"""DuckDB catalog: a persistent DB of views over the parquet lake. See architecture.md."""
from __future__ import annotations

import lake

# duckdb is imported lazily inside connect() so importing this module does
# not require duckdb. Test modules that `import catalog` for path helpers can
# be collected without duckdb installed; only code that actually opens a
# connection needs it. Lets CI without duckdb skip lake tests cleanly instead
# of failing at collection time.


def connect(root=None):
	import duckdb

	path = lake.catalog_path(root)
	path.parent.mkdir(parents=True, exist_ok=True)
	return duckdb.connect(str(path))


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
