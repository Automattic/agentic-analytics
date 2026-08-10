"""Visit reconstruction and derived tables for journey-style reports.

Shared data layer, sibling of ``events.py``. Where ``events.py`` streams event
dicts into Python for row-by-row report logic (the staircase pattern), this
module does the work in DuckDB: sessionisation is a window function, and at
half a million events per pull that is the difference between seconds and
minutes.

Everything here is derived state. Call ``build(con, cfg, ...)`` and query the
tables it creates; nothing is persisted to the catalog — the tables are
``CREATE TEMP TABLE``, so they live in the connection's temp catalog and
vanish when it closes.

Tables created (all TEMP, dropped and rebuilt on each call):

``j_pv``      one row per pageview, enriched with engaged seconds, the section
              taken from the URL path, source label, campaign and any
              traffic-quality exclusion.
``j_act``     qualifying-action candidates: pageviews, conversions, videostarts.
``j_sess``    ``j_act`` plus a visit id (``sid``) from the session-gap rule.
``j_step``    per visit, the ordered sequence of *distinct* URLs. ``step_idx``
              0 is the entry. This is the spine of the route tree and the
              loss map.
``j_visit``   one row per visit: entry, source, campaign, depth with and
              without the engaged-time threshold, loaded pageviews, exclusion.

Engaged time is NOT a column on pageview rows in DPL. It arrives on
``heartbeat`` events and is joined back on ``pageview_id``; see ``_ENGAGED_SQL``.
Every event in the by-apikey parquet carries ``pageview_id``, so the join is
exact. This is the single most load-bearing piece of plumbing in the report and
the reason the metric is not ordinary pages-per-session.

See architecture.md for the lake layout and docs/journey-report.md for the
metric definitions this supports.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence

# Columns the journey tables need from dpl_events. Superset of what
# events.EVENT_COLUMNS carries, because the journey report reads engaged time,
# the campaign field, page type and the UA/geo fields used for traffic-quality
# segmentation.
JOURNEY_COLUMNS = (
    "action", "ts_action", "visitor_site_id", "pageview_id",
    "url_clean", "url_path", "metadata_page_type", "metadata_title",
    "engaged_time_inc", "campaign_id", "utm_source", "utm_medium",
    "sref_category", "sref_domain",
    "ip_country", "ua_devicetype", "ua_browser",
    "extra_data",
)

# Actions that can earn a point. Heartbeats are consumed only as engaged-time
# fuel and never become actions themselves.
ACTION_KINDS = ("pageview", "conversion", "videostart")

_IDENT = re.compile(r"^[a-z_][a-z0-9_]*$")


def _q(value: Any) -> str:
    """SQL literal for a config-supplied value."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return repr(value)
    return "'" + str(value).replace("'", "''") + "'"


def _col(name: str) -> str:
    """Validate a config-supplied column name before interpolating it.

    Config is local and user-owned, but a typo here would otherwise surface as
    a confusing SQL error deep inside a CTE, and a column name cannot be bound
    as a parameter. Fail early and say which key is wrong.
    """
    if not _IDENT.match(str(name)) or name not in JOURNEY_COLUMNS:
        raise ValueError(
            "config refers to column {!r}, which is not in JOURNEY_COLUMNS. "
            "Add it there if the lake really has it.".format(name)
        )
    return '"{}"'.format(name)


def _match_sql(match: Dict[str, Any]) -> str:
    """Render a config ``match`` dict as a conjunctive predicate.

    An empty dict is the catch-all ``TRUE``, which is how the last rule in an
    ordered rule list becomes the default.
    """
    if not match:
        return "TRUE"
    parts = []
    for col, val in match.items():
        if val is None:
            parts.append("{} IS NULL".format(_col(col)))
        else:
            parts.append("{} = {}".format(_col(col), _q(val)))
    return "(" + " AND ".join(parts) + ")"


def _case_from_rules(
    rules: Sequence[Dict[str, Any]], value_key: str, default: str
) -> str:
    """Ordered first-match-wins CASE expression from a config rule list."""
    if not rules:
        return _q(default)
    whens = []
    for rule in rules:
        whens.append(
            "WHEN {} THEN {}".format(
                _match_sql(rule.get("match", {})), _q(rule[value_key])
            )
        )
    return "CASE " + " ".join(whens) + " ELSE " + _q(default) + " END"


