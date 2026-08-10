"""DuckDB catalog: a persistent DB of views over the parquet lake. See architecture.md."""
from __future__ import annotations

import os

import lake

# duckdb is imported lazily inside connect() so importing this module does
# not require duckdb. Test modules that `import catalog` for path helpers can
# be collected without duckdb installed; only code that actually opens a
# connection needs it. Lets CI without duckdb skip lake tests cleanly instead
# of failing at collection time.

# Cap DuckDB's buffer pool so the journey report's CREATE TEMP TABLE derived
# tables (j_pv, j_act, j_sess, j_step, j_visit) spill to the temp directory
# instead of growing to fill ~80% of system RAM. Without this a large lake
# (tens of millions of events) can consume 40+ GB on a beefy machine and swap
# a customer's laptop to death. Override with the env var if you have the RAM
# and want it used.
DEFAULT_MEMORY_LIMIT = "8GB"


def connect(root=None):
	import duckdb

	path = lake.catalog_path(root)
	path.parent.mkdir(parents=True, exist_ok=True)
	con = duckdb.connect(str(path))

	# Bound memory and give temp tables a spill path. The temp directory lives
	# next to catalog.duckdb so it shares the lake's data root and is cleaned
	# up by the same lifecycle. temp_directory is what makes CREATE TEMP TABLE
	# safe under a memory cap: without it the derived tables are pinned in RAM.
	con.execute("PRAGMA memory_limit='{}'".format(
		os.environ.get("AGENTIC_ANALYTICS_MEMORY_LIMIT") or DEFAULT_MEMORY_LIMIT))
	con.execute("PRAGMA temp_directory='{}'".format(path.parent / "tmp"))
	return con


def ensure_view(con, source, dataset, view=None, root=None):
	"""CREATE OR REPLACE a view over <root>/<source>/<dataset>/**/*.parquet (hive)."""
	view = view or f"{source}_{dataset}"
	glob = (lake.source_dir(source, dataset, root) / "**" / "*.parquet").as_posix()
	glob = glob.replace("'", "''")
	con.execute(
		f"CREATE OR REPLACE VIEW {view} AS "
		f"SELECT * FROM read_parquet('{glob}', hive_partitioning=1, union_by_name=1)"
	)
	return view
