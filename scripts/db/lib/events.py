"""Lake-backed DPL event source. Yields ev dicts matching the old gz/json shape
(extra_data decoded to a dict) so report logic is unchanged. See architecture.md."""
from __future__ import annotations

import json
from typing import Iterator, Sequence

# Union of event fields the reports consume (flat DPL parquet columns).
EVENT_COLUMNS = [
	"action", "apikey", "ts_action", "visitor_site_id",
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
	When site is None, the site predicate is dropped so events from ALL sites
	are pooled. extra_data (a JSON string column) is decoded to a dict ({} on
	failure)."""
	col_sql = ", ".join('"{}"'.format(c) for c in columns)
	if site is None:
		cur = con.execute(
			"SELECT {} FROM {} WHERE day BETWEEN ? AND ?".format(col_sql, view),
			[day_start, day_end],
		)
	else:
		cur = con.execute(
			"SELECT {} FROM {} WHERE site = ? AND day BETWEEN ? AND ?".format(col_sql, view),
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
