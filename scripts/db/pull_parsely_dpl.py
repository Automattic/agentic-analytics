#!/usr/bin/env python3
"""Pull Parse.ly DPL by-apikey PARQUET from S3 into the local lake, then register the
DuckDB view. Reads s3://<bucket>/by-apikey/apikey=<apikey>/day=<d>/*.parquet into
<root>/dpl/events/apikey=<apikey>/day=<d>/. Incremental (skips days already present).

Usage:
  python3 pull_parsely_dpl.py --bucket parsely-dw-acme --site blog.com \
      --start 2026-05-01 --end 2026-06-29 [--profile agentic-analytics]
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import catalog  # noqa: E402
import lake  # noqa: E402


def daterange(start: dt.date, end: dt.date):
    d = start
    while d <= end:
        yield d
        d += dt.timedelta(days=1)


def s3_src(bucket: str, site, d: dt.date) -> str:
    if site:
        return f"s3://{bucket}/by-apikey/apikey={site}/day={d.isoformat()}/"
    return f"s3://{bucket}/by-apikey/"


def dest_dir(root: Path, site, d: dt.date) -> Path:
    base = lake.source_dir("dpl", "events", root)
    if site:
        return base / f"apikey={site}" / f"day={d.isoformat()}"
    return base


def day_has_parquet(path: Path) -> bool:
    return path.is_dir() and any(path.rglob("*.parquet"))


def _sync(src: str, dst: Path, profile, dry_run: bool) -> int:
    dst.mkdir(parents=True, exist_ok=True)
    cmd = ["aws", "s3", "sync", src, str(dst), "--exclude", "*", "--include", "*.parquet"]
    if profile:
        cmd += ["--profile", profile]
    if dry_run:
        cmd += ["--dryrun"]
    print("  $ " + " ".join(cmd), file=sys.stderr)
    return subprocess.call(cmd)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--bucket", required=True)
    ap.add_argument(
        "--site",
        default=None,
        help=(
            "Single apikey / site to pull (e.g. blog.acme.com). "
            "When provided, pulls only the day-partitioned prefix for that site "
            "and respects --start/--end for incremental day-scoped syncing. "
            "When omitted, syncs the entire by-apikey/ prefix in one coarse pass "
            "(--start/--end are still REQUIRED by the parser but are IGNORED in "
            "this mode — the whole prefix is synced regardless of date range; "
            "use --force to re-sync already-present data)."
        ),
    )
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--root", default=None, help="Lake root (default $AGENTIC_ANALYTICS_DATA_DIR).")
    ap.add_argument("--profile", default=None)
    ap.add_argument(
        "--force",
        action="store_true",
        help="Re-sync days already present. Only meaningful with --site — the "
        "no-site whole-prefix pass always re-runs (aws s3 sync is itself "
        "incremental), so --force is a no-op there.",
    )
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    root = Path(args.root) if args.root else lake.data_root()
    start = dt.date.fromisoformat(args.start)
    end = dt.date.fromisoformat(args.end)

    failures = 0
    if args.site:
        for d in daterange(start, end):
            dst = dest_dir(root, args.site, d)
            if not args.force and day_has_parquet(dst):
                continue
            if _sync(s3_src(args.bucket, args.site, d), dst, args.profile, args.dry_run) != 0:
                failures += 1
    else:
        # Whole-prefix mode: --start/--end are accepted but ignored (see --site
        # help). A "does the lake have *any* parquet yet" skip can't tell which
        # site is actually complete, so it doesn't gate here — always run the
        # sync and let aws s3 sync's own incremental diff do the skipping.
        dst = dest_dir(root, None, start)
        if _sync(s3_src(args.bucket, None, start), dst, args.profile, args.dry_run) != 0:
            failures += 1

    if not args.dry_run:
        con = catalog.connect(root)
        catalog.ensure_view(con, "dpl", "events", root=root)
        con.close()
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
