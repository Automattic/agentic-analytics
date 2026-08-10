# Architecture: local parquet data lake

This document is the authoritative standard for data storage, querying, directory layout, and testing in this plugin. All code in the repo conforms to it.

---

## 1. Local data lake

### Root directory

```
$AGENTIC_ANALYTICS_DATA_DIR          # default: ~/.local/share/agentic-analytics
```

Set the env var to override. The root is **user-managed**: data is immutable once pulled and is re-pullable at any time. It is not a cache — do not store it under `~/.cache`.

### Layout: source-first, Hive-partitioned

```
<root>/
  <source>/<dataset>/<key=value>/.../*.parquet

  dpl/events/apikey=<apikey>/day=<YYYY-MM-DD>/hour=<HH>/*.parquet   # source #1 (now)
  ga/sessions/apikey=<apikey>/day=<YYYY-MM-DD>/*.parquet             # future
  salesforce/opportunities/account=<id>/*.parquet                  # future
```

**Required partition keys** (where applicable to the source):

| Key | Format | Purpose |
|-----|--------|---------|
| `day=` | `YYYY-MM-DD` UTC date | common time key; required for all time-series sources |
| `apikey=` | Parse.ly API key | cross-source join key; required for any per-site source |

Finer keys (`hour=`) are permitted. Sources without a site dimension (e.g. Salesforce) omit `apikey=`.

**Source-to-S3 mapping (DPL):** the producer writes `s3://<bucket>/by-apikey/apikey=…/day=…/hour=…/part-*.parquet`; the fetcher syncs those files into `<root>/dpl/events/apikey=…/day=…/hour=…/`. The producer prefix `by-apikey/` maps to the lake dataset `dpl/events/`.

---

## 2. DuckDB catalog ("parquet as a DB")

A persistent DuckDB database at `<root>/catalog.duckdb` holds one **named view per source/dataset**. Reports query views by name — they never reference raw file paths.

### View naming and definition

```sql
-- One view per source/dataset; registered by scripts/db/lib/ on first use
CREATE OR REPLACE VIEW dpl_events AS
    SELECT * FROM read_parquet(
        '<root>/dpl/events/**/*.parquet',
        hive_partitioning = 1,
        union_by_name = 1
    );
```

Note: `<root>` is a documentation placeholder. At catalog-creation time `lake.py` resolves it to the absolute path of `$AGENTIC_ANALYTICS_DATA_DIR`.

Glob-views auto-include newly pulled files; no catalog rebuild is needed after a pull.

### Querying

Reports filter at query time using the Hive partition columns:

```sql
SELECT url, sessions
FROM   dpl_events
WHERE  site = 'example.com'
  AND  day BETWEEN '2026-06-01' AND '2026-06-07';
```

Cross-source joins use the common keys:

```sql
SELECT d.url, g.sessions
FROM   dpl_events d
JOIN   ga_sessions g USING (apikey, day)
WHERE  d.apikey = 'example.com';
```

### Shared data-layer library

`scripts/db/lib/` contains:

- **`lake.py`** — resolves `$AGENTIC_ANALYTICS_DATA_DIR`, builds lake paths.
- **`catalog.py`** — opens `catalog.duckdb`; `ensure_view(source, dataset)` creates or replaces the view for a source/dataset pair.
- **`events.py`** — event-row query helper; `events.query_event_rows(con, site, day_start, day_end, *, columns=…)` projects only the needed columns for one site+day range and yields event dicts (with `extra_data` decoded to a dict). Reports source events from this instead of reading gz files.

---

## 3. Adding a source (checklist)

To add a new data source to the lake, do exactly this — no report changes required:

1. Add `scripts/db/pull_<source>.py` that syncs data from the upstream store into `<root>/<source>/<dataset>/` in the standard Hive layout (include `apikey=` and `day=` where applicable; include `hour=` if the data is hourly).
2. Register the dataset via `catalog.ensure_view(con, "dpl", "events")` from the fetcher after the sync — this creates view `dpl_events` (pattern: `<source>_<dataset>`) in `catalog.duckdb`.
3. Add tests for the fetcher in `scripts/test/`.

That is all. Existing reports that join on `apikey`/`day` will pick up the new source automatically.

---

## 4. Directory and plugin-structure convention

```
commands/                          # thin slash-command entry points (invoke a skill)
skills/<name>/SKILL.md             # orchestration prompts (the actual flow) + NL entry points
skills/<name>/scripts/             # report-SPECIFIC code + its colocated tests
                                   #   e.g. staircase.py, test_staircase.py
scripts/                           # SHARED, cross-skill code
  scripts/db/
    pull_parsely_dpl.py            # DPL fetcher (syncs by-apikey/ parquet -> lake)
    pull_<source>.py               # future fetchers; name states the source
    lib/                           # shared data layer (lake paths, catalog, query helper)
  scripts/lib/                     # other shared, non-db helpers (if needed)
  scripts/clear_configs.py         # shared config scripts
  scripts/refresh_cache.py
  scripts/test/                    # tests for shared scripts (scripts/db/, scripts/lib/, ...)
    run.sh                         # single entry: self-provisions plugin/.venv, then unittest discover
```

### Commands vs skills

`skills/<name>/SKILL.md` hold the orchestration prompts (the step-by-step flow). `commands/*.md` are thin slash-command entry points that invoke the matching skill and follow it end to end. They are **not 1:1** by name:

- `init` is the command that invokes the `getting-started` skill (the skill is the canonical home; `getting-started` has no command named after it).
- `staircase` \u2192 `staircase-report`, `journey` \u2192 `journey-report`, `refresh-cache` \u2192 `refresh-cache`, `identify-employees` \u2192 `identify-employees`, `clear-configs` \u2192 `clear-configs`.

### Placement rule

> Cross-skill code belongs in `scripts/`. Report-specific code belongs in that skill's `scripts/`.

Concretely: `pull_parsely_dpl.py` lives in `scripts/db/` because conversions and identify-employees also need DPL events. `staircase.py` stays in `skills/staircase-report/scripts/` because it is report-specific.

---

## 5. Testing convention

- Use stdlib **`unittest`** only. No additional test dependency.
- **Shared-script tests** go in `scripts/test/` (tests for `scripts/db/`, `scripts/lib/`, etc.).
- **Skill-specific tests** are colocated in the skill's `scripts/` directory (keeps skills self-contained).
- `scripts/test/run.sh` runs the full suite: it self-provisions `plugin/.venv` (via `scripts/ensure_venv.sh` + `requirements.txt`) and then runs `unittest discover` with the venv's python.
- **Parity/characterization tests gate format cutovers.** Before removing any data-read path, golden outputs captured on the old path must be reproduced on the new path. Fixtures are committed to the repo so tests are deterministic and offline.

---

## Quick reference

| Thing | Location |
|---|---|
| Data root env var | `$AGENTIC_ANALYTICS_DATA_DIR` |
| Default data root | `~/.local/share/agentic-analytics` |
| DPL events (lake) | `<root>/dpl/events/apikey=<apikey>/day=<YYYY-MM-DD>/hour=<HH>/*.parquet` |
| DuckDB catalog | `<root>/catalog.duckdb` |
| View name pattern | `<source>_<dataset>` (e.g. `dpl_events`) |
| DPL fetcher | `scripts/db/pull_parsely_dpl.py` |
| Shared data layer | `scripts/db/lib/` |
| Shared test runner | `scripts/test/run.sh` |
