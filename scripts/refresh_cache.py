#!/usr/bin/env python3
"""Blow away the local data lake so the next report rebuilds it from scratch.

Backs /agentic-analytics:refresh-cache. Removes:

- The DPL events subtree at ``<lake-root>/dpl/events/`` (the whole Parquet
  tree — safe to wipe because it is re-pulled from S3).
- The DuckDB catalog at ``<lake-root>/catalog.duckdb`` (derived state any
  report can regenerate by re-running pull_parsely_dpl.py).
- (Legacy) the pre-lake gz-JSON cache at
  ``${XDG_CACHE_HOME:-~/.cache}/agentic-analytics/dpl/<cache_dir>/`` and the
  shared ``duckdb-tmp/`` working dir, if present. The lake code never reads
  these; they're swept on refresh so users upgrading from a pre-lake version
  don't keep orphaned gz files around forever. No-op for fresh installs.

The lake root is resolved via ``lake.data_root()``:
``$AGENTIC_ANALYTICS_DATA_DIR`` if set, else
``~/.local/share/agentic-analytics``.

Leaves config alone. If the bucket / profile settings are gone too, use
``/agentic-analytics:clear-configs`` instead.

The customer the lake belongs to is read from
``${XDG_CONFIG_HOME:-~/.config}/agentic-analytics/bucket.json`` (the file
``/agentic-analytics:init`` writes) — used only for messaging. Deletion is
scoped to the full ``dpl/events/`` subtree (all sites) and the catalog.
The slash command is responsible for re-pulling fresh data after this script
runs; deletion and re-pull are split so this script stays stdlib-only and
offline-safe.

Stdlib only on purpose so it runs anywhere Python 3 is installed.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path
from typing import Optional, Tuple

# lake.py lives in scripts/db/lib/; add it to the path so we can import it
# without any third-party dependencies (matching the repo's flat-import
# convention used by pull_parsely_dpl.py).
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "db", "lib"))
import lake  # noqa: E402


def _config_home() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    return Path(xdg) if xdg else Path(os.path.expanduser("~/.config"))


def _legacy_cache_root() -> Path:
    """Legacy pre-lake cache root: ``$XDG_CACHE_HOME/agentic-analytics``, else
    ``~/.cache/agentic-analytics``. The gz-JSON DPL cache (the old ``pull_dpl.py``)
    and the shared ``duckdb-tmp/`` working dir lived here before the parquet
    lake. Swept on refresh so upgrading users don't keep orphaned gz files."""
    xdg = os.environ.get("XDG_CACHE_HOME")
    base = Path(xdg) if xdg else Path(os.path.expanduser("~/.cache"))
    return base / "agentic-analytics"


def read_cache_dir(config_home: Optional[Path] = None) -> Optional[str]:
    """Return the ``cache_dir`` field from bucket.json, or None if absent."""
    root = config_home if config_home is not None else _config_home()
    path = root / "agentic-analytics" / "bucket.json"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    val = data.get("cache_dir")
    return val if isinstance(val, str) and val else None


def clear_dir(path: Path) -> Tuple[bool, int]:
    """Remove a directory tree. Returns (removed, bytes_freed).

    bytes_freed is best-effort: computed before deletion. If the dir doesn't
    exist or isn't a directory, returns (False, 0).
    """
    if not path.exists() or not path.is_dir():
        return False, 0
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += (Path(root) / f).stat().st_size
            except OSError:
                pass
    shutil.rmtree(path)
    return True, total


def clear_file(path: Path) -> Tuple[bool, int]:
    """Remove a single file. Returns (removed, bytes_freed).

    If the path doesn't exist or isn't a regular file, returns (False, 0).
    """
    if not path.exists() or not path.is_file():
        return False, 0
    try:
        size = path.stat().st_size
    except OSError:
        size = 0
    path.unlink()
    return True, size


def _fmt_size(n: float) -> str:
    if n < 1024:
        return f"{int(n)} B"
    for unit in ("KB", "MB"):
        n /= 1024
        if n < 1024:
            return f"{n:.1f} {unit}"
    return f"{n / 1024:.1f} GB"


def main() -> int:
    cache_dir_name = read_cache_dir()
    if not cache_dir_name:
        print(
            "No bucket.json found; nothing to refresh. "
            "Run /agentic-analytics:init first.",
            file=sys.stderr,
        )
        return 1

    lake_root = lake.data_root()
    dpl_events = lake.source_dir("dpl", "events", lake_root)
    catalog = lake.catalog_path(lake_root)

    print(f"Cleared cache for '{cache_dir_name}':")
    total_bytes = 0
    any_cleared = False

    ok, freed = clear_dir(dpl_events)
    if ok:
        print(f"  - {dpl_events} ({_fmt_size(freed)})")
        total_bytes += freed
        any_cleared = True

    ok, freed = clear_file(catalog)
    if ok:
        print(f"  - {catalog} ({_fmt_size(freed)})")
        total_bytes += freed
        any_cleared = True

    catalog_wal = Path(str(catalog) + ".wal")
    ok, freed = clear_file(catalog_wal)
    if ok:
        print(f"  - {catalog_wal} ({_fmt_size(freed)})")
        total_bytes += freed
        any_cleared = True

    # Legacy sweep: the pre-lake gz-JSON cache (old pull_dpl.py) and the shared
    # duckdb-tmp/ working dir lived under the XDG cache home. The lake code
    # never reads them, so on an upgrade from a pre-lake version they're
    # orphaned — clear them here so they don't sit around forever. No-op for
    # fresh installs (the paths don't exist). Scoped to this customer's
    # cache_dir slug, matching what the old script managed.
    legacy_root = _legacy_cache_root()
    for legacy_path, label in (
        (legacy_root / "dpl" / cache_dir_name, "legacy gz cache"),
        (legacy_root / "duckdb-tmp", "legacy"),
    ):
        ok, freed = clear_dir(legacy_path)
        if ok:
            print(f"  - {legacy_path} ({_fmt_size(freed)}) [{label}]")
            total_bytes += freed
            any_cleared = True

    if any_cleared:
        print(f"  Freed: {_fmt_size(total_bytes)}")
    else:
        print("  (nothing to clear)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
