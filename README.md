# GBIF endangered species data quality pipeline

[![Tests](https://github.com/ansh5-cell/gbif-quality-pipeline/actions/workflows/ci.yml/badge.svg)](https://github.com/ansh5-cell/gbif-quality-pipeline/actions/workflows/ci.yml)

This pipeline downloads wildlife sightings of 10 endangered species from [GBIF](https://www.gbif.org) (the Global Biodiversity Information Facility) and answers one question: **how much of this data can you trust?** It checks every record against 24 rules, keeps the usable ones, quarantines the bad ones with the reason, and watches for changes in the data between runs. Each run produces a written report and updates a dashboard.

**Latest measured run (19 December 2026):** 48,812 sightings since 2020 · 97.54% usable · 1,202 rejected, each with a reason

![Dashboard: headline numbers, rates over runs and records flagged per rule](docs/images/dashboard_top.jpg)

[See the whole dashboard](docs/images/dashboard.jpg), including the verdicts per species and the map.

## How it works

```mermaid
flowchart TD
    API[GBIF API] --> RAW["Raw JSON files, never edited<br/>+ raw_occurrences table"]
    RAW --> RULES["24 quality rules<br/>Pandera + shapely / Natural Earth"]
    RULES -->|pass or warn| CLEAN[clean_sightings]
    RULES -->|warn or reject| QUAR["quarantine_sightings<br/>with reasons"]
    RAW --> WATCH["Schema drift, freshness<br/>and volume checks"]
    RULES --> REPORT["Markdown report<br/>+ run history tables"]
    WATCH --> REPORT
    CLEAN --> DB["Published DuckDB file"]
    QUAR -->|rejects only| DB
    REPORT --> DB
    DB --> DASH[Streamlit dashboard]
```

In words:

1. **Download** every record since 2020 for each species in [`config/watchlist.yaml`](config/watchlist.yaml).
2. **Store** it exactly as GBIF sent it, as compressed JSON files and in a DuckDB table.
3. **Check** every record. It ends up as **pass**, **warn** (usable, with a caution) or **reject** (can't be trusted as a sighting).
4. **Split**: pass and warn go to `clean_sightings`; warn and reject go to `quarantine_sightings` with the reasons.
5. **Compare with earlier runs**: did fields change, did a species stop getting new records, did the count drop?
6. **Publish** a report and a small copy of the database, which the dashboard reads.

GitHub Actions runs the tests on every push. A second workflow runs the whole pipeline and commits the results. It's scheduled daily at 06:17 UTC and can also be started by hand.

## Quick start (Mac)

```bash
git clone https://github.com/ansh5-cell/gbif-quality-pipeline.git
cd gbif-quality-pipeline
python3.14 -m venv .venv          # a private Python just for this project
source .venv/bin/activate
pip install -r requirements.txt
pytest                            # 139 tests, a few seconds, no internet needed
streamlit run dashboard/app.py    # the dashboard, using the database in this repo
```

To download fresh data and run every check yourself (about 6 minutes, no account or key needed):

```bash
python scripts/run_pipeline.py
```

That writes to `data/warehouse.duckdb` and `reports/`. To see your own run in the dashboard:

```bash
DASHBOARD_DB=data/warehouse.duckdb streamlit run dashboard/app.py
```

## Results from real runs

| run | records | passed | warned | rejected | pass rate | usable rate |
|---|---|---|---|---|---|---|
| `20261213T043138Z` | 48,449 | 18,613 | 28,634 | 1,202 | 38.42% | 97.52% |
| `20261215T215457Z` | 48,449 | 18,613 | 28,634 | 1,202 | 38.42% | 97.52% |
| `20261219T022930Z` (on GitHub) | 48,812 | 18,627 | 28,983 | 1,202 | 38.16% | 97.54% |

*Pass rate* = records that broke no rule. *Usable rate* = passed + warned.

What the data showed:

- **Most warnings are deliberate.** 27,964 records (57%) have a location known only to within more than 10 km. Most come from iNaturalist, which hides the exact location of threatened species to protect them. That's why the pass rate looks low while the usable rate is high.
- **Rejects:** 977 records have no coordinates, and 225 are surveys that looked for the animal and did *not* find it.
- **The third run found 367 new sightings**, led by African elephants (184), hawksbill turtles (72) and whooping cranes (63). 4 earlier records were gone.
- **No schema drift, volume drops or stale species** in any run. To show those checks do work, [a simulation](docs/stage5_drift_freshness.md#simulated-example-problems-planted-on-purpose) plants problems in a copy of the data, and all of them are caught.
- **Run time:** about 7 minutes on GitHub, including setup.

[Read the full report for the latest run](reports/run_20261219T022930Z.md).

## The 24 rules

| rule | severity | what it catches | latest run |
|---|---|---|---|
| **Missing values** | | | |
| `species_missing` | reject | no species name | 0 |
| `latitude_missing` | reject | can't be placed on a map | 977 |
| `longitude_missing` | reject | can't be placed on a map | 977 |
| `event_date_missing` | reject | no date | 0 |
| **Types and ranges** | | | |
| `latitude_not_a_number` | reject | unreadable latitude | 0 |
| `longitude_not_a_number` | reject | unreadable longitude | 0 |
| `latitude_out_of_range` | reject | outside -90 to 90 | 0 |
| `longitude_out_of_range` | reject | outside -180 to 180 | 0 |
| `event_date_unparseable` | reject | not a real date | 0 |
| `event_date_in_future` | reject | after today | 0 |
| `event_date_imprecise` | warn | only the month or year is known, or a long range | 2,435 |
| `individual_count_invalid` | warn | animal count isn't a whole number above 0 | 0 |
| `coordinate_uncertainty_large` | warn | location known only to within more than 10 km | 27,964 |
| **Duplicates** | | | |
| `duplicate_gbif_key` | reject | the same record twice in one run | 0 |
| `possible_duplicate_sighting` | warn | same species, place, date and observer as an earlier record | 1,216 |
| **Meaning** | | | |
| `zero_zero_coordinates` | reject | exactly (0, 0), a common placeholder | 0 |
| `not_detected` | reject | a survey that did not find the animal | 225 |
| `wrong_species` | reject | filed under a different species than requested | 0 |
| `not_a_field_record` | warn | museum specimen, lab sample or citation | 307 |
| **Map** | | | |
| `land_species_at_sea` | warn | land animal at sea, up to 50 km past the allowance | 1 |
| `land_species_far_at_sea` | reject | land animal at sea, over 50 km past the allowance | 0 |
| `marine_species_far_inland` | warn | sea animal well inland | 21 |
| `country_coordinate_mismatch` | warn | not in or near the country the record names | 0 |
| `coordinates_swapped_or_negated` | warn | swapping or flipping the coordinates would fix it | 0 |

One record can break several rules. The rules at 0 are guards: GBIF already cleans a lot, and these would catch it if that changed. The allowance is 10 km, or the record's own stated uncertainty if that's larger.

## Design decisions

- **Search by GBIF's species key, not by name.** Names have synonyms: GBIF files "Panthera uncia" under "Uncia uncia". The accepted key finds every record, whichever name was used.
- **Never edit the raw data.** It's saved before anything else happens, so a bug in a later step can be fixed and re-run without downloading again. Loading the same file twice doesn't create duplicates.
- **Warn instead of reject when a record is still useful.** Rejecting blurred locations would throw away most sightings of the animals this project is about.
- **Split big downloads.** GBIF gets very slow past record 10,000 of a search, so larger species are fetched year by year (and month by month if needed). Each page also has a total time limit, after one response trickled in so slowly that a run hung.
- **Only watch the fields the code uses.** A run has over 200 field names, because every publisher sends its own set. Drift alerts cover the 15 the pipeline reads, and compare how often each is filled in, since some are normally missing.
- **Each species gets its own freshness limit.** Whooping cranes get several records a day and giant pandas about two a year, so one limit can't fit both. Limits run from 30 days to about 4 years.
- **Keep history, not everything.** Committing every record from every run would pass GitHub's 100 MB file limit within days. The published copy keeps all the summaries but only the newest run's sightings, which cut it from 60 MB (two runs) to about 7 MB. The cost: git still stores every version, about 1.7 MB per run.
- **GitHub Actions instead of an orchestrator such as Dagster.** This is one job, once a day, with steps in a fixed order. A workflow file does that with no server to run.

## Tools

| tool | why |
|---|---|
| Python, pandas | reading and reshaping the records |
| DuckDB | a full SQL database in one file, with no server |
| Pandera | runs all the rules and collects every failure, not just the first |
| shapely + Natural Earth | is this point on land, and in which country? |
| Streamlit + Altair | a dashboard written in Python |
| pytest | 139 tests that never touch the network |
| GitHub Actions | runs the tests and the scheduled pipeline |

## Known limitations

- **The daily run can start late.** It's set for 06:17 UTC. GitHub delays scheduled jobs when it's busy: the first automatic run, on 19 December 2026, succeeded but started about 6 hours late.
- **`possible_duplicate_sighting` is mostly false alarms.** Wildlife surveys often file each animal separately, which looks like a duplicate. That's why it only warns.
- **The map is coarse.** The 1:50m borders leave out small islands, so a point on one reads as "at sea". They also have no national waters, so country checks only apply on land.
- **The pass rate mostly measures location blurring**, so the usable rate and the rule counts say more about quality.
- **Ten species, since 2020.** Giant panda (14 records) and axolotl (8) have too few for their percentages to mean much.

## Future work

- Cover many more species using GBIF's bulk downloads and Parquet files
- Host the dashboard publicly
- Use a more detailed map with small islands and national waters

## Where things are

```
config/watchlist.yaml     the species to watch
src/gbif_quality/         the pipeline: download, parse, rules, map, quarantine, drift, health, report
scripts/                  commands to run (run_pipeline.py does everything)
dashboard/                the Streamlit app
schemas/                  the fields we expect from GBIF
tests/                    139 tests
published/                the small database the dashboard reads
reports/                  one Markdown report per scheduled run
docs/                     detailed notes for each stage
.github/workflows/        tests on every push + the scheduled run
```

Detailed notes: [1. first look at the data](docs/stage1_findings.md) · [2. raw storage](docs/stage2_raw_storage.md) · [3. validation rules](docs/stage3_validation.md) · [4. quarantine and reports](docs/stage4_quarantine_report.md) · [5. drift and freshness](docs/stage5_drift_freshness.md) · [6. schedule, tests and dashboard](docs/stage6_schedule_ci_dashboard.md) · [8. bulk scale: 4.78 million records](docs/stage8_bulk_scale.md) · [9. incremental: re-check only what changed](docs/stage9_incremental.md) · [10. dbt models and tests](docs/stage10_dbt.md) · [11. BigQuery](docs/stage11_bigquery.md) · [12. Airflow](docs/stage12_airflow.md)

## Data and license

Sightings come from [GBIF.org](https://www.gbif.org) and the organisations that publish through it; each dataset has its own license. Country borders are from [Natural Earth](https://www.naturalearthdata.com) (public domain). The code is under the [MIT License](LICENSE).