def source_sql(rules: Sequence[Dict[str, Any]]) -> str:
    """Entry source: configured rules if there are any, Parse.ly's own otherwise.

    ``source_rules`` is one of only two things this report cannot work out for
    itself, because how a site tags its paid traffic is a fact about that site
    and not about its URLs. With no rules configured the fallback is
    ``sref_category``, Parse.ly's referrer classification — always present, and
    right for most traffic.

    It is not right for all of it, which is why the rules exist: traffic that
    arrives from inside the Meta apps has its referrer stripped and reads as
    direct. So the honest default is "the referrer says so", never a single
    hardcoded label, which would quietly turn the whole source filter into one
    bucket and look like the site had no traffic sources at all.
    """
    if rules:
        return _case_from_rules(rules, "label", "Direct")
    return "COALESCE(nullif(sref_category, ''), 'direct')"


HOME_SECTION = "(home)"


# Shape of a locale segment: two letters, a separator, then a region or script.
# de-de, pt_BR, zh-hant. A bare "de" is never matched; see section_sql.
LOCALE_RE = "^[a-z]{2}[-_][a-z]{2,4}$"

# Shape alone is not enough. "co-op" and "hi-fi" have the same shape and are
# perfectly good section names, so a match only counts as a locale when the
# data agrees: several of them side by side, which is what a site partitioned
# by language looks like and what a section never looks like.
MIN_LOCALE_SIBLINGS = 2
# The other shape a partition takes: one prefix in front of essentially every
# URL, which is a site published in a single locale. The bar is set high on
# purpose. A lookalike section such as /co-op/ can easily be most of a small
# site's traffic; what it cannot be is the site's only top-level segment. And
# if a prefix really is on 95% of URLs, calling it a section is wrong whatever
# the word means, because the whole report collapses into one row.
LONE_LOCALE_SHARE = 0.95


def detect_locale_prefixes(con, view, *, site_pred="TRUE", day_start=None,
                           day_end=None, column="url_path") -> list:
    """Leading path segments this site uses as a locale, from the data itself.

    Returns the segments to strip, lowercased and sorted, or an empty list.
    Deciding from the data rather than from a list of ISO codes keeps a real
    section called ``co-op`` intact while still catching ``pt-br``.
    """
    where = [site_pred, "action = 'pageview'"]
    if day_start and day_end:
        where.append("day BETWEEN {} AND {}".format(_q(day_start), _q(day_end)))
    rows = con.execute("""
        WITH seg AS (
            SELECT lower(regexp_extract(
                       rtrim(COALESCE({col}, ''), '/'), '^/([^/]+)', 1)) AS s
            FROM {view} WHERE {where}
        )
        SELECT s, count(*) AS n FROM seg
        WHERE regexp_matches(s, {re}) GROUP BY s ORDER BY n DESC, s
    """.format(col=column, view=view, where=" AND ".join(where),
               re=_q(LOCALE_RE))).fetchall()
    if not rows:
        return []
    total = con.execute("SELECT count(*) FROM {view} WHERE {where}".format(
        view=view, where=" AND ".join(where))).fetchone()[0] or 1
    if len(rows) >= MIN_LOCALE_SIBLINGS:
        return sorted(r[0] for r in rows)
    if rows[0][1] / float(total) >= LONE_LOCALE_SHARE:
        return [rows[0][0]]
    return []


def _delocalised_sql(column: str = "url_path", locales=()) -> str:
    """The path with its trailing slash and any leading locale removed."""
    t = "rtrim(COALESCE({}, ''), '/')".format(column)
    locales = [l for l in (locales or ())]
    if not locales:
        return t
    inlist = ", ".join(_q(l) for l in sorted(set(locales)))
    return ("CASE WHEN lower(regexp_extract({t}, '^/([^/]+)', 1)) IN ({inlist}) "
            "THEN regexp_replace({t}, '^/[^/]+', '') ELSE {t} END"
            ).format(t=t, inlist=inlist)


