# gbif-quality-pipeline
Automated data quality pipeline for GBIF endangered species sightings: validation, quarantine, and per-run quality reports

## Quick start (Mac)

```bash
git clone https://github.com/ansh5-cell/gbif-quality-pipeline.git
cd gbif-quality-pipeline
python3.14 -m venv .venv          # create a private Python just for this project
source .venv/bin/activate         # turn it on (your prompt shows "(.venv)")
pip install -r requirements.txt   # install the libraries
pytest                            # run the tests
python scripts/stage1_explore.py  # Stage 1: pull snow leopard data and profile it
python scripts/stage2_ingest.py   # Stage 2: pull every watchlist species into data/warehouse.duckdb
python scripts/stage3_validate.py # Stage 3: check every record against the quality rules
python scripts/run_checks.py      # Stages 3-5: rules, clean/quarantine split, drift, freshness, reports/run_<id>.md
python scripts/run_pipeline.py    # everything at once: ingest + Stages 3-5 (what the daily GitHub run does)
streamlit run dashboard/app.py    # the dashboard (reads published/warehouse.duckdb)
```

## Project status

- [x] Stage 1: pull one species from GBIF and profile messy fields ([findings](docs/stage1_findings.md))
- [x] Stage 2: raw JSON + DuckDB raw table ([notes](docs/stage2_raw_storage.md))
- [x] Stage 3: validation rules ([findings](docs/stage3_validation.md))
- [x] Stage 4: quarantine split + per-run report ([notes + sample report](docs/stage4_quarantine_report.md))
- [x] Stage 5: schema drift + freshness/volume ([notes + simulation](docs/stage5_drift_freshness.md))
- [x] Stage 6: scheduling, CI, dashboard ([notes + screenshot](docs/stage6_schedule_ci_dashboard.md))
- [ ] Stage 7: final README with real numbers
