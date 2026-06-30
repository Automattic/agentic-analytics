"""Build tiny DPL parquet fixtures in the lake layout for tests (requires duckdb)."""
from __future__ import annotations

from pathlib import Path

import duckdb


def write_dpl_events(root: Path, site: str, day: str, hour: str, rows: list) -> Path:
	"""Write rows (list of dicts of DATA columns, e.g. action/apikey/ts_action/extra_data)
	to <root>/dpl/events/site=<site>/day=<day>/hour=<hour>/part-0.parquet. All-VARCHAR."""
	if not rows:
		raise ValueError("write_dpl_events: rows must be non-empty")
	d = root / "dpl" / "events" / f"site={site}" / f"day={day}" / f"hour={hour}"
	d.mkdir(parents=True, exist_ok=True)
	out = d / "part-0.parquet"
	cols = list(rows[0].keys())
	con = duckdb.connect()
	con.execute("CREATE TABLE t (" + ", ".join(f'"{c}" VARCHAR' for c in cols) + ")")
	con.executemany(
		"INSERT INTO t VALUES (" + ", ".join("?" for _ in cols) + ")",
		[[r[c] for c in cols] for r in rows],
	)
	out_sql = out.as_posix().replace("'", "''")
	con.execute(f"COPY t TO '{out_sql}' (FORMAT PARQUET)")
	con.close()
	return out
