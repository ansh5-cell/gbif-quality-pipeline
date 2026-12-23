# Stage 14: a dashboard for all 4.78 million records

The Stage 6 dashboard shows v1's 10 species. Stage 14 adds a page for **v2: every Critically Endangered and Endangered animal**, built from the dbt marts (Stage 10), with the same numbers as the BigQuery tables (Stage 11). It's made to be **hosted online** as a public link.

```bash
streamlit run dashboard/app.py
```

The app has two pages:

| page | data | where it shows |
|---|---|---|
| **All endangered animals** (default) | `published/marts_v2.duckdb` (committed): 4,778,040 records, 4,751 species, 2,640 datasets | everywhere, including the hosted app |
| **Daily watchlist (10 species)** | `published/warehouse.duckdb`, the v1 page unchanged | **only where that file exists** |

**Why the v1 page isn't online.** Since Stage 13, the daily database lives in a release of the repository, not in git. The repository is private, so the hosted app could only download it with a GitHub token stored on the hosting service. We decided against storing one. So `app.py` lists the v1 page only when the file is there: on your own computer after `python scripts/published_db.py download`, or after running the v1 pipeline. Online there is one page, and the sidebar is hidden.

**No links to the repository.** It's private, so a link would show visitors a 404. The page links only to GBIF and to the download's DOI.

## What the v2 page shows

1. **Headline numbers:** usable 62.5%, passed every rule 40.3%, warned and rejected counts.
2. **What the checks found:** the kelp survey's piled-up date, the introduced European rabbit, and the sturgeon dataset published twice. Their numbers are read from the data, not typed in.
3. **"How good is the data for one species?"** You search 4,751 species and see the verdict split, the animal group, the habitat, and every rule its records broke.
4. **By animal group:** the 15 biggest groups, plus "Other", sorted by usable share. Birds are at the top (eBird), sea snails at the bottom (the kelp survey).
5. **By year:** 2023 towers over the other years, because of the kelp survey's piled-up date.
6. **Records flagged per rule:** all 16 rules that fired, plus the 10 that found nothing, named in a caption.
7. **Datasets** (searchable), **countries**, the **snapshots** applied (Stage 9), and table views of the charts.

The colours are the v1 page's status colours (pass green, warn yellow, reject red), and every chart has a legend and a hover tooltip.

## Why a published file and not a live BigQuery connection

A hosted app reading BigQuery needs Google credentials stored on the hosting service, usually a service-account key file. This project has avoided key files so far (Stage 11 uses a browser sign-in), and a public app would also spend the BigQuery quota on every visit.

So `scripts/stage14_publish_marts.py` writes **`published/marts_v2.duckdb`, 3.7 MB**. It holds:
- every summary and dimension table from the marts;
- two small breakdowns of the fact table: year × group × verdict (748 rows) and species × rule (9,532 rows).

The **4.78-million-row fact table is left out.** It stays in DuckDB and BigQuery.

The file is committed, so the hosted app has no server, no credentials, and nothing secret online. Stage 13 took v1's *daily* 7 MB file out of git for growing history. This file is smaller (3.7 MB) and changes at most weekly, when someone commits a new v2 build, which is a deliberate, much slower growth. If that ever matters, it can move to a release the same way.

**The file is checked before it replaces the old one.**
- It's written to a temporary file first.
- Every breakdown (species, dataset, group, country, year) must add up to the overall record count, and every species must have a summary.
- If anything doesn't add up, the old published file stays as it was.

A test plants a missing record and checks that the old file survives.

**Airflow refreshes it.** The DAG gains a step, `publish_dashboard_data`, after `dbt_build` and next to `load_bigquery`. So the file is only rewritten from tested marts. Committing it is left to a person.

## Hosting: Streamlit Community Cloud

- **Free.** It runs the app from this GitHub repo and redeploys on every push to `main`.
- **`dashboard/requirements.txt`** lists only what the app needs (Streamlit, Altair, pydeck, DuckDB, pandas). The service uses the requirements file next to the app, so it doesn't install dbt, BigQuery or shapely.
- **DuckDB must be 2.x** to read the published files.
- **Python 3.13** is fine. The dashboard code doesn't need 3.14.

Deploying (done once, by the repo's owner):
1. Go to share.streamlit.io, sign in with GitHub, and allow it to read the repository.
2. **Create app → Deploy a public app from GitHub:**
   - repository `ansh5-cell/gbif-quality-pipeline`;
   - branch `main`;
   - main file `dashboard/app.py`.
3. Under **Advanced settings**, choose Python 3.13, then click **Deploy**.

## Tests

`tests/test_dashboard_data_v2.py` (10 tests) builds a tiny marts database by hand, publishes it, and checks:

- the fact table is left out;
- the breakdowns add up, and a file that doesn't add up is refused with the old file kept;
- the species picker and the per-species rules;
- verdict shares add to 100%;
- small groups fold into "Other";
- the findings are read from the data;
- simulated snapshots are hidden;
- the dataset search works;
- the committed file has every table the page reads.

I broke the code on purpose twice: once skipping the add-up check, once showing simulated snapshots. Each break failed a test.

I also checked the app in a browser: both pages, every chart, and the tables. Two fixes came from that:
- The rule chart's sort order is now explicit: Altair drops `sort="-x"` when the bar and label layers are combined.
- Big counts show as "1.06M", so the headline numbers fit their columns.

## Not done yet

- **The v2 page has no map.** The published file has no coordinates (that would be the 4.78M-row fact table), and a country map needs border shapes in the app. The countries table stands in for now.
- **Refreshing the hosted data takes a commit:** run the pipeline, then commit `published/marts_v2.duckdb`.
