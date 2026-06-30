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


def _row(**over):
    base = {c: "" for c in events.EVENT_COLUMNS}
    base.update(over)
    return base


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


if __name__ == "__main__":
    unittest.main()
