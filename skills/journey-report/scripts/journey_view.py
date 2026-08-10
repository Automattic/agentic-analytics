#!/usr/bin/env python3
"""HTML view for the Journey Report.

Renders the snapshot produced by ``journey.py`` into a single self-contained
page. The stylesheet, DOM shape, section order and wording follow
the report's visual design: strict typographic roles, exit rendered in red at
every level, and numbers always in a monospace face.

Two things worth knowing about how it is built:

* All four time windows are computed in the engine and embedded whole, so the
  window selector recomputes every section without another pass over the data.
* The three route-tree filters recompute the tree client-side by rolling up the
  fact table the engine emits. Rolling up from facts is what makes the "child
  branch volumes sum to the parent branch volume" invariant true by
  construction rather than by assertion.

No network calls, no build step, no JS dependencies. Google Fonts is the one
external reference and the page degrades to system fonts without it.
"""
from __future__ import annotations

import html
import json
import os
from typing import Any, Dict

_HERE = os.path.dirname(os.path.abspath(__file__))
_CSS_PATH = os.path.normpath(os.path.join(_HERE, os.pardir, "assets", "journey.css"))

_FONTS = (
    '<link rel="preconnect" href="https://fonts.googleapis.com">\n'
    '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>\n'
    '<link href="https://fonts.googleapis.com/css2?family=Archivo:wght@500;600;700;800'
    '&family=Inter:wght@400;500;600&family=IBM+Plex+Mono:wght@400;500;600&display=swap"'
    ' rel="stylesheet">'
)


def _esc(v: Any) -> str:
    return html.escape("" if v is None else str(v), quote=True)


def _load_css() -> str:
    with open(_CSS_PATH, "r", encoding="utf-8") as fh:
        return fh.read()


def dashboard_url(site: str):
    """The Parse.ly dashboard for this publisher, or None if we cannot be sure.

    The site id in the lake is the Parse.ly apikey, which is the same string
    that forms the dashboard path (``dash.parsely.com/example.com/``). When the
    report covers every site there is no single dashboard to open, and a link
    that goes somewhere plausible but wrong is worse than no link.
    """
    s = (site or "").strip()
    if not s or " " in s or "." not in s or s.startswith("("):
        return None
    return "https://dash.parsely.com/{}/".format(s)


def _dash_link_html(site: str) -> str:
    url = dashboard_url(site)
    if not url:
        return ""
    return ('          <a class="dashlink" href="{}" target="_blank" '
            'rel="noopener">Open Parse.ly dashboard &#8599;</a>'.format(_esc(url)))


def render_html(snap: Dict[str, Any], default_window: int = 60,
                live: bool = False) -> str:
    """Render the page. ``live`` means serve.py is behind it, so the question
    box can reach the data; without it the box explains that it cannot."""
    meta = snap["meta"]
    cfg = meta["config"]
    windows = snap["windows"]
    order = sorted(windows, key=lambda k: int(k))
    start = str(default_window) if str(default_window) in windows else order[-1]

    payload = {
        "windows": windows,
        "order": order,
        "start": start,
        "site": meta["site"],
        "generated": meta["generated"],
        "notes": meta.get("notes", []),
        "cfg": {
            "threshold": cfg.get("engaged_time_threshold_seconds", 15),
            "gap": cfg.get("session_gap_minutes", 30),
            "min_branch": cfg.get("min_visits_branch", 200),
            "home_section": "(home)",
            "other_section": "(other sections)",
        },
        "available": {
            "from": meta.get("data_available_from"),
            "to": meta.get("data_available_to"),
            "days": meta.get("available_days"),
        },
        "problems": snap.get("validation", {}).get("problems", []),
        "live": bool(live),
        # Whether these numbers came from the customer's lake or from the
        # synthetic fixture used for the shipped example.
        "sample": bool(meta.get("sample")),
    }

    buttons = "\n".join(
        '      <button data-w="{w}"{on}>{w}d</button>'.format(
            w=w, on=' class="on"' if w == start else "")
        for w in order
    )
    # Placeholder substitution rather than str.format: the stylesheet is full
    # of braces and format() would choke on every one of them.
    out = _PAGE
    for token, value in (
        ("__TITLE__", _esc("Journey Report · {}".format(meta["site"]))),
        ("__FONTS__", _FONTS),
        ("__CSS__", _load_css()),
        ("__SITE__", _esc(meta["site"])),
        ("__DASHLINK__", _dash_link_html(meta["site"])),
        ("__WINDOW_BUTTONS__", buttons),
        ("__DATA__", json.dumps(payload, default=str)),
        ("__SCRIPT__", _SCRIPT),
    ):
        out = out.replace(token, value)
    return out


# --------------------------------------------------------------------------
# page skeleton.
# --------------------------------------------------------------------------

_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>__TITLE__</title>
__FONTS__
<style>
__CSS__
</style>
</head>
<body>

<div class="topbar">
  <div class="wrap">
    <div class="brand">
      <div class="mark">A&#178;</div>
      <div class="bcol">
        <div class="t">Journey Report</div>
        <div class="s">Parse.ly Agentic Analytics &middot; __SITE__</div>
        <div class="hactions">
          <button class="savebtn" id="savePdf" title="Save or share as PDF">&#10515; Save as PDF</button>
__DASHLINK__
        </div>
        <div class="light" id="dataLight"><span class="dot"></span><span class="ltxt"></span></div>
      </div>
    </div>
    <div class="rightbar">
      <div class="seg" id="winSeg">
__WINDOW_BUTTONS__
      </div>
      <div class="topmeta" id="winMeta"></div>
    </div>
  </div>
</div>

