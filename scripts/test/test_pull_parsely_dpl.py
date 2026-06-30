import datetime as dt
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "db"))
import pull_parsely_dpl as p  # noqa: E402


class PullTest(unittest.TestCase):
    def test_daterange_inclusive(self):
        days = list(p.daterange(dt.date(2026, 5, 1), dt.date(2026, 5, 3)))
        self.assertEqual(days, [dt.date(2026, 5, 1), dt.date(2026, 5, 2), dt.date(2026, 5, 3)])

    def test_s3_src_with_site(self):
        self.assertEqual(
            p.s3_src("parsely-dw-acme", "blog.com", dt.date(2026, 5, 1)),
            "s3://parsely-dw-acme/by-site/site=blog.com/day=2026-05-01/",
        )

    def test_s3_src_all_sites(self):
        self.assertEqual(
            p.s3_src("parsely-dw-acme", None, dt.date(2026, 5, 1)),
            "s3://parsely-dw-acme/by-site/",
        )

    def test_dest_dir(self):
        self.assertEqual(
            p.dest_dir(Path("/lk"), "blog.com", dt.date(2026, 5, 1)),
            Path("/lk/dpl/events/site=blog.com/day=2026-05-01"),
        )


if __name__ == "__main__":
    unittest.main()
