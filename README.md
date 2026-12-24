# GBIF endangered species data quality pipeline

[![Tests](https://github.com/ansh5-cell/gbif-quality-pipeline/actions/workflows/ci.yml/badge.svg)](https://github.com/ansh5-cell/gbif-quality-pipeline/actions/workflows/ci.yml) [![Open the dashboard](https://static.streamlit.io/badges/streamlit_badge_black_white.svg)](https://gbif-quality-pipeline-drfzdm5ebwuduucptvwqen.streamlit.app/)

**[Live dashboard: all 4.78 million records →](https://gbif-quality-pipeline-drfzdm5ebwuduucptvwqen.streamlit.app/)** (free hosting: if it's been asleep, click "wake up" and give it about 30 seconds)

This pipeline answers one question about public wildlife data from [GBIF](https://www.gbif.org) (the Global Biodiversity Information Facility): **how much of it can you trust?** It checks every record of an endangered animal against 26 quality rules. Usable records are kept, and the rest are quarantined with the reason.

It runs at two sizes:

| | **v2: every endangered animal** | **v1: daily watchlist** |
|---|---|---|
| scope | every Critically Endangered or Endangered animal with records since 2020 | 10 hand-picked species since 2020 |
| records | **4,779,707** from 4,751 species and 2,640 datasets | **48,812** |
| source | one GBIF bulk download (Parquet), [DOI 10.15468/dl.qcxttj](https://doi.org/10.15468/dl.qcxttj) (24 Dec 2026) | GBIF search API (JSON) |
| usable | **62.54%** (40.31% passed every rule) | **97.54%** (38.16% passed every rule) |
| full check | 4.8 min, 2.8 GB of memory, on a laptop | about 7 min on GitHub, including setup |
| incremental | **a real week of GBIF changes** (1,680 new, 63,058 changed, 13 removed): 66,868 records re-checked in **7.4 s** instead of about 5 min, **0 differences** from a full re-check | |
| modelled with | dbt: 15 models, 39 data tests, 2 unit tests | |
| warehouse | BigQuery: 10 tables, checked against DuckDB after every load | DuckDB file |
| scheduled by | Airflow DAG, weekly, local | GitHub Actions, daily at 06:17 UTC |

v2 is less usable than v1 because it includes survey datasets that record *absences*: places divers or rangers looked and found nothing. Those are 37% of v2's records, and they aren't sightings.

![Dashboard: headline numbers, rates over runs and records flagged per rule](docs/images/dashboard_top.jpg)

The dashboard above shows v1's daily runs. [See the whole dashboard](docs/images/dashboard.jpg), including the verdicts per species and the map.

## What the checks found (v2, 4.78 million records)

- **One survey is 38.5% of all records, and 97% of it has the same date.** A California kelp-forest survey holds 1,839,371 records; 1,784,961 of them say 2023-11-30, though the surveys ran from 2020. That looks like a publishing date stored as the sighting date. New rule: `event_date_pileup`.
- **The most-recorded "endangered" animal is the European rabbit** (344,506 records). It's Endangered only in its native Spain, Portugal and France. Most records come from Britain, Australia and Chile, where it was introduced. New rule: `introduced_population`, which uses reviewed native ranges; it flags 304,441 records.
- **The same sturgeon-tracking dataset is published twice,** with 145,111 identical records. The duplicate rule catches the second copy.
- **Birds are 99.75% usable** (mostly eBird). **Sea snails are 7.14% usable** (mostly the kelp survey's absences).

Full results: [the bulk quality report](reports/bulk_0015457-261214114630708.md) (the first snapshot's: [14 Dec](reports/bulk_0011978-261214114630708.md)).

**The first real weekly update** (14 → 24 Dec 2026): GBIF's new download had 1,667 more records. Fingerprints found 1,680 new, 63,058 changed and 13 removed. With the records whose verdict could depend on those, 66,868 records (1.4%) were re-checked, in 7.4 s. A full re-check from scratch gave exactly the same verdicts, clean and quarantine tables (`--verify`: 0 differences), and so did a separate full Stage 8 check. Details: [Stage 9](docs/stage9_incremental.md#the-first-real-week).

## How it works

```mermaid
flowchart LR
    subgraph v2 ["v2: weekly, Airflow"]
        BULK["GBIF bulk download<br/>Parquet, 4.78M records"] --> COMPACT["compact<br/>7,852 files → 1"]
        COMPACT --> STATE["state database<br/>re-check only what changed"]
        STATE --> DBT["dbt models + 39 data tests"]
        DBT --> BQ["BigQuery<br/>checked against DuckDB"]
    end
    subgraph v1 ["v1: daily, GitHub Actions"]
        API["GBIF search API<br/>10 species"] --> RAW["raw JSON, never edited"]
        RAW --> SPLIT["clean / quarantine<br/>+ drift, freshness, volume"]
        SPLIT --> DASH["report + Streamlit dashboard"]
    end
    RULES(["26 quality rules<br/>pandas + Pandera types + shapely"]) -.-> STATE
    RULES -.-> SPLIT
```

Every record gets one verdict:
- **pass:** broke no rule;
- **warn:** usable, with a caution, for example a location blurred to 30 km to protect the animal;
- **reject:** can't be trusted as a sighting, for example no coordinates, or a survey that did *not* find the animal.

**v2, step by step** (the Airflow DAG in [`orchestration/dags/`](orchestration/dags/gbif_quality_pipeline.py)):
1. **Request** a bulk download of every CR/EN animal since 2020, then **wait** for GBIF to build it (about an hour) and **fetch** it.
2. **Compact** GBIF's 7,852 Parquet pieces into one file (507 MB → 161 MB).
3. **Apply the snapshot.** Each record is fingerprinted, and only records that are new or changed, or whose verdict depends on one that changed, are re-checked. It all happens in one transaction, so a crash changes nothing.
4. **Build with dbt:** a fact table, dimensions and 7 summaries, with 39 data tests. A failed test stops the run before anything is published.
5. **Load into BigQuery,** then compare every table and every (species, verdict) count with DuckDB.

**v1, step by step** ([`scripts/run_pipeline.py`](scripts/run_pipeline.py), daily on GitHub Actions):
1. **Download** every record since 2020 for each species in [`config/watchlist.yaml`](config/watchlist.yaml).
2. **Store** it exactly as GBIF sent it.
3. **Check** every record and **split** it into `clean_sightings` and `quarantine_sightings`.
4. **Compare with earlier runs:** did fields change, did a species stop getting new records, did the count drop?
5. **Publish** a report (committed) and the database (kept in the `data-latest` release, not in git).

## Quick start (Mac)

```bash
git clone https://github.com/ansh5-cell/gbif-quality-pipeline.git
cd gbif-quality-pipeline
python3.14 -m venv .venv          # a private Python just for this project
source .venv/bin/activate
pip install -r requirements.txt
pytest                            # about 210 tests, under 10 seconds, no internet needed
```

**v1:** download fresh data and run every check (about 6 minutes, no account or key needed), then open the dashboard:

```bash
python scripts/run_pipeline.py
DASHBOARD_DB=data/warehouse.duckdb streamlit run dashboard/app.py
```

To see the scheduled runs' database instead, get it from the release (needs the [GitHub CLI](https://cli.github.com), signed in), then run `streamlit run dashboard/app.py`:

```bash
python scripts/published_db.py download
```

**v2** needs a free GBIF account. The bulk download is 337 MB, and the full check needs about 3 GB of memory.

```bash
python scripts/stage8_bulk_download.py --user <gbif username>   # request, wait, download
python scripts/stage9_apply_snapshot.py --key <download key>     # check (incrementally after the first time)
python scripts/stage10_dbt.py                                    # dbt models + tests
python scripts/stage11_load_bigquery.py --project <gcp project>  # optional: BigQuery sandbox
```

Or run all of it on a schedule with Airflow: [`docs/stage12_airflow.md`](docs/stage12_airflow.md).

**v2 dashboard,** with no download needed: it reads the committed summary file `published/marts_v2.duckdb` (3.9 MB).

```bash
streamlit run dashboard/app.py
```

It shows all 4.78M records: the findings, a search over 4,751 species, verdicts by animal group and by year, every rule, and the datasets. The v1 page appears too if you have the daily database (`python scripts/published_db.py download`).

## v1 results from real runs

| run | records | passed | warned | rejected | pass rate | usable rate |
|---|---|---|---|---|---|---|
| `20261213T043138Z` | 48,449 | 18,613 | 28,634 | 1,202 | 38.42% | 97.52% |
| `20261215T215457Z` | 48,449 | 18,613 | 28,634 | 1,202 | 38.42% | 97.52% |
| `20261219T022930Z` (first on GitHub) | 48,812 | 18,627 | 28,983 | 1,202 | 38.16% | 97.54% |
| `20261222T142030Z` | 48,812 | 18,627 | 28,983 | 1,202 | 38.16% | 97.54% |
| `20261223T140052Z` (latest) | 48,812 | 18,627 | 28,983 | 1,202 | 38.16% | 97.54% |

*Pass rate* = records that broke no rule. *Usable rate* = passed + warned.

What the data showed:

- **Most warnings are deliberate.** 27,964 records (57%) have a location known only to within more than 10 km. Most come from iNaturalist, which hides the exact location of threatened species to protect them. That's why the pass rate looks low while the usable rate is high.
- **Rejects:** 977 records have no coordinates, and 225 are surveys that looked for the animal and did *not* find it.
- **The third run found 367 new sightings**, led by African elephants (184), hawksbill turtles (72) and whooping cranes (63). 4 earlier records were gone.
- **No schema drift, volume drops or stale species** in any run. To show those checks do work, [a simulation](docs/stage5_drift_freshness.md#simulated-example-problems-planted-on-purpose) plants problems in a copy of the data, and all of them are caught.

[Read the report for the latest run](reports/run_20261223T140052Z.md).

## The 26 rules

| rule | severity | what it catches | v1 latest run | v2 (24 Dec) |
|---|---|---|---|---|
| **Missing values** | | | | |
| `species_missing` | reject | no species name | 0 | 0 |
| `latitude_missing` | reject | can't be placed on a map | 977 | 19,061 |
| `longitude_missing` | reject | can't be placed on a map | 977 | 19,061 |
| `event_date_missing` | reject | no date | 0 | 0 |
| **Types and ranges** | | | | |
| `latitude_not_a_number` | reject | unreadable latitude | 0 | 0 |
| `longitude_not_a_number` | reject | unreadable longitude | 0 | 0 |
| `latitude_out_of_range` | reject | outside -90 to 90 | 0 | 0 |
| `longitude_out_of_range` | reject | outside -180 to 180 | 0 | 0 |
| `event_date_unparseable` | reject | not a real date | 0 | 0 |
| `event_date_in_future` | reject | after today | 0 | 0 |
| `event_date_imprecise` | warn | only the month or year is known, or a long range | 2,435 | 49,835 |
| `individual_count_invalid` | warn | animal count isn't a whole number above 0 | 0 | 9,911 |
| `coordinate_uncertainty_large` | warn | location known only to within more than 10 km | 27,964 | 282,423 |
| **Duplicates** | | | | |
| `duplicate_gbif_key` | reject | the same record twice in one run | 0 | 0 |
| `possible_duplicate_sighting` | warn | same species, place, date and observer as an earlier record | 1,216 | 280,397 |
| **Meaning** | | | | |
| `zero_zero_coordinates` | reject | exactly (0, 0), a common placeholder | 0 | 20 |
| `not_detected` | reject | a survey that did not find the animal | 225 | 1,770,930 |
| `wrong_species` | reject | filed under a different species than requested | 0 | 0 |
| `not_a_field_record` | warn | museum specimen, lab sample or citation | 307 | 92,713 |
| **Map** | | | | |
| `land_species_at_sea` | warn | land animal at sea, up to 50 km past the allowance | 1 | 1,966 |
| `land_species_far_at_sea` | reject | land animal at sea, over 50 km past the allowance | 0 | 285 |
| `marine_species_far_inland` | warn | sea animal well inland | 21 | 368 |
| `country_coordinate_mismatch` | warn | not in or near the country the record names | 0 | 9,379 |
| `coordinates_swapped_or_negated` | warn | swapping or flipping the coordinates would fix it | 0 | 483 |
| **Added for v2** | | | | |
| `event_date_pileup` | warn | one exact date covers over half of a dataset with 1,000+ records | n/a | 1,784,961 |
| `introduced_population` | warn | outside the species' reviewed native range, or marked introduced | n/a | 304,441 |

One record can break several rules. The two v2 rules need data v1 doesn't have (a whole download; reviewed native ranges). The rules at 0 are guards: GBIF already cleans a lot, and these would catch it if that changed. The allowance is 10 km, or the record's own stated uncertainty if that's larger.

## Design decisions

- **Search by GBIF's species key, not by name.** Names have synonyms: GBIF files "Panthera uncia" under "Uncia uncia". The accepted key finds every record, whichever name was used.
- **Never edit the raw data.** It's saved before anything else happens, so a bug in a later step can be fixed and re-run without downloading again. Loading the same file twice doesn't create duplicates.
- **Warn instead of reject when a record is still useful.** Rejecting blurred locations would throw away most sightings of the animals this project is about.
- **Split big downloads.** GBIF gets very slow past record 10,000 of a search, so larger species are fetched year by year (and month by month if needed). Each page also has a total time limit, after one response trickled in so slowly that a run hung.
- **Only watch the fields the code uses.** A run has over 200 field names, because every publisher sends its own set. Drift alerts cover the 15 the pipeline reads, and compare how often each is filled in, since some are normally missing.
- **Each species gets its own freshness limit.** Whooping cranes get several records a day and giant pandas about two a year, so one limit can't fit both. Limits run from 30 days to about 4 years.
- **Keep history, not everything.** The daily database keeps all the summaries but only the newest run's sightings, about 7 MB instead of 60 MB for two runs.
- **Keep the daily database out of git.** Git stores every version of a binary file forever, and the daily commit grew the repository by about 1.7 MB a run. Since Stage 13 the file lives in the `data-latest` GitHub Release and is replaced each run. Only the small text report is committed.
- **GitHub Actions for v1, Airflow for v2.** v1 is one 7-minute job a day, and a workflow file does that with no server. v2 waits about an hour for GBIF, needs about 3 GB of memory, and has a quality gate before publishing, which is what an orchestrator is for.

**v2 (Stages 8–12)**

- **Bulk download instead of the search API.** The search API stops at 100,000 records per query. The bulk download is one request, already typed (Parquet), and citable with a DOI.
- **Compact the small files.** GBIF sent 7,852 pieces of about 65 KB, one of them empty. One sorted, zstd-compressed file is 161 MB and reads in one pass.
- **Batches by species, never splitting one.** The duplicate rules need all of a species' records together. Measuring memory found Pandera's failure report was the cost (9.4 GB). The rules now run directly, with identical results (tested) and 20–40× faster, so the peak is 2.8 GB.
- **Fingerprint records, ignoring `lastInterpreted`.** GBIF has no change feed, and it bumps that field whenever it reprocesses a record: in the first real week, 263,894 records got a new date, and at least 200,836 of them had no other change. Fingerprints are MD5 hashes of every other field, in alphabetical order, so column order doesn't matter.
- **Prove incremental equals full.** `--verify` compares the incremental result with checking from scratch: 0 differences. dbt's incremental build is compared with `--full-refresh` the same way.
- **BigQuery layout chosen by measuring.** Year partitions split every species seven ways. Clustering by species with no partitions made a species query read 8.4 MB instead of 70.5 MB.
- **Reviewed native ranges, not raw reference data.** GBIF's distribution data flagged the rabbit in Portugal (its native range) and the Mauritius fody in Mauritius (the only place it lives), so `introduced_population` uses ranges a person reviewed.

## Tools

| tool | why |
|---|---|
| Python, pandas | reading and reshaping the records |
| DuckDB | a full SQL database in one file, with no server; reads Parquet directly |
| Parquet | GBIF's bulk format: columnar, typed, compressed |
| Pandera | the column-type contract on every batch |
| shapely + Natural Earth | is this point on land, and in which country? |
| dbt (dbt-duckdb) | SQL models with tests, docs and lineage |
| BigQuery (sandbox) | the cloud warehouse: anyone with access can query 4.78M rows |
| Airflow | the weekly v2 schedule, with a sensor, retries and a quality gate |
| GitHub Actions | the tests on every push, and the daily v1 run |
| Streamlit + Altair | the dashboard: v2 (4.78M records, hostable) and v1 (daily) pages |
| pytest | about 210 tests that never touch the network, plus 6 Airflow DAG tests |

## Known limitations

- **The daily run can start late.** It's set for 06:17 UTC. GitHub delays scheduled jobs when it's busy: the first automatic run, on 19 December 2026, succeeded but started about 6 hours late.
- **`possible_duplicate_sighting` is mostly false alarms.** Wildlife surveys often file each animal separately, which looks like a duplicate. That's why it only warns.
- **The map is coarse.** The 1:50m borders leave out small islands, so a point on one reads as "at sea". They also have no national waters, so country checks only apply on land.
- **The pass rate mostly measures location blurring**, so the usable rate and the rule counts say more about quality.
- **v1 covers ten species since 2020.** Giant panda (14 records) and axolotl (8) have too few for their percentages to mean much.
- **v2 has been through one real week so far** (plus a simulated one). The real one changed 1.4% of records; a week with a big dataset republished would re-check far more.
- **v2 runs on a laptop.** Airflow is local, and BigQuery is the free sandbox, whose tables expire 60 days after the last load.
- **Native ranges are reviewed for three species.** The report lists the biggest unreviewed candidates.

## Future work

- Run v2 on a hosted scheduler, with alerts when a run fails
- Use a more detailed map with small islands and national waters

## Where things are

```
config/                   watchlist (v1), bulk download filter and reviewed native ranges (v2)
src/gbif_quality/         the pipeline: download, parse, rules, map, quarantine, drift, bulk, incremental, BigQuery
scripts/                  commands to run (run_pipeline.py for v1; stage8_… to stage11_… for v2)
dbt/                      dbt project: staging models, marts, tests, seeds
orchestration/            Airflow DAG, its tests, and run_local.sh
dashboard/                the Streamlit app (v2 page + v1 page)
published/                marts_v2.duckdb: the v2 summaries the dashboard reads
schemas/                  the fields we expect from GBIF
tests/                    about 210 tests, no network
reports/                  one Markdown report per scheduled run, plus the v2 bulk report
docs/                     detailed notes for each stage
.github/workflows/        tests on every push + the daily v1 run
```

Detailed notes: [1. first look at the data](docs/stage1_findings.md) · [2. raw storage](docs/stage2_raw_storage.md) · [3. validation rules](docs/stage3_validation.md) · [4. quarantine and reports](docs/stage4_quarantine_report.md) · [5. drift and freshness](docs/stage5_drift_freshness.md) · [6. schedule, tests and dashboard](docs/stage6_schedule_ci_dashboard.md) · [8. bulk scale: 4.78 million records](docs/stage8_bulk_scale.md) · [9. incremental: re-check only what changed](docs/stage9_incremental.md) · [10. dbt models and tests](docs/stage10_dbt.md) · [11. BigQuery](docs/stage11_bigquery.md) · [12. Airflow](docs/stage12_airflow.md) · [13. repository growth](docs/stage13_repo_growth.md) · [14. dashboard for all 4.78M records](docs/stage14_dashboard_v2.md)

## Data and license

Sightings come from [GBIF.org](https://www.gbif.org) and the organisations that publish through it; each dataset has its own license. Country borders are from [Natural Earth](https://www.naturalearthdata.com) (public domain). The code is under the [MIT License](LICENSE).
