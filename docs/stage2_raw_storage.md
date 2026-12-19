# Stage 2: raw JSON + DuckDB raw table

Run with `python scripts/stage2_ingest.py` on 2026-12-12 (US Central). With no cap, a full run of all 10 species took about 6 minutes and loaded 48,449 records.

## What a run produces

```
data/raw/<run_id>/<species>.json.gz   exactly what GBIF sent, gzip-compressed
data/warehouse.duckdb                 tables: runs, raw_occurrences
```

`run_id` is the UTC start time, e.g. `20261213T002617Z`. `data/` is in `.gitignore`: running the pipeline rebuilds it.

### Table `runs`: one row per run

| column | meaning |
|---|---|
| run_id | UTC start time |
| started_at / finished_at | timestamps |
| status | `running` → `success`, `partial` (some species failed) or `failed` |
| species_count / record_count | what got loaded |

### Table `raw_occurrences`: one row per GBIF record per run

| column | meaning |
|---|---|
| run_id, species_key, searched_name | which run and species |
| gbif_record_key | the record's own `key` (NULL if missing) |
| fetched_at, source_file | lineage: when it was downloaded, and from which raw file |
| record | the **whole** record as JSON |

## Design decisions

- **Keep the whole record as JSON instead of fixed columns.** Stage 1 found 154 different fields, and different publishers send different ones. Fixed columns would either break or silently drop data when GBIF adds a field. Stage 3 pulls out the fields it checks, e.g. `record->>'decimalLatitude'`.
- **Save the raw file before loading it.** If a later stage has a bug, we can rebuild from the files without downloading again.
- **Loading is idempotent.** Reloading the same run + species deletes and re-inserts inside one transaction, so you never get duplicates or half-loaded data.
- **Each run is kept separately** (append-only by run_id). That's what lets Stage 5 compare runs for drift, freshness and volume.
- **One species failing doesn't stop the run.** The run is marked `partial` and the script exits with code 1.
- **No cap: every record since `start_year` is pulled.** The first version capped runs at 5,000 records per species, which silently left out two-thirds of the elephant and whooping crane records, so the cap was removed. For a quick test run, pass `--max-records 500`. (GBIF itself won't page past 100,000 records per search; no watchlist species is near that.)
- **A whole page download must finish within 2 minutes** (`MAX_SECONDS_PER_REQUEST` in `gbif_client.py`), or it's retried. `requests`' own timeout only limits the gap *between* chunks of data, and on the first uncapped run a GBIF response trickled in so slowly that the run hung for 10+ minutes without ever timing out.
- **Big species are split by year.** Measured: GBIF pages past record 10,000 crawl (90 s for a sixth of a page, vs ~2 s normally). So any species with more than 10,000 records is fetched with one search per year, and a year with more than 10,000 with one search per month. The result is the same records, with no search paging past 10,000. Elephant and whooping crane use this.
- **gzip:** raw JSON shrinks about 26x (146 MB → 5.5 MB for 21,300 records).

## First full run (no cap)

Run `20261213T043138Z`: status=success, 6 min 15 s, 0 retries. Raw folder 13 MB.

```
species                         records  with coords   GBIF total
Grus americana                    19686        19635        19686  (split by year)
Loxodonta africana                15191        14472        15191  (split by year)
Eretmochelys imbricata             7272         7164         7272
Panthera tigris                    3515         3472         3515
Neomonachus schauinslandi          2067         2052         2067
Pongo abelii                        429          416          429
Panthera uncia                      204          187          204
Ailurus fulgens                      63           57           63
Ailuropoda melanoleuca               14           14           14
Ambystoma mexicanum                   8            3            8
total                             48449   (48,449 distinct GBIF keys: no duplicates)
```

basisOfRecord across all 48,449: HUMAN_OBSERVATION 47,439 · MACHINE_OBSERVATION 700 · PRESERVED_SPECIMEN 208 · MATERIAL_SAMPLE 96 · MATERIAL_CITATION 3 · OCCURRENCE 3.

Worth a look in Stage 3: giant panda (14) and axolotl (8) are surprisingly low for well-known animals. Both names matched GBIF exactly (ACCEPTED), so this is probably real. Zoo and pet sightings are mostly kept out of GBIF, and wild sightings of these species are rare. Axolotl has coordinates on only 3 of its 8 records.

## Try it yourself

```bash
python - <<'PY'
import duckdb
con = duckdb.connect("data/warehouse.duckdb", read_only=True)
print(con.sql("SELECT * FROM runs"))
print(con.sql("""
    SELECT record->>'countryCode' AS country, count(*) AS n
    FROM raw_occurrences
    WHERE searched_name = 'Panthera tigris'
    GROUP BY country ORDER BY n DESC LIMIT 5
"""))
PY
```
