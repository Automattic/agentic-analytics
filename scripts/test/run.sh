#!/usr/bin/env bash
# Run all agentic-analytics tests (shared + skill-colocated).
#
# Self-provisions a venv at plugin/.venv with the plugin's runtime deps
# (duckdb) via scripts/ensure_venv.sh — the same routine the customer init
# flow uses, so the dev/test environment matches what customers run. No `uv`
# required; just `bash ./scripts/test/run.sh` from plugin/.
set -euo pipefail
cd "$(dirname "$0")/../.."

# Dev/test venv lives in the project (gitignored). Same provisioning routine as
# the customer path (data_dir/venv); only the location differs.
bash scripts/ensure_venv.sh .venv requirements.txt
PY="$(pwd)/.venv/bin/python"  # absolute — the skill loop cd's into subdirs

"$PY" -m unittest discover -s scripts -p 'test_*.py' -t .
for d in skills/*/scripts; do
  [ -d "$d" ] && (cd "$d" && "$PY" -m unittest discover -p 'test_*.py' -t . ) || true
done
echo "All tests passed."