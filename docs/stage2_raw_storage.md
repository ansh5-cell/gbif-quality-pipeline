# Stage 2: raw JSON + DuckDB raw table

Run with `python scripts/stage2_ingest.py` on 2026-12-12 (US Central). It took about 2.5 minutes for all 10 species.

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
- **Cap of 5,000 records per species** (`max_records_per_species` in `config/watchlist.yaml`). Change it, or pass `--max-records`, to pull more.
- **gzip:** 146 MB of raw JSON per run became 5.5 MB.

## First full run

```
species                         records  with coords   GBIF total
Loxodonta africana                 5000         4325        15191  (capped)
Eretmochelys imbricata             5000         4921         7272  (capped)
Grus americana                     5000         4974        19686  (capped)
Panthera tigris                    3515         3472
Neomonachus schauinslandi          2067         2052
Pongo abelii                        429          416
Panthera uncia                      204          187
Ailurus fulgens                      63           57
Ailuropoda melanoleuca               14           14
Ambystoma mexicanum                   8            3
total                             21300
```

basisOfRecord across all 21,300: HUMAN_OBSERVATION 20,370 · MACHINE_OBSERVATION 683 · PRESERVED_SPECIMEN 164 · MATERIAL_SAMPLE 80 · MATERIAL_CITATION 3.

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
