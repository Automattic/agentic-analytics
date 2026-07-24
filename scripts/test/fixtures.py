"""Build tiny DPL parquet fixtures in the lake layout for tests (requires duckdb)."""
from __future__ import annotations

from pathlib import Path

# duckdb imported lazily inside write_dpl_events() / write_dpl_events_struct() so
# this module imports without duckdb installed (lets test collection succeed in CI
# envs that haven't provisioned duckdb; the duckdb-dependent tests skip themselves).


def write_dpl_events(root: Path, site: str, day: str, hour: str, rows: list) -> Path:
	"""Write rows (list of dicts of DATA columns, e.g. action/apikey/ts_action/extra_data)
	to <root>/dpl/events/apikey=<site>/day=<day>/hour=<hour>/part-0.parquet. All-VARCHAR.

	`extra_data`, when present, is written as a JSON **string** (VARCHAR). This is
	the legacy-gz / processed-pixel-logs shape. For the production by-apikey shape —
	where the DPL repartition pipeline writes `extra_data` as a parquet STRUCT —
	use write_dpl_events_struct() instead."""
	import duckdb

	if not rows:
		raise ValueError("write_dpl_events: rows must be non-empty")
	d = root / "dpl" / "events" / f"apikey={site}" / f"day={day}" / f"hour={hour}"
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


# --- struct-type inference for write_dpl_events_struct ---------------------
# Mirrors what pyarrow.json / pa.array would infer for `extra_data` in the real
# DPL repartition output: a STRUCT whose keys are the union across all rows
# (missing -> NULL) and whose leaf types come from the first non-null value.
# Boolean stays BOOLEAN (so `is_employee: true` round-trips as Python True, not
# the string "true"), and timestamp-looking strings stay VARCHAR (Spark/pyarrow
# default), which is what the reports and detect_employee_filter expect.

def _duck_type(value):
	if isinstance(value, bool):
		return "BOOLEAN"
	if isinstance(value, int):
		return "BIGINT"
	if isinstance(value, float):
		return "DOUBLE"
	if isinstance(value, str):
		return "VARCHAR"
	if isinstance(value, list):
		et = "VARCHAR"
		for x in value:
			t = _duck_type(x)
			if t is not None:
				et = t
				break
		return f"{et}[]"
	return None  # None / unknown / null leaf


def _struct_keys(dicts: list) -> dict:
	"""Union of keys across a list of dicts (recursive), with per-key kind/type.
	Returns {key: ("leaf", duckdb_type) | ("nested", child_keys_dict)}. Kind/type
	come from the first non-null value across all rows; a key seen as a dict in
	any row is "nested" for all rows."""
	keys = {}
	nested_children = {}  # key -> list of child dicts to recurse into
	for d in dicts:
		if not isinstance(d, dict):
			continue
		for k, v in d.items():
			if isinstance(v, dict):
				nested_children.setdefault(k, []).append(v)
				keys.setdefault(k, ("nested", None))
			else:
				t = _duck_type(v)
				if t is not None and k not in keys:
					keys[k] = ("leaf", t)
	for k, (kind, _info) in list(keys.items()):
		if kind == "nested":
			keys[k] = ("nested", _struct_keys(nested_children.get(k, [])))
	return keys


def _duck_type_from_shape(shape: dict) -> str:
	parts = []
	for k, (kind, info) in shape.items():
		if kind == "leaf":
			parts.append((k, info))
		else:
			parts.append((k, _duck_type_from_shape(info)))
	return "STRUCT(" + ", ".join(f'"{k}" {t}' for k, t in parts) + ")"


def _fill(value, shape: dict):
	"""Return `value` completed to the full unioned shape (missing -> None,
	recursive). Mirrors pyarrow's pa.array behavior where {} becomes a struct
	with all-NULL fields rather than a NULL struct (DuckDB rejects inserting an
	empty dict into a declared STRUCT)."""
	if value is None:
		return None
	out = {}
	for k, (kind, info) in shape.items():
		if k in value:
			v = value[k]
			out[k] = _fill(v, info) if kind == "nested" else v
		else:
			out[k] = None
	return out


def write_dpl_events_struct(root: Path, site: str, day: str, hour: str, rows: list) -> Path:
	"""Like write_dpl_events, but `extra_data` is written as a parquet STRUCT
	matching the production DPL by-apikey shape (the DPL repartition pipeline's
	`spark.read.json` / pyarrow output). `rows` carry `extra_data` as a Python dict
	(or None); keys are unioned across rows (missing -> NULL) and nested dicts
	become nested structs. All other columns are VARCHAR, as in write_dpl_events."""
	import duckdb

	if not rows:
		raise ValueError("write_dpl_events_struct: rows must be non-empty")
	d = root / "dpl" / "events" / f"apikey={site}" / f"day={day}" / f"hour={hour}"
	d.mkdir(parents=True, exist_ok=True)
	out = d / "part-0.parquet"
	cols = [c for c in rows[0] if c != "extra_data"]
	shape = _struct_keys([r.get("extra_data") for r in rows])
	if not shape:
		raise ValueError(
			"write_dpl_events_struct: could not infer a STRUCT type for extra_data "
			"(no row has a dict extra_data). Add at least one row with a non-empty "
			"dict, or use write_dpl_events for the all-NULL / string shape."
		)
	ed_type = _duck_type_from_shape(shape)
	coldefs = ", ".join(f'"{c}" VARCHAR' for c in cols) + f', "extra_data" {ed_type}'
	con = duckdb.connect()
	con.execute(f"CREATE TABLE t ({coldefs})")
	placeholders = ", ".join("?" for _ in cols) + ", ?"
	ins = f"INSERT INTO t VALUES ({placeholders})"
	for r in rows:
		con.execute(ins, [r.get(c) for c in cols] + [_fill(r.get("extra_data"), shape)])
	out_sql = out.as_posix().replace("'", "''")
	con.execute(f"COPY t TO '{out_sql}' (FORMAT PARQUET)")
	con.close()
	return out
