# Stage 6: scheduling, CI and the dashboard

> **Changed in Stage 13:** the database is no longer committed. It's kept in the `data-latest` GitHub Release and replaced by each run, and only the report is committed. See [Stage 13](stage13_repo_growth.md). The retention policy below still decides what's in the file.

![Dashboard](images/dashboard.jpg)

## 1. Tests on every push: `.github/workflows/ci.yml`

On every push and pull request, GitHub Actions installs Python **3.14** (`actions/setup-python` has it, so no fallback was needed), restores the pip download cache and runs `pytest`.

**The tests never use the network.** `tests/conftest.py` blocks every connection attempt, so a GBIF outage can't turn CI red, and a test that accidentally downloads something fails straight away. 139 tests, about 4 seconds.

## 2. The daily run: `.github/workflows/scheduled_run.yml`

| what | how |
|---|---|
| when | `17 6 * * *`: **06:17 UTC daily**. Not on the hour, because GitHub's scheduler is busiest at :00 and delays or drops jobs then. 06:17 UTC is early morning in Copenhagen (GBIF's home) and night in the Americas. |
| by hand | the **Run workflow** button (`workflow_dispatch`) |
| what runs | `python scripts/run_pipeline.py --keep-detail-runs 1 --slim`: ingest (Stage 2), then checks (Stages 3–5) and the report, then retention |
| commits | `published/warehouse.duckdb` + `reports/run_<id>.md`, by `github-actions[bot]`, message `Scheduled run <id>: success, pass rate 38.42%, usable 97.52%` |
| permissions | `contents: write` (only to push that commit) |
| overlap | `concurrency: scheduled-pipeline`, so a second run waits for the first and never runs at the same time |
| borders file | Natural Earth (3 MB) is downloaded on the first run, then restored from the Actions cache |
| raw JSON | uploaded as a workflow **artifact** `raw-json-<run_id>`, kept 30 days (11.6 MB a run, so about 350 MB in total; the free plan for private repositories includes 500 MB) |
| failure | the data and report are still committed (so you can see what went wrong), then the job is marked failed. Exit codes: 1 = a species failed to download, 2 = drift or volume raised an **alert** |

`scripts/run_pipeline.py` also works locally. Without flags it keeps everything in `data/warehouse.duckdb`, and nothing is pruned.

### Why the committed database needs a retention policy

Measured on the real data (one run = 48,449 records):

| what's kept | file | added to git per commit* |
|---|---|---|
| everything, 2 runs (your local `data/warehouse.duckdb`) | 60 MB | n/a (not committed) |
| every table, newest run only | 24.9 MB | ~19 MB |
| **newest run, slimmed (what's committed)** | **6.8 MB** | **~1.7 MB** |

\* gzip size. Git stores every committed version compressed, and a changed binary file doesn't diff well, so this is roughly what the repository grows by each day.

Without retention, each run adds about 28 MB to the file, which would pass GitHub's 100 MB file limit within a week. The policy (`src/gbif_quality/retention.py`):

- **Kept forever** (small, one row per run, rule or species): `runs`, `run_quality`, `run_rule_counts`, `run_species_quality`, `run_species_health`, `run_schema_drift`, plus `record_first_seen` (one row per GBIF key, the first run it appeared in). These are all the trend charts and Stage 5's history checks need. I tested this: after the old raw rows were deleted, a third run still compared volume with the earlier runs and still counted "new" keys correctly.
- **Newest successful run only**: `clean_sightings` (the dashboard map) and the **rejected** rows of `quarantine_sightings` (with their original JSON).
- **Not committed**: `raw_occurrences` and `validation_results` (the raw JSON is in the artifact, and the results can be rebuilt from it), and quarantine rows with severity `warn` (the same warnings are in `clean_sightings.warnings`).
- DuckDB doesn't shrink a file when rows are deleted, so `retention.compact()` rewrites it.

**Projection:** the file stays around **7 MB**. It only grows with the species' record counts (a few hundred KB a year) and a few KB of summary rows per run, so it never gets near 100 MB. **Git history grows about 1.7 MB a day, about 0.6 GB a year.** GitHub is fine with that for a while; it recommends keeping repositories under 1 GB, and under 5 GB at most. If that becomes a problem: run weekly (about 90 MB a year), or squash the bot's commits now and then.

### "Never modify raw data" in CI

The raw GBIF JSON (`data/raw/<run_id>/*.json.gz`) is still written once and never changed. It just doesn't live in git: it's uploaded as a 30-day artifact. After that, a run's raw JSON is gone, but its summaries, first-seen keys and its rejected records' original JSON stay in the database. Your local `data/` folder keeps everything.

### Before the schedule can start (one-time, by you)

GitHub only runs scheduled workflows that are on the **default branch** (`main`), and `main` only has the README right now. To switch it on:

1. Open a pull request from `stage-6-schedule-ci-dashboard` into `main` (it contains Stages 1–6) and merge it.
2. Check **Settings → Actions → General → Workflow permissions**. `permissions: contents: write` in the workflow is normally enough, but if your account or organisation defaults to read-only, set it to "Read and write".
3. **Actions → Scheduled pipeline run → Run workflow** to test it once, without waiting until 06:17 UTC.

(GitHub turns off scheduled workflows in a repository with no activity for 60 days. The bot's daily commit counts as activity.)

## 3. Dashboard: `dashboard/app.py`

```bash
streamlit run dashboard/app.py
```

It reads `published/warehouse.duckdb` **read-only** (set `DASHBOARD_DB=data/warehouse.duckdb` to look at your full local database). Data loading is in `dashboard/data.py` as plain functions, tested in `tests/test_dashboard_data.py`.

From top to bottom:
- **Run picker** + four headline numbers with the change since the previous run.
- **Pass rate and usable rate over runs**: one axis (both are % of records pulled).
- **Records flagged per rule**: warn rules in yellow, reject rules in red.
- **Verdicts per species**: a 100% bar per species, sorted by pass rate.
- **Schema drift, freshness and volume** for the chosen run. Every status has an icon and a word, not just a colour.
- **Map of clean sightings**: pass in green, warn in yellow, with a species filter. Rejected records aren't shown, and older runs' points were removed by retention, so the map is only available for the newest run.

Colours: the two lines use the first two slots of a colour-blind-checked palette (blue, orange). Pass/warn/reject use fixed status colours (green, yellow, red) and always come with a legend or label.

What it shows on the real data today: 2 runs, a flat 38.42% pass rate and 97.52% usable rate; `coordinate_uncertainty_large` dominates the rule chart (27,615 records, iNaturalist's ~30 km blurring of threatened species); the whooping crane passes most (86%); no drift; every species ok; 47,247 clean points on the map.

`.streamlit/config.toml` turns off Streamlit's usage statistics.
