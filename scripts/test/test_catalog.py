import os
import sys
import tempfile
import unittest
from pathlib import Path

_LIB = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "db", "lib")
sys.path.insert(0, _LIB)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalog  # noqa: E402
import fixtures  # noqa: E402

try:
    import duckdb  # noqa: F401
    _HAS_DUCKDB = True
except ImportError:
    _HAS_DUCKDB = False


@unittest.skipUnless(_HAS_DUCKDB, "duckdb not installed; install with `pip install duckdb`")
class CatalogTest(unittest.TestCase):
    def test_ensure_view_queryable_with_hive_partitions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixtures.write_dpl_events(
                root, "blog.parsely.com", "2026-05-01", "00",
                [{"action": "pageview", "apikey": "blog.parsely.com", "ts_action": "2026-05-01T00:00:01Z"}],
            )
            con = catalog.connect(root)
            view = catalog.ensure_view(con, "dpl", "events", root=root)
            self.assertEqual(view, "dpl_events")
            n = con.execute(
                "SELECT count(*) FROM dpl_events WHERE apikey = ? AND day = ?",
                ["blog.parsely.com", "2026-05-01"],
            ).fetchone()[0]
            self.assertEqual(n, 1)

    def test_connect_sets_memory_limit_and_temp_directory(self):
        # The journey report materializes tens of millions of rows into CREATE
        # TEMP TABLE derived tables. Without a memory cap and a spill path those
        # tables are pinned in RAM and can consume 40+ GB on a large lake. This
        # test pins both pragmas so the cap cannot be removed by accident.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            con = catalog.connect(root)
            settings = dict(con.execute(
                "SELECT name, value FROM duckdb_settings() "
                "WHERE name IN ('memory_limit', 'temp_directory')"
            ).fetchall())
            # DuckDB renders the limit in GiB, so just assert it is set and
            # is not the default "0GB" (unlimited) sentinel.
            self.assertIn("memory_limit", settings)
            self.assertNotEqual(settings["memory_limit"], "0GB")
            self.assertIn("temp_directory", settings)
            self.assertIn(str(root), settings["temp_directory"])

    def test_connect_memory_limit_overridable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = os.environ.get("AGENTIC_ANALYTICS_MEMORY_LIMIT")
            os.environ["AGENTIC_ANALYTICS_MEMORY_LIMIT"] = "2GB"
            try:
                con = catalog.connect(root)
                mem = dict(con.execute(
                    "SELECT name, value FROM duckdb_settings() "
                    "WHERE name = 'memory_limit'"
                ).fetchall())["memory_limit"]
                # 2GB renders as ~1.8 GiB; the default 8GB renders as ~7.4
                # GiB, so the override must be strictly smaller.
                self.assertTrue("GiB" in mem or "MiB" in mem,
                                "memory_limit not rendered as a size: " + str(mem))
                self.assertNotIn("7.4 GiB", str(mem))
            finally:
                if old is None:
                    os.environ.pop("AGENTIC_ANALYTICS_MEMORY_LIMIT", None)
                else:
                    os.environ["AGENTIC_ANALYTICS_MEMORY_LIMIT"] = old


if __name__ == "__main__":
    unittest.main()
