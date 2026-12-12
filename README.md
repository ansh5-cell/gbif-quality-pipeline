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
```

## Project status

- [x] Stage 1: pull one species from GBIF and profile messy fields ([findings](docs/stage1_findings.md))
- [ ] Stage 2: raw JSON + DuckDB raw table
- [ ] Stage 3: validation rules
- [ ] Stage 4: quarantine split + per-run report
- [ ] Stage 5: schema drift + freshness/volume
- [ ] Stage 6: scheduling, CI, dashboard
- [ ] Stage 7: final README with real numbers
