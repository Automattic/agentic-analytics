"""Local parquet data-lake paths + root resolution. See architecture.md."""
from __future__ import annotations

import os
from pathlib import Path

DEFAULT_DATA_DIR = "~/.local/share/agentic-analytics"


def data_root() -> Path:
    """Lake root: $AGENTIC_ANALYTICS_DATA_DIR, else ~/.local/share/agentic-analytics."""
    env = os.environ.get("AGENTIC_ANALYTICS_DATA_DIR")
    base = env if env else os.path.expanduser(DEFAULT_DATA_DIR)
    return Path(base)


def source_dir(source: str, dataset: str, root: "Path | None" = None) -> Path:
    return (root if root is not None else data_root()) / source / dataset


def catalog_path(root: "Path | None" = None) -> Path:
    return (root if root is not None else data_root()) / "catalog.duckdb"
