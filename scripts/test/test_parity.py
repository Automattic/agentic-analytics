"""Verify write_dual groups rows per partition (no overwrite) and both formats are consistent."""
from __future__ import annotations

import gzip
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

_LIB = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "db", "lib")
sys.path.insert(0, _LIB)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import events  # noqa: E402
import parity  # noqa: E402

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
class WriteJualParityTest(unittest.TestCase):
	def test_no_overwrite_and_both_formats_consistent(self):
		rows = [
			_row(apikey="s.com", ts_action="2026-05-01T00:00:01Z", action="pageview"),
			_row(apikey="s.com", ts_action="2026-05-01T00:30:02Z", action="pageview"),
			_row(apikey="s.com", ts_action="2026-05-02T00:00:03Z", action="pageview"),
		]
		with tempfile.TemporaryDirectory() as tmp:
			gz_dir, lake_root, con = parity.write_dual(Path(tmp), rows)

			# parquet: both same-partition rows must be present (not overwritten)
			n = con.execute(
				"SELECT count(*) FROM dpl_events WHERE apikey = 's.com'"
			).fetchone()[0]
			self.assertEqual(n, 3, "same-partition rows must not overwrite each other")

			# gz: 3 event lines total across all .gz files
			gz_lines = []
			for gz_file in sorted(gz_dir.rglob("*.gz")):
				with gzip.open(gz_file, "rt", encoding="utf-8") as fh:
					gz_lines.extend(line for line in fh if line.strip())
			self.assertEqual(len(gz_lines), 3, "gz side must have all 3 event lines")


if __name__ == "__main__":
	unittest.main()
