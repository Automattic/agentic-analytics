#!/usr/bin/env python3
"""Detect employee-traffic tagging in DPL lake events.

Queries the DuckDB parquet lake for `extra_data` keys matching the
internal-traffic whitelist. Auto-writes the discovered filter into
bucket.json when (a) the key matches the whitelist, (b) the value is
boolean-ish, and (c) the tagged share is between 0.1% and 25% of sampled
pageviews. Ambiguous setups are a silent no-op.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from collections import Counter
from typing import Any, Dict, Optional, Tuple


# Customer-defined keys that conventionally tag employee / internal traffic.
# Matched case-insensitively against `extra_data` keys.
INTERNAL_KEY_WHITELIST = (
    "internal",
    "is_internal",
    "is_employee",
    "employee",
    "staff",
    "internal_user",
    "internaluser",
    "internal_traffic",
)

# Values that count as the "tagged-internal" side of a boolean-ish flag.
TRUTHY_VALUES = (True, 1, "1", "true", "yes")

# Share-of-events guardrails. Below 0.1% is probably noise / a different
# concept; above 25% is too much to be employee traffic and is more likely a
# generic flag with a confusingly-named key.
MIN_SHARE_PCT = 0.1
MAX_SHARE_PCT = 25.0


def _is_truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes"}
    return value in TRUTHY_VALUES


def collect_extra_data_stats(
    con, site: Optional[str] = None, view: str = "dpl_events"
) -> Tuple[Counter, int]:
    """Count (key, json_value) pairs in extra_data across pageviews. site=None scans all."""
    where = "action = 'pageview'"
    params = []
    if site:
        where += " AND apikey = ?"
        params.append(site)
    cur = con.execute(f"SELECT extra_data FROM {view} WHERE {where}", params)
    counts: Counter = Counter()
    total = 0
    for (ed_str,) in cur.fetchall():
        total += 1
        try:
            ed = json.loads(ed_str) if isinstance(ed_str, str) else ed_str
        except Exception:
            ed = None
        if not isinstance(ed, dict):
            continue
        for k, v in ed.items():
            counts[(k, json.dumps(v))] += 1
    return counts, total


def detect_filter(counts: Counter, total: int) -> Optional[Dict[str, Any]]:
    """Return a filter dict if a single unambiguous candidate is found, else None."""
    if total == 0:
        return None

    whitelist_lower = {k.lower() for k in INTERNAL_KEY_WHITELIST}

    # Group by exact key so we can detect multi-value keys (e.g. an enum
    # carrying several distinct values) and reject them.
    by_key: Dict[str, Dict[str, int]] = {}
    for (k, v_json), n in counts.items():
        if k.lower() not in whitelist_lower:
            continue
        by_key.setdefault(k, {})[v_json] = n

    candidates = []
    for key, value_counts in by_key.items():
        truthy_total = 0
        truthy_value = None
        non_truthy_total = 0
        for v_json, n in value_counts.items():
            v = json.loads(v_json)
            if _is_truthy(v):
                truthy_total += n
                # Keep the first canonical truthy value; if there are several
                # (e.g. true and "true"), the key is ambiguous and we drop it.
                if truthy_value is None:
                    truthy_value = v
                elif v != truthy_value:
                    truthy_total = -1
                    break
            else:
                non_truthy_total += n
        if truthy_total <= 0:
            continue
        # If the same key carries multiple non-truthy meanings on top of the
        # truthy one, treat as ambiguous: probably a multi-valued enum (e.g.
        # userType: subscriber/guest/employee), not a simple internal flag.
        if non_truthy_total > 0 and len(value_counts) > 2:
            continue
        share = 100.0 * truthy_total / total
        if not (MIN_SHARE_PCT <= share <= MAX_SHARE_PCT):
            continue
        candidates.append((key, truthy_value, share, truthy_total))

    if len(candidates) != 1:
        return None
    key, value, share, tagged = candidates[0]
    return {
        "extra_data_key": key,
        "extra_data_value": value,
        "detected_share_pct": round(share, 2),
        "tagged_event_count": tagged,
        "sample_event_count": total,
    }


def write_filter_to_bucket_config(bucket_config_path: str, filt: Dict[str, Any]) -> None:
    with open(bucket_config_path, "r", encoding="utf-8") as fh:
        config = json.load(fh)
    config["employee_filter"] = {
        "extra_data_key": filt["extra_data_key"],
        "extra_data_value": filt["extra_data_value"],
        "detected_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "detected_share_pct": filt["detected_share_pct"],
        "sample_event_count": filt["sample_event_count"],
    }
    config["employee_filter_checked"] = True
    with open(bucket_config_path, "w", encoding="utf-8") as fh:
        json.dump(config, fh, indent=2)
        fh.write("\n")


def mark_filter_checked(bucket_config_path: str) -> None:
    with open(bucket_config_path, "r", encoding="utf-8") as fh:
        config = json.load(fh)
    config["employee_filter_checked"] = True
    with open(bucket_config_path, "w", encoding="utf-8") as fh:
        json.dump(config, fh, indent=2)
        fh.write("\n")


def clear_filter_from_bucket_config(bucket_config_path: str) -> bool:
    with open(bucket_config_path, "r", encoding="utf-8") as fh:
        config = json.load(fh)
    had_filter = "employee_filter" in config or "employee_filter_checked" in config
    config.pop("employee_filter", None)
    config.pop("employee_filter_checked", None)
    if not had_filter:
        return False
    with open(bucket_config_path, "w", encoding="utf-8") as fh:
        json.dump(config, fh, indent=2)
        fh.write("\n")
    return True


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--site", default=None,
                   help="Optional: limit scan to a single site (apikey). Omit to scan all sites.")
    p.add_argument("--catalog", default=None,
                   help="Path to the DuckDB catalog directory (lake root). "
                        "Defaults to the standard lake root inferred from the environment.")
    p.add_argument("--bucket-config", required=True,
                   help="Path to bucket.json (read for current state, written when a filter is detected).")
    p.add_argument("--clear", action="store_true",
                   help="Remove any existing employee_filter (and the employee_filter_checked flag) "
                        "from bucket.json and exit without scanning.")
    p.add_argument("--quiet", action="store_true",
                   help="Suppress all stdout. Used by /agentic-analytics:staircase to run detection "
                        "silently the first time the lake is populated.")
    args = p.parse_args(argv)

    if not os.path.isfile(args.bucket_config):
        print(f"bucket.json not found at {args.bucket_config}. "
              f"Run /agentic-analytics:init first.", file=sys.stderr)
        return 1

    if args.clear:
        cleared = clear_filter_from_bucket_config(args.bucket_config)
        if not args.quiet:
            if cleared:
                print("Cleared employee_filter from bucket.json.")
            else:
                print("No employee_filter was set; nothing to clear.")
        return 0

    # Import catalog here (not at module level) so the script remains importable
    # in test contexts where sys.path is set up just before import.
    try:
        import catalog as _catalog
    except ImportError:
        # Allow callers to have catalog on sys.path via the standard lake lib path.
        scripts_db_lib = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            os.pardir, os.pardir, os.pardir, "scripts", "db", "lib",
        )
        sys.path.insert(0, os.path.normpath(scripts_db_lib))
        import catalog as _catalog  # type: ignore

    from pathlib import Path
    root = Path(args.catalog) if args.catalog else None
    con = _catalog.connect(root)
    _catalog.ensure_view(con, "dpl", "events", root=root)

    counts, total = collect_extra_data_stats(con, site=args.site)
    if total == 0:
        # No events in lake yet – don't mark as checked.
        if not args.quiet:
            site_msg = f" for site {args.site!r}" if args.site else ""
            print(f"No pageview events found in the lake{site_msg}. "
                  f"Run /agentic-analytics:staircase or /agentic-analytics:refresh-cache first.",
                  file=sys.stderr)
        return 0

    filt = detect_filter(counts, total)
    if filt is None:
        mark_filter_checked(args.bucket_config)
        if not args.quiet:
            print(f"No unambiguous employee-traffic tag detected in {total:,} sampled pageviews. "
                  f"No filter applied.")
        return 0

    write_filter_to_bucket_config(args.bucket_config, filt)
    if not args.quiet:
        key_repr = filt["extra_data_key"]
        val_repr = json.dumps(filt["extra_data_value"])
        print(
            f"Detected employee traffic tagged with extra_data['{key_repr}'] = {val_repr} "
            f"({filt['detected_share_pct']:.1f}% of {total:,} sampled pageviews). "
            f"Will filter this out of audience reports so it doesn't skew your results. "
            f"Tell me if this is incorrect."
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
