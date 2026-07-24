"""Unit tests for refresh_cache.py.

Run from the repo root:
    python3 scripts/test_refresh_cache.py

Stdlib only on purpose, matching the rest of the project.
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import refresh_cache  # noqa: E402


class ReadCacheDirTest(unittest.TestCase):
    def test_reads_cache_dir_from_bucket_json(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            (tdp / "agentic-analytics").mkdir()
            (tdp / "agentic-analytics" / "bucket.json").write_text(
                json.dumps({"bucket": "parsely-dw-acme", "cache_dir": "acme"})
            )
            self.assertEqual(refresh_cache.read_cache_dir(tdp), "acme")

    def test_returns_none_when_missing(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertIsNone(refresh_cache.read_cache_dir(Path(td)))

    def test_returns_none_on_malformed_json(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            (tdp / "agentic-analytics").mkdir()
            (tdp / "agentic-analytics" / "bucket.json").write_text("not-json{{{")
            self.assertIsNone(refresh_cache.read_cache_dir(tdp))

    def test_returns_none_when_cache_dir_field_absent(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            (tdp / "agentic-analytics").mkdir()
            (tdp / "agentic-analytics" / "bucket.json").write_text(
                json.dumps({"bucket": "parsely-dw-acme"})
            )
            self.assertIsNone(refresh_cache.read_cache_dir(tdp))


class ClearDirTest(unittest.TestCase):
    def test_removes_dir_and_reports_bytes(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            target = tdp / "victim"
            (target / "a" / "b").mkdir(parents=True)
            (target / "a" / "b" / "f.gz").write_bytes(b"x" * 100)
            (target / "a" / "g.gz").write_bytes(b"y" * 50)
            ok, freed = refresh_cache.clear_dir(target)
            self.assertTrue(ok)
            self.assertEqual(freed, 150)
            self.assertFalse(target.exists())

    def test_returns_false_when_missing(self):
        with tempfile.TemporaryDirectory() as td:
            ok, freed = refresh_cache.clear_dir(Path(td) / "nope")
            self.assertFalse(ok)
            self.assertEqual(freed, 0)

    def test_returns_false_when_path_is_a_file(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "f"
            f.write_text("hi")
            ok, freed = refresh_cache.clear_dir(f)
            self.assertFalse(ok)
            self.assertEqual(freed, 0)
            self.assertTrue(f.exists())


class ClearFileTest(unittest.TestCase):
    def test_removes_file_and_reports_bytes(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "catalog.duckdb"
            f.write_bytes(b"x" * 512)
            ok, freed = refresh_cache.clear_file(f)
            self.assertTrue(ok)
            self.assertEqual(freed, 512)
            self.assertFalse(f.exists())

    def test_returns_false_when_missing(self):
        with tempfile.TemporaryDirectory() as td:
            ok, freed = refresh_cache.clear_file(Path(td) / "nope.db")
            self.assertFalse(ok)
            self.assertEqual(freed, 0)

    def test_returns_false_when_path_is_a_directory(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td) / "subdir"
            d.mkdir()
            ok, freed = refresh_cache.clear_file(d)
            self.assertFalse(ok)
            self.assertEqual(freed, 0)
            self.assertTrue(d.exists())


class FmtSizeTest(unittest.TestCase):
    def test_bytes(self):
        self.assertEqual(refresh_cache._fmt_size(0), "0 B")
        self.assertEqual(refresh_cache._fmt_size(1), "1 B")
        self.assertEqual(refresh_cache._fmt_size(1023), "1023 B")

    def test_kilobytes(self):
        self.assertEqual(refresh_cache._fmt_size(1024), "1.0 KB")
        self.assertEqual(refresh_cache._fmt_size(1536), "1.5 KB")

    def test_megabytes(self):
        self.assertEqual(refresh_cache._fmt_size(1024 * 1024), "1.0 MB")
        self.assertEqual(refresh_cache._fmt_size(int(2.5 * 1024 * 1024)), "2.5 MB")

    def test_gigabytes(self):
        self.assertEqual(refresh_cache._fmt_size(1024 ** 3), "1.0 GB")
        self.assertEqual(refresh_cache._fmt_size(int(3.7 * 1024 ** 3)), "3.7 GB")

    def test_handles_values_larger_than_a_terabyte(self):
        # Bytes freed could plausibly exceed 1024 GB for big customers; the
        # formatter should still produce something reasonable rather than
        # raise.
        self.assertEqual(refresh_cache._fmt_size(2048 * 1024 ** 3), "2048.0 GB")


class MainTest(unittest.TestCase):
    def _fake_env(self, td: Path) -> dict:
        """Return env vars pointing config at td/config, lake at td/lake, and the
        legacy gz cache at td/cache (so the legacy sweep is isolated from the
        real ~/.cache)."""
        return {
            "XDG_CONFIG_HOME": str(td / "config"),
            "AGENTIC_ANALYTICS_DATA_DIR": str(td / "lake"),
            "XDG_CACHE_HOME": str(td / "cache"),
        }

    def test_exits_nonzero_when_no_bucket_json(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            env = self._fake_env(tdp)
            with mock.patch.dict(os.environ, env, clear=False):
                buf_out, buf_err = io.StringIO(), io.StringIO()
                with redirect_stdout(buf_out), redirect_stderr(buf_err):
                    rc = refresh_cache.main()
                self.assertEqual(rc, 1)
                self.assertIn("init", buf_err.getvalue())

    def test_clears_dpl_events_and_catalog_for_configured_customer(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            env = self._fake_env(tdp)

            # Write bucket.json so main() can read the customer name.
            cfg_dir = tdp / "config" / "agentic-analytics"
            cfg_dir.mkdir(parents=True)
            (cfg_dir / "bucket.json").write_text(
                json.dumps({"bucket": "parsely-dw-acme", "cache_dir": "acme"})
            )

            # Fake DPL events tree under the lake root.
            lake_root = tdp / "lake"
            dpl_events = lake_root / "dpl" / "events" / "apikey=blog.acme.com" / "day=2026-05-14"
            dpl_events.mkdir(parents=True)
            (dpl_events / "part0.parquet").write_bytes(b"z" * 1024)

            # Fake catalog file and its WAL sidecar.
            catalog = lake_root / "catalog.duckdb"
            catalog.write_bytes(b"w" * 2048)
            catalog_wal = lake_root / "catalog.duckdb.wal"
            catalog_wal.write_bytes(b"v" * 256)

            # A sibling directory that should NOT be touched.
            other = lake_root / "other-data"
            other.mkdir(parents=True)
            (other / "keep.txt").write_bytes(b"q" * 10)

            with mock.patch.dict(os.environ, env, clear=False):
                buf_out = io.StringIO()
                with redirect_stdout(buf_out):
                    rc = refresh_cache.main()
                self.assertEqual(rc, 0)

            # dpl/events subtree cleared.
            self.assertFalse((lake_root / "dpl" / "events").exists())
            # catalog.duckdb cleared.
            self.assertFalse(catalog.exists())
            # catalog.duckdb.wal sidecar cleared.
            self.assertFalse(catalog_wal.exists())
            # Unrelated sibling untouched.
            self.assertTrue(other.exists())
            self.assertTrue((other / "keep.txt").exists())
            # Config untouched.
            self.assertTrue((cfg_dir / "bucket.json").exists())

            output = buf_out.getvalue()
            # Reports the customer scope.
            self.assertIn("Cleared cache for 'acme'", output)
            # Reports total bytes freed (1024 dpl + 2048 catalog + 256 wal = 3328 B = 3.25 KB... but
            # _fmt_size divides by 1024 twice: 3328/1024 = 3.25 KB -> "3.2 KB" due to f"{n:.1f}").
            self.assertIn("Freed: 3.2 KB", output)
            # Lists all three paths cleared.
            self.assertIn("dpl/events", output)
            self.assertIn("catalog.duckdb", output)
            self.assertIn("catalog.duckdb.wal", output)

    def test_clears_legacy_gz_cache_for_upgrading_users(self):
        """A pre-lake install leaves a gz cache + duckdb-tmp under the XDG cache
        home. refresh-cache must sweep them (scoped to this customer's cache_dir)
        while leaving an unrelated customer's cache and a non-agentic sibling
        untouched."""
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            env = self._fake_env(tdp)
            cfg_dir = tdp / "config" / "agentic-analytics"
            cfg_dir.mkdir(parents=True)
            (cfg_dir / "bucket.json").write_text(
                json.dumps({"bucket": "parsely-dw-acme", "cache_dir": "acme"})
            )
            # Lake root exists but is empty; the point of this test is the
            # legacy sweep, not the lake clearing.
            (tdp / "lake").mkdir(parents=True)

            cache_root = tdp / "cache" / "agentic-analytics"
            # This customer's legacy gz cache + a duckdb-tmp working dir.
            legacy_gz = cache_root / "dpl" / "acme" / "2026" / "05" / "14"
            legacy_gz.mkdir(parents=True)
            (legacy_gz / "evt.gz").write_bytes(b"z" * 2048)
            duckdb_tmp = cache_root / "duckdb-tmp"
            duckdb_tmp.mkdir(parents=True)
            (duckdb_tmp / "scratch.db").write_bytes(b"w" * 512)
            # A DIFFERENT customer's legacy cache must survive.
            other_customer = cache_root / "dpl" / "other-customer"
            other_customer.mkdir(parents=True)
            (other_customer / "evt.gz").write_bytes(b"q" * 10)
            # A non-agentic sibling under the cache home must survive.
            (tdp / "cache" / "unrelated-app").mkdir(parents=True)

            with mock.patch.dict(os.environ, env, clear=False):
                buf_out = io.StringIO()
                with redirect_stdout(buf_out):
                    rc = refresh_cache.main()
                self.assertEqual(rc, 0)

            # This customer's legacy gz cache + duckdb-tmp are gone.
            self.assertFalse((cache_root / "dpl" / "acme").exists())
            self.assertFalse(duckdb_tmp.exists())
            # Other customer's legacy cache is untouched.
            self.assertTrue(other_customer.exists())
            self.assertTrue((other_customer / "evt.gz").exists())
            # Non-agentic sibling untouched.
            self.assertTrue((tdp / "cache" / "unrelated-app").exists())

            output = buf_out.getvalue()
            self.assertIn("dpl/acme", output)
            self.assertIn("legacy gz cache", output)
            self.assertIn("duckdb-tmp", output)
            self.assertIn("legacy", output)
            # The other customer's path must NOT appear in the output.
            self.assertNotIn("other-customer", output)

    def test_runs_clean_when_lake_already_empty(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            env = self._fake_env(tdp)
            cfg_dir = tdp / "config" / "agentic-analytics"
            cfg_dir.mkdir(parents=True)
            (cfg_dir / "bucket.json").write_text(
                json.dumps({"cache_dir": "acme"})
            )
            # Lake root exists but dpl/events and catalog.duckdb do not.
            (tdp / "lake").mkdir(parents=True)
            with mock.patch.dict(os.environ, env, clear=False):
                buf_out = io.StringIO()
                with redirect_stdout(buf_out):
                    rc = refresh_cache.main()
                self.assertEqual(rc, 0)
                self.assertIn("nothing to clear", buf_out.getvalue())


if __name__ == "__main__":
    unittest.main()
