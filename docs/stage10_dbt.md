# Stage 10: dbt models over the state database

Stage 9 keeps every record's current verdict in a state database. Stage 10 turns that into **tested, documented tables** that a dashboard or a warehouse can use, with [dbt](https://docs.getdbt.com/): SQL models, tests and docs, run with DuckDB.

```bash
python scripts/stage10_dbt.py                 # build every model and run every test
python scripts/stage10_dbt.py --full-refresh  # rebuild the incremental model from scratch
python scripts/stage10_dbt.py docs            # the docs site, with lineage (dbt/target/index.html)
python scripts/stage10_build_seeds.py --key <download key>   # refresh the reference tables
```

| | |
|---|---|
| models | 15: 5 staging views and 10 marts (1 incremental, 9 tables) |
| seeds | 2: the 26 rules (generated from `rules.py`) and the names of all 2,640 datasets |
| data tests | 39: keys, accepted values, relationships, plus "every record lands once" and "summaries add up" |
| unit tests | 2: summary logic on hand-written rows |
| build + all tests, 4.8 million records | **0.9 s** |

## The models

```
state.duckdb (Stage 9, read-only) ──► stg_verdicts ─────────┐
                                     stg_rule_failures ─────┤
                                     stg_snapshots ─────────┤
                                     stg_species_context ───┤
GBIF snapshot (Parquet) ───────────► stg_occurrences ───────┤
seeds: rules, dataset_titles ───────────────────────────────┤
                                                            ▼
                     fct_record_quality (incremental)   dim_species   dim_datasets
                                                            │
                ┌──────────────┬──────────────┬─────────────┼──────────────┬─────────────┐
                ▼              ▼              ▼             ▼              ▼             ▼
       agg_overall     agg_species     agg_dataset     agg_rule      agg_class     agg_country
                                                         (+ agg_snapshot_history from stg_snapshots)
```

**Where the data comes from**
- **Read-only.** dbt attaches the state database read-only (`dbt/profiles.yml`) and writes its own `data/warehouse/marts.duckdb`. A bug in a model can't damage the verdicts.
- **The raw snapshot fills in fields the state database doesn't keep:** class, family, publisher, year. `stage10_dbt.py` reads which snapshot the state was last brought up to and passes it in (`--vars '{"snapshot": ...}'`), so the raw fields always come from the same snapshot as the verdicts.

**Rules shared by all the summaries**
- **Pass, warn and reject are counted in one macro** (`macros/quality_columns.sql`), so every summary computes its rates the same way.
- **Fishes get a class.** GBIF's backbone gives ray-finned fishes no class (656,000 records), so `dim_species.class_group` falls back to the order: "(Acipenseriformes)" for sturgeon.
- **`agg_rule_summary` lists every rule,** including the 10 that found nothing, by starting from the rules seed. A rule that finds nothing is information too.

## `fct_record_quality`: an incremental model

This is the main table: one row per current record, with its verdict, the rules it broke, and the fields to slice by. It follows Stage 9's pattern:

- **Each run takes in only the records the state database re-checked** since the table was last built: those whose snapshot was applied later. It replaces them with `delete+insert` on `gbif_record_key`.
- **A post-hook deletes records GBIF removed.**
- **`--full-refresh` rebuilds it from scratch,** and must give the same table.

That last point was tested on real data:

1. I rebuilt the state at Stage 8's snapshot and built dbt from it. The headline numbers match the Stage 8 report exactly: 40.31% pass, 62.53% usable.
2. I applied the simulated week (Stage 9) to the state.
3. dbt ran incrementally: `fct_record_quality` took in **exactly the 60,869 re-checked records**.
4. I compared the result with a `--full-refresh` build.

| table | rows | differences, incremental vs full rebuild |
|---|---|---|
| fct_record_quality | 4,814,052 | **0** |
| agg_species_quality | 4,750 | 0 |
| agg_dataset_quality | 2,638 | 0 |
| agg_country_quality | 243 | 0 |
| agg_class_quality | 54 | 0 |
| agg_rule_summary | 26 | 0 |
| agg_overall_quality | 1 | 0 |
| dim_species, dim_datasets | 4,750, 2,638 | 0 |

**Honest note: on DuckDB, the incremental build barely saves time.** The fact table takes 0.22 s incrementally and 0.46 s from scratch, and the whole build is about 3 s either way. DuckDB scans 4.8 million rows faster than dbt starts up. It's here because the pattern matters in the next stage: in **BigQuery** you pay for every byte a query scans, so rebuilding only what changed is what keeps a warehouse cheap.

## Tests

The data tests run on the real 4.8 million records on every `dbt build`. A failure stops the models that depend on it.

| test | checks |
|---|---|
| `unique` / `not_null` | every key, in staging and marts |
| `accepted_values` | verdicts are pass / warn / reject; habitats are land / marine / freshwater / both / unknown |
| `relationships` | every fact row has its species and dataset; every failed rule is in the rules seed; every verdict's snapshot is in the log |
| `every_record_lands_once` | fact rows = records in the state = records in the snapshot; clean + rejected = all; quarantine = warned + rejected |
| `summaries_add_up` | the species, dataset, class and country summaries each add up to the total |
| `between_0_and_100` | rates are percentages |

**Unit tests** (a dbt feature since 1.8) run a model on a few hand-written rows and compare it with the expected output:
- **`agg_species_quality`:** counts and rates, plus which rule fails most, with ties broken by name.
- **`agg_rule_summary`:** keeps rules that found nothing.

**A unit test caught a real bug on the first run:** DuckDB doesn't allow `QUALIFY` together with `GROUP BY ALL`. The model now names its group columns.

**CI also covers the project.** The state database isn't in git, so CI can't run `dbt build`. Instead, `tests/test_dbt_project.py` runs `dbt parse` on a copy of the project with no data at all. That catches broken SQL references, bad YAML or a missing model, and the test checks that all 15 models and both unit tests are there. `tests/test_rules.py` checks that the rules seed matches `rules.py`.

## Seeds

- **`rules.csv`** is generated from `rules.py` by `stage10_build_seeds.py`, never edited by hand, and a test fails if they drift apart.
- **`dataset_titles.csv`** names all 2,640 datasets from GBIF's dataset API, cached in `data/reference/dataset_titles.json`. The first build takes about 7 minutes; later builds take under a second.

## Not done yet

- **The dashboard still reads v1's database.** I removed a dbt "exposure" saying it uses these marts, because it doesn't yet.
- **The marts live in a local DuckDB file.** Stage 11 loads them into BigQuery.
