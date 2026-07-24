import datetime as dt
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "db"))
import pull_parsely_dpl as p  # noqa: E402


class PullTest(unittest.TestCase):
    def test_daterange_inclusive(self):
        days = list(p.daterange(dt.date(2026, 5, 1), dt.date(2026, 5, 3)))
        self.assertEqual(days, [dt.date(2026, 5, 1), dt.date(2026, 5, 2), dt.date(2026, 5, 3)])

    def test_s3_src_with_site(self):
        self.assertEqual(
            p.s3_src("parsely-dw-acme", "blog.com", dt.date(2026, 5, 1)),
            "s3://parsely-dw-acme/by-apikey/apikey=blog.com/day=2026-05-01/",
        )

    def test_s3_src_all_sites(self):
        self.assertEqual(
            p.s3_src("parsely-dw-acme", None, dt.date(2026, 5, 1)),
            "s3://parsely-dw-acme/by-apikey/",
        )

    def test_dest_dir(self):
        self.assertEqual(
            p.dest_dir(Path("/lk"), "blog.com", dt.date(2026, 5, 1)),
            Path("/lk/dpl/events/apikey=blog.com/day=2026-05-01"),
        )


class MainWholeBucketModeTest(unittest.TestCase):
    """Regression coverage for the bug where a second no-site invocation silently
    no-op'd once the lake had *any* parquet in it, from any site — a partial or
    interrupted sync could never be completed by retrying."""

    def _run(self, root: Path, mock_subprocess) -> int:
        mock_subprocess.call.return_value = 0
        return p.main(
            [
                "--bucket", "parsely-dw-acme",
                "--start", "2026-05-25", "--end", "2026-07-22",
                "--root", str(root),
                "--dry-run",
            ]
        )

    def test_second_invocation_still_syncs_when_lake_has_other_site_data(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Simulate a prior run that fully synced one site (e.g. barrons.com)
            # but was interrupted before wsj.com's files landed.
            other_site_day = root / "dpl" / "events" / "apikey=barrons.com" / "day=2026-07-21"
            other_site_day.mkdir(parents=True)
            (other_site_day / "part-0.parquet").write_bytes(b"x")

            with mock.patch.object(p, "subprocess") as mock_subprocess:
                rc1 = self._run(root, mock_subprocess)
                rc2 = self._run(root, mock_subprocess)

            self.assertEqual(rc1, 0)
            self.assertEqual(rc2, 0)
            self.assertEqual(
                mock_subprocess.call.call_count,
                2,
                "each invocation must attempt the sync — the lake already having "
                "some other site's parquet must not skip it",
            )

    def test_syncs_whole_prefix_once_per_invocation_not_once_per_day(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with mock.patch.object(p, "subprocess") as mock_subprocess:
                self._run(root, mock_subprocess)

            self.assertEqual(mock_subprocess.call.call_count, 1)
            cmd = mock_subprocess.call.call_args_list[0].args[0]
            self.assertIn("s3://parsely-dw-acme/by-apikey/", cmd)


class MainSiteModeSkipTest(unittest.TestCase):
    """--site mode's per-day skip must be unaffected by the whole-bucket fix."""

    def test_skips_only_the_day_already_present_for_the_given_site(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            site = "wsj.com"
            present_day = root / "dpl" / "events" / f"apikey={site}" / "day=2026-07-21"
            present_day.mkdir(parents=True)
            (present_day / "part-0.parquet").write_bytes(b"x")

            with mock.patch.object(p, "subprocess") as mock_subprocess:
                mock_subprocess.call.return_value = 0
                rc = p.main(
                    [
                        "--bucket", "parsely-dw-acme",
                        "--site", site,
                        "--start", "2026-07-21", "--end", "2026-07-23",
                        "--root", str(root),
                        "--dry-run",
                    ]
                )

            self.assertEqual(rc, 0)
            calls = mock_subprocess.call.call_args_list
            self.assertEqual(len(calls), 2, "only the two missing days should be synced")
            synced_days = {c.args[0][3].rstrip("/").rsplit("day=", 1)[1] for c in calls}
            self.assertEqual(synced_days, {"2026-07-22", "2026-07-23"})

    def test_force_resyncs_the_already_present_day_too(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            site = "wsj.com"
            present_day = root / "dpl" / "events" / f"apikey={site}" / "day=2026-07-21"
            present_day.mkdir(parents=True)
            (present_day / "part-0.parquet").write_bytes(b"x")

            with mock.patch.object(p, "subprocess") as mock_subprocess:
                mock_subprocess.call.return_value = 0
                rc = p.main(
                    [
                        "--bucket", "parsely-dw-acme",
                        "--site", site,
                        "--start", "2026-07-21", "--end", "2026-07-21",
                        "--root", str(root),
                        "--dry-run",
                        "--force",
                    ]
                )

            self.assertEqual(rc, 0)
            self.assertEqual(mock_subprocess.call.call_count, 1)


if __name__ == "__main__":
    unittest.main()
