#!/usr/bin/env python3
"""Journey Report engine: how far into the site a visit gets, and where it ends.

Companion to the staircase report, not a replacement. The staircase asks how
often a *visitor* comes back; this asks how much of the site a single *visit*
gets through. The unit of analysis is the visit.

Reads the local parquet lake through the DuckDB catalog (see architecture.md)
and the derived visit tables in scripts/db/lib/sessions.py. Emits a snapshot
dict, a markdown body for reading in chat, and a standalone HTML page.

Stdlib-only apart from duckdb, which arrives via the shared catalog module, so
this file stays cheap to reason about and cheap to throw away.

Nothing about a particular site is configured. Sections are the first segment
of the URL path, so the report runs against any site without being told what
that site contains. Settings, when there are any, live under a ``journey`` key
in the plugin's own ``bucket.json``; absent, defaults apply.

Usage:
  python3 journey.py --output-md /tmp/journey.md --output-html /tmp/journey.html

  python3 journey.py --site www.example.com \\
      --windows 7,30,60,90 --output-json /tmp/journey.json
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from typing import Any, Dict, List, Optional, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.normpath(os.path.join(
    _HERE, os.pardir, os.pardir, os.pardir, "scripts", "db", "lib")))
sys.path.insert(0, _HERE)

import catalog as _catalog  # noqa: E402
import sessions as _sessions  # noqa: E402

DEPTH_BUCKETS = (("1", 1, 1), ("2", 2, 2), ("3", 3, 3), ("4", 4, 4),
                 ("5", 5, 5), ("6-9", 6, 9), ("10+", 10, None))
DEFAULT_WINDOWS = (7, 30, 60, 90)
EXIT_LABEL = "Left the site here"

# A prior window missing more than this share of its days cannot support an
# honest delta. Below the bar the engine reports the headline without a change
# figure and says why, rather than printing a delta against partial history.
PRIOR_COVERAGE_MIN = 0.8
# Below this many continuing visits, a modal "next step" is one or two people.
NEXT_STEP_MIN_CONTINUERS = 30
# Above this many events the sessionization build is slow (tens of minutes on
# a big content site). The probe in compute_snapshot counts first and warns so
# the user knows what they are committing to before the build starts. Override
# via the ``large_event_threshold`` setting under the ``journey`` config key.
LARGE_EVENT_THRESHOLD = 10_000_000


class ValidationError(Exception):
    """Raised when one of the engine's consistency checks fails.

    Deliberately fatal. A plausible-looking wrong number is worse than no
    report, because nobody audits a number that looks fine.
    """


# --------------------------------------------------------------------------
# windows
# --------------------------------------------------------------------------

def compute_windows(
    avail_min: str, avail_max: str, window_days=DEFAULT_WINDOWS
) -> List[Dict[str, Any]]:
    """Build current/prior window pairs anchored on the latest complete day.

    Anchored on the data, never on today: the pull is incremental and a cache
    that is a few days behind would otherwise silently produce a window whose
    last days are empty.
    """
    lo = dt.date.fromisoformat(avail_min)
    hi = dt.date.fromisoformat(avail_max)
    available = (hi - lo).days + 1
    out = []
    for n in window_days:
        cur_end = hi
        cur_start = hi - dt.timedelta(days=n - 1)
        prior_end = cur_start - dt.timedelta(days=1)
        prior_start = prior_end - dt.timedelta(days=n - 1)

        cur_days = (min(cur_end, hi) - max(cur_start, lo)).days + 1
        cur_days = max(cur_days, 0)
        prior_days = (min(prior_end, hi) - max(prior_start, lo)).days + 1
        prior_days = max(prior_days, 0)

        out.append({
            "days": n,
            "start": cur_start.isoformat(), "end": cur_end.isoformat(),
            "prior_start": prior_start.isoformat(), "prior_end": prior_end.isoformat(),
            "current_days_available": min(cur_days, n),
            "prior_days_available": min(prior_days, n),
            "current_complete": cur_days >= n,
            "delta_available": prior_days >= n * PRIOR_COVERAGE_MIN,
            "available_days_total": available,
        })
    return out


def _ts_bounds(start: str, end: str) -> Tuple[str, str]:
    """Half-open timestamp bounds for an inclusive day range."""
    end_next = (dt.date.fromisoformat(end) + dt.timedelta(days=1)).isoformat()
    return start + " 00:00:00", end_next + " 00:00:00"


def _visit_pred(start: str, end: str, alias: str = "v", clean: bool = True) -> str:
    t0, t1 = _ts_bounds(start, end)
    pred = "{a}.started_at >= TIMESTAMP '{t0}' AND {a}.started_at < TIMESTAMP '{t1}'".format(
        a=alias, t0=t0, t1=t1)
    if clean:
        pred += " AND {a}.exclusion IS NULL".format(a=alias)
    return pred


# --------------------------------------------------------------------------
# sections
# --------------------------------------------------------------------------

def compute_totals(con, start: str, end: str) -> Dict[str, Any]:
    """The composition tiles: what the depth counts are made of."""
    pred = _visit_pred(start, end)
    row = con.execute("""
        SELECT count(*), count(DISTINCT v.vsid),
               COALESCE(sum(v.loaded_pageviews), 0),
               COALESCE(sum(v.downloads), 0),
               COALESCE(sum(v.video_plays), 0)
        FROM j_visit v WHERE {}
    """.format(pred)).fetchone()
    eng = con.execute("""
        SELECT count(*), COALESCE(median(s.engaged_seconds), 0)
        FROM j_step s JOIN j_visit v USING (vsid, sid)
        WHERE {} AND s.qualifies = 1
    """.format(pred)).fetchone()
    return {
        "visits": int(row[0]), "unique_visitors": int(row[1]),
        "loaded_pageviews": int(row[2]), "downloads": int(row[3]),
        "video_plays": int(row[4]),
        "engaged_pageviews": int(eng[0]),
        "median_engaged_seconds": int(round(eng[1] or 0)),
    }


def compute_excluded(con, start: str, end: str) -> List[Dict[str, Any]]:
    """Traffic-quality blocs set aside, with their own headline.

    Reported rather than dropped. Two of these on this site are large enough
    that hiding them would change the headline without saying so.
    """
    pred = _visit_pred(start, end, clean=False)
    rows = con.execute("""
        SELECT v.exclusion, count(*),
               round(100.0 * avg(CASE WHEN v.depth_qualified >= 2 THEN 1 ELSE 0 END), 2),
               round(100.0 * avg(CASE WHEN v.depth_raw >= 2 THEN 1 ELSE 0 END), 2)
        FROM j_visit v WHERE {} AND v.exclusion IS NOT NULL
        GROUP BY 1 ORDER BY 2 DESC, 1
    """.format(pred)).fetchall()
    return [{"label": r[0], "visits": int(r[1]),
             "headline_pct": float(r[2]), "without_threshold_pct": float(r[3])}
            for r in rows]


def compute_depth(con, win: Dict[str, Any]) -> Dict[str, Any]:
    """Engagement-depth headline and distribution.

    Reported as a distribution and never as an average: on this site roughly
    99 in 100 visits sit at depth 1, so a mean would be near 1.0 and would
    never move. The shape is the signal.
    """
    def _one(start: str, end: str) -> Optional[Dict[str, Any]]:
        pred = _visit_pred(start, end)
        row = con.execute("""
            SELECT count(*),
                   sum(CASE WHEN v.depth_qualified >= 2 THEN 1 ELSE 0 END),
                   sum(CASE WHEN v.depth_raw >= 2 THEN 1 ELSE 0 END)
            FROM j_visit v WHERE {}
        """.format(pred)).fetchone()
        if not row[0]:
            return None
        total = int(row[0])
        return {"visits": total,
                "headline_pct": round(100.0 * int(row[1] or 0) / total, 2),
                "without_threshold_pct": round(100.0 * int(row[2] or 0) / total, 2)}

    cur = _one(win["start"], win["end"])
    if cur is None:
        return {"visits": 0, "headline_pct": 0.0, "without_threshold_pct": 0.0,
                "headline_delta_pts": None, "distribution": [],
                "delta_unavailable_reason": "no visits in window"}

    prior = _one(win["prior_start"], win["prior_end"]) if win["delta_available"] else None
    delta = None
    reason = None
    if prior:
        delta = round(cur["headline_pct"] - prior["headline_pct"], 2)
    else:
        reason = (
            "the prior {n}-day window needs {n} days of history and the lake holds "
            "{have} of them, so a change figure would compare against partial data"
        ).format(n=win["days"], have=win["prior_days_available"])

    pred = _visit_pred(win["start"], win["end"])
    dist = []
    for label, lo, hi in DEPTH_BUCKETS:
        cond = ("v.depth_qualified >= {}".format(lo) if hi is None
                else "v.depth_qualified BETWEEN {} AND {}".format(lo, hi))
        n = con.execute("SELECT count(*) FROM j_visit v WHERE {} AND {}".format(
            pred, cond)).fetchone()[0]
        dist.append({"bucket": label, "visits": int(n),
                     "pct": round(100.0 * int(n) / cur["visits"], 2)})

    return {
        "visits": cur["visits"],
        "headline_pct": cur["headline_pct"],
        "headline_delta_pts": delta,
        "delta_unavailable_reason": reason,
        "prior_headline_pct": prior["headline_pct"] if prior else None,
        "without_threshold_pct": cur["without_threshold_pct"],
        "headline_definition": "share of visits with engagement depth 2 or more",
        "distribution": dist,
    }


def compute_tree_facts(
    con, cfg: Dict[str, Any], win: Dict[str, Any]
) -> Dict[str, Any]:
    """Flat fact table behind the route tree.

    One row per (entry, campaign, source, step-1 section, step-2 section,
    step-3 section) with a visit count. ``None`` in a step slot means the visit
    ended before reaching that level, which is how exit becomes a real branch
    rather than a leftover remainder.

    Branches are **sections**, taken from the URL path. On a site laid out the
    normal way this reads as you would want it to: of the visits that landed on
    ``/products``, how many went on to ``/news``, to ``/support``, or to
    another page inside ``/products``. Nothing here knows what those sections
    mean, which is exactly why it works on any site.

    Emitting facts instead of a pre-rolled tree is what makes
    "child branch volumes sum to the parent branch volume" true by
    construction: every level of the rendered tree is a sum over the same
    rows, so it cannot drift. It also means the three local filters recompute
    in the view without another pass over half a million events.
    """
    pred = _visit_pred(win["start"], win["end"])
    top_n = int(cfg.get("tree_entry_points", 6))
    max_branches = int(cfg.get("tree_max_branches", 8))

    entries = con.execute("""
        SELECT v.entry_path, min(v.entry_section), count(*) n,
               min(v.entry_title)
        FROM j_visit v WHERE {} AND v.entry_path IS NOT NULL
        GROUP BY 1 ORDER BY n DESC, v.entry_path LIMIT {}
    """.format(pred, top_n)).fetchall()
    if not entries:
        return {"entries": [], "default_entry": None, "facts": [],
                "branch_sections": [], "other_label": OTHER_SECTION}

    # A site with no section layer can have hundreds of sections — every
    # article becomes one. Rather than cap that with a heuristic about what a
    # "real" section looks like, keep the biggest few by volume and pool the
    # rest honestly under one bucket, which is the same volume-floor logic the
    # loss map and the scoreboard already use.
    top_sections = [r[0] for r in con.execute("""
        SELECT s.section, count(*) n
        FROM j_step s JOIN j_visit v USING (vsid, sid)
        WHERE {} AND s.step_idx > 0
        GROUP BY 1 ORDER BY n DESC, s.section LIMIT {}
    """.format(pred, max_branches)).fetchall()]

    def bucket(col: str) -> str:
        if not top_sections:
            return "NULL"
        keep = ", ".join("'" + s.replace("'", "''") + "'" for s in top_sections)
        return ("CASE WHEN {c} IS NULL THEN NULL WHEN {c} IN ({k}) THEN {c} "
                "ELSE {o} END").format(c=col, k=keep,
                                       o="'" + OTHER_SECTION.replace("'", "''") + "'")

    paths = ", ".join("'" + e[0].replace("'", "''") + "'" for e in entries)
    # source and source_raw are both dimensions so the filter can offer the
    # interpreted label and the underlying signal side by side. The raw value
    # very nearly determines the label, so grouping by both adds observed
    # combinations rather than a cross product.
    facts = con.execute("""
        SELECT v.entry_path,
               COALESCE(v.campaign, '(no campaign)')      AS campaign,
               COALESCE(v.source, 'Direct')               AS source,
               COALESCE(v.source_detail, 'no source signal') AS source_raw,
               {b1} AS c1, {b2} AS c2, {b3} AS c3,
               count(*) AS visits
        FROM j_visit v
        LEFT JOIN j_step s1 ON s1.vsid = v.vsid AND s1.sid = v.sid AND s1.step_idx = 1
        LEFT JOIN j_step s2 ON s2.vsid = v.vsid AND s2.sid = v.sid AND s2.step_idx = 2
        LEFT JOIN j_step s3 ON s3.vsid = v.vsid AND s3.sid = v.sid AND s3.step_idx = 3
        WHERE {pred} AND v.entry_path IN ({paths})
        GROUP BY 1, 2, 3, 4, 5, 6, 7
        -- Ordered so two runs over the same lake produce byte-identical output.
        -- The rollup in the view sums these rows and does not care about order,
        -- but a report someone will regenerate and diff does.
        ORDER BY 1, 2, 3, 4, 5 NULLS FIRST, 6 NULLS FIRST, 7 NULLS FIRST
    """.format(b1=bucket("s1.section"), b2=bucket("s2.section"),
               b3=bucket("s3.section"), pred=pred, paths=paths)).fetchall()

    entry_list = [{"path": e[0], "section": e[1], "visits": int(e[2]),
                   "name": _page_name(cfg, e[0], e[3])} for e in entries]
    return {
        "entries": entry_list,
        "default_entry": _default_entry(cfg, entry_list),
        "branch_sections": top_sections,
        "other_label": OTHER_SECTION,
        "facts": [{"entry": f[0], "campaign": f[1], "source": f[2],
                   "source_raw": f[3],
                   "s1": f[4], "s2": f[5], "s3": f[6], "visits": int(f[7])}
                  for f in facts],
    }


def _default_entry(cfg: Dict[str, Any], entries: List[Dict[str, Any]]) -> Optional[str]:
    """Which entry point the tree opens on.

    Not the highest-volume page, which is what "first in the list" would give.
    On a site fed by paid social the top entries are individual articles the
    ads point at, and they exit at 98-99%: a true picture of where the spend
    goes, and a useless place to open a route tree, because there is barely a
    route. The home page is where the branching lives.

    Resolution order: an explicit path in config, then the root, then the
    highest-volume entry. All three are URL facts; nothing here needs to know
    what the site is about.
    """
    if not entries:
        return None
    paths = {e["path"] for e in entries}

    want = cfg.get("tree_default_entry")
    if want and want in paths:
        return want

    for root in ("/", "//"):
        if root in paths:
            return root

    return entries[0]["path"]


def compute_loss_map(con, cfg: Dict[str, Any], win: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Pages ranked by the share of visits that end on them.

    The per-page expression of the headline: depth >= 2 at site level and
    continuation at page level are two views of one thing, which is why there
    is no separate site-level continuation metric.
    """
    pred = _visit_pred(win["start"], win["end"])
    floor = loss_floor(cfg, win["days"])

    rows = con.execute("""
        WITH inc AS (
            SELECT s.url_path, min(s.section) AS section,
                   min(s.title) AS title,
                   count(*) AS visits_included,
                   sum(CASE WHEN s.step_idx = v.max_step_idx THEN 1 ELSE 0 END) AS visits_last,
                   sum(CASE WHEN s.step_idx = 0 THEN 1 ELSE 0 END) AS visits_entered
            FROM j_step s JOIN j_visit v USING (vsid, sid)
            WHERE {pred} GROUP BY s.url_path
        )
        SELECT url_path, section, visits_included, visits_last, visits_entered, title
        FROM inc WHERE visits_included >= {floor}
        ORDER BY visits_last * 1.0 / visits_included DESC, visits_included DESC, url_path
    """.format(pred=pred, floor=floor)).fetchall()

    out = []
    for path, sect, included, last, entered, title in rows:
        included, last, entered = int(included), int(last), int(entered)
        nxt = con.execute("""
            SELECT n.url_path, min(n.section), count(*) c,
                   min(n.title)
            FROM j_step s
            JOIN j_visit v USING (vsid, sid)
            JOIN j_step n ON n.vsid = s.vsid AND n.sid = s.sid
                         AND n.step_idx = s.step_idx + 1
            WHERE {pred} AND s.url_path = ?
            GROUP BY 1 ORDER BY c DESC, n.url_path LIMIT 1
        """.format(pred=pred), [path]).fetchone()
        continuers = included - last
        row = {
            "page": path,
            "name": _page_name(cfg, path, title),
            "section": sect,
            "visits": included,
            "visits_entered": entered,
            "visits_last": last,
            "loss_rate_pct": round(100.0 * last / included, 2),
            "continuers": continuers,
            "top_next_step": None,
            "top_next_step_share_pct": None,
            "top_next_step_section": None,
        }
        if nxt and continuers >= NEXT_STEP_MIN_CONTINUERS:
            row["top_next_step"] = _page_name(cfg, nxt[0], nxt[3])
            row["top_next_step_section"] = nxt[1]
            row["top_next_step_share_pct"] = round(100.0 * int(nxt[2]) / continuers, 1)
        out.append(row)
    return out