def section_sql(depth: int = 1, column: str = "url_path", locales=()) -> str:
    """The section a URL belongs to, taken straight from the path.

    ``example.com/products/warranty/`` is in section ``products``. So is
    ``example.com/products/``. The root is ``(home)``.

    This is the whole rule. There is no configuration beyond ``depth``, no
    curated list of sections, and nothing read from page metadata — which is
    the point, because a report meant to run against any business unit cannot
    depend on someone first writing that unit's site map into a JSON file.

    A locale in front of the section is stripped first, so ``/de-de/support``
    and ``/support`` are both section ``support``. This is not a nicety: sites
    localise *part* of their traffic, and on a real lake the split was 59%
    prefixed and 41% not. Taking the first segment blindly would report six
    languages as the six biggest sections, while a fixed ``depth`` of 2 would
    then mangle the unprefixed 41%. Only a per-URL rule gets both right.

    Which segments count as locales comes from the data, not from a list of
    ISO codes: ``detect_locale_prefixes`` looks for several of them side by
    side, which is what a language partition looks like and a section does
    not. Shape alone would eat ``/co-op/`` and ``/hi-fi/``. A bare two-letter
    segment is never matched either, because ``/hr/`` is Croatian *and* human
    resources, and ``/it/`` is Italian *and* the IT department.

    ``depth`` remains for prefixes a URL cannot classify, such as
    ``/content/<section>/``. It applies after the locale is stripped.

    A caveat worth stating rather than engineering around: on a *flat* site,
    where articles sit at the root instead of under a section, every article
    becomes its own section. That is not the rule misfiring, it is the rule
    describing a site with no section layer. The engine measures how flat a
    site is and says so in the report instead of hiding it behind a heuristic.
    """
    depth = max(1, int(depth))
    # rtrim the trailing slash so '/products' and '/products/' agree, then drop
    # a leading locale, then take the nth remaining segment.
    trimmed = _delocalised_sql(column, locales)
    seg = "regexp_extract({}, '^{}/([^/]+)', 1)".format(
        trimmed, "(?:/[^/]+)" * (depth - 1))
    return (
        "CASE WHEN {t} = '' THEN {home} "
        "WHEN {seg} = '' THEN {home} "
        "ELSE {seg} END"
    ).format(t=trimmed, seg=seg, home=_q(HOME_SECTION))


def is_section_landing_sql(depth: int = 1, column: str = "url_path",
                           locales=()) -> str:
    """TRUE when the URL *is* the section's own landing page, not a page inside it.

    ``/products`` yes, ``/products/warranty`` no. Used to tell a hub from its
    contents without asking anyone to enumerate the hubs.
    """
    depth = max(1, int(depth))
    # Same delocalised path the section came from, or /de-de/support would look
    # like a page inside a section rather than the section's own landing page.
    trimmed = _delocalised_sql(column, locales)
    # The root counts: it is the landing page of the (home) section.
    return (
        "(length({t}) - length(replace({t}, '/', ''))) <= {d}"
    ).format(t=trimmed, d=depth)


def exclusion_sql(exclusions: Sequence[Dict[str, Any]]) -> str:
    """CASE returning the label of the first matching exclusion, else NULL.

    Exclusions are labelled rather than boolean so the report can state which
    bloc it set aside and how big it was. Silently dropping traffic is exactly
    the failure mode the consistency checks exist to prevent.
    """
    if not exclusions:
        return "NULL"
    whens = [
        "WHEN {} THEN {}".format(_match_sql(e.get("match", {})), _q(e["label"]))
        for e in exclusions
    ]
    return "CASE " + " ".join(whens) + " ELSE NULL END"


_ENGAGED_SQL = """
SELECT pageview_id, sum(engaged_time_inc) AS engaged_seconds
FROM {view}
WHERE action = 'heartbeat' AND {site_pred} AND day BETWEEN {d0} AND {d1}
GROUP BY 1
"""


