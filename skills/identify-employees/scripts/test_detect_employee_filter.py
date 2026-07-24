import os, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir, os.pardir, "scripts", "db", "lib"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir, os.pardir, "scripts", "test"))
import catalog, fixtures  # noqa
import detect_employee_filter as d  # noqa

try:
    import duckdb  # noqa: F401
    _HAS_DUCKDB = True
except ImportError:
    _HAS_DUCKDB = False


@unittest.skipUnless(_HAS_DUCKDB, "duckdb not installed; install with `pip install duckdb`")
class CollectTest(unittest.TestCase):
    def _make_con(self, tmp):
        root = Path(tmp)
        fixtures.write_dpl_events(root, "s.com", "2026-05-01", "00", [
            {"action": "pageview", "apikey": "s.com", "ts_action": "2026-05-01T00:00:01Z",
             "extra_data": '{"is_employee": true}'},
            {"action": "conversion", "apikey": "s.com", "ts_action": "2026-05-01T00:00:02Z",
             "extra_data": '{"is_employee": true}'},
        ])
        con = catalog.connect(root)
        catalog.ensure_view(con, "dpl", "events", root=root)
        return con, root

    def test_collect_counts_pageviews_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            con, _ = self._make_con(tmp)
            counts, total = d.collect_extra_data_stats(con)
            self.assertEqual(total, 1)  # only the pageview counts
            self.assertEqual(counts[("is_employee", "true")], 1)

    def test_detection_selects_whitelisted_key(self):
        # Build a fixture with enough pageviews for the share guardrails:
        # 1 tagged out of 100 total = 1%, which is within [0.1%, 25%].
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rows = [
                {"action": "pageview", "apikey": "s.com",
                 "ts_action": f"2026-05-01T00:{m:02d}:00Z",
                 "extra_data": '{}'}
                for m in range(99)
            ] + [
                {"action": "pageview", "apikey": "s.com", "ts_action": "2026-05-01T01:00:00Z",
                 "extra_data": '{"is_employee": true}'},
            ]
            fixtures.write_dpl_events(root, "s.com", "2026-05-01", "00", rows)
            con = catalog.connect(root)
            catalog.ensure_view(con, "dpl", "events", root=root)

            counts, total = d.collect_extra_data_stats(con)
            self.assertEqual(total, 100)
            self.assertEqual(counts[("is_employee", "true")], 1)

            filt = d.detect_filter(counts, total)
            self.assertIsNotNone(filt)
            self.assertEqual(filt["extra_data_key"], "is_employee")
            self.assertEqual(filt["extra_data_value"], True)
            self.assertAlmostEqual(filt["detected_share_pct"], 1.0)
            self.assertEqual(filt["tagged_event_count"], 1)
            self.assertEqual(filt["sample_event_count"], 100)

            # conversion events must not appear in counts
            self.assertNotIn(("is_employee", "true"),
                             {k for k in counts if counts[k] == 0})

    def test_collect_handles_struct_extra_data(self):
        # Production by-apikey parquet carries `extra_data` as a STRUCT (dict),
        # not a JSON string. collect_extra_data_stats must handle that path:
        # `ed = json.loads(ed_str) if isinstance(ed_str, str) else ed_str` keeps
        # the dict as-is, then iterates .items(). A BOOLEAN is_employee must
        # round-trip as Python True so json.dumps(True) == "true" matches the
        # string-shaped fixture path's count key.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rows = [
                {"action": "pageview", "apikey": "s.com",
                 "ts_action": f"2026-05-01T00:{m:02d}:00Z",
                 "extra_data": {}}
                for m in range(99)
            ] + [
                {"action": "pageview", "apikey": "s.com",
                 "ts_action": "2026-05-01T01:00:00Z",
                 "extra_data": {"is_employee": True}},
            ]
            fixtures.write_dpl_events_struct(root, "s.com", "2026-05-01", "00", rows)
            con = catalog.connect(root)
            catalog.ensure_view(con, "dpl", "events", root=root)

            counts, total = d.collect_extra_data_stats(con)
            self.assertEqual(total, 100)
            # Same count key as the string-shaped fixtures: ("is_employee", "true")
            self.assertEqual(counts[("is_employee", "true")], 1)

            filt = d.detect_filter(counts, total)
            self.assertIsNotNone(filt)
            self.assertEqual(filt["extra_data_key"], "is_employee")
            self.assertIs(filt["extra_data_value"], True)


if __name__ == "__main__":
    unittest.main()
