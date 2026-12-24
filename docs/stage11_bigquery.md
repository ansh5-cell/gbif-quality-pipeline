# Stage 11: the marts in BigQuery

Stage 10's dbt marts now also live in **BigQuery**, Google's cloud data warehouse, in a free **sandbox** project: `gbif-quality`, dataset `gbif_quality`, location US. Anyone with access can query 4.78 million verdicts with SQL, without the laptop.

```bash
python scripts/stage11_load_bigquery.py --project gbif-quality            # load + check
python scripts/stage11_load_bigquery.py --project gbif-quality --measure  # + bytes-read comparison
```

| | |
|---|---|
| tables loaded | 10 (the fact table, 2 dimensions, 7 summaries) |
| rows | 4,778,040 in `fct_record_quality` |
| size in BigQuery | 964 MB (uncompressed, as BigQuery counts it; the free tier is 10 GB) |
| time | about 70 s for export, upload and checks |
| check | every table's row count, and records per (species, verdict), match DuckDB exactly |
| cost | $0: loads are free, and queries are far under the free 1 TB a month |

## Signing in without a key file

The loader uses **Application Default Credentials**. You sign in once with `gcloud auth application-default login`: a browser window, your Google account, "Allow". Google stores a token in `~/.config/gcloud/`, outside the repository, and the BigQuery library finds it.

- **No service-account key file**, so there's nothing that could leak into git.
- **No password ever passes through the code.**
- **Not set up yet:** if the load later runs in GitHub Actions, the right way is Workload Identity Federation (short-lived tokens), not a key stored as a secret.

## What the sandbox allows, and how the design fits it

| sandbox limit | what it means | how this stage handles it |
|---|---|---|
| **no DML** (INSERT, UPDATE, DELETE, MERGE) | BigQuery can't change rows in place, so it can't run Stage 9's incremental updates | incremental work stays in DuckDB (Stages 9–10); BigQuery gets **finished tables**, replaced on each load (`WRITE_TRUNCATE`) |
| **tables expire after 60 days** | an unused table disappears | every load renews the expiry to 59 days, and the dataset's default is 60 days for new tables (see the note below) |
| **10 GB storage, 1 TB of queries a month** | | 964 MB stored; a typical query reads 8–70 MB |

Loading is a **load job**, not DML, so it's allowed and free.

- The marts are exported from DuckDB to Parquet (zstd).
- `rules_failed` arrives as a real list column (`STRING REPEATED`), thanks to `enable_list_inference`.

## Laying out the big table: measured, not guessed

BigQuery charges by the bytes a query **reads**, so how the table is stored decides what every query costs. My first layout was the textbook one: **partition by year, cluster by species, dataset and verdict**. Then I measured it against the alternatives, with four typical queries on the real table:

| layout | one species (rabbit) | one year (2025) | one dataset (eBird) | whole table |
|---|---|---|---|---|
| no layout | 70.5 MB | 70.5 MB | 181.6 MB | 32.2 MB |
| partition by year + cluster species, dataset, verdict | 28.6 | **6.8** | 169.2 | 32.2 |
| **cluster species, dataset, verdict (chosen)** | **6.9–8.4** | 70.5 | 181.6 | 32.2 |
| cluster dataset, species, verdict | 34.7 | 42.3 | 47.2 | 32.2 |

What the numbers showed:

- **Year partitions split every species seven ways.** The rabbit has records in every year from 2020 to 2026, so with year partitions a species query reads about 4× more than it needs to.
- **This pipeline's main question is "how good is the data for species X?"** (the dashboard, the per-species report). So the table is **clustered by species with no partitions**: species queries read **8× less** (70.5 → 8.4 MB). The price is that a query on one year alone saves nothing, and the table above says so.
- **Clustering only helps a filter on the first clustered column.** The dataset filter saved nothing in any layout that put species first, and moving dataset first cut it from 181.6 to 47.2 MB. A filter has to match the clustering order.
- **BigQuery's minimum charge is 10 MB per query.** The 8.4 MB species query was billed as 10.5 MB. Below that size, the layout no longer changes the price.
- **The measured species number varies a little** (6.9 MB on a test copy, 8.4 MB on the real table). BigQuery re-clusters newly loaded data in the background, so the docs give the range.

`--measure` reruns this comparison: it loads a copy without clustering, runs the four queries on both tables, then deletes the copy.

## Checks after every load

`stage11_load_bigquery.py` stops with an error unless BigQuery holds exactly what DuckDB does:

1. **Row counts for all 10 tables.**
2. **Records per (species, verdict) in the fact table**: 4,751 species × 3 verdicts, compared one by one. A load that dropped, duplicated or mixed up records would show here even if the total matched.

The headline numbers queried in BigQuery match Stage 8's report: 4,778,040 records, **40.31% pass, 62.53% usable**.

## Only real data goes in

Before loading, I rebuilt the state database and the marts from **the real GBIF snapshot only**. Stage 9's simulated week (40,000 made-up records) was still in them from testing, and it shouldn't be published. `agg_snapshot_history` in BigQuery has one row: the real snapshot, `is_simulated = false`.

## Tests

`tests/test_bigquery_load.py` (7 tests) needs no account and no network. It covers:

- the export;
- the comparison logic;
- the expiry renewal (59 days);
- the layout: species clustered first, at most 4 clustering columns, no partitioning;
- the load configs;
- a fake BigQuery client, which checks that each table is replaced and gets its expiry renewed.

## Not done yet

- **The load runs by hand.** Stage 12 (Airflow) puts download → compact → apply → dbt → BigQuery on a schedule.
- **The sandbox's 60-day limit means a pipeline that stops for two months loses its BigQuery tables.** They can always be reloaded from DuckDB in about a minute.

## Fixed later: renewing the expiry

The first reload, on 24 Dec 2026 after the first real weekly snapshot, failed on its second table: `403 … Table expiration time must be less than 60 days while in sandbox mode`. Each load had set the expiry to *now + 60 days*. That had worked for all 10 tables on 22 Dec, and it worked for the first table again that day.

I tried it by hand on the refused table: now + 59.9 days was refused, now + 59 days was accepted. Google doesn't document the exact rule, so renewals now use **59 days**, and a test pins it. The reload then passed every check: 10 tables, 4,779,707 records, every (species, verdict) count equal to DuckDB.