<div class="wrap">

  <div class="eyebrow">Engagement depth &middot; how far into the story they get</div>
  <div class="dgrid">
    <div class="hero">
      <div class="cap">Did more than arrive</div>
      <div class="big" id="hBig">&mdash;</div>
      <div class="sub" id="hSub"></div>
      <div class="contrast" id="hContrast"></div>
    </div>
    <div class="distcard">
      <div class="hd">Engagement depth across your visitor base</div>
      <div class="hs">Every new page, download, or video play a visitor engages with adds
        one point. Returning to a page they already saw adds nothing.</div>
      <div id="distRows"></div>
      <div class="hs">Bars below the line are scaled to each other so the tail stays
        readable. The shape of this curve, not its average, is what moves when the site
        works harder.</div>
    </div>
  </div>

  <details class="methodbox">
    <summary>&#9656; How engagement depth is counted<span class="smeta">engaged time, actions, and what does not count</span></summary>
    <div class="method">
      <div class="mcell">
        <div class="ic g">&#9201;</div>
        <div class="k">Engaged time, not page loads</div>
        <div class="p">Parse.ly measures attention continuously through <b>heartbeats</b>,
          so we know how long someone was actually present on a page, not just that it
          opened. A page counts toward depth only past <b id="mThresh"></b> of engaged
          time. This is what separates this number from an ordinary pages-per-session
          figure.</div>
      </div>
      <div class="mcell">
        <div class="ic e">+1</div>
        <div class="k">Actions, not only pages</div>
        <div class="p">A new page, a report download, and a video play each add one point.
          Downloads count here rather than sitting in a separate conversion figure,
          because they are one more piece of the story consumed.</div>
      </div>
      <div class="mcell">
        <div class="ic i">&#8634;</div>
        <div class="k">New only, no double counting</div>
        <div class="p">Returning to a page already seen adds no point. Depth measures how
          much of the site someone got through, so navigating back and forth between two
          pages cannot inflate it.</div>
      </div>
    </div>
  </details>

  <div class="chatbar">
    <span style="color:var(--muted-2);font-size:17px">&#128172;</span>
    <input id="chatInput" placeholder="Ask about this data..." autocomplete="off">
    <button class="send" id="chatSend" title="Ask">&#8593;</button>
  </div>
  <div class="chips" id="chatChips"></div>
  <div id="chatAnswer" class="answer" hidden></div>

  <div class="eyebrow big">Route tree &middot; where they go, and where you lose them</div>
  <div class="filters">
    <div class="f-entry"><div class="fl">Entry point</div><select class="dd" id="fEntry"></select></div>
    <div class="f-narrow"><div class="fl">Campaign</div><select class="dd" id="fCamp"></select></div>
    <div class="f-narrow"><div class="fl">Entry source</div><select class="dd" id="fSrc"></select></div>
    <span id="fReset" class="reset">reset</span>
  </div>
  <div class="block">
    <div class="bhead">
      <div class="ttl"><span style="color:var(--ember)">&#8674;</span>
        <span id="treeTitle"></span></div>
      <div class="hint" id="treeHint"></div>
      <div class="printfilters" id="printFilters"></div>
    </div>
    <div class="sankeywrap">
      <div id="sankeyBox"></div>
      <div class="skcap">Ribbon thickness is visits, on one scale across the whole
        diagram. Flows below three pixels are drawn at three pixels so they stay
        visible, so read the volumes rather than eyeballing the thin ones. Exit
        sits at the foot of each column.</div>
    </div>
    <div class="colhead">
      <div>Destination</div><div>Share of branch</div>
      <div style="text-align:right">%</div><div style="text-align:right">Visits</div>
    </div>
    <div class="steps" id="treeSteps"></div>
  </div>
  <div class="note" id="treeNote"></div>

  <div class="eyebrow ind">What page loses them</div>
  <div class="block">
    <div class="bhead">
      <div class="ttl"><span style="color:var(--indigo)">&#9635;</span> Loss map</div>
      <div class="hint" id="lossHint"></div>
    </div>
    <table class="lt">
      <thead><tr>
        <th>Page</th><th style="text-align:right">Visits</th>
        <th style="text-align:right">Loss rate</th>
        <th>Most common next step, when they do continue</th>
      </tr></thead>
      <tbody id="lossBody"></tbody>
    </table>
  </div>

  <div class="eyebrow">Sections, ranked by the activity around them</div>
  <div class="block">
    <div class="bhead">
      <div class="ttl"><span style="color:var(--ember)">&#9638;</span> Section scoreboard</div>
      <div class="hint">total engaged actions in each section in this window<br>
        and how deep the visits that touched it went</div>
    </div>
    <div class="phead pgrid">
      <div></div><div>Section</div>
      <div style="text-align:right">Engaged actions</div>
      <div style="text-align:right">Avg depth</div>
      <div style="text-align:right">Continued on</div>
    </div>
    <div id="progTop"></div>
    <details class="morebox" id="progMore">
      <summary>&#9656; <span id="progMoreLabel"></span><span class="smeta" id="progMoreMeta"></span></summary>
      <div id="progRest"></div>
    </details>
  </div>
  <div class="note" id="progNote"></div>

  <div class="eyebrow ind">What made up the depth this window</div>
  <div class="tiles" id="tilesBox"></div>
  <div class="note" id="qualityNote"></div>

  <div class="foot">
    <div>Journey Report &middot; <span id="footSite"></span> &middot; generated <span id="footGen"></span></div>
    <div id="footCov"></div>
  </div>
</div>

