#!/usr/bin/env python3
"""Serve a journey report so its question box can reach the plugin.

Opened as a file, the report is a snapshot: the numbers are in the page and
there is nothing behind it to ask. Served by this, the box has somewhere to
send a question.

What it does with the question is the point, and it is deliberately almost
nothing. The question goes to `claude` verbatim -- the same command line the
user would otherwise open a terminal to type -- and whatever comes back is
rendered in the page. The plugin does the thinking. This is a pipe.

    python3 serve.py                 # build, serve, open the browser
    python3 serve.py --no-browser
    python3 serve.py --port 8899

Stops with Ctrl-C. Nothing is left running.

Two limits, because this puts a socket on a machine that holds customer data:

* Binds to 127.0.0.1 only. Never reachable from another machine.
* Every request carries a token minted at startup, so another process on the
  same host cannot reach it by guessing the port.
"""
from __future__ import annotations

import argparse
import http.server
import json
import os
import secrets
import socketserver
import sys
import threading
import webbrowser
from urllib.parse import urlparse, parse_qs

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.normpath(os.path.join(
    _HERE, os.pardir, os.pardir, os.pardir, "scripts", "db", "lib")))
sys.path.insert(0, _HERE)

import catalog as _catalog      # noqa: E402
import journey                  # noqa: E402
import journey_view             # noqa: E402
import ask                      # noqa: E402


class State:
    """Everything the request handlers need, built once at startup."""

    def __init__(self, html: str, token: str, site: str):
        self.html = html
        self.token = token
        self.site = site
        self.session_id = None  # threads follow-ups onto the same conversation
        self.lock = threading.Lock()


STATE: State = None  # set in main()


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        # One quiet line per question is useful; the asset noise is not.
        if "/api/" in (self.path or ""):
            sys.stderr.write("  %s\n" % (fmt % args))

    def _send(self, code, body: bytes, ctype="application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        # The page is local and single-origin; nothing here should be embedded
        # elsewhere or cached into a stale answer.
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj).encode("utf-8"))

    def _authorised(self, query) -> bool:
        return (query.get("t", [""])[0] or
                self.headers.get("X-Journey-Token", "")) == STATE.token

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path in ("/", "/index.html"):
            if not self._authorised(q):
                self._send(403, b"Missing or wrong token. Use the URL this "
                                b"server printed when it started.",
                           "text/plain; charset=utf-8")
                return
            self._send(200, STATE.html.encode("utf-8"),
                       "text/html; charset=utf-8")
            return
        if u.path == "/api/health":
            self._json(200, {"ok": True, "site": STATE.site})
            return
        self._send(404, b"Not found", "text/plain; charset=utf-8")

    def do_POST(self):
        u = urlparse(self.path)
        if u.path != "/api/ask":
            self._send(404, b"Not found", "text/plain; charset=utf-8")
            return
        if not self._authorised(parse_qs(u.query)):
            self._json(403, {"error": "bad token"})
            return
        try:
            n = int(self.headers.get("Content-Length", "0"))
            # A question is a sentence. Anything much larger is not one, and
            # there is no reason to read it into memory.
            if n > 4000:
                self._json(413, {"error": "question too long"})
                return
            payload = json.loads(self.rfile.read(n) or b"{}")
            question = str(payload.get("question", ""))[:1000]
        except Exception as exc:
            self._json(400, {"error": "could not read the question: %s" % exc})
            return

        # Serialised on purpose: two agents answering at once would each spend
        # money and tokens, and the second answer would land on a page that has
        # moved on.
        with STATE.lock:
            prior = STATE.session_id
            try:
                out = ask.ask_agent(question, session_id=prior)
            except ask.AgentUnavailable as exc:
                self._json(503, {"error": str(exc)}); return
            except Exception as exc:
                self._json(500, {"error": "{}: {}".format(type(exc).__name__, exc)})
                return
            if out.get("session_id"):
                STATE.session_id = out["session_id"]
        if out.get("error"):
            self._json(200, {"error": out["error"]}); return
        self._json(200, {"answer": out.get("answer", ""),
                         "denied": out.get("denied"),
                         "duration_ms": out.get("duration_ms"),
                         "cost_usd": out.get("cost_usd")})


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config", default=None)
    ap.add_argument("--site", default=None)
    ap.add_argument("--windows", default="7,30,60,90")
    ap.add_argument("--default-window", type=int, default=60)
    ap.add_argument("--port", type=int, default=0, help="0 picks a free port.")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--root", default=None, help="Lake root override.")
    args = ap.parse_args(argv)

    cfg = journey.load_config(args.config)
    windows = tuple(int(x) for x in args.windows.split(",") if x.strip())

    from pathlib import Path
    root = Path(args.root) if args.root else None
    con = _catalog.connect(root)
    _catalog.ensure_view(con, "dpl", "events", root=root)

    try:
        site = journey.resolve_site(con, cfg, args.site)
        sys.stderr.write("Building the report for {}...\n".format(site or "(all sites)"))
        snap = journey.compute_snapshot(con, cfg, site=site, window_days=windows)
    except journey.ValidationError as exc:
        sys.stderr.write(str(exc) + "\n")
        return 1

    # Let go of the lake. DuckDB gives the write lock to one process, and the
    # agent will want to open the same catalog the moment a question arrives.
    con.close()

    if not ask.claude_binary():
        sys.stderr.write(
            "\n  Note: the `claude` command is not on PATH, so the question box\n"
            "  will say it has nothing to ask. The report itself is unaffected.\n")

    html = journey_view.render_html(snap, args.default_window, live=True)
    token = secrets.token_urlsafe(16)
    global STATE
    STATE = State(html, token, site or "(all sites)")

    with Server(("127.0.0.1", args.port), Handler) as httpd:
        port = httpd.server_address[1]
        url = "http://127.0.0.1:{}/?t={}".format(port, token)
        w = snap["windows"][str(args.default_window)] if str(args.default_window) in snap["windows"] else None
        sys.stderr.write("\n  Journey Report for {}\n".format(site or "(all sites)"))
        if w:
            sys.stderr.write("  {:,} visits, {}% did more than arrive\n".format(
                w["totals"]["visits"], w["depth"]["headline_pct"]))
        sys.stderr.write("\n  {}\n\n  Ctrl-C to stop.\n\n".format(url))
        if not args.no_browser:
            threading.Timer(0.4, lambda: webbrowser.open(url)).start()
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            sys.stderr.write("\nStopped.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