def build(
    con,
    cfg: Dict[str, Any],
    *,
    site: Optional[str],
    day_start: str,
    day_end: str,
    view: str = "dpl_events",
) -> Dict[str, int]:
    """Build the journey tables for one site over an inclusive day range.

    ``site`` is the Parse.ly apikey; ``None`` pools every site in the lake,
    matching the convention in ``events.query_event_rows``.

    Returns a dict of row counts, useful for the "all-zero over a window that
    has data is an error" check the caller is required to make.
    """
    gap = int(cfg.get("session_gap_minutes", 30))
    threshold = int(cfg.get("engaged_time_threshold_seconds", 15))
    campaign_col = _col(cfg.get("campaign_field", "campaign_id"))
    download_types = cfg.get("download_conversion_types", []) or []
    depth = int(cfg.get("section_path_depth", 1))

    site_pred = "TRUE" if site is None else "apikey = {}".format(_q(site))
    d0, d1 = _q(day_start), _q(day_end)

    # One pass before anything is built, so every table in this build agrees on
    # what a section is. Config wins if it names them; otherwise ask the data.
    locales = cfg.get("locale_prefixes")
    if locales is None:
        locales = detect_locale_prefixes(
            con, view, site_pred=site_pred, day_start=day_start, day_end=day_end)
    locales = sorted(str(x).lower() for x in (locales or []))

    section = section_sql(depth, locales=locales)
    landing = is_section_landing_sql(depth, locales=locales)
    source = source_sql(cfg.get("source_rules", []))
    excl = exclusion_sql(cfg.get("traffic_quality_exclusions", []))

    engaged = _ENGAGED_SQL.format(view=view, site_pred=site_pred, d0=d0, d1=d1)

    # --- j_pv: one row per pageview, fully enriched -----------------------
    con.execute("DROP TABLE IF EXISTS j_pv")
    con.execute("""
        CREATE TEMP TABLE j_pv AS
        SELECT
            p.pageview_id,
            p.visitor_site_id                     AS vsid,
            CAST(p.ts_action AS TIMESTAMP)        AS ts,
            p.url_clean,
            p.url_path,
            p.metadata_page_type,
            p.metadata_title                      AS title,
            COALESCE(h.engaged_seconds, 0)        AS engaged_seconds,
            {campaign_col}                        AS campaign,
            {section}                             AS section,
            {landing}                             AS is_section_landing,
            {source}                              AS source,
            -- The raw signal behind the interpreted source label. Carried
            -- alongside it, not instead of it: the label is what makes the
            -- report correct (referrer alone mislabels paid traffic that
            -- arrives with the referrer stripped), but a reader who wants to
            -- know *why* a visit is "Paid social", or to filter to one
            -- platform rather than the whole rule, needs the value itself.
            CASE
                WHEN utm_source IS NOT NULL AND utm_source <> ''
                    THEN 'utm_source=' || utm_source
                WHEN sref_category IS NOT NULL AND sref_category <> ''
                    THEN 'sref_category=' || sref_category
                ELSE 'no source signal'
            END                                   AS source_detail,
            {excl}                                AS exclusion
        FROM {view} p
        LEFT JOIN ({engaged}) h USING (pageview_id)
        WHERE p.action = 'pageview'
          AND {site_pred}
          AND p.day BETWEEN {d0} AND {d1}
          AND p.visitor_site_id IS NOT NULL
    """.format(
        campaign_col=campaign_col, section=section, landing=landing,
        source=source, excl=excl,
        view=view, engaged=engaged, site_pred=site_pred, d0=d0, d1=d1,
    ))

    # --- j_act: everything that can earn a point --------------------------
    # Conversions and videostarts inherit content class and source from the
    # pageview they belong to (same pageview_id), so a download on a program
    # page is attributed to that page rather than to "(unknown)".
    # With no type filter configured, every conversion counts. The opposite
    # default -- none of them -- drops real signal without saying anything,
    # which is the failure mode this report is otherwise careful to avoid: a
    # site that fires conversions would quietly report lower depth than it has.
    # Narrow it with download_conversion_types when only some types are
    # "consumed a piece of the story" rather than, say, a form submission.
    dl_pred = (
        "extra_data._conversion_type IN ({})".format(
            ", ".join(_q(t) for t in download_types)
        )
        if download_types else "TRUE"
    )
    con.execute("DROP TABLE IF EXISTS j_act")
    con.execute("""
        CREATE TEMP TABLE j_act AS
        SELECT pageview_id,
               vsid, ts, 'pageview' AS kind, url_clean, url_path, title, section,
               is_section_landing,
               source, source_detail, campaign, exclusion, engaged_seconds,
               NULL AS conv_type, NULL AS conv_label
        FROM j_pv
        UNION ALL
        SELECT e.pageview_id,
               e.visitor_site_id, CAST(e.ts_action AS TIMESTAMP),
               CASE WHEN e.action = 'videostart' THEN 'videostart' ELSE 'download' END,
               v.url_clean, v.url_path, v.title, v.section, v.is_section_landing,
               v.source, v.source_detail, v.campaign,
               v.exclusion, 0,
               e.extra_data._conversion_type, e.extra_data._conversion_label
        FROM {view} e
        LEFT JOIN j_pv v USING (pageview_id)
        WHERE {site_pred}
          AND e.day BETWEEN {d0} AND {d1}
          AND e.visitor_site_id IS NOT NULL
          AND (e.action = 'videostart' OR (e.action = 'conversion' AND {dl_pred}))
    """.format(view=view, site_pred=site_pred, d0=d0, d1=d1, dl_pred=dl_pred))

    # --- j_sess: attach a visit id ----------------------------------------
    # A visit is a run of events from one visitor with no gap longer than
    # session_gap_minutes. Midnight is not a boundary; the running sum over the
    # whole visitor partition is what keeps a visit whole across days.
    # The ordering below must be a TOTAL order, and the same one in both window
    # passes. ts_action has one-second granularity, so a visitor firing two
    # events in the same second is routine. With only (ts, kind) to sort by,
    # the lag() pass and the running-sum pass can break a tie differently: the
    # is_new flag gets attached to one tied row, then the cumulative sum reads
    # them in the other order, and the event lands in the neighbouring visit.
    # The session count stays the same, so it looks harmless, but the visit's
    # start time and its composition shift — which is enough to move one visit
    # across a window boundary or an exclusion boundary. That showed up as the
    # same report differing by one visit between consecutive runs.
    # pageview_id is the row identity that makes this a total order. Without it
    # the sort is only near-total, and DuckDB's parallel window execution was
    # observed to break the remaining ties differently between runs, which
    # moved a single event between two visits and changed the session count by
    # one. It looked like a rounding artefact; it was not.
    order = "ts, kind, pageview_id, url_clean, source, campaign"
    con.execute("DROP TABLE IF EXISTS j_sess")
    con.execute("""
        CREATE TEMP TABLE j_sess AS
        SELECT *, sum(is_new) OVER (
                   PARTITION BY vsid ORDER BY {order}
                   ROWS UNBOUNDED PRECEDING) AS sid
        FROM (
            SELECT *, CASE
                        WHEN prev_ts IS NULL
                          OR date_diff('minute', prev_ts, ts) > {gap}
                        THEN 1 ELSE 0
                      END AS is_new
            FROM (
                SELECT *, lag(ts) OVER (
                            PARTITION BY vsid ORDER BY {order}) AS prev_ts
                FROM j_act
            )
        )
    """.format(gap=gap, order=order))

    # --- j_step: ordered distinct URLs per visit --------------------------
    # One row per (visit, URL), ordered by when the URL was first seen.
    # step_idx 0 is the entry page. Deduplicating here rather than at read
    # time is what makes the tree, the loss map and the depth headline three
    # views of one structure instead of three subtly different ones — which is
    # what the cross-section consistency checks require.
    con.execute("DROP TABLE IF EXISTS j_step")
    con.execute("""
        CREATE TEMP TABLE j_step AS
        SELECT vsid, sid, url_clean, url_path, title, section, is_section_landing, first_ts,
               engaged_seconds, qualifies,
               -- url_clean is the tie-break, not decoration: ts_action has
               -- one-second granularity so two steps sharing a timestamp are
               -- common, and without a deterministic order the same input
               -- produces slightly different step indices run to run.
               row_number() OVER (PARTITION BY vsid, sid
                                  ORDER BY first_ts, url_clean) - 1 AS step_idx
        FROM (
            SELECT vsid, sid, url_clean, min(url_path) AS url_path,
                   min(title) AS title,
                   min(section) AS section,
                   bool_or(is_section_landing) AS is_section_landing,
                   min(ts) AS first_ts,
                   max(engaged_seconds) AS engaged_seconds,
                   max(CASE WHEN kind = 'pageview' AND engaged_seconds > {threshold}
                            THEN 1 ELSE 0 END) AS qualifies
            FROM j_sess
            WHERE kind = 'pageview' AND url_clean IS NOT NULL
            GROUP BY vsid, sid, url_clean
        )
    """.format(threshold=threshold))

    # --- j_visit: one row per visit ---------------------------------------
    # depth_qualified counts distinct URLs that cleared the engaged-time bar
    # plus every download and video play. depth_raw is the same count with the
    # bar removed; the contrast between the two is the report's headline proof
    # that this is not pages-per-session. Both floor at 1: a visit always
    # represents at least the arrival.
    con.execute("DROP TABLE IF EXISTS j_visit")
    con.execute("""
        CREATE TEMP TABLE j_visit AS
        WITH extras AS (
            SELECT vsid, sid,
                   count(*) FILTER (kind = 'download')   AS downloads,
                   count(*) FILTER (kind = 'videostart') AS video_plays,
                   count(*) FILTER (kind = 'pageview')   AS loaded_pageviews,
                   max(CASE WHEN exclusion IS NOT NULL THEN 1 ELSE 0 END) AS any_excluded,
                   any_value(exclusion) FILTER (exclusion IS NOT NULL) AS exclusion
            FROM j_sess GROUP BY vsid, sid
        ),
        steps AS (
            SELECT vsid, sid,
                   count(*)                                   AS distinct_urls,
                   sum(qualifies)                             AS engaged_urls,
                   min(first_ts)                              AS started_at,
                   max(first_ts)                              AS last_step_at,
                   arg_min(url_clean, step_idx)               AS entry_url,
                   arg_min(url_path,  step_idx)               AS entry_path,
                   arg_min(title,     step_idx)               AS entry_title,
                   arg_min(section, step_idx)                 AS entry_section,
                   arg_max(url_clean, step_idx)               AS last_url,
                   max(step_idx)                              AS max_step_idx
            FROM j_step GROUP BY vsid, sid
        ),
        firstev AS (
            -- Source and campaign are taken from the visit's first event: the
            -- question is how the visit was acquired, not where it drifted.
            -- Picked with an explicit total order rather than arg_min, whose
            -- tie-break is arbitrary; at one-second timestamp granularity ties
            -- are the norm and the report has to be reproducible.
            SELECT vsid, sid, source, source_detail, campaign FROM (
                SELECT vsid, sid, source, source_detail, campaign,
                       row_number() OVER (
                           PARTITION BY vsid, sid
                           ORDER BY ts, kind, url_clean, source, campaign) AS rn
                FROM j_sess
            ) WHERE rn = 1
        )
        SELECT s.vsid, s.sid, s.started_at, s.last_step_at,
               s.entry_url, s.entry_path, s.entry_title, s.entry_section, s.last_url,
               s.distinct_urls, s.max_step_idx,
               f.source, f.source_detail, f.campaign,
               COALESCE(e.loaded_pageviews, 0) AS loaded_pageviews,
               COALESCE(e.downloads, 0)        AS downloads,
               COALESCE(e.video_plays, 0)      AS video_plays,
               e.exclusion,
               greatest(COALESCE(s.engaged_urls, 0)
                        + COALESCE(e.downloads, 0)
                        + COALESCE(e.video_plays, 0), 1) AS depth_qualified,
               greatest(COALESCE(s.distinct_urls, 0)
                        + COALESCE(e.downloads, 0)
                        + COALESCE(e.video_plays, 0), 1) AS depth_raw
        FROM steps s
        LEFT JOIN extras e USING (vsid, sid)
        LEFT JOIN firstev f USING (vsid, sid)
    """)

    counts = {}
    for table in ("j_pv", "j_act", "j_sess", "j_step", "j_visit"):
        counts[table] = con.execute(
            "SELECT count(*) FROM {}".format(table)
        ).fetchone()[0]
    # Not a count, but the caller has to be able to say in the report which
    # prefixes were folded away. A silent transformation of every URL is
    # exactly the kind of thing a reader should be told about.
    counts["locale_prefixes"] = locales
    return counts


def available_days(con, site: Optional[str], view: str = "dpl_events"):
    """(min_day, max_day) as ISO strings for the site, or (None, None)."""
    pred = "TRUE" if site is None else "apikey = {}".format(_q(site))
    row = con.execute(
        "SELECT min(day), max(day) FROM {} WHERE {}".format(view, pred)
    ).fetchone()
    if not row or row[0] is None:
        return None, None
    return str(row[0]), str(row[1])