<script id="journeyData" type="application/json">__DATA__</script>
<script>
__SCRIPT__
</script>
</body>
</html>
"""


# --------------------------------------------------------------------------
# client
# --------------------------------------------------------------------------

_SCRIPT = r"""
(function(){
  var D = JSON.parse(document.getElementById('journeyData').textContent);
  var CUR = D.start;
  var EXIT = 'Left the site here';

  // Sections come from the URL, so there is no fixed set of them and no fixed
  // palette either. Colour is a stable hash of the section name: the same
  // section keeps the same colour across windows and filters, and a site
  // nobody has configured still gets a legible diagram.
  var PALETTE = ['#E8792B','#2C5E96','#2FA36B','#5A4FCF','#B4762A','#0E7C86',
                 '#9E4B7E','#5D6B77'];
  function sectionColor(sec){
    if (sec === null || sec === undefined) return '#C4472F';       // exit
    if (sec === D.cfg.home_section)  return 'var(--ink)';
    if (sec === D.cfg.other_section) return 'var(--muted-2)';
    var h = 0;
    for (var i = 0; i < sec.length; i++){ h = (h * 31 + sec.charCodeAt(i)) >>> 0; }
    return PALETTE[h % PALETTE.length];
  }

  function fmt(n){ return Math.round(n).toLocaleString(); }
  // Option labels are clipped so the native dropdown stays a sane width. The
  // seller-story slugs on this site run past 70 characters on their own.
  function clip(s, n){
    s = String(s === null || s === undefined ? '' : s);
    return s.length > n ? s.slice(0, n - 1).replace(/[\s\-\/]+$/, '') + '…' : s;
  }
  function esc(s){
    return String(s === null || s === undefined ? '' : s)
      .replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
  }
  function w(){ return D.windows[CUR]; }
  // Written as the path segment it is. Not prettified: the reader can match it
  // against the address bar, and inventing display names is the first step
  // back to a per-customer glossary.
  function label(sec){
    if (sec === null || sec === undefined) return EXIT;
    if (sec === D.cfg.home_section || sec === D.cfg.other_section) return sec;
    return '/' + sec;
  }

  // ---- filters -----------------------------------------------------------
  var fEntry = document.getElementById('fEntry');
  var fCamp  = document.getElementById('fCamp');
  var fSrc   = document.getElementById('fSrc');

  function opts(sel, list, keep, allLabel, fallback){
    var prev = keep ? sel.value : null;
    var h = allLabel ? '<option value="all">' + esc(allLabel) + '</option>' : '';
    for (var i = 0; i < list.length; i++){
      h += '<option value="' + esc(list[i][0]) + '">' + esc(list[i][1]) + '</option>';
    }
    sel.innerHTML = h;
    // Keep the user's choice across a window change when it still exists; the
    // set of entry pages and campaigns is not identical in every window.
    var want = prev || fallback;
    if (want){
      for (var j = 0; j < sel.options.length; j++){
        if (sel.options[j].value === want){ sel.value = want; return; }
      }
    }
  }

  function syncFilters(keep){
    var tw = w().tree;
    // The engine resolves which entry to open on; see _default_entry there for
    // why it is not simply the highest-volume page.
    //
    // The path is appended to every option, not just shown as a name: these
    // are URLs, and a CMS title alone left the homepage indistinguishable from
    // an article. If the reader has to guess which page they are looking at,
    // the whole section is untrustworthy.
    opts(fEntry, tw.entries.map(function(e){
      var nm = clip(e.name || e.path, 44);
      var pt = clip(e.path, 38);
      return [e.path, e.path && e.path !== (e.name || e.path) ? nm + '  ·  ' + pt : nm];
    }), keep, null, tw.default_entry);

    var camps = {}, interp = {}, raw = {};
    tw.facts.forEach(function(f){
      camps[f.campaign]      = (camps[f.campaign]      || 0) + f.visits;
      interp[f.source]       = (interp[f.source]       || 0) + f.visits;
      raw[f.source_raw]      = (raw[f.source_raw]      || 0) + f.visits;
    });
    function byVol(o){ return Object.keys(o).sort(function(a,b){ return o[b] - o[a]; }); }

    opts(fCamp, byVol(camps).map(function(k){ return [k, k]; }), keep, 'All campaigns');

    // Two groups, because the two answer different questions. The interpreted
    // label is what makes the report correct: paid traffic that arrives from
    // inside the Meta apps has its referrer stripped, so classifying on the
    // referrer alone would file tens of thousands of paid visits as direct.
    // But a label hides what it was built from, and it cannot isolate one
    // platform inside a rule that covers several. So both are offered, with
    // the raw options showing the field and value verbatim.
    var prev = keep ? fSrc.value : null;
    var h = '<option value="all">All sources</option>';
    h += '<optgroup label="Interpreted">';
    byVol(interp).forEach(function(k){
      h += '<option value="i:' + esc(k) + '">' + esc(k) + ' — ' + fmt(interp[k]) + '</option>';
    });
    h += '</optgroup><optgroup label="Raw signal">';
    byVol(raw).forEach(function(k){
      h += '<option value="r:' + esc(k) + '">' + esc(k) + ' — ' + fmt(raw[k]) + '</option>';
    });
    h += '</optgroup>';
    fSrc.innerHTML = h;
    if (prev){
      for (var i = 0; i < fSrc.options.length; i++){
        if (fSrc.options[i].value === prev){ fSrc.value = prev; break; }
      }
    }
  }

  function srcMatches(f){
    var v = fSrc.value;
    if (v === 'all') return true;
    if (v.slice(0, 2) === 'i:') return f.source === v.slice(2);
    if (v.slice(0, 2) === 'r:') return f.source_raw === v.slice(2);
    return true;
  }

  function srcLabel(){
    var v = fSrc.value;
    if (v === 'all') return 'all sources';
    return v.slice(2);
  }

  // ---- tree rollup -------------------------------------------------------
  // Every level is a sum over the same fact rows, so a child level can never
  // fail to add up to its parent.
  function rollup(){
    var tw = w().tree;
    var entry = fEntry.value, camp = fCamp.value;
    var rows = tw.facts.filter(function(f){
      return f.entry === entry
          && (camp === 'all' || f.campaign === camp)
          && srcMatches(f);
    });
    var total = rows.reduce(function(a,f){ return a + f.visits; }, 0);

    function group(list, key){
      var m = {}, order = [];
      list.forEach(function(f){
        var k = f[key] === null || f[key] === undefined ? '\u0000exit' : f[key];
        if (!(k in m)){ m[k] = {cls: f[key], visits: 0, rows: []}; order.push(k); }
        m[k].visits += f.visits;
        m[k].rows.push(f);
      });
      return order.map(function(k){ return m[k]; }).sort(function(a,b){
        if ((a.cls === null) !== (b.cls === null)) return a.cls === null ? -1 : 1;
        return b.visits - a.visits;
      });
    }

    var lvl1 = group(rows, 's1');
    lvl1.forEach(function(b1){
      if (b1.cls === null){ b1.children = []; return; }
      b1.children = group(b1.rows, 's2');
      b1.children.forEach(function(b2){
        b2.children = (b2.cls === null) ? [] : group(b2.rows, 's3');
      });
    });
    var eo = tw.entries.filter(function(e){ return e.path === entry; })[0] || {};
    return {entry: entry, entryName: eo.name || entry, total: total, branches: lvl1};
  }

  function rowHTML(lvl, b, parentTotal, expanded){
    var isExit = b.cls === null;
    var pct = parentTotal ? (100 * b.visits / parentTotal) : 0;
    var col = sectionColor(b.cls);
    var badge = isExit ? '<span class="cls exit">EXIT</span>' : '';
    var sub = (lvl === 1 && isExit) ? '<small>saw nothing else</small>' : '';
    var nm = isExit
      ? '<span class="nm" style="color:var(--red)">' + EXIT + sub + '</span>'
      : '<span class="nm">' + esc(label(b.cls)) + sub + '</span>';
    // .bar is the track and its inner <i> is the fill. The stylesheet only
    // styles it that way, so the nesting is not optional.
    var bar = isExit
      ? '<div class="bar drop"><i style="width:' + pct.toFixed(0) + '%"></i></div>'
      : '<div class="bar"><i style="width:' + pct.toFixed(0) + '%;background:'
        + col + '"></i></div>';

    // Volume guard: below the floor a percentage would read as solid when it
    // is describing a handful of people, so the share is withheld and the
    // volume speaks for itself.
    var thin = !isExit && b.visits < D.cfg.min_branch;
    var pctCell = thin
      ? '<span class="muted" title="below the ' + D.cfg.min_branch
        + ' visit floor, too small to read as a rate">–</span>'
      : pct.toFixed(1) + '%';

    var mark = String(lvl) + (expanded ? ' ▾' : ' ▸');
    // Four grid cells: dest, bar, pct, volume. The level mark lives inside
    // .dest, matching .dest .lvlmark in the stylesheet.
    return '<div class="dest"><span class="lvlmark">' + mark + '</span>'
         + nm + badge + '</div>'
         + bar
         + '<div class="pctcell">' + pctCell + '</div>'
         + '<div class="volcell">' + fmt(b.visits) + '</div>';
  }

  // ---- sankey -------------------------------------------------------------
  // Same rollup as the table, drawn as flow. The table gives the numbers; this
  // gives the shape, which is the thing a stakeholder reads first. Hand-rolled
  // SVG because the page carries no JS dependencies and should not start now.
  var SK = {W: 1040, H: 400, NW: 13, PAD: 26, GAP: 7, MINH: 3};

  function sankeyModel(t){
    var cols = [], links = [];

    cols.push([{key: 'entry', label: t.entryName, visits: t.total, cls: 'entry'}]);

    function nodeKey(cls){ return cls === null ? 'exit' : cls; }

    // level 1
    var c1 = t.branches.map(function(b){
      return {key: nodeKey(b.cls), cls: b.cls, visits: b.visits,
              label: b.cls === null ? EXIT : label(b.cls)};
    });
    cols.push(c1);
    t.branches.forEach(function(b){
      links.push({col: 0, from: 'entry', to: nodeKey(b.cls), visits: b.visits, cls: b.cls});
    });

    // levels 2 and 3: nodes are per content class, aggregated across parents,
    // which is what makes this a sankey rather than a redrawn tree.
    function nextLevel(parents, childKey){
      var agg = {}, ord = [], lk = [];
      parents.forEach(function(p){
        (p.children || []).forEach(function(c){
          var k = nodeKey(c.cls);
          if (!(k in agg)){
            agg[k] = {key: k, cls: c.cls, visits: 0,
                      label: c.cls === null ? EXIT : label(c.cls)};
            ord.push(k);
          }
          agg[k].visits += c.visits;
          lk.push({from: nodeKey(p.cls), to: k, visits: c.visits, cls: c.cls});
        });
      });
      return {nodes: ord.map(function(k){ return agg[k]; }), links: lk,
              children: parents.reduce(function(a, p){
                return a.concat(p.children || []); }, [])};
    }

    var real1 = t.branches.filter(function(b){ return b.cls !== null; });
    var lv2 = nextLevel(real1, 's2');
    if (lv2.nodes.length){
      cols.push(lv2.nodes);
      lv2.links.forEach(function(l){ l.col = 1; links.push(l); });
      var real2 = lv2.children.filter(function(b){ return b.cls !== null; });
      var lv3 = nextLevel(real2, 's3');
      if (lv3.nodes.length){
        cols.push(lv3.nodes);
        lv3.links.forEach(function(l){ l.col = 2; links.push(l); });
      }
    }

    // Exit sinks last in each column: the eye reads loss as falling out of the
    // flow, and it keeps the continuing trunk on a straight line across.
    cols.forEach(function(c){
      c.sort(function(a, b){
        if ((a.key === 'exit') !== (b.key === 'exit')) return a.key === 'exit' ? 1 : -1;
        return b.visits - a.visits;
      });
    });
    return {cols: cols, links: links};
  }

  function renderSankey(t){
    var box = document.getElementById('sankeyBox');
    var cap = document.querySelector('.skcap');

    // Volume guard on the whole diagram, not only on individual branches.
    // Narrow filter combinations collapse fast here — entry page plus one raw
    // utm_source can leave a couple of visits — and a flow diagram drawn from
    // three people looks exactly as authoritative as one drawn from thirty
    // thousand. Say the number instead.
    if (!t.total || t.total < D.cfg.min_branch){
      box.innerHTML = '<div class="sk-thin">'
        + (t.total ? '<b>' + fmt(t.total) + '</b> visit' + (t.total === 1 ? '' : 's')
                     + ' match these filters, below the ' + fmt(D.cfg.min_branch)
                     + ' needed to draw a flow worth reading. Widen the filters, '
                     + 'or read the volumes in the table below.'
                   : 'No visits match these filters.')
        + '</div>';
      if (cap) cap.style.display = 'none';
      return;
    }
    if (cap) cap.style.display = '';

    var m = sankeyModel(t);
    if (m.cols.length < 2){ box.innerHTML = ''; return; }

    var nCols = m.cols.length;
    var usable = SK.H - SK.PAD * 2;
    // One scale for the whole diagram, set by the entry total, so a ribbon's
    // thickness means the same thing in every column.
    var maxGaps = Math.max.apply(null, m.cols.map(function(c){ return c.length; })) - 1;
    var scale = (usable - maxGaps * SK.GAP) / t.total;
    var colX = function(i){
      return SK.PAD + i * ((SK.W - SK.PAD * 2 - SK.NW) / Math.max(1, nCols - 1));
    };

    var byKey = [];
    m.cols.forEach(function(c, ci){
      var y = SK.PAD;
      var map = {};
      c.forEach(function(n){
        n.h = Math.max(SK.MINH, n.visits * scale);
        n.y = y; n.x = colX(ci); n.col = ci;
        n.outY = n.y; n.inY = n.y;
        y += n.h + SK.GAP;
        map[n.key] = n;
      });
      byKey.push(map);
    });

    var colorOf = sectionColor;

    // Draw links before nodes so the node rects sit on top of the ribbons.
    var ribbons = '';
    m.links.sort(function(a, b){ return a.col - b.col || b.visits - a.visits; });
    m.links.forEach(function(l){
      var s = byKey[l.col][l.from], d2 = byKey[l.col + 1][l.to];
      if (!s || !d2) return;
      var th = Math.max(2, l.visits * scale);
      var x0 = s.x + SK.NW, x1 = d2.x;
      var y0 = s.outY, y1 = d2.inY;
      s.outY += th; d2.inY += th;
      var cx = (x0 + x1) / 2;
      var p = 'M' + x0 + ',' + y0
            + 'C' + cx + ',' + y0 + ' ' + cx + ',' + y1 + ' ' + x1 + ',' + y1
            + 'L' + x1 + ',' + (y1 + th)
            + 'C' + cx + ',' + (y1 + th) + ' ' + cx + ',' + (y0 + th) + ' '
            + x0 + ',' + (y0 + th) + 'Z';
      ribbons += '<path d="' + p + '" fill="' + colorOf(l.cls) + '" fill-opacity="'
        + (l.cls === null ? '0.30' : '0.34') + '"><title>'
        + esc(s.label || s.key) + ' → ' + esc(d2.label) + ': ' + fmt(l.visits)
        + ' visits</title></path>';
    });

    var rects = '';
    m.cols.forEach(function(c, ci){
      c.forEach(function(n){
        var col = ci === 0 ? '#101A24' : colorOf(n.cls);
        rects += '<rect x="' + n.x + '" y="' + n.y + '" width="' + SK.NW
          + '" height="' + n.h + '" rx="2" fill="' + col + '"><title>'
          + esc(n.label) + ': ' + fmt(n.visits) + ' visits</title></rect>';
        // Label outside the last column, inside otherwise, so nothing clips.
        var last = ci === nCols - 1;
        var tx = last ? n.x - 7 : n.x + SK.NW + 7;
        var anchor = last ? 'end' : 'start';
        var ty = n.y + Math.max(9, n.h / 2 + 3.5);
        var short = n.label.length > 34 ? n.label.slice(0, 32) + '…' : n.label;
        rects += '<text x="' + tx + '" y="' + ty + '" text-anchor="' + anchor
          + '" class="sk-lbl' + (n.key === 'exit' ? ' sk-exit' : '') + '">'
          + esc(short) + ' <tspan class="sk-num">' + fmt(n.visits) + '</tspan></text>';
      });
    });

    var heads = ['Entered', 'Step 1', 'Step 2', 'Step 3'].slice(0, nCols)
      .map(function(h, i){
        return '<text x="' + colX(i) + '" y="14" class="sk-head">' + h + '</text>';
      }).join('');

    box.innerHTML = '<svg viewBox="0 0 ' + SK.W + ' ' + SK.H
      + '" preserveAspectRatio="xMidYMid meet" class="sankey" role="img" '
      + 'aria-label="Route flow from ' + esc(t.entryName) + '">'
      + heads + ribbons + rects + '</svg>';
  }

  function renderTree(){
    var t = rollup();
    var steps = document.getElementById('treeSteps');
    var entryObj = w().tree.entries.filter(function(e){ return e.path === t.entry; })[0] || {};
    var h = '';

    var real = t.branches.filter(function(b){ return b.cls !== null; });
    var expandable = real.slice(0, 2).map(function(b){ return b.cls; });

    t.branches.forEach(function(b1){
      var exp1 = expandable.indexOf(b1.cls) >= 0 && b1.children.length > 1;
      h += '<div class="srow' + (b1.cls === null ? ' droprow' : '')
         + (exp1 ? ' expanded' : '') + '"><div class="smain">'
         + rowHTML(1, b1, t.total, exp1) + '</div>';
      if (exp1){
        h += '<div class="lvl2"><div class="l2note">Of the ' + fmt(b1.visits)
           + ' who reached ' + esc(label(b1.cls).toLowerCase()) + ', what happened next:</div>';
        var real2 = b1.children.filter(function(b){ return b.cls !== null; });
        var exp2cls = real2.length ? real2[0].cls : null;
        b1.children.forEach(function(b2){
          var exp2 = b2.cls !== null && b2.cls === exp2cls && b2.children.length > 1;
          h += '<div class="l2row">' + rowHTML(2, b2, b1.visits, exp2) + '</div>';
          if (exp2){
            h += '<div class="lvl3">';
            b2.children.forEach(function(b3){
              h += '<div class="l3row">' + rowHTML(3, b3, b2.visits, false) + '</div>';
            });
            h += '</div>';
          }
        });
        h += '</div>';
      }
      h += '</div>';
    });

    steps.innerHTML = h || '<div class="l2note">No visits match these filters.</div>';
    steps.classList.remove('flash'); void steps.offsetWidth; steps.classList.add('flash');

    renderSankey(t);

    var campTxt = fCamp.value === 'all' ? 'all campaigns' : fCamp.value;
    var srcTxt  = fSrc.value === 'all' ? '' : ' arriving via ' + srcLabel();
    document.getElementById('treeTitle').textContent =
      'From ' + (entryObj.name || t.entry) + ', one step at a time';
    document.getElementById('treeHint').innerHTML =
      '<b>' + fmt(t.total) + '</b> visits entered here from ' + esc(campTxt) + esc(srcTxt)
      + '<br>the two largest onward branches are expanded';
    document.getElementById('printFilters').innerHTML =
      'SHOWING entry <b>' + esc(entryObj.name || t.entry) + '</b> &middot; campaign <b>'
      + esc(campTxt) + '</b> &middot; source <b>' + esc(srcLabel())
      + '</b> &middot; window <b>last ' + CUR + ' days</b>';

    var exitB = t.branches.filter(function(b){ return b.cls === null; })[0];
    var big = t.branches.filter(function(b){ return b.cls !== null; })[0];
    var note = document.getElementById('treeNote');
    if (exitB && big && big.children.length){
      var childExit = big.children.filter(function(b){ return b.cls === null; })[0];
      note.innerHTML = '<b>Reading this:</b> of the ' + fmt(t.total)
        + ' visits that landed on ' + esc(entryObj.name || t.entry) + ' from ' + esc(campTxt)
        + ', ' + fmt(exitB.visits) + ' saw nothing else. Of the ' + fmt(big.visits)
        + ' who did continue to the biggest onward branch, '
        + fmt(childExit ? childExit.visits : 0)
        + ' stopped there. Those two numbers are where the story breaks.';
      note.style.display = '';
    } else {
      note.style.display = 'none';
    }
  }

  // ---- depth -------------------------------------------------------------
  function renderDepth(){
    var d = w().depth;
    document.getElementById('hBig').textContent = d.headline_pct.toFixed(2) + '%';

    var sub = 'of visits took a second engaged action beyond the page they landed on';
    if (d.headline_delta_pts !== null && d.headline_delta_pts !== undefined){
      var up = d.headline_delta_pts >= 0;
      sub += ' &middot; <span class="' + (up ? 'up' : 'down') + '">'
           + (up ? '▲ +' : '▼ ') + d.headline_delta_pts.toFixed(2)
           + ' pts</span> vs the prior ' + CUR + ' days';
    } else if (d.delta_unavailable_reason){
      sub += ' &middot; <span class="muted">no change figure: '
           + esc(d.delta_unavailable_reason) + '</span>';
    }
    document.getElementById('hSub').innerHTML = sub;

    document.getElementById('hContrast').innerHTML =
      'Counted the ordinary way, as raw pages per session, this same window would read '
      + '<b>' + d.without_threshold_pct.toFixed(2) + '%</b>. The difference is visits that '
      + 'loaded a second page nobody actually read.';

    var rows = '', dist = d.distribution;
    var second = dist.length > 1 ? dist[1].pct : 0;
    var labels = ['1 action','2','3','4','5','6 to 9','10+'];
    dist.forEach(function(b, i){
      var deep = i > 0;
      // The depth-1 bar is shown to its own scale; the tail is normalised
      // against the depth-2 bar so it stays visible at all.
      var width = deep ? (second ? Math.min(100, 100 * b.pct / second) : 0) : b.pct;
      rows += '<div class="drow ' + (deep ? 'deep' : 'one') + '">'
            + '<div class="lbl">' + esc(labels[i] || b.bucket) + '</div>'
            + '<div class="track"><div class="fill" style="width:' + width.toFixed(1) + '%"></div></div>'
            + '<div class="v">' + b.pct.toFixed(2) + '% <em>' + fmt(b.visits) + '</em></div>'
            + '</div>';
      if (i === 0){
        rows += '<div class="cutline"><span>Depth 2+ &middot; the number we track &middot; '
              + d.headline_pct.toFixed(2) + '%</span></div>';
      }
    });
    document.getElementById('distRows').innerHTML = rows;
    document.getElementById('mThresh').textContent = D.cfg.threshold + ' seconds';
  }

  // ---- loss map ----------------------------------------------------------
  function renderLoss(){
    var rows = w().loss_map, h = '';
    rows.forEach(function(r){
      var k = r.loss_rate_pct >= 70 ? 'hi' : (r.loss_rate_pct >= 60 ? 'mid' : 'lo');
      var nxt = r.top_next_step
        ? esc(r.top_next_step) + ' <span class="muted">&middot; '
          + r.top_next_step_share_pct.toFixed(0) + '% of continuers</span>'
        : '<span class="muted">too few continued to name one</span>';
      h += '<tr><td><div class="pgname">' + esc(r.name) + '</div>'
         + '<div class="pgurl">' + esc(r.page) + '</div></td>'
         + '<td style="text-align:right">' + fmt(r.visits) + '</td>'
         + '<td style="text-align:right"><span class="lossp ' + k + '">'
         + r.loss_rate_pct.toFixed(1) + '%</span></td>'
         + '<td class="onward">' + nxt + '</td></tr>';
    });
    document.getElementById('lossBody').innerHTML = h
      || '<tr><td colspan="4" class="muted">No page clears the volume floor in this window.</td></tr>';
    document.getElementById('lossHint').textContent =
      'pages included in ' + fmt(w().loss_floor || 0)
      + '+ visits, ranked by the share of visits that end there';
  }

  // ---- sections ----------------------------------------------------------
  function sectionRow(r){
    var d = r.avg_depth, dk = d >= 2.5 ? 'g' : (d >= 2.0 ? 'm' : 'b');
    var sub = fmt(r.pages) + (r.pages === 1 ? ' page' : ' pages') + ' &middot; '
            + fmt(r.visits_touched) + ' visits touched it';
    return '<div class="prow pgrid">'
      + '<div class="prank">' + r.rank + '</div>'
      + '<div><div class="pname"><span class="secdot" style="background:'
      + sectionColor(r.section) + '"></span>' + esc(label(r.section)) + '</div>'
      + '<div class="psub">' + sub + '</div></div>'
      + '<div class="pact">' + fmt(r.engaged_actions) + '</div>'
      + '<div class="pdepth ' + dk + '">' + d.toFixed(2) + '</div>'
      + '<div class="pact">' + r.continuation_pct.toFixed(1) + '%</div>'
      + '</div>';
  }

  function renderSections(){
    var p = w().sections || [];
    document.getElementById('progTop').innerHTML = p.slice(0, 5).map(sectionRow).join('');
    var rest = p.slice(5);
    document.getElementById('progRest').innerHTML = rest.map(sectionRow).join('');
    document.getElementById('progMore').style.display = rest.length ? '' : 'none';
    document.getElementById('progMoreLabel').textContent =
      'Show the remaining ' + rest.length + ' sections';
    document.getElementById('progMoreMeta').textContent = 'ranked 6 to ' + p.length;

    var best = null;
    p.forEach(function(r){
      if (r.visits_touched >= 100 && (!best || r.avg_depth > best.avg_depth)) best = r;
    });
    var note = '<b>Two different questions in one table:</b> the actions column is size, '
      + 'the depth column is pull.';
    if (best){
      note += ' ' + esc(label(best.section)) + ' carries visitors furthest, at an '
        + 'average depth of ' + best.avg_depth.toFixed(2) + ' across the '
        + fmt(best.visits_touched) + ' visits that touched it.';
    }
    // Sections are the first segment of the URL path, so this table needs no
    // configuration and no list of what the site contains. Saying how flat the
    // site is matters because it changes how the table should be read.
    var sh = w().site_shape;
    if (sh && sh.sections){
      note += '<br><br><b>Sections come straight from the URL:</b> everything under '
        + '<code>/products/</code> is the <code>/products</code> section, including '
        + '<code>/products</code> itself. ';
      if (sh.flat){
        note += 'This site is <b>flat</b> — ' + fmt(sh.sections) + ' sections across '
          + fmt(sh.pages) + ' pages, about ' + sh.pages_per_section + ' page each, so '
          + 'articles sit at the root instead of under a section. The table therefore '
          + 'reads closer to a page ranking than it would on a site with a section layer.';
      } else {
        note += fmt(sh.sections) + ' sections across ' + fmt(sh.pages) + ' pages, about '
          + sh.pages_per_section + ' pages each.';
      }
    }
    (D.notes || []).forEach(function(n){ note += ' <b>' + esc(n) + '</b>'; });
    document.getElementById('progNote').innerHTML = note;
  }

  // ---- tiles + quality ---------------------------------------------------
  function renderTiles(){
    var t = w().totals;
    var per = t.unique_visitors ? (t.visits / t.unique_visitors) : 0;
    var tiles = [
      ['Engaged pageviews', fmt(t.engaged_pageviews),
       'past the ' + D.cfg.threshold + ' second bar, out of ' + fmt(t.loaded_pageviews) + ' loaded'],
      ['Report downloads', fmt(t.downloads), 'each one counts as an action'],
      ['Video plays', fmt(t.video_plays), 'embedded seller films'],
      ['Visits', fmt(t.visits), D.cfg.gap + ' minute inactivity window'],
      ['Unique visitors', fmt(t.unique_visitors), per.toFixed(2) + ' visits each'],
      ['Median engaged time', t.median_engaged_seconds + 's', 'per engaged pageview']
    ];
    document.getElementById('tilesBox').innerHTML = tiles.map(function(x){
      return '<div class="tile"><div class="k">' + esc(x[0]) + '</div>'
           + '<div class="v">' + x[1] + '</div><div class="d">' + esc(x[2]) + '</div></div>';
    }).join('');

    var ex = w().excluded || [];
    var q = document.getElementById('qualityNote');
    if (!ex.length){ q.style.display = 'none'; return; }
    q.style.display = '';
    var parts = ex.map(function(x){
      return '<b>' + esc(x.label) + '</b> (' + fmt(x.visits) + ' visits, depth 2+ at '
        + x.headline_pct.toFixed(2) + '%)';
    });
    q.innerHTML = '<b>Traffic set aside:</b> every number above excludes ' + parts.join(' and ')
      + '. Both are reported rather than dropped: one emits almost no engaged time at all, '
      + 'the other navigates more than any segment on the site yet never clears the '
      + D.cfg.threshold + ' second bar, so its depth cannot be measured. Confirm with '
      + 'your team before treating this baseline as settled.';
  }

  // ---- chat ---------------------------------------------------------------
  // The box is the command line, moved into the page: the question goes to
  // `claude` untouched and the reply is rendered below. It works only when
  // serve.py is behind the page. Opened as a plain file there is nothing to
  // ask, and a box that looks like it works but does not is worse than no box,
  // so it says which one it is instead of pretending.
  var CHIPS = [
    'Which pages lose the most visits?',
    'Which section carries visitors furthest?',
    'Which entry sources bring the deepest visits?',
    'Compare the last 30 days with the 30 before'
  ];
  var API = D.live ? ('/api/ask' + window.location.search) : null;

  function chatEls(){
    return {
      input: document.getElementById('chatInput'),
      send:  document.getElementById('chatSend'),
      chips: document.getElementById('chatChips'),
      out:   document.getElementById('chatAnswer')
    };
  }

  function renderChat(){
    var el = chatEls();
    el.chips.innerHTML = CHIPS.map(function(c){
      return '<span class="chip" data-q="' + esc(c) + '">' + esc(c) + '</span>';
    }).join('');

    if (!API){
      // Static file: no server, no answers. Say so once, plainly, and turn the
      // chips into something that still helps — the question on the clipboard,
      // ready to paste where a model can actually read it.
      el.input.readOnly = true;
      el.input.placeholder = 'Questions need the report served by the plugin';
      el.send.disabled = true;
      el.out.hidden = false;
      el.out.className = 'answer note';
      el.out.innerHTML = '<b>This copy is a static file.</b> Re-open the report '
        + 'with <code>/agentic-analytics:journey</code> to ask questions against '
        + 'the data. Meanwhile, clicking a suggestion copies it so you can paste '
        + 'it into Claude Code.';
      el.chips.addEventListener('click', function(e){
        var chip = e.target.closest('.chip'); if (!chip) return;
        var q = chip.getAttribute('data-q');
        el.input.value = q;
        if (navigator.clipboard) navigator.clipboard.writeText(q).then(function(){
          var was = chip.textContent; chip.textContent = 'copied';
          setTimeout(function(){ chip.textContent = was; }, 900);
        }, function(){});
      });
      return;
    }

    el.chips.addEventListener('click', function(e){
      var chip = e.target.closest('.chip'); if (!chip) return;
      el.input.value = chip.getAttribute('data-q');
      submit();
    });
    el.send.addEventListener('click', submit);
    el.input.addEventListener('keydown', function(e){
      if (e.key === 'Enter') submit();
    });
  }

  function submit(){
    var el = chatEls();
    var q = (el.input.value || '').trim();
    if (!q) return;
    el.out.hidden = false;
    el.out.className = 'answer';
    // This is a real command-line turn, so it takes seconds and sometimes
    // longer. Say what is happening rather than leaving a dead box.
    el.out.innerHTML = '<div class="a-q">' + esc(q) + '</div>'
      + '<div class="a-wait">asking the plugin<span class="dots"></span></div>';
    el.send.disabled = true;
    var t0 = Date.now();
    var tick = setInterval(function(){
      var d = document.querySelector('#chatAnswer .dots');
      if (d) d.textContent = ' · ' + Math.round((Date.now() - t0) / 1000) + 's';
    }, 1000);

    fetch(API, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({question: q})
    }).then(function(r){ return r.json(); }).then(function(d){
      clearInterval(tick); el.send.disabled = false;
      render(q, d);
    }).catch(function(err){
      clearInterval(tick); el.send.disabled = false;
      render(q, {error: 'Could not reach the plugin: ' + err
        + '. If the server was stopped, the page can no longer ask anything.'});
    });

    function render(q, d){
      var h = '<div class="a-q">' + esc(q) + '</div>';
      if (d.error){
        h += '<div class="a-err">' + esc(d.error) + '</div>';
      } else {
        h += '<div class="a-md">' + md(d.answer || '') + '</div>';
        // It answered, but something it wanted was blocked, so the answer may
        // be thinner than it looks. Better said than silently absorbed.
        if (d.denied){
          h += '<div class="a-err">' + esc(d.denied) + '</div>';
        }
        if (d.duration_ms){
          h += '<div class="a-meta">answered in '
             + (d.duration_ms / 1000).toFixed(1) + 's</div>';
        }
      }
      el.out.innerHTML = h;
      el.input.value = '';
    }
  }

  // The agent replies in markdown. This renders the small subset it uses:
  // paragraphs, bold, code, bullet lists and pipe tables. Everything is escaped
  // first, so nothing the agent writes can inject markup into the page.
  function md(src){
    var lines = String(src || '').split('\n');
    var out = [], i = 0;

    function inline(t){
      return esc(t)
        .replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>')
        .replace(/`([^`]+)`/g, '<code>$1</code>');
    }
    function isRow(l){ return /^\s*\|.*\|\s*$/.test(l); }
    function cells(l){
      return l.trim().replace(/^\||\|$/g, '').split('|').map(function(c){
        return c.trim();
      });
    }

    while (i < lines.length){
      var line = lines[i];

      if (isRow(line) && i + 1 < lines.length && /^[\s|:-]+$/.test(lines[i + 1])){
        var head = cells(line); i += 2;
        var body = [];
        while (i < lines.length && isRow(lines[i])){ body.push(cells(lines[i])); i++; }
        out.push('<table class="lt a-tbl"><thead><tr>' + head.map(function(c, n){
          return '<th' + (n ? ' style="text-align:right"' : '') + '>' + inline(c) + '</th>';
        }).join('') + '</tr></thead><tbody>' + body.map(function(r){
          return '<tr>' + r.map(function(c, n){
            return '<td' + (n ? ' style="text-align:right"' : '') + '>' + inline(c) + '</td>';
          }).join('') + '</tr>';
        }).join('') + '</tbody></table>');
        continue;
      }

      if (/^\s*[-*]\s+/.test(line)){
        var items = [];
        while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])){
          items.push('<li>' + inline(lines[i].replace(/^\s*[-*]\s+/, '')) + '</li>');
          i++;
        }
        out.push('<ul>' + items.join('') + '</ul>');
        continue;
      }

      if (line.trim()){
        var para = [];
        while (i < lines.length && lines[i].trim() && !isRow(lines[i])
               && !/^\s*[-*]\s+/.test(lines[i])){
          para.push(lines[i].trim()); i++;
        }
        out.push('<p>' + inline(para.join(' ')) + '</p>');
        continue;
      }
      i++;
    }
    return out.join('');
  }

  // ---- chrome ------------------------------------------------------------
  function renderChrome(){
    var x = w();
    document.getElementById('winMeta').innerHTML =
      'Last ' + CUR + ' days &middot; ' + esc(x.start) + ' – ' + esc(x.end)
      + ' <span class="dot"></span> ' + (x.current_complete ? 'complete' : 'partial history');
    document.getElementById('footSite').textContent = D.site;
    document.getElementById('footGen').textContent = D.generated;
    document.getElementById('footCov').textContent =
      'Lake covers ' + D.available.from + ' to ' + D.available.to + ' (' + D.available.days
      + ' days) · visit = ' + D.cfg.gap + ' min inactivity gap · engaged bar = '
      + D.cfg.threshold + 's'
      + (D.problems && D.problems.length
          ? ' · ' + D.problems.length + ' consistency warning(s)' : '');
  }

  function renderAll(keepFilters){
    syncFilters(keepFilters);
    renderChrome(); renderDepth(); renderLoss(); renderSections(); renderTiles(); renderTree();
  }

  document.getElementById('winSeg').addEventListener('click', function(e){
    var b = e.target.closest('button');
    if (!b) return;
    var seg = document.getElementById('winSeg');
    Array.prototype.forEach.call(seg.children, function(c){ c.classList.remove('on'); });
    b.classList.add('on');
    CUR = b.getAttribute('data-w');
    renderAll(true);            // window is global: every section recomputes
  });

  [fEntry, fCamp, fSrc].forEach(function(s){
    s.addEventListener('change', renderTree);   // filters are local to the tree
  });

  document.getElementById('fReset').addEventListener('click', function(){
    fCamp.value = 'all'; fSrc.value = 'all';
    var def = w().tree.default_entry;
    fEntry.value = def || (fEntry.options.length ? fEntry.options[0].value : '');
    if (!fEntry.value && fEntry.options.length) fEntry.selectedIndex = 0;
    renderTree();
  });

  document.getElementById('savePdf').addEventListener('click', function(){
    var opened = [];
    Array.prototype.forEach.call(document.querySelectorAll('details'), function(d){
      if (!d.open){ d.open = true; opened.push(d); }
    });
    window.print();
    setTimeout(function(){ opened.forEach(function(d){ d.open = false; }); }, 500);
  });

  // ---- data light ---------------------------------------------------------
  // Two facts decide whether a number on this page can be trusted: where it
  // came from, and how old it is. Both are one glance here rather than buried
  // in a footer, because a stale report looks exactly like a fresh one.
  (function(){
    var el = document.getElementById('dataLight');
    if (!el) return;
    var dot = el.querySelector('.ltxt');
    var built = new Date(D.generated);
    var through = D.available && D.available.to ? new Date(D.available.to + 'T00:00:00Z') : null;

    function ago(then){
      var mins = Math.max(0, Math.round((Date.now() - then.getTime()) / 60000));
      if (mins < 60)   return mins <= 1 ? 'just now' : mins + ' min ago';
      var hrs = Math.round(mins / 60);
      if (hrs < 36)    return hrs + 'h ago';
      return Math.round(hrs / 24) + ' days ago';
    }
    function day(d){
      return d.toLocaleDateString('en-GB', {day:'numeric', month:'short', timeZone:'UTC'});
    }

    var cls, txt;
    if (D.sample){
      cls = 'sample';
      txt = 'Sample data \u00B7 not a real site';
    } else {
      // The lake ends on the last complete day, so a day or two behind is
      // normal and green. Beyond that the cache is the likely reason.
      var lag = through
        ? Math.round((built.getTime() - through.getTime()) / 86400000) : null;
      // Two ways for a page to be out of date, and a reader cannot tell them
      // apart from the numbers alone: the cache was behind when it was built,
      // or the page itself is old. A saved file or an emailed PDF hits the
      // second one, and looks identical to a fresh report.
      var old_cache = lag !== null && lag > 2;
      var old_page  = (Date.now() - built.getTime()) / 86400000 > 7;
      cls = (old_cache || old_page) ? 'warn' : 'ok';
      txt = 'Live data';
      if (through) txt += ' \u00B7 through ' + day(through);
      if (old_cache) txt += ' \u00B7 ' + lag + ' days behind';
      txt += ' \u00B7 built ' + ago(built);
    }
    el.className = 'light ' + cls;
    dot.textContent = txt;
    el.title = cls === 'warn'
      ? 'These numbers may be out of date. Re-run the report, and if the lake '
        + 'itself is behind, /agentic-analytics:update-cache tops it up.'
      : 'Report built ' + built.toISOString().replace('T', ' ').slice(0, 16) + ' UTC';
  })();

  renderChat();
  renderAll(false);
})();
"""