def compute_sections(con, cfg: Dict[str, Any], win: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Section scoreboard: size in one column, pull in the other.

    Sections come from the URL path, so this table needs no list of what the
    site contains and behaves the same on a site nobody here has ever seen.

    Size alone is a popularity contest. The finding lives in the contrast, for
    example a small section with the highest average depth on the board.
    """
    pred = _visit_pred(win["start"], win["end"])
    top_n = int(cfg.get("scoreboard_sections", 25))

    rows = con.execute("""
        SELECT s.section,
               sum(s.qualifies)                                            AS engaged_actions,
               count(*)                                                    AS visits_touched,
               count(DISTINCT s.url_path)                                  AS pages,
               avg(v.depth_qualified)                                      AS avg_depth,
               sum(CASE WHEN s.step_idx < v.max_step_idx THEN 1 ELSE 0 END) AS continued,
               min(CASE WHEN s.is_section_landing THEN s.url_path END)     AS landing
        FROM j_step s JOIN j_visit v USING (vsid, sid)
        WHERE {pred}
        GROUP BY 1
        ORDER BY engaged_actions DESC, visits_touched DESC, s.section
        LIMIT {top_n}
    """.format(pred=pred, top_n=top_n)).fetchall()

    dl = dict(con.execute("""
        SELECT a.section, count(*) FROM j_sess a JOIN j_visit v USING (vsid, sid)
        WHERE {pred} AND a.kind = 'download' GROUP BY 1 ORDER BY 1
    """.format(pred=pred)).fetchall())

    out = []
    for section, engaged, touched, pages, avg_depth, continued, landing in rows:
        touched = int(touched)
        out.append({
            "section": section,
            "path": landing or ("/" if section == _sessions.HOME_SECTION else "/" + section),
            "pages": int(pages),
            "engaged_actions": int(engaged or 0) + int(dl.get(section, 0)),
            "visits_touched": touched,
            "avg_depth": round(float(avg_depth or 0), 2),
            "continuation_pct": round(100.0 * int(continued or 0) / touched, 1) if touched else 0.0,
        })
    out.sort(key=lambda r: (-r["engaged_actions"], -r["visits_touched"], r["section"]))
    for i, r in enumerate(out, 1):
        r["rank"] = i
    return out


def compute_site_shape(con, win: Dict[str, Any]) -> Dict[str, Any]:
    """How the site is laid out, measured rather than assumed.

    Sections are the first path segment. That reads correctly where there is a
    section layer -- /products/warranty belongs to products -- and it
    degenerates on a flat site where every article sits at the root and so
    becomes a section of one page.

    Both are real shapes. The report says which one it is looking at instead of
    quietly applying a threshold that would make a flat site look structured.
    pages_per_section near 1 means flat.
    """
    pred = _visit_pred(win["start"], win["end"])
    row = con.execute("""
        SELECT count(DISTINCT s.section)  AS sections,
               count(DISTINCT s.url_path) AS pages,
               sum(CASE WHEN s.is_section_landing THEN 1 ELSE 0 END) AS landing_steps,
               count(*) AS steps
        FROM j_step s JOIN j_visit v USING (vsid, sid) WHERE {pred}
    """.format(pred=pred)).fetchone()
    sections, pages, landing_steps, steps = (int(x or 0) for x in row)
    ppc = round(pages / sections, 2) if sections else 0.0
    return {
        "sections": sections,
        "pages": pages,
        "pages_per_section": ppc,
        "landing_page_share_pct": round(100.0 * landing_steps / steps, 1) if steps else 0.0,
        "flat": bool(sections) and ppc < 1.5,
    }



OTHER_SECTION = "(other sections)"


def _section_label(section: Optional[str]) -> str:
    """How a section is written in the report: as the URL segment it is.

    Deliberately not prettified into title case. These are paths, the reader
    can match them against the address bar, and inventing a display name is
    the first step back towards a per-customer glossary.
    """
    if section is None:
        return EXIT_LABEL
    if section in (_sessions.HOME_SECTION, OTHER_SECTION):
        return section
    return "/" + section


def _shape_note(shape: Dict[str, Any]) -> str:
    """One line saying what kind of site this is, from the measurement."""
    if not shape or not shape.get("sections"):
        return ""
    if shape.get("flat"):
        return (
            "This site is **flat**: {sections:,} sections across {pages:,} pages, "
            "about {ppc} page per section, and {land}% of pageviews are on a "
            "section's own landing page. Articles live at the root rather than "
            "under a section, so section and page largely coincide here and the "
            "scoreboard reads more like a page ranking. On a site with a section "
            "layer the same table groups every article under its parent."
        ).format(sections=shape["sections"], pages=shape["pages"],
                 ppc=shape["pages_per_section"],
                 land=shape["landing_page_share_pct"])
    return (
        "{sections:,} sections across {pages:,} pages, about {ppc} pages per "
        "section."
    ).format(sections=shape["sections"], pages=shape["pages"],
             ppc=shape["pages_per_section"])


def loss_floor(cfg: Dict[str, Any], days: int) -> int:
    """Volume floor for the loss map, scaled to the window.

    ``min_visits_page`` in config is expressed against a 60-day window, which
    is what a figure like 3,000 assumes. Applying it unchanged
    to a 7-day window would leave one row in the table, so it scales with the
    window and never drops below a floor where a ranking still means something.
    """
    base = int(cfg.get("min_visits_page", 3000))
    scaled = int(round(base * days / 60.0))
    return max(int(cfg.get("min_visits_page_floor", 200)), scaled)


def _page_name(cfg: Dict[str, Any], path: Optional[str], title: Optional[str]) -> str:
    """Display name for a page: config override, then the CMS title, then slug.

    ``metadata_title`` is what the customer sees in Parse.ly's own dashboard,
    so preferring it keeps the two readable side by side. It is only absent on
    the handful of events with no metadata at all.

    But the CMS title is not always a *recognisable* name. The homepage of this
    site is titled "Small businesses, thriving communities - the pilot customer Selling
    Partners", which reads as an article rather than as the front page, so
    "Home" appearing nowhere made the entry picker look like it had opened on
    some interior page. ``page_names`` in config overrides the title for hubs
    where the URL is the identity.
    """
    names = cfg.get("page_names", {}) or {}
    if path and names.get(path):
        return names[path]
    # The root is Home, whatever the CMS calls it. Homepages are routinely
    # titled like a feature article, and with no config to override it the
    # entry picker would open on something that reads like an interior page.
    # Derived from the URL, so it needs nobody to configure it.
    if path in ("/", "//"):
        return "Home"
    if title and str(title).strip():
        t = str(title).strip()
        return t if len(t) <= 78 else t[:75].rstrip() + "…"
    return _friendly(path)


def _friendly(path: Optional[str]) -> str:
    """Human label for a URL path when neither config nor the CMS names it."""
    if not path or path in ("/", "//"):
        return "Home"
    slug = path.strip("/").split("/")[-1]
    slug = slug.replace("-", " ").replace("_", " ").strip()
    if not slug:
        return "Home"
    if len(slug) > 62:
        slug = slug[:59].rstrip() + "…"
    return slug[0].upper() + slug[1:]


# --------------------------------------------------------------------------
# validation
# --------------------------------------------------------------------------

def _rollup_level1(facts: List[Dict[str, Any]], entry: str) -> Dict[Optional[str], int]:
    out: Dict[Optional[str], int] = {}
    for f in facts:
        if f["entry"] != entry:
            continue
        out[f["s1"]] = out.get(f["s1"], 0) + f["visits"]
    return out


def validate(window: Dict[str, Any]) -> List[str]:
    """The five consistency checks, plus the all-zero guard.

    Returns the list of failures. The caller raises; the checks themselves stay
    pure so tests can assert on them directly.
    """
    problems: List[str] = []
    depth, tree = window["depth"], window["tree"]
    totals, loss = window["totals"], window["loss_map"]

    if totals["visits"] == 0:
        problems.append(
            "window {}: no visits at all. A window the lake has data for cannot be "
            "empty; this is an error condition, not a valid report.".format(window["days"]))
        return problems

    # 1. depth distribution sums to 100
    total = sum(b["pct"] for b in depth["distribution"])
    if depth["distribution"] and abs(total - 100.0) > 0.5:
        problems.append("window {}: depth distribution sums to {:.2f}%, not 100%.".format(
            window["days"], total))
    dist_visits = sum(b["visits"] for b in depth["distribution"])
    if dist_visits != depth["visits"]:
        problems.append(
            "window {}: depth buckets hold {} visits but the window has {}.".format(
                window["days"], dist_visits, depth["visits"]))

    # 2 + 5. branch volumes roll up to the parent, exit included
    for entry in tree["entries"]:
        level1 = _rollup_level1(tree["facts"], entry["path"])
        if not level1:
            continue
        got = sum(level1.values())
        if got != entry["visits"]:
            problems.append(
                "window {}: entry {} has {} visits but its level-1 branches "
                "(exit included) sum to {}.".format(
                    window["days"], entry["path"], entry["visits"], got))

    # 3. entries cannot exceed the window
    for entry in tree["entries"]:
        if entry["visits"] > totals["visits"]:
            problems.append(
                "window {}: entry {} reports {} visits, more than the {} in the "
                "whole window.".format(window["days"], entry["path"],
                                       entry["visits"], totals["visits"]))
    entry_sum = sum(e["visits"] for e in tree["entries"])
    if entry_sum > totals["visits"]:
        problems.append(
            "window {}: entry pages sum to {} visits, more than the {} in the "
            "window.".format(window["days"], entry_sum, totals["visits"]))

    # 4. a page cannot be entered on more often than it is included in
    for row in loss:
        if row["visits_entered"] > row["visits"]:
            problems.append(
                "window {}: {} was entered on {} times but included in only {} "
                "visits.".format(window["days"], row["page"],
                                 row["visits_entered"], row["visits"]))
        if row["visits_last"] > row["visits"]:
            problems.append(
                "window {}: {} is the last step in {} visits but included in only "
                "{}.".format(window["days"], row["page"],
                             row["visits_last"], row["visits"]))

    return problems


# --------------------------------------------------------------------------
# snapshot
# --------------------------------------------------------------------------
def _locale_note(counts) -> list:
    """Say so when every URL was rewritten before a section was read off it.

    The reader is entitled to know: without this the report quietly reports on
    a different set of sections than the URLs literally contain.
    """
    found = counts.get("locale_prefixes") or []
    if not found:
        return []
    shown = ", ".join(found[:6]) + (", ..." if len(found) > 6 else "")
    return ["This site puts a locale in front of its paths ({}), so sections "
            "are read after it: /{}/products and /products are both "
            "**products**. Pages whose slug is itself translated stay separate, "
            "because a URL cannot tell you that two words mean the same thing."
            .format(shown, found[0])]


def compute_snapshot(
    con, cfg: Dict[str, Any], *, site: Optional[str],
    window_days=DEFAULT_WINDOWS, strict: bool = True,
) -> Dict[str, Any]:
    """Build every window in one pass over the lake.

    The derived visit tables are built once over the full available span and
    each window is a predicate on ``started_at``. Rebuilding per window would
    reread the parquet four times for no benefit.
    """
    avail_min, avail_max = _sessions.available_days(con, site)
    if avail_min is None:
        raise ValidationError(
            "no DPL events in the lake{}. Run the cache update first.".format(
                " for site '{}'".format(site) if site else ""))

    windows = compute_windows(avail_min, avail_max, window_days)
    span_start = min(w["prior_start"] for w in windows)
    span_start = max(span_start, avail_min)

    # Probe the event count before committing to the build. The sessionization
    # is a single-threaded window function over every event in the span; on a
    # large content site that is tens of millions of rows and tens of minutes.
    # A count(*) with a day predicate prunes to the relevant parquet
    # partitions, so it is cheap relative to the build it precedes, and it lets
    # us warn the user before they wait.
    site_pred = "TRUE" if site is None else "apikey = {}".format(_sessions._q(site))
    n_events = con.execute(
        "SELECT count(*) FROM dpl_events WHERE {} AND day BETWEEN '{}' AND '{}'"
        .format(site_pred, span_start, avail_max)).fetchone()[0]
    threshold = int(cfg.get("large_event_threshold", LARGE_EVENT_THRESHOLD))
    if n_events and n_events >= threshold:
        n_win = len(windows)
        print(
            "WARNING: the lake holds {:,} events for {}..{}. The journey "
            "report sessionizes every event in a single pass, so this will "
            "likely take several minutes. Pass fewer windows (e.g. "
            "--windows 60) to cut the per-window aggregation, or narrow the "
            "date range, if you don't need all four windows."
            .format(n_events, span_start, avail_max),
            file=sys.stderr)

    counts = _sessions.build(
        con, cfg, site=site, day_start=span_start, day_end=avail_max)
    if not counts.get("j_visit"):
        raise ValidationError(
            "the lake has events for {}..{} but no visits could be reconstructed. "
            "Check ts_action parsing and the session gap.".format(span_start, avail_max))

    snapshot: Dict[str, Any] = {
        "meta": {
            "site": site or "(all sites)",
            "generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "data_available_from": avail_min,
            "data_available_to": avail_max,
            "available_days": (dt.date.fromisoformat(avail_max)
                               - dt.date.fromisoformat(avail_min)).days + 1,
            "events_scanned": n_events,
            "row_counts": counts,
            "config": {k: v for k, v in cfg.items() if not k.startswith("_")},
            "notes": list(cfg.get("notes", [])) + _locale_note(counts),
            "locale_prefixes": counts.get("locale_prefixes", []),
        },
        "windows": {},
        "validation": {"problems": []},
    }

    problems: List[str] = []
    for win in windows:
        block = dict(win)
        block["totals"] = compute_totals(con, win["start"], win["end"])
        block["excluded"] = compute_excluded(con, win["start"], win["end"])
        block["depth"] = compute_depth(con, win)
        block["tree"] = compute_tree_facts(con, cfg, win)
        block["loss_floor"] = loss_floor(cfg, win["days"])
        block["loss_map"] = compute_loss_map(con, cfg, win)
        block["sections"] = compute_sections(con, cfg, win)
        block["site_shape"] = compute_site_shape(con, win)
        problems.extend(validate(block))
        snapshot["windows"][str(win["days"])] = block

    snapshot["validation"]["problems"] = problems
    if problems and strict:
        raise ValidationError(
            "consistency checks failed, refusing to render:\n  - "
            + "\n  - ".join(problems))
    return snapshot


# --------------------------------------------------------------------------
# markdown
# --------------------------------------------------------------------------

def _n(v: Any) -> str:
    try:
        return "{:,}".format(int(round(float(v))))
    except (TypeError, ValueError):
        return "–"


def render_markdown(snap: Dict[str, Any], default_window: int = 60) -> str:
    """Markdown body for reading in chat. The HTML carries more detail."""
    meta = snap["meta"]
    key = str(default_window)
    if key not in snap["windows"]:
        key = sorted(snap["windows"], key=lambda k: int(k))[-1]
    w = snap["windows"][key]
    d, t = w["depth"], w["totals"]
    L: List[str] = []

    L.append("# Journey Report")
    L.append("")
    L.append("**{}** · last {} days, {} to {}".format(
        meta["site"], w["days"], w["start"], w["end"]))
    if not w["current_complete"]:
        L.append("")
        L.append("> The lake holds {} of the {} days this window asks for. "
                 "Shorter history is noisier.".format(
                     w["current_days_available"], w["days"]))
    L.append("")

    # headline
    delta = ""
    if d["headline_delta_pts"] is not None:
        delta = " · {:+.1f} pts vs the prior {} days".format(
            d["headline_delta_pts"], w["days"])
    L.append("## Did more than arrive: {:.2f}%{}".format(d["headline_pct"], delta))
    L.append("")
    L.append("{} of {} visits took a second engaged action beyond the page they "
             "landed on.".format(
                 _n(round(d["headline_pct"] * d["visits"] / 100.0)), _n(d["visits"])))
    if d.get("delta_unavailable_reason"):
        L.append("")
        L.append("> No change figure: {}.".format(d["delta_unavailable_reason"]))
    L.append("")
    L.append("Counted the ordinary way, as raw pages per session, the same window "
             "reads **{:.2f}%**. The difference is visits that loaded a second page "
             "nobody actually read.".format(d["without_threshold_pct"]))
    L.append("")

    L.append("| Depth | Visits | Share |")
    L.append("|---|---:|---:|")
    for b in d["distribution"]:
        L.append("| {} | {} | {:.2f}% |".format(b["bucket"], _n(b["visits"]), b["pct"]))
    L.append("")

    # composition
    L.append("## What made up the depth")
    L.append("")
    L.append("| | |")
    L.append("|---|---:|")
    L.append("| Engaged pageviews (past {}s) | {} |".format(
        meta["config"].get("engaged_time_threshold_seconds", 15),
        _n(t["engaged_pageviews"])))
    L.append("| Loaded pageviews | {} |".format(_n(t["loaded_pageviews"])))
    L.append("| Report downloads | {} |".format(_n(t["downloads"])))
    L.append("| Video plays | {} |".format(_n(t["video_plays"])))
    L.append("| Visits | {} |".format(_n(t["visits"])))
    L.append("| Unique visitors | {} |".format(_n(t["unique_visitors"])))
    L.append("| Median engaged time per engaged pageview | {}s |".format(
        t["median_engaged_seconds"]))
    L.append("")

    if w["excluded"]:
        L.append("## Traffic set aside")
        L.append("")
        L.append("Counted separately because it distorts depth. Not dropped silently.")
        L.append("")
        L.append("| Bloc | Visits | Depth 2+ | Without threshold |")
        L.append("|---|---:|---:|---:|")
        for x in w["excluded"]:
            L.append("| {} | {} | {:.2f}% | {:.2f}% |".format(
                x["label"], _n(x["visits"]), x["headline_pct"],
                x["without_threshold_pct"]))
        L.append("")

    # route tree, level 1 only in markdown
    L.append("## Route tree")
    L.append("")
    floor = meta["config"].get("min_visits_branch", 200)
    for entry in w["tree"]["entries"]:
        level1 = _rollup_level1(w["tree"]["facts"], entry["path"])
        if not level1:
            continue
        L.append("**{}** — {} visits entered here".format(
            entry.get("name") or _friendly(entry["path"]), _n(entry["visits"])))
        L.append("")
        L.append("| Next section | Visits | Share |")
        L.append("|---|---:|---:|")
        ordered = sorted(level1.items(), key=lambda kv: (kv[0] is not None, -kv[1]))
        for sect, n in ordered:
            label = EXIT_LABEL if sect is None else _section_label(sect)
            share = "{:.1f}%".format(100.0 * n / entry["visits"])
            if n < floor and sect is not None:
                share = "– (only {} visits, too small to read)".format(_n(n))
            L.append("| {} | {} | {} |".format(label, _n(n), share))
        L.append("")
    L.append("Deeper levels and the entry/campaign/source filters are in the HTML "
             "version.")
    L.append("")

    # loss map
    L.append("## Loss map")
    L.append("")
    L.append("Pages included in {}+ visits, ranked by the share of visits that end "
             "there.".format(_n(loss_floor(meta["config"], w["days"]))))
    L.append("")
    L.append("| Page | Visits | Loss rate | Most common next step |")
    L.append("|---|---:|---:|---|")
    for r in w["loss_map"]:
        nxt = "–"
        if r["top_next_step"]:
            nxt = "{} · {:.0f}% of continuers".format(
                r["top_next_step"], r["top_next_step_share_pct"])
        L.append("| {} | {} | {:.1f}% | {} |".format(
            r["name"], _n(r["visits"]), r["loss_rate_pct"], nxt))
    L.append("")

    # sections
    if w["sections"]:
        L.append("## Section scoreboard")
        L.append("")
        L.append("Sections are the first segment of the URL path. Nothing is "
                 "configured; this is the site's own structure.")
        L.append("")
        L.append("| # | Section | Pages | Engaged actions | Visits touched | Avg depth | Continued on |")
        L.append("|---:|---|---:|---:|---:|---:|---:|")
        for r in w["sections"][:10]:
            L.append("| {} | `{}` | {} | {} | {} | {:.2f} | {:.1f}% |".format(
                r["rank"], _section_label(r["section"]), _n(r["pages"]),
                _n(r["engaged_actions"]), _n(r["visits_touched"]),
                r["avg_depth"], r["continuation_pct"]))
        L.append("")
        L.append(_shape_note(w["site_shape"]))
        L.append("")
        for note in meta["notes"]:
            L.append("> {}".format(note))
            L.append("")

    return "\n".join(L).rstrip() + "\n"


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def default_config_path() -> str:
    """The plugin's own config file, the one the init flow already writes."""
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "agentic-analytics", "bucket.json")


