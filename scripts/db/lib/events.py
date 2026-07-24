"""Lake-backed DPL event source. Yields ev dicts matching the old gz/json shape
(extra_data decoded to a dict) so report logic is unchanged. See architecture.md."""
from __future__ import annotations

import json
from typing import Iterator, Sequence

# Union of event DATA fields the reports consume (flat DPL parquet columns).
# NOTE: the per-site identity is NOT a data column here — in the by-apikey lake
# layout it lives in the Hive partition key `apikey` (the directory name
# `apikey=<value>/...`), surfaced as a virtual column by DuckDB. There is no
# `apikey` column in the real parquet file; `query_event_rows` selects the
# Hive `apikey` virtual column directly. See AGENTS.md "Parse.ly terminology"
# and architecture.md.
EVENT_COLUMNS = [
	"action", "ts_action", "visitor_site_id",
	"url", "url_clean", "metadata_canonical_url", "metadata_section", "metadata_authors",
	"utm_medium", "utm_source", "sref_category", "sref_domain",
	"ip_city", "ua_browser", "ua_browserversion", "ua_os",
	"extra_data",
]


def query_event_rows(
	con, site, day_start, day_end, *,
	columns=EVENT_COLUMNS, view="dpl_events",
):
	"""Yield ev dicts for one site over [day_start, day_end] (UTC 'YYYY-MM-DD').
	When site is None, the apikey predicate is dropped so events from ALL sites
	are pooled. The Hive `apikey` partition column is selected directly into
	each ev dict (see the note on EVENT_COLUMNS). `extra_data` is normalized to a
	dict: real by-apikey parquet stores it as a STRUCT (already a dict), while
	fixtures/legacy gz store it as a JSON string (decoded here; {} on failure)."""
	col_sql = ", ".join('"{}"'.format(c) for c in columns) + ', "apikey"'
	if site is None:
		cur = con.execute(
			"SELECT {} FROM {} WHERE day BETWEEN ? AND ?".format(col_sql, view),
			[day_start, day_end],
		)
	else:
		cur = con.execute(
			"SELECT {} FROM {} WHERE apikey = ? AND day BETWEEN ? AND ?".format(col_sql, view),
			[site, day_start, day_end],
		)
	names = [d[0] for d in cur.description]
	for row in cur.fetchall():
		ev = dict(zip(names, row))
		ed = ev.get("extra_data")
		if isinstance(ed, str):
			try:
				ev["extra_data"] = json.loads(ed)
			except Exception:
				ev["extra_data"] = {}
		yield ev
