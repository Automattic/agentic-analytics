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


if __name__ == "__main__":
    unittest.main()