def load_config(path: Optional[str] = None) -> Dict[str, Any]:
    """Journey settings, read from the plugin's existing ``bucket.json``.

    There is no separate journey config file. Everything this report can work
    out for itself it works out, and the handful of settings that are left live
    under a ``journey`` key in the config the plugin already has — the same
    pattern ``identify-employees`` uses for ``employee_filter``. A second file
    would be a second thing to find, keep in sync and forget to ship.

    A missing file, or a file with no ``journey`` key, is not an error: it
    means defaults, which is the intended way to run against a new site.

    Passing ``--config`` at a bare settings file (no ``bucket``/``journey``
    keys) also works, for testing a tuning change without editing the real one.
    """
    path = os.path.expanduser(path or default_config_path())
    if not os.path.isfile(path):
        return {}
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        return {}
    if "journey" in data:
        return data.get("journey") or {}
    # A file that is clearly the plugin's bucket config but carries no journey
    # block means "defaults", not "use the bucket fields as journey settings".
    if "bucket" in data or "cache_dir" in data:
        return {}
    return data


def resolve_site(con, cfg: Dict[str, Any], arg: Optional[str]) -> Optional[str]:
    """Which site to report on: the flag, then config, then the lake itself.

    A lake holding exactly one apikey needs no answer from anyone, which is the
    common case and keeps the zero-configuration path genuinely zero. With more
    than one, refuse and list them rather than picking.
    """
    if arg:
        return arg
    if cfg.get("site"):
        return cfg["site"]
    sites = [r[0] for r in con.execute(
        "SELECT DISTINCT apikey FROM dpl_events ORDER BY 1").fetchall()]
    if len(sites) == 1:
        return sites[0]
    if not sites:
        return None
    raise ValidationError(
        "the lake holds {} sites and none was named. Pass --site with one of:\n  - {}"
        .format(len(sites), "\n  - ".join(sites)))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config", default=None,
                    help="Config file. Defaults to the plugin's own "
                         "bucket.json, whose optional `journey` key holds any "
                         "settings. Omit it entirely to run on defaults.")
    ap.add_argument("--site", default=None,
                    help="Parse.ly apikey. Omitted, the lake is used: one site "
                         "there needs no answer, several and this is required.")
    ap.add_argument("--windows", default="7,30,60,90",
                    help="Comma-separated window lengths in days.")
    ap.add_argument("--default-window", type=int, default=60,
                    help="Window the markdown body and the HTML open on.")
    ap.add_argument("--output-md", default=None)
    ap.add_argument("--output-html", default=None)
    ap.add_argument("--output-json", default=None)
    ap.add_argument("--root", default=None, help="Lake root override.")
    ap.add_argument("--sample", action="store_true",
                    help="Mark the output as built on sample data. Only for the "
                         "shipped example; the page says so plainly so nobody "
                         "mistakes it for their own numbers.")
    ap.add_argument("--no-strict", action="store_true",
                    help="Report consistency failures without refusing to render. "
                         "For debugging only; never for a customer-facing run.")
    args = ap.parse_args(argv)

    cfg = load_config(args.config)
    windows = tuple(int(x) for x in args.windows.split(",") if x.strip())

    from pathlib import Path
    root = Path(args.root) if args.root else None
    con = _catalog.connect(root)
    _catalog.ensure_view(con, "dpl", "events", root=root)

    try:
        site = resolve_site(con, cfg, args.site)
        snap = compute_snapshot(con, cfg, site=site, window_days=windows,
                                strict=not args.no_strict)
        if args.sample:
            snap["meta"]["sample"] = True
    except ValidationError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if snap["validation"]["problems"]:
        print("WARNING: consistency checks failed (--no-strict):", file=sys.stderr)
        for p in snap["validation"]["problems"]:
            print("  - " + p, file=sys.stderr)

    if args.output_json:
        with open(args.output_json, "w", encoding="utf-8") as fh:
            json.dump(snap, fh, indent=2, default=str)
            fh.write("\n")
        print("wrote {}".format(args.output_json), file=sys.stderr)

    md = render_markdown(snap, args.default_window)
    if args.output_md:
        with open(args.output_md, "w", encoding="utf-8") as fh:
            fh.write(md)
        print("wrote {}".format(args.output_md), file=sys.stderr)

    if args.output_html:
        import journey_view
        html = journey_view.render_html(snap, args.default_window)
        with open(args.output_html, "w", encoding="utf-8") as fh:
            fh.write(html)
        print("wrote {}".format(args.output_html), file=sys.stderr)

    if not (args.output_md or args.output_html or args.output_json):
        sys.stdout.write(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
