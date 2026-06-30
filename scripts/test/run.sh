#!/usr/bin/env bash
# Run all agentic-analytics tests (shared + skill-colocated).
# duckdb is required; the easy path is uv:  uv run ./scripts/test/run.sh
# (or `uv sync` once, then ./scripts/test/run.sh from an activated .venv).
set -euo pipefail
cd "$(dirname "$0")/../.."
python3 -m unittest discover -s scripts -p 'test_*.py' -t .
for d in skills/*/scripts; do
  [ -d "$d" ] && (cd "$d" && python3 -m unittest discover -p 'test_*.py' -t . ) || true
done
echo "All tests passed."
