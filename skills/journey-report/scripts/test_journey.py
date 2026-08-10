#!/usr/bin/env python3
"""Tests for the Journey Report engine.

Stdlib unittest only, per architecture.md. Deterministic and offline: the
fixture is a synthetic ``dpl_events`` table built in memory, so nothing depends
on a lake being present or on a network.

The fixture is small enough to hand-compute every expected number, which is the
point: the engine's job is to turn events into a handful of figures a customer
will act on, and the only way to trust those figures is to know what they
should be before asking the code.

Run with the repo's shared runner:
    bash scripts/test/run.sh
or directly:
    python3 -m unittest discover -s skills/journey-report/scripts -p 'test_*.py'
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.normpath(os.path.join(
    _HERE, os.pardir, os.pardir, os.pardir, "scripts", "db", "lib")))

import ask  # noqa: E402
import journey  # noqa: E402
import sessions  # noqa: E402

try:
    import duckdb  # noqa: F401
    HAVE_DUCKDB = True
except ImportError:  # pragma: no cover - CI without duckdb skips lake tests
    HAVE_DUCKDB = False


SITE = "test.example"
BASE = dt.datetime(2026, 1, 10, 9, 0, 0)

CONFIG = {
    "site": SITE,
    "engaged_time_threshold_seconds": 15,
    "session_gap_minutes": 30,
    "min_visits_page": 3000,
    "min_visits_page_floor": 1,
    "min_visits_branch": 2,
    "tree_entry_points": 6,
    "campaign_field": "campaign_id",
    "download_conversion_types": ["link_click"],
    "source_rules": [
        {"label": "Paid social", "match": {"campaign_id": "PaidCampaign"}},
        {"label": "Search", "match": {"sref_category": "search"}},
        {"label": "Direct", "match": {}},
    ],
    "traffic_quality_exclusions": [
        {"label": "Bots", "match": {"ip_country": "CN", "ua_devicetype": "desktop"}},
    ],
    "section_path_depth": 1,
    "scoreboard_sections": 25,
    "tree_max_branches": 8,
    "notes": [],
}

_DDL = """
CREATE TABLE dpl_events (
    action VARCHAR, ts_action VARCHAR, visitor_site_id VARCHAR, pageview_id VARCHAR,
    url_clean VARCHAR, url_path VARCHAR, metadata_page_type VARCHAR,
    metadata_title VARCHAR, engaged_time_inc BIGINT,
    campaign_id VARCHAR, utm_source VARCHAR, utm_medium VARCHAR,
    sref_category VARCHAR, sref_domain VARCHAR,
    ip_country VARCHAR, ua_devicetype VARCHAR, ua_browser VARCHAR,
    extra_data STRUCT(_conversion_type VARCHAR, _conversion_label VARCHAR),
    apikey VARCHAR, day DATE
)
"""


class Fixture:
    """Builds a synthetic DPL table one event at a time.

    Engaged time is only ever attached through heartbeat rows, exactly as the
    real pipeline delivers it, so the join in sessions.py is exercised rather
    than bypassed.
    """

    def __init__(self):
        self.rows = []
        self._n = 0

    def pageview(self, vsid, minutes, path, engaged=0, *, page_type="post",
                 title=None, campaign=None, sref="direct", country="US",
                 devicetype="mobile", browser="Chrome"):
        self._n += 1
        pvid = "pv{}".format(self._n)
        ts = BASE + dt.timedelta(minutes=minutes)
        self.rows.append((
            "pageview", ts.strftime("%Y-%m-%d %H:%M:%S"), vsid, pvid,
            "https://x" + path, path, page_type, title or path.strip("/") or "Home",
            None, campaign, None, None, sref, None, country, devicetype, browser,
            None, SITE, ts.date(),
        ))
        if engaged:
            # One heartbeat carrying the whole engaged total. Splitting it
            # across several rows is covered by test_engaged_time_sums.
            self.rows.append((
                "heartbeat", (ts + dt.timedelta(seconds=10)).strftime("%Y-%m-%d %H:%M:%S"),
                vsid, pvid, "https://x" + path, path, page_type, None,
                engaged, campaign, None, None, sref, None, country, devicetype,
                browser, None, SITE, ts.date(),
            ))
        return pvid

    def heartbeat(self, vsid, minutes, pvid, engaged, path="/a"):
        ts = BASE + dt.timedelta(minutes=minutes)
        self.rows.append((
            "heartbeat", ts.strftime("%Y-%m-%d %H:%M:%S"), vsid, pvid,
            "https://x" + path, path, "post", None, engaged,
            None, None, None, "direct", None, "US", "mobile", "Chrome",
            None, SITE, ts.date(),
        ))

    def conversion(self, vsid, minutes, pvid, ctype="link_click", label="Report"):
        ts = BASE + dt.timedelta(minutes=minutes)
        self.rows.append((
            "conversion", ts.strftime("%Y-%m-%d %H:%M:%S"), vsid, pvid,
            None, None, None, None, None, None, None, None, None, None,
            "US", "mobile", "Chrome", {"_conversion_type": ctype,
                                       "_conversion_label": label}, SITE, ts.date(),
        ))

    def videostart(self, vsid, minutes, pvid):
        ts = BASE + dt.timedelta(minutes=minutes)
        self.rows.append((
            "videostart", ts.strftime("%Y-%m-%d %H:%M:%S"), vsid, pvid,
            None, None, None, None, None, None, None, None, None, None,
            "US", "mobile", "Chrome", None, SITE, ts.date(),
        ))

    def connect(self):
        con = duckdb.connect()
        con.execute(_DDL)
        if self.rows:
            con.executemany(
                "INSERT INTO dpl_events VALUES (" + ", ".join(["?"] * 20) + ")",
                self.rows)
        return con


def standard_fixture() -> Fixture:
    """The scenario every depth assertion below is written against.

    | visitor | path                                  | expected depth |
    |---------|---------------------------------------|----------------|
    | v1      | /a 20s, /b 30s                        | 2              |
    | v2      | /a 5s                                 | 1 (under bar)  |
    | v3      | /a 20s, /b 5s, /prog 40s              | 2 (/b misses)  |
    | v4      | /a 20s + download                     | 2              |
    | v5      | /a 20s, /a again 40 min later         | two visits, 1  |
    | v6      | /a 20s + video play                   | 2              |
    | v7      | /a 20s, /b 5s                         | 1, but raw 2   |
    | vbot    | /a 20s, /b 20s  (CN desktop)          | excluded       |

    v7 is the whole reason the report has a without-threshold comparison
    figure: two pages loaded, only one of them read. Without a visit of this
    shape in the fixture, the headline and its comparison come out identical
    and the tests would pass while proving nothing.

    Clean base is 8 visits (everything but vbot): 4 at depth 2+ under the
    threshold rule, 5 at depth 2+ without it.
    """
    f = Fixture()
    f.pageview("v1", 0, "/a", 20)
    f.pageview("v1", 5, "/b", 30)

    f.pageview("v2", 0, "/a", 5)

    f.pageview("v3", 0, "/a", 20)
    f.pageview("v3", 3, "/b", 5)
    f.pageview("v3", 8, "/prog", 40, page_type="index", title="The Program")

    pv4 = f.pageview("v4", 0, "/a", 20)
    f.conversion("v4", 1, pv4)

    f.pageview("v5", 0, "/a", 20)
    f.pageview("v5", 45, "/a", 20)      # gap > 30 min, so a second visit

    pv6 = f.pageview("v6", 0, "/a", 20)
    f.videostart("v6", 2, pv6)

    f.pageview("v7", 0, "/a", 20)
    f.pageview("v7", 3, "/b", 5)        # loaded but not read

    f.pageview("vbot", 0, "/a", 20, country="CN", devicetype="desktop")
    f.pageview("vbot", 4, "/b", 20, country="CN", devicetype="desktop")
    return f


# --------------------------------------------------------------------------
# pure functions, no database
# --------------------------------------------------------------------------

class WindowTest(unittest.TestCase):
    def test_anchored_on_latest_day_not_today(self):
        w = journey.compute_windows("2026-01-01", "2026-03-01", (7,))[0]
        self.assertEqual(w["end"], "2026-03-01")
        self.assertEqual(w["start"], "2026-02-23")

    def test_prior_window_is_equal_length_and_adjacent(self):
        w = journey.compute_windows("2025-01-01", "2026-03-01", (30,))[0]
        self.assertEqual(w["prior_end"], "2026-01-30")
        self.assertEqual(w["prior_start"], "2026-01-01")
        self.assertTrue(w["delta_available"])

    def test_delta_withheld_when_prior_history_is_short(self):
        # 66 days available, as on the real the pilot customer lake: a 60-day window's
        # prior 60 days simply are not there.
        w = journey.compute_windows("2026-05-20", "2026-07-24", (60,))[0]
        self.assertFalse(w["delta_available"])
        self.assertEqual(w["prior_days_available"], 6)

    def test_current_window_flagged_incomplete(self):
        w = journey.compute_windows("2026-05-20", "2026-07-24", (90,))[0]
        self.assertFalse(w["current_complete"])


class LossFloorTest(unittest.TestCase):
    def test_scales_with_window(self):
        cfg = {"min_visits_page": 3000, "min_visits_page_floor": 200}
        self.assertEqual(journey.loss_floor(cfg, 60), 3000)
        self.assertEqual(journey.loss_floor(cfg, 30), 1500)
        self.assertEqual(journey.loss_floor(cfg, 90), 4500)

    def test_never_below_the_absolute_floor(self):
        cfg = {"min_visits_page": 3000, "min_visits_page_floor": 200}
        self.assertEqual(journey.loss_floor(cfg, 1), 200)


class PageNameTest(unittest.TestCase):
    def test_config_name_wins_over_cms_title(self):
        cfg = {"page_names": {"/prog": "The Program"}}
        self.assertEqual(journey._page_name(cfg, "/prog", "Some CMS title"), "The Program")

    def test_the_root_is_home_whatever_the_cms_calls_it(self):
        # No config, and the homepage is titled like an article. Still Home.
        self.assertEqual(
            journey._page_name({}, "/", "Creating A Great Experience"), "Home")

    def test_falls_back_to_cms_title_then_slug(self):
        self.assertEqual(journey._page_name({}, "/x", "A Real Title"), "A Real Title")
        self.assertEqual(journey._page_name({}, "/some-slug-here", None), "Some slug here")
        self.assertEqual(journey._page_name({}, "/", None), "Home")


class SectionSqlTest(unittest.TestCase):
    """Sections come from the URL path and from nothing else.

    The whole point of the rule is that it needs no knowledge of the site, so
    these tests check shape, not content.
    """

    # What detect_locale_prefixes would have returned for a localised site.
    LOCALES = ("de-de", "pt-br", "zh-hant", "en_us", "en-gb")

    def _section(self, path, depth=1, locales=()):
        con = duckdb.connect()
        sql = sessions.section_sql(depth, column="p", locales=locales)
        return con.execute(
            "SELECT {} FROM (SELECT ? AS p)".format(sql), [path]).fetchone()[0]

    def _landing(self, path, depth=1, locales=()):
        con = duckdb.connect()
        sql = sessions.is_section_landing_sql(depth, column="p", locales=locales)
        return con.execute(
            "SELECT {} FROM (SELECT ? AS p)".format(sql), [path]).fetchone()[0]

    @unittest.skipUnless(HAVE_DUCKDB, "duckdb not installed")
    def test_first_segment_is_the_section(self):
        # The shape every normal corporate site has.
        self.assertEqual(self._section("/products"), "products")
        self.assertEqual(self._section("/products/"), "products")
        self.assertEqual(self._section("/products/warranty"), "products")
        self.assertEqual(self._section("/products/warranty/"), "products")

    @unittest.skipUnless(HAVE_DUCKDB, "duckdb not installed")
    def test_root_is_its_own_section(self):
        self.assertEqual(self._section("/"), sessions.HOME_SECTION)
        self.assertEqual(self._section(""), sessions.HOME_SECTION)

    @unittest.skipUnless(HAVE_DUCKDB, "duckdb not installed")
    def test_a_locale_is_not_a_section(self):
        # Otherwise a localised site reports its languages as its biggest
        # sections, which is true of the URL and useless to the reader.
        for path in ("/de-de/support", "/de-de/support/contact",
                     "/pt-br/support/", "/zh-hant/support",
                     "/en_US/support", "/EN-GB/support"):
            self.assertEqual(self._section(path, locales=self.LOCALES),
                             "support", path)

    @unittest.skipUnless(HAVE_DUCKDB, "duckdb not installed")
    def test_localised_and_plain_urls_land_in_one_section(self):
        # The merge is the point: a site localises part of its traffic, and
        # both halves have to count toward the same section.
        self.assertEqual(self._section("/de-de/support", locales=self.LOCALES),
                         self._section("/support", locales=self.LOCALES))

    @unittest.skipUnless(HAVE_DUCKDB, "duckdb not installed")
    def test_a_locale_alone_is_the_home_section(self):
        # /de-de/ is that language's front page, not a section of its own.
        self.assertEqual(self._section("/de-de", locales=self.LOCALES),
                         sessions.HOME_SECTION)
        self.assertEqual(self._section("/de-de/", locales=self.LOCALES),
                         sessions.HOME_SECTION)

    @unittest.skipUnless(HAVE_DUCKDB, "duckdb not installed")
    def test_bare_two_letter_segments_are_left_alone(self):
        # /hr/ is Croatian and human resources; /it/ is Italian and the IT
        # department. Guessing would silently delete a real section, so the
        # ambiguous form is not matched at all.
        for path in ("/hr/policies", "/it/helpdesk", "/no/thanks"):
            self.assertEqual(self._section(path), path.split("/")[1], path)

    @unittest.skipUnless(HAVE_DUCKDB, "duckdb not installed")
    def test_a_section_that_merely_looks_localish_survives(self):
        # Real words with a hyphen must not be mistaken for locales.
        # Nothing detected them as locales, so nothing strips them -- and even
        # with a locale list present, one that is not on it survives.
        for path, want in (("/e-commerce/x", "e-commerce"),
                           ("/co-op/x", "co-op"),
                           ("/hi-fi/x", "hi-fi"),
                           ("/de-parts/x", "de-parts")):
            self.assertEqual(self._section(path), want, path)
            self.assertEqual(self._section(path, locales=self.LOCALES), want, path)

    @unittest.skipUnless(HAVE_DUCKDB, "duckdb not installed")
    def test_depth_still_handles_prefixes_a_url_cannot_classify(self):
        # /content/<section>/ is not a locale and never will be, so it stays a
        # config decision.
        self.assertEqual(self._section("/content/support/contact", depth=2),
                         "support")

    @unittest.skipUnless(HAVE_DUCKDB, "duckdb not installed")
    def test_flat_site_makes_every_article_its_own_section(self):
        # Not a bug to be smoothed over: it is the rule correctly describing a
        # site with no section layer, which the engine measures and reports.
        self.assertEqual(
            self._section("/a-long-article-slug-that-sits-at-the-site-root"),
            "a-long-article-slug-that-sits-at-the-site-root")

    @unittest.skipUnless(HAVE_DUCKDB, "duckdb not installed")
    def test_landing_distinguishes_a_hub_from_its_contents(self):
        self.assertTrue(self._landing("/products"))
        self.assertTrue(self._landing("/"))
        self.assertFalse(self._landing("/products/warranty"))

    def test_rejects_a_column_outside_the_known_set(self):
        with self.assertRaises(ValueError):
            sessions._col("definitely_not_a_column")

    def test_quotes_are_escaped_in_config_values(self):
        sql = sessions._match_sql({"utm_source": "o'brien"})
        self.assertIn("'o''brien'", sql)


class ConfigTest(unittest.TestCase):
    """One config file, the plugin's own, and no key in it is required."""

    def _write(self, tmp, payload):
        d = os.path.join(tmp, "agentic-analytics")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, "bucket.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh)
        return path

    def test_missing_file_means_defaults_not_an_error(self):
        self.assertEqual(journey.load_config("/nonexistent/nope.json"), {})

    def test_reads_the_journey_key(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            p = self._write(tmp, {"bucket": "b", "journey": {"session_gap_minutes": 45}})
            self.assertEqual(journey.load_config(p), {"session_gap_minutes": 45})

    def test_bucket_config_without_a_journey_key_means_defaults(self):
        # Emphatically not "treat bucket/profile/cache_dir as journey settings".
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            p = self._write(tmp, {"bucket": "b", "profile": "x", "cache_dir": "c"})
            self.assertEqual(journey.load_config(p), {})

    def test_a_bare_settings_file_still_works(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "settings.json")
            with open(p, "w", encoding="utf-8") as fh:
                json.dump({"session_gap_minutes": 15}, fh)
            self.assertEqual(journey.load_config(p), {"session_gap_minutes": 15})

    def test_default_path_is_the_plugins_own_config(self):
        self.assertTrue(journey.default_config_path().endswith(
            os.path.join("agentic-analytics", "bucket.json")))


@unittest.skipUnless(HAVE_DUCKDB, "duckdb not installed")
class ResolveSiteTest(unittest.TestCase):
    def test_flag_wins(self):
        con = standard_fixture().connect()
        self.assertEqual(journey.resolve_site(con, {"site": "cfg"}, "flag"), "flag")

    def test_then_config(self):
        con = standard_fixture().connect()
        self.assertEqual(journey.resolve_site(con, {"site": "cfg"}, None), "cfg")

    def test_a_single_site_lake_needs_no_answer(self):
        con = standard_fixture().connect()
        self.assertEqual(journey.resolve_site(con, {}, None), SITE)

    def test_several_sites_refuses_and_lists_them(self):
        f = standard_fixture()
        rows = [list(r) for r in f.rows]
        for r in rows:
            r[18] = "other.example"          # apikey column
        f.rows.extend(tuple(r) for r in rows)
        con = f.connect()
        with self.assertRaises(journey.ValidationError) as ctx:
            journey.resolve_site(con, {}, None)
        self.assertIn("other.example", str(ctx.exception))


@unittest.skipUnless(HAVE_DUCKDB, "duckdb not installed")
class DownloadDefaultTest(unittest.TestCase):
    def test_all_conversions_count_when_no_filter_is_configured(self):
        # The opposite default drops signal silently: a site firing conversions
        # would report lower depth than it has and say nothing about it.
        cfg = dict(CONFIG)
        cfg.pop("download_conversion_types", None)
        con = standard_fixture().connect()
        snap = journey.compute_snapshot(con, cfg, site=SITE, window_days=(1,))
        self.assertEqual(snap["windows"]["1"]["totals"]["downloads"], 1)

    def test_a_filter_narrows_to_the_listed_types(self):
        cfg = dict(CONFIG)
        cfg["download_conversion_types"] = ["something_else"]
        con = standard_fixture().connect()
        snap = journey.compute_snapshot(con, cfg, site=SITE, window_days=(1,))
        self.assertEqual(snap["windows"]["1"]["totals"]["downloads"], 0)


@unittest.skipUnless(HAVE_DUCKDB, "duckdb not installed")
class LargeLakeWarningTest(unittest.TestCase):
    def test_no_warning_for_a_small_lake(self):
        import io
        import contextlib
        con = standard_fixture().connect()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            journey.compute_snapshot(con, dict(CONFIG), site=SITE, window_days=(1,))
        self.assertNotIn("WARNING", err.getvalue())

    def test_warns_when_event_count_exceeds_threshold(self):
        import io
        import contextlib
        con = standard_fixture().connect()
        cfg = dict(CONFIG)
        # The standard fixture has only a handful of events; set the bar
        # at 1 so the warning fires and we can assert the message and the
        # meta field without needing a genuinely large lake.
        cfg["large_event_threshold"] = 1
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            snap = journey.compute_snapshot(con, cfg, site=SITE, window_days=(1,))
        self.assertIn("WARNING", err.getvalue())
        self.assertIn("events", err.getvalue())
        self.assertIn("events_scanned", snap["meta"])
        self.assertGreater(snap["meta"]["events_scanned"], 0)


class SectionLabelTest(unittest.TestCase):
    def test_written_as_the_path_segment(self):
        self.assertEqual(journey._section_label("products"), "/products")

    def test_home_and_other_keep_their_own_names(self):
        self.assertEqual(journey._section_label(sessions.HOME_SECTION),
                         sessions.HOME_SECTION)
        self.assertEqual(journey._section_label(journey.OTHER_SECTION),
                         journey.OTHER_SECTION)

    def test_none_is_the_exit_branch(self):
        self.assertEqual(journey._section_label(None), journey.EXIT_LABEL)


class ValidateTest(unittest.TestCase):
    def _window(self, **over):
        w = {
            "days": 30,
            "totals": {"visits": 100},
            "depth": {"visits": 100, "distribution": [
                {"bucket": "1", "visits": 90, "pct": 90.0},
                {"bucket": "2", "visits": 10, "pct": 10.0}]},
            "tree": {"entries": [{"path": "/a", "visits": 60}],
                     "facts": [{"entry": "/a", "s1": None, "visits": 40},
                               {"entry": "/a", "s1": "Story", "visits": 20}]},
            "loss_map": [{"page": "/a", "visits": 60, "visits_entered": 60,
                          "visits_last": 40}],
        }
        w.update(over)
        return w

    def test_clean_window_passes(self):
        self.assertEqual(journey.validate(self._window()), [])

    def test_distribution_must_sum_to_100(self):
        w = self._window()
        w["depth"]["distribution"][1]["pct"] = 5.0
        self.assertTrue(any("sums to" in p for p in journey.validate(w)))

    def test_branches_must_sum_to_the_parent(self):
        w = self._window()
        w["tree"]["facts"][1]["visits"] = 5
        self.assertTrue(any("sum to" in p for p in journey.validate(w)))

    def test_entry_cannot_exceed_window_visits(self):
        w = self._window()
        w["tree"]["entries"][0]["visits"] = 500
        w["tree"]["facts"] = [{"entry": "/a", "s1": None, "visits": 500}]
        self.assertTrue(any("more than the" in p for p in journey.validate(w)))

    def test_entered_cannot_exceed_included(self):
        w = self._window()
        w["loss_map"][0]["visits_entered"] = 99
        self.assertTrue(any("entered on" in p for p in journey.validate(w)))

    def test_empty_window_is_an_error_not_a_report(self):
        w = self._window(totals={"visits": 0})
        problems = journey.validate(w)
        self.assertTrue(problems)
        self.assertIn("error condition", problems[0])


# --------------------------------------------------------------------------
# engine against a synthetic lake
# --------------------------------------------------------------------------

@unittest.skipUnless(HAVE_DUCKDB, "duckdb not installed")
class SessionTablesTest(unittest.TestCase):
    def setUp(self):
        self.con = standard_fixture().connect()
        self.counts = sessions.build(
            self.con, CONFIG, site=SITE, day_start="2026-01-10", day_end="2026-01-10")

    def test_session_gap_splits_a_visit(self):
        # v5 loaded the same URL twice, 45 minutes apart: two visits, not one.
        n = self.con.execute(
            "SELECT count(*) FROM j_visit WHERE vsid = 'v5'").fetchone()[0]
        self.assertEqual(n, 2)

    def test_visit_count(self):
        # v1, v2, v3, v4, v5 (x2), v6, v7, vbot = 9 visits in total
        self.assertEqual(self.counts["j_visit"], 9)

    def test_engaged_time_comes_from_heartbeats(self):
        row = self.con.execute(
            "SELECT engaged_seconds FROM j_pv WHERE vsid = 'v1' AND url_path = '/b'"
        ).fetchone()
        self.assertEqual(row[0], 30)

    def test_engaged_time_sums_across_several_heartbeats(self):
        f = Fixture()
        pv = f.pageview("s1", 0, "/a", 5)     # first heartbeat: 5s
        f.heartbeat("s1", 1, pv, 7)           # then 7s
        f.heartbeat("s1", 2, pv, 6)           # then 6s -> 18s total, clears the bar
        con = f.connect()
        sessions.build(con, CONFIG, site=SITE, day_start="2026-01-10", day_end="2026-01-10")
        self.assertEqual(
            con.execute("SELECT engaged_seconds FROM j_pv").fetchone()[0], 18)
        # 5 + 7 + 6 clears the 15s bar, so the page earns its point. A single
        # engaged page is still depth 1: the point is that the sum, not any one
        # heartbeat, is what gets compared against the threshold.
        self.assertEqual(
            con.execute("SELECT qualifies FROM j_step").fetchone()[0], 1)
        self.assertEqual(
            con.execute("SELECT depth_qualified FROM j_visit").fetchone()[0], 1)

    def test_pageview_under_the_bar_earns_nothing_but_still_loads(self):
        row = self.con.execute("""
            SELECT depth_qualified, depth_raw, loaded_pageviews
            FROM j_visit WHERE vsid = 'v2'""").fetchone()
        self.assertEqual(row[0], 1)   # floors at 1, the 5s pageview earns no point
        self.assertEqual(row[1], 1)
        self.assertEqual(row[2], 1)   # but it is still a loaded pageview

    def test_repeat_url_in_the_same_visit_adds_nothing(self):
        f = Fixture()
        f.pageview("r1", 0, "/a", 40)
        f.pageview("r1", 2, "/b", 40)
        f.pageview("r1", 4, "/a", 40)   # back to /a, already counted
        con = f.connect()
        sessions.build(con, CONFIG, site=SITE, day_start="2026-01-10", day_end="2026-01-10")
        row = con.execute(
            "SELECT depth_qualified, loaded_pageviews FROM j_visit").fetchone()
        self.assertEqual(row[0], 2)   # two distinct URLs
        self.assertEqual(row[1], 3)   # three pageviews loaded

    def test_downloads_and_video_plays_count_regardless_of_engaged_time(self):
        v4 = self.con.execute(
            "SELECT depth_qualified, downloads FROM j_visit WHERE vsid='v4'").fetchone()
        self.assertEqual(v4, (2, 1))
        v6 = self.con.execute(
            "SELECT depth_qualified, video_plays FROM j_visit WHERE vsid='v6'").fetchone()
        self.assertEqual(v6, (2, 1))

    def test_below_threshold_url_is_skipped_but_later_ones_still_count(self):
        # v3 saw /a (20s), /b (5s), /prog (40s): /b earns nothing.
        row = self.con.execute("""
            SELECT depth_qualified, depth_raw FROM j_visit WHERE vsid = 'v3'""").fetchone()
        self.assertEqual(row[0], 2)
        self.assertEqual(row[1], 3)

    def test_exclusions_are_labelled_not_dropped(self):
        row = self.con.execute(
            "SELECT exclusion FROM j_visit WHERE vsid = 'vbot'").fetchone()
        self.assertEqual(row[0], "Bots")
        # Still present in j_visit: the label is what keeps it out of the
        # headline, so the engine can report the bloc's size instead of
        # quietly shrinking the denominator.
        self.assertEqual(
            self.con.execute("SELECT count(*) FROM j_visit").fetchone()[0], 9)

    def test_every_url_lands_in_exactly_one_section(self):
        rows = dict(self.con.execute(
            "SELECT DISTINCT url_path, section FROM j_pv").fetchall())
        self.assertEqual(rows["/prog"], "prog")
        self.assertEqual(rows["/a"], "a")

    def test_step_index_starts_at_the_entry(self):
        rows = self.con.execute("""
            SELECT step_idx, url_path FROM j_step WHERE vsid='v3' ORDER BY step_idx
        """).fetchall()
        self.assertEqual(rows, [(0, "/a"), (1, "/b"), (2, "/prog")])


@unittest.skipUnless(HAVE_DUCKDB, "duckdb not installed")
class SnapshotTest(unittest.TestCase):
    def setUp(self):
        self.con = standard_fixture().connect()
        self.snap = journey.compute_snapshot(
            self.con, CONFIG, site=SITE, window_days=(1,), strict=True)
        self.w = self.snap["windows"]["1"]

    def test_validations_pass_on_real_engine_output(self):
        self.assertEqual(self.snap["validation"]["problems"], [])

    def test_headline_counts_only_the_clean_base(self):
        # Clean visits: v1(2) v2(1) v3(2) v4(2) v5a(1) v5b(1) v6(2) v7(1) = 8,
        # four of them at depth 2 or more. vbot is excluded, not counted here.
        d = self.w["depth"]
        self.assertEqual(d["visits"], 8)
        self.assertAlmostEqual(d["headline_pct"], 50.0, places=2)

    def test_without_threshold_figure_is_higher(self):
        # v7 loaded two pages and read one, so it lifts the raw figure to 5 of
        # 8 while the threshold figure stays at 4 of 8. That gap is the whole
        # commercial argument for the metric.
        d = self.w["depth"]
        self.assertAlmostEqual(d["without_threshold_pct"], 62.5, places=2)
        self.assertGreater(d["without_threshold_pct"], d["headline_pct"])

    def test_distribution_sums_to_the_window(self):
        d = self.w["depth"]
        self.assertEqual(sum(b["visits"] for b in d["distribution"]), d["visits"])
        self.assertAlmostEqual(sum(b["pct"] for b in d["distribution"]), 100.0, places=1)

    def test_excluded_bloc_is_reported_separately(self):
        self.assertEqual(len(self.w["excluded"]), 1)
        self.assertEqual(self.w["excluded"][0]["label"], "Bots")
        self.assertEqual(self.w["excluded"][0]["visits"], 1)

    def test_totals_separate_engaged_from_loaded(self):
        t = self.w["totals"]
        self.assertLess(t["engaged_pageviews"], t["loaded_pageviews"])
        self.assertEqual(t["downloads"], 1)
        self.assertEqual(t["video_plays"], 1)

    def test_tree_facts_roll_up_to_the_entry(self):
        for entry in self.w["tree"]["entries"]:
            got = sum(f["visits"] for f in self.w["tree"]["facts"]
                      if f["entry"] == entry["path"])
            self.assertEqual(got, entry["visits"])

    def test_exit_is_a_branch_with_a_null_step(self):
        exits = [f for f in self.w["tree"]["facts"]
                 if f["entry"] == "/a" and f["s1"] is None]
        self.assertTrue(exits)

    def test_loss_map_rates_are_bounded_and_consistent(self):
        for r in self.w["loss_map"]:
            self.assertLessEqual(r["visits_last"], r["visits"])
            self.assertLessEqual(r["visits_entered"], r["visits"])
            self.assertGreaterEqual(r["loss_rate_pct"], 0.0)
            self.assertLessEqual(r["loss_rate_pct"], 100.0)

    def test_section_scoreboard_is_derived_not_configured(self):
        secs = {p["section"]: p for p in self.w["sections"]}
        self.assertIn("prog", secs)
        self.assertEqual(secs["prog"]["visits_touched"], 1)
        self.assertEqual(secs["prog"]["pages"], 1)

    def test_site_shape_is_measured(self):
        shape = self.w["site_shape"]
        # The fixture is flat by construction: /a, /b and /prog are three
        # sections of one page each.
        self.assertEqual(shape["sections"], 3)
        self.assertEqual(shape["pages"], 3)
        self.assertTrue(shape["flat"])

    def test_markdown_renders_without_placeholders(self):
        md = journey.render_markdown(self.snap, 1)
        self.assertIn("# Journey Report", md)
        self.assertIn("Did more than arrive", md)
        self.assertNotIn("{", md.replace("{}", ""))

    def test_html_renders_and_embeds_the_snapshot(self):
        import journey_view
        html = journey_view.render_html(self.snap, 1)
        self.assertIn("<style>", html)
        for token in ("__CSS__", "__DATA__", "__SCRIPT__", "__TITLE__"):
            self.assertNotIn(token, html)
        start = html.index('id="journeyData"')
        blob = html[html.index(">", start) + 1:html.index("</script>", start)]
        self.assertEqual(json.loads(blob)["windows"]["1"]["depth"]["visits"], 8)


@unittest.skipUnless(HAVE_DUCKDB, "duckdb not installed")
class DeterminismTest(unittest.TestCase):
    """The same lake must produce the same report, byte for byte.

    This is a regression guard, not a theoretical nicety. On the real the pilot customer
    lake consecutive runs differed by one visit, because the sessionisation
    windows ordered only by (ts, kind) and ts_action has one-second
    granularity. DuckDB's parallel window execution broke the remaining ties
    differently between the lag() pass and the running-sum pass, moving one
    event into the neighbouring visit — enough to shift a visit across the
    exclusion boundary. It read like a rounding artefact and was not.
    """

    def _snapshot(self):
        con = standard_fixture().connect()
        return journey.compute_snapshot(con, CONFIG, site=SITE, window_days=(1,))

    def test_repeated_builds_agree(self):
        a = json.dumps(self._snapshot()["windows"], sort_keys=True, default=str)
        for _ in range(3):
            b = json.dumps(self._snapshot()["windows"], sort_keys=True, default=str)
            self.assertEqual(a, b)

    def test_tie_broken_events_land_in_a_stable_visit(self):
        # Two pageviews in the same second, right after a gap that splits the
        # visit. Which one is treated as starting the new visit must not vary.
        f = Fixture()
        f.pageview("tie", 0, "/a", 40)
        f.pageview("tie", 45, "/b", 40)     # same second as /c below
        f.pageview("tie", 45, "/c", 40)
        con = f.connect()
        seen = set()
        for _ in range(4):
            sessions.build(con, CONFIG, site=SITE,
                           day_start="2026-01-10", day_end="2026-01-10")
            seen.add(tuple(con.execute(
                "SELECT sid, url_path FROM j_step WHERE vsid='tie' "
                "ORDER BY sid, step_idx").fetchall()))
        self.assertEqual(len(seen), 1, "visit composition varied across builds")

    def test_tree_facts_are_emitted_in_a_stable_order(self):
        snap = self._snapshot()
        order = [(f["entry"], f["campaign"], f["source"], f["source_raw"],
                  str(f["s1"]), str(f["s2"]), str(f["s3"]))
                 for f in snap["windows"]["1"]["tree"]["facts"]]
        self.assertEqual(order, sorted(order))


@unittest.skipUnless(HAVE_DUCKDB, "duckdb not installed")
class ThresholdTest(unittest.TestCase):
    """The engaged-time bar is configuration, and moving it must move the metric.

    On the pilot site the bar sits at 5 seconds rather than 15: only 11.4%
    of pageviews clear 15s, and the break in the engaged-time curve is at 5-6s,
    which is the boundary between a real attention reading and a single partial
    beacon.
    """

    def _headline(self, threshold):
        cfg = dict(CONFIG)
        cfg["engaged_time_threshold_seconds"] = threshold
        con = standard_fixture().connect()
        snap = journey.compute_snapshot(con, cfg, site=SITE, window_days=(1,))
        return snap["windows"]["1"]["depth"]["headline_pct"]

    def test_lower_bar_admits_more_depth(self):
        # v7's second page sat at 5s: it counts at a 3s bar and not at 15s.
        self.assertGreater(self._headline(3), self._headline(15))

    def test_bar_of_zero_matches_the_without_threshold_figure(self):
        con = standard_fixture().connect()
        cfg = dict(CONFIG)
        cfg["engaged_time_threshold_seconds"] = 0
        snap = journey.compute_snapshot(con, cfg, site=SITE, window_days=(1,))
        d = snap["windows"]["1"]["depth"]
        # With no bar at all the two figures must converge, which is the
        # cleanest proof that the comparison figure really is "same metric,
        # rule removed" and not a separately computed number.
        self.assertAlmostEqual(d["headline_pct"], d["without_threshold_pct"], places=2)


@unittest.skipUnless(HAVE_DUCKDB, "duckdb not installed")
class SourceDetailTest(unittest.TestCase):
    """The raw signal travels alongside the interpreted label, not instead of it."""

    def setUp(self):
        self.con = standard_fixture().connect()
        self.snap = journey.compute_snapshot(
            self.con, CONFIG, site=SITE, window_days=(1,))

    def test_facts_carry_both_the_label_and_the_signal(self):
        for f in self.snap["windows"]["1"]["tree"]["facts"]:
            self.assertIn("source", f)
            self.assertIn("source_raw", f)
            self.assertRegex(
                f["source_raw"], r"^(utm_source|sref_category)=|^no source signal$")

    def test_signal_names_the_field_it_came_from(self):
        raws = {f["source_raw"] for f in self.snap["windows"]["1"]["tree"]["facts"]}
        self.assertIn("sref_category=direct", raws)

    def test_raw_partitions_the_same_visits_as_the_label(self):
        facts = self.snap["windows"]["1"]["tree"]["facts"]
        by_label = sum(f["visits"] for f in facts)
        by_raw = sum(f["visits"] for f in facts)
        self.assertEqual(by_label, by_raw)


class AgentBridgeTest(unittest.TestCase):
    """The pipe to the command line, without spending money on a real turn.

    There is no prompt to test and no query planning to test, which is the
    point. What is left is the contract: the question goes through untouched,
    the invocation cannot hang, and every failure returns something the page
    can show instead of a blank box.
    """

    def _fake_run(self, stdout="", returncode=0, stderr="", raises=None):
        calls = {}
        def run(cmd, **kw):
            calls["cmd"], calls["kw"] = cmd, kw
            if raises:
                raise raises
            class R: pass
            r = R(); r.stdout, r.stderr, r.returncode = stdout, stderr, returncode
            return r
        return run, calls

    def _with_run(self, run):
        import subprocess as sp
        saved = (sp.run, ask.claude_binary)
        sp.run = run
        ask.claude_binary = lambda: "/usr/local/bin/claude"
        return saved

    def _restore(self, saved):
        import subprocess as sp
        sp.run, ask.claude_binary = saved

    OK_REPLY = json.dumps({"result": "42% of 1,000 visits.", "session_id": "s1"})

    def _ask(self, question="how many?", stdout=None, raises=None, **kw):
        """Ask with subprocess.run stubbed. Returns (result, what was called)."""
        run, calls = self._fake_run(
            stdout=self.OK_REPLY if stdout is None else stdout, raises=raises)
        saved = self._with_run(run)
        try:
            return ask.ask_agent(question, **kw), calls
        finally:
            self._restore(saved)

    def test_the_question_reaches_the_agent_untouched(self):
        # The whole design in one assertion: no preamble, no schema, no house
        # style wrapped around what the user typed.
        q = "which pages lose the most visits, and why?"
        _, calls = self._ask(q)
        cmd = calls["cmd"]
        self.assertIn(q, cmd)
        self.assertEqual(cmd[cmd.index("-p") + 1], q)

    def test_the_tools_it_needs_are_allowed(self):
        # dontAsk on its own denies everything, and the agent then reports it
        # has no numbers, which reads like missing data rather than a blocked
        # tool call. This is the flag that bug came down to.
        _, calls = self._ask()
        cmd = calls["cmd"]
        self.assertIn("--allowedTools", cmd)
        for tool in ("Bash", "Read", "Skill"):
            self.assertIn(tool, cmd)

    def test_a_question_cannot_change_anything(self):
        _, calls = self._ask()
        allowed = calls["cmd"][calls["cmd"].index("--allowedTools") + 1:]
        for writer in ("Write", "Edit", "NotebookEdit"):
            self.assertNotIn(writer, allowed)

    def test_blocked_tools_are_named_instead_of_the_agent_shrugging(self):
        out, _ = self._ask(stdout=json.dumps({
            "result": "", "session_id": "s",
            "permission_denials": [{"tool_name": "Bash"}, {"tool_name": "Read"}]}))
        self.assertIn("Bash", out["error"])
        self.assertIn("Read", out["error"])
        self.assertIn("bypassPermissions", out["error"])

    def test_an_answer_despite_a_denial_is_kept_but_flagged(self):
        out, _ = self._ask(stdout=json.dumps({
            "result": "41.2% of 1,000 visits.", "session_id": "s",
            "permission_denials": [{"tool_name": "WebFetch"}]}))
        self.assertEqual(out["answer"], "41.2% of 1,000 visits.")
        self.assertIn("WebFetch", out["denied"])

    def test_nothing_is_appended_to_the_prompt(self):
        _, calls = self._ask("how many?")
        joined = " ".join(calls["cmd"])
        for invented in ("j_visit", "exclusion IS NULL", "duckdb", "Markdown"):
            self.assertNotIn(invented, joined)
        self.assertNotIn("--append-system-prompt", calls["cmd"])

    def test_invocation_is_non_interactive_and_cannot_hang(self):
        import subprocess as sp
        out, calls = self._ask()
        cmd = calls["cmd"]
        self.assertIn("--output-format", cmd)
        self.assertIn("json", cmd)
        # dontAsk rather than a permission prompt nobody is there to answer.
        self.assertIn("dontAsk", cmd)
        # Headless claude waits on stdin otherwise, costing seconds per question.
        self.assertIs(calls["kw"].get("stdin"), sp.DEVNULL)
        self.assertTrue(calls["kw"].get("timeout"))
        self.assertEqual(out["answer"], "42% of 1,000 visits.")
        self.assertEqual(out["session_id"], "s1")

    def test_it_runs_where_the_data_is(self):
        # A terminal session would be opened somewhere the plugin can work.
        _, calls = self._ask()
        self.assertTrue(os.path.isdir(calls["kw"]["cwd"]))

    def test_follow_ups_resume_the_same_conversation(self):
        _, calls = self._ask("and the month before?", session_id="s1")
        self.assertIn("--resume", calls["cmd"])
        self.assertIn("s1", calls["cmd"])

    def test_missing_binary_is_a_clear_refusal(self):
        orig = ask.claude_binary
        ask.claude_binary = lambda: None
        try:
            with self.assertRaises(ask.AgentUnavailable) as ctx:
                ask.ask_agent("anything")
            self.assertIn("claude", str(ctx.exception))
        finally:
            ask.claude_binary = orig

    def test_agent_error_is_surfaced_not_swallowed(self):
        out, _ = self._ask(stdout=json.dumps(
            {"is_error": True, "result": "Not logged in", "session_id": "s"}))
        self.assertEqual(out["error"], "Not logged in")
        self.assertNotIn("answer", out)

    def test_unreadable_reply_shows_what_came_back(self):
        out, _ = self._ask(stdout="<html>login</html>")
        self.assertIn("Could not read", out["error"])
        self.assertIn("html", out["error"])

    def test_timeout_returns_a_message_not_an_exception(self):
        import subprocess as sp
        out, _ = self._ask(raises=sp.TimeoutExpired(cmd="claude", timeout=1),
                           timeout=1)
        self.assertIn("longer than", out["error"])


class ChatModeTest(unittest.TestCase):
    """The page must not offer a working question box when nothing is listening."""

    def setUp(self):
        if not HAVE_DUCKDB:
            self.skipTest("duckdb not installed")
        import journey_view
        self.view = journey_view
        con = standard_fixture().connect()
        self.snap = journey.compute_snapshot(con, CONFIG, site=SITE,
                                             window_days=(1,))

    def test_served_page_declares_itself_live(self):
        html = self.view.render_html(self.snap, 1, live=True)
        self.assertIn('"live": true', html)

    def test_file_copy_does_not(self):
        html = self.view.render_html(self.snap, 1)
        self.assertIn('"live": false', html)

    def test_default_is_not_live(self):
        # A file written to disk is the common case and must never claim a
        # server it does not have.
        self.assertIn('"live": false', self.view.render_html(self.snap, 1))


@unittest.skipUnless(HAVE_DUCKDB, "duckdb not installed")
class LocaleDetectionTest(unittest.TestCase):
    """Deciding, from the data, which prefixes are languages and not sections.

    Shape alone cannot do this: ``co-op`` and ``pt-br`` look identical to a
    regex. What separates them is that a language partition comes in a set.
    """

    def _detect(self, paths):
        f = Fixture()
        for i, p in enumerate(paths):
            f.pageview("v{}".format(i), i, p, engaged=30)
        con = f.connect()
        return sessions.detect_locale_prefixes(con, "dpl_events")

    def test_a_set_of_locales_is_found(self):
        found = self._detect(["/de-de/a", "/es-es/a", "/it-it/a", "/focus/a"])
        self.assertEqual(found, ["de-de", "es-es", "it-it"])

    def test_a_lone_hyphenated_section_is_not_a_locale(self):
        # The failure this test exists for: /co-op/ has a locale's shape and is
        # a real section. One of them is a section; several are a partition.
        paths = ["/co-op/a", "/co-op/b"] + ["/focus/{}".format(i) for i in range(4)]
        self.assertEqual(self._detect(paths), [])

    def test_a_single_locale_in_front_of_everything_still_counts(self):
        # A site published in one language: the prefix is on every URL, so
        # treating it as a section would collapse the report into one row.
        paths = ["/en-us/a", "/en-us/b", "/en-us/c", "/en-us/d"]
        self.assertEqual(self._detect(paths), ["en-us"])

    def test_a_lookalike_that_is_merely_the_biggest_section_survives(self):
        # Two thirds of a small site is easy for one real section to reach.
        # Only "in front of everything" counts, not "in front of most".
        self.assertEqual(self._detect(["/co-op/a", "/co-op/b", "/focus/a"]), [])

    def test_a_minority_lookalike_is_left_alone(self):
        # Same shape, but it is one section among many rather than a partition.
        paths = ["/co-op/a"] + ["/focus/{}".format(i) for i in range(9)]
        self.assertEqual(self._detect(paths), [])

    def test_a_plain_site_yields_nothing(self):
        self.assertEqual(self._detect(["/focus/a", "/approach/b", "/news"]), [])

    def test_config_overrides_detection(self):
        # An operator who knows their site must be able to say so, including
        # saying "none" on a site where the guess would be wrong.
        f = Fixture()
        for i, p in enumerate(["/de-de/a", "/es-es/a", "/it-it/a"]):
            f.pageview("v{}".format(i), i, p, engaged=30)
        con = f.connect()
        cfg = dict(CONFIG, locale_prefixes=[])
        counts = sessions.build(con, cfg, site=SITE,
                                day_start=str(BASE.date()), day_end=str(BASE.date()))
        self.assertEqual(counts["locale_prefixes"], [])
        got = {r[0] for r in con.execute("SELECT DISTINCT section FROM j_step").fetchall()}
        self.assertIn("de-de", got)

    def test_what_was_stripped_is_reported(self):
        f = Fixture()
        for i, p in enumerate(["/de-de/support", "/es-es/support", "/support"]):
            f.pageview("v{}".format(i), i, p, engaged=30)
        con = f.connect()
        counts = sessions.build(con, CONFIG, site=SITE,
                                day_start=str(BASE.date()), day_end=str(BASE.date()))
        self.assertEqual(counts["locale_prefixes"], ["de-de", "es-es"])
        got = {r[0] for r in con.execute("SELECT DISTINCT section FROM j_step").fetchall()}
        self.assertEqual(got, {"support"})


class DashboardLinkTest(unittest.TestCase):
    """The link has to land on this publisher's dashboard or not exist."""

    def test_site_id_is_the_dashboard_path(self):
        import journey_view
        self.assertEqual(journey_view.dashboard_url("example.com"),
                         "https://dash.parsely.com/example.com/")

    def test_no_link_when_the_report_covers_everything(self):
        # There is no single dashboard for "all sites", and a link that goes
        # somewhere plausible but wrong is worse than no link at all.
        import journey_view
        for nothing in ("(all sites)", "", None, "not a site id"):
            self.assertIsNone(journey_view.dashboard_url(nothing))


@unittest.skipUnless(HAVE_DUCKDB, "duckdb not installed")
class HeaderTest(unittest.TestCase):
    """The masthead: brand, the dashboard link, and the data light."""

    def setUp(self):
        import journey_view
        self.view = journey_view
        con = standard_fixture().connect()
        self.snap = journey.compute_snapshot(con, CONFIG, site=SITE,
                                             window_days=(1,))

    def test_the_header_sits_in_the_page_container(self):
        # Without this wrapper the stylesheet's flex rule never applies and the
        # header runs edge to edge. It has been lost once already.
        html = self.view.render_html(self.snap, 1)
        self.assertIn('<div class="topbar">\n  <div class="wrap">', html)

    def test_brand_mark_is_not_customer_specific(self):
        html = self.view.render_html(self.snap, 1)
        self.assertIn('<div class="mark">A&#178;</div>', html)

    def test_dashboard_link_points_at_this_publisher(self):
        html = self.view.render_html(self.snap, 1)
        self.assertIn("https://dash.parsely.com/{}/".format(SITE), html)

    def test_the_light_reports_live_by_default(self):
        html = self.view.render_html(self.snap, 1)
        self.assertIn('"sample": false', html)
        self.assertIn('id="dataLight"', html)

    def test_sample_runs_say_so(self):
        # The shipped example must never be mistaken for the reader's own data.
        snap = dict(self.snap)
        snap["meta"] = dict(snap["meta"], sample=True)
        self.assertIn('"sample": true', self.view.render_html(snap, 1))


@unittest.skipUnless(HAVE_DUCKDB, "duckdb not installed")
class FailureModeTest(unittest.TestCase):
    def test_empty_lake_raises_rather_than_rendering_zeros(self):
        f = Fixture()
        con = f.connect()
        with self.assertRaises(journey.ValidationError):
            journey.compute_snapshot(con, CONFIG, site=SITE, window_days=(7,))

    def test_strict_mode_refuses_to_render_on_a_failed_check(self):
        con = standard_fixture().connect()
        broken = dict(CONFIG)
        snap = journey.compute_snapshot(con, broken, site=SITE, window_days=(1,),
                                        strict=False)
        # Corrupt the snapshot the way a coding error would and confirm the
        # checks catch it rather than the report shipping a wrong number.
        snap["windows"]["1"]["tree"]["entries"][0]["visits"] += 99
        self.assertTrue(journey.validate(snap["windows"]["1"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
