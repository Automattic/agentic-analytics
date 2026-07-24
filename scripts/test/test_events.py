import os
import sys
import tempfile
import unittest
from pathlib import Path

_LIB = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "db", "lib")
sys.path.insert(0, _LIB)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalog  # noqa: E402
import events  # noqa: E402
import fixtures  # noqa: E402

try:
    import duckdb  # noqa: F401
    _HAS_DUCKDB = True
except ImportError:
    _HAS_DUCKDB = False


def _row(**over):
    base = {c: "" for c in events.EVENT_COLUMNS}
    base.update(over)
    return base


@unittest.skipUnless(_HAS_DUCKDB, "duckdb not installed; install with `pip install duckdb`")
class EventsTest(unittest.TestCase):
    def _con(self, root):
        rows = [
            _row(action="pageview", apikey="s.com", ts_action="2026-05-01T00:00:01Z",
                 extra_data='{"is_staff": true}'),
            _row(action="conversion", apikey="s.com", ts_action="2026-05-01T00:00:02Z",
                 extra_data='{"_conversion_type": "newsletter_signup"}'),
        ]
        fixtures.write_dpl_events(root, "s.com", "2026-05-01", "00", rows)
        con = catalog.connect(root)
        catalog.ensure_view(con, "dpl", "events", root=root)
        return con

    def test_yields_rows_with_extra_data_parsed(self):
        with tempfile.TemporaryDirectory() as tmp:
            con = self._con(Path(tmp))
            evs = list(events.query_event_rows(con, "s.com", "2026-05-01", "2026-05-01"))
            self.assertEqual(len(evs), 2)
            by_action = {e["action"]: e for e in evs}
            self.assertEqual(by_action["pageview"]["extra_data"], {"is_staff": True})
            self.assertEqual(by_action["conversion"]["extra_data"]["_conversion_type"], "newsletter_signup")
            self.assertEqual(by_action["pageview"]["apikey"], "s.com")

    def test_site_and_day_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            con = self._con(Path(tmp))
            self.assertEqual(list(events.query_event_rows(con, "other.com", "2026-05-01", "2026-05-01")), [])
            self.assertEqual(list(events.query_event_rows(con, "s.com", "2026-04-01", "2026-04-30")), [])

    def test_all_sites_when_site_is_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixtures.write_dpl_events(
                root, "a.com", "2026-05-01", "00",
                [_row(action="pageview", apikey="a.com",
                      ts_action="2026-05-01T00:00:01Z", extra_data="{}")],
            )
            fixtures.write_dpl_events(
                root, "b.com", "2026-05-01", "00",
                [_row(action="pageview", apikey="b.com",
                      ts_action="2026-05-01T00:00:02Z", extra_data="{}")],
            )
            con = catalog.connect(root)
            catalog.ensure_view(con, "dpl", "events", root=root)
            evs = list(events.query_event_rows(con, None, "2026-05-01", "2026-05-01"))
            self.assertEqual({e["apikey"] for e in evs}, {"a.com", "b.com"})
            # Day filter still applies with site=None.
            self.assertEqual(
                list(events.query_event_rows(con, None, "2026-04-01", "2026-04-30")), [])

    def test_apikey_from_hive_partition_when_no_apikey_data_column(self):
        """Real by-apikey parquet has NO `apikey` data column — the site identity
        lives only in the Hive `apikey=` partition (the directory name
        `apikey=<apikey>/`). query_event_rows selects that virtual column so
        report code reading ev.get('apikey') keeps working against the
        production parquet shape."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Row has NO `apikey` key — matches real by-apikey parquet data columns.
            row = {c: "" for c in events.EVENT_COLUMNS}
            row.update(action="pageview", ts_action="2026-05-01T00:00:01Z",
                       extra_data="{}")
            fixtures.write_dpl_events(root, "example.com", "2026-05-01", "00", [row])
            con = catalog.connect(root)
            catalog.ensure_view(con, "dpl", "events", root=root)
            evs = list(events.query_event_rows(con, "example.com",
                                               "2026-05-01", "2026-05-01"))
            self.assertEqual(len(evs), 1)
            self.assertEqual(evs[0]["apikey"], "example.com")  # from hive `apikey` partition


@unittest.skipUnless(_HAS_DUCKDB, "duckdb not installed; install with `pip install duckdb`")
class EventsStructExtraDataTest(unittest.TestCase):
    """Exercises the *struct* shape of `extra_data` — what the production DPL
    by-apikey repartition pipeline actually writes (parquet STRUCT, not a JSON
    string). The string shape is covered by EventsTest above; this covers the
    branch in events.query_event_rows that leaves a dict extra_data as-is
    (instead of json.loads-ing it). See events.py docstring."""

    def _con(self, root):
        # No `apikey` key in the row — matches real by-apikey parquet (apikey is the
        # Hive partition key, not a data column). extra_data is a Python dict
        # (written as a STRUCT), with keys unioned across rows (missing -> NULL)
        # and a nested struct, plus a timestamp-looking leaf kept as VARCHAR.
        rows = [
            {c: "" for c in events.EVENT_COLUMNS}
            for _ in range(2)
        ]
        rows[0].update(action="pageview", ts_action="2026-05-01T00:00:01Z",
                        extra_data={"is_staff": True,
                                    "parsely:metadata-detection":
                                        {"version": 1, "url": "2026-05-01T00:00:00", "hash": 9}})
        rows[1].update(action="conversion", ts_action="2026-05-01T00:00:02Z",
                        extra_data={"_conversion_type": "newsletter_signup",
                                    "parsely:metadata-detection":
                                        {"version": 0, "url": "https://x", "hash": 1}})
        fixtures.write_dpl_events_struct(root, "s.com", "2026-05-01", "00", rows)
        con = catalog.connect(root)
        catalog.ensure_view(con, "dpl", "events", root=root)
        return con

    def test_extra_data_is_a_dict_not_a_string(self):
        with tempfile.TemporaryDirectory() as tmp:
            con = self._con(Path(tmp))
            evs = list(events.query_event_rows(con, "s.com", "2026-05-01", "2026-05-01"))
            self.assertEqual(len(evs), 2)
            by_action = {e["action"]: e for e in evs}
            # struct path: extra_data arrives as a dict (not a JSON string)
            self.assertIsInstance(by_action["pageview"]["extra_data"], dict)
            self.assertIsInstance(by_action["conversion"]["extra_data"], dict)
            self.assertEqual(by_action["pageview"]["extra_data"]["is_staff"], True)
            self.assertEqual(by_action["conversion"]["extra_data"]["_conversion_type"],
                             "newsletter_signup")

    def test_nested_struct_round_trips_as_nested_dict(self):
        with tempfile.TemporaryDirectory() as tmp:
            con = self._con(Path(tmp))
            evs = list(events.query_event_rows(con, "s.com", "2026-05-01", "2026-05-01"))
            by_action = {e["action"]: e for e in evs}
            nested = by_action["pageview"]["extra_data"]["parsely:metadata-detection"]
            self.assertIsInstance(nested, dict)
            # timestamp-looking `url` stays a string (VARCHAR), NOT a timestamp
            self.assertEqual(nested["url"], "2026-05-01T00:00:00")
            self.assertEqual(nested["version"], 1)
            self.assertEqual(nested["hash"], 9)

    def test_unioned_keys_missing_become_none(self):
        # is_staff is only on the pageview; _conversion_type only on the
        # conversion. Across the struct view they union and missing -> None.
        with tempfile.TemporaryDirectory() as tmp:
            con = self._con(Path(tmp))
            evs = list(events.query_event_rows(con, "s.com", "2026-05-01", "2026-05-01"))
            by_action = {e["action"]: e for e in evs}
            self.assertIsNone(by_action["conversion"]["extra_data"].get("is_staff"))
            self.assertIsNone(by_action["pageview"]["extra_data"].get("_conversion_type"))

    def test_null_extra_data_row(self):
        # An hour always has at least one event with extra_data, so the struct
        # column has keys; events whose extra_data is NULL come back as None
        # (the whole struct is NULL), NOT coerced to {} — the struct path leaves
        # a non-str extra_data untouched.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = {c: "" for c in events.EVENT_COLUMNS}
            rows = [
                dict(base, action="pageview", ts_action="2026-05-01T00:00:01Z",
                     extra_data={"is_staff": True}),
                dict(base, action="conversion", ts_action="2026-05-01T00:00:02Z",
                     extra_data={"_conversion_type": "x"}),
                dict(base, action="pageview", ts_action="2026-05-01T00:00:03Z",
                     extra_data=None),
            ]
            fixtures.write_dpl_events_struct(root, "s.com", "2026-05-01", "00", rows)
            con = catalog.connect(root)
            catalog.ensure_view(con, "dpl", "events", root=root)
            evs = list(events.query_event_rows(con, "s.com", "2026-05-01", "2026-05-01"))
            self.assertEqual(len(evs), 3)
            by_ts = {e["ts_action"]: e for e in evs}
            self.assertIsNone(by_ts["2026-05-01T00:00:03Z"]["extra_data"])
            self.assertIsInstance(by_ts["2026-05-01T00:00:01Z"]["extra_data"], dict)
            self.assertIsInstance(by_ts["2026-05-01T00:00:02Z"]["extra_data"], dict)


if __name__ == "__main__":
    unittest.main()
