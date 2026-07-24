#!/usr/bin/env bash
# Ensure a Python venv exists at $1 with deps installed from $2 (requirements
# file). Idempotent: a ready venv is a fast no-op.
#
# Usage:
#   bash ensure_venv.sh <venv_path> <requirements_file>
set -euo pipefail

venv="${1:?usage: ensure_venv.sh <venv_path> <requirements_file>}"
reqs="${2:?usage: ensure_venv.sh <venv_path> <requirements_file>}"
py="$venv/bin/python"

# Create the venv if it doesn't exist.
create=0
if [ ! -x "$py" ]; then
    python3 -m venv "$venv"
    create=1
fi

# Fast path: existing venv already has duckdb.
if [ "$create" -eq 0 ] && "$py" -c "import duckdb" >/dev/null 2>&1; then
    exit 0
fi

# Bootstrap pip if the venv's interpreter shipped without it.
if ! "$py" -c "import pip" >/dev/null 2>&1; then
    "$py" -m ensurepip --upgrade >/dev/null
fi

# Install deps.
"$py" -m pip install --quiet --disable-pip-version-check -r "$reqs"