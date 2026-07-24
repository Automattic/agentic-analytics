"""Write the same events as gz (old format) AND parquet (lake) for source-parity tests."""
from __future__ import annotations

import gzip
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "db", "lib"))
import catalog  # noqa: E402
import fixtures  # noqa: E402


def write_dual(tmp_root: Path, rows: list):
	"""rows: full ev dicts incl. action, apikey, ts_action, extra_data(dict), etc.
	Groups by (apikey, day, hour) from ts_action (YYYY-MM-DDTHH...). Returns
	(gz_dir, lake_root, con-with-dpl_events)."""
	gz_dir = tmp_root / "gz"
	lake_root = tmp_root / "lake"
	# gz: one file per day under YYYY/MM/DD/ (matches the old cache glob **/*.gz)
	by_day: dict = {}
	for r in rows:
		day = r["ts_action"][:10]  # YYYY-MM-DD
		by_day.setdefault(day, []).append(r)
	for day, drows in by_day.items():
		y, m, d = day.split("-")
		ddir = gz_dir / y / m / d
		ddir.mkdir(parents=True, exist_ok=True)
		with gzip.open(ddir / "part.jsonl.gz", "wt", encoding="utf-8") as fh:
			for r in drows:
				fh.write(json.dumps(r) + "\n")  # extra_data stays a dict in gz
	# parquet: lake layout; extra_data serialized to a JSON string (production shape)
	# Group by (apikey, day, hour) so all rows sharing a partition are written at once;
	# calling write_dpl_events once per row would overwrite part-0.parquet each time.
	by_partition: dict = {}
	for r in rows:
		day = r["ts_action"][:10]
		hour = r["ts_action"][11:13]
		key = (r["apikey"], day, hour)
		prow = dict(r)
		prow["extra_data"] = json.dumps(r.get("extra_data") or {})
		# only data columns; apikey/day/hour come from the path
		prow.pop("apikey", None); prow.pop("day", None); prow.pop("hour", None)
		by_partition.setdefault(key, []).append(prow)
	for (apikey, day, hour), prows in by_partition.items():
		fixtures.write_dpl_events(lake_root, apikey, day, hour, prows)
	con = catalog.connect(lake_root)
	catalog.ensure_view(con, "dpl", "events", root=lake_root)
	return gz_dir, lake_root, con
