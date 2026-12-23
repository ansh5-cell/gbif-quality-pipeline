# Stage 8: from 48,000 records to 4.78 million

Version 1 pulled ten named species through GBIF's search API, 300 records per request, which is about 48,000 records a day. That's fine for ten species, but the search API stops at 100,000 records per query, so it can't grow much further.

Stage 8 uses GBIF's **bulk download** instead. It covers **every Critically Endangered and Endangered animal, with records since 2020**, in one file.

| | v1 (search API) | v2 (bulk download) |
|---|---|---|
| scope | 10 hand-picked species | every CR/EN animal: **4,751 species** |
| records | ~48,000 | **4,778,040** |
| datasets | ~400 | **2,640** |
| how | 300 records per request, JSON | one asynchronous job, Parquet |
| checked in | ~10 s | **4.8 minutes, 2.8 GB of memory** (laptop) |
| citable | no | yes: [doi.org/10.15468/dl.vqghsm](https://doi.org/10.15468/dl.vqghsm) |

Results: [the bulk quality report](../reports/bulk_0011978-261214114630708.md).

## 1. Getting the file: `scripts/stage8_bulk_download.py`

```bash
python scripts/stage8_bulk_download.py --user <gbif username>
```

1. **Count first.** The script asks the search API how many records match. This number checks the file later.
2. **Request.** It sends `POST /v1/occurrence/download/request` with the filter in `config/bulk_download.yaml`:
   - kingdom Animalia;
   - IUCN category CR or EN;
   - year ≥ 2020;
   - format `SIMPLE_PARQUET`.
3. **Wait.** GBIF builds the file in the background, which took about an hour here. The script checks every 60 s for up to 12 hours, and stops on `FAILED`, `KILLED` or `CANCELLED`. If it's interrupted, `--key <download key>` picks the same job up again.
4. **Fetch.** It downloads to `<key>.zip.part`, resuming after a dropped connection. It checks the size, then renames the file and saves GBIF's metadata (DOI, record count) next to it.

**The password is never in the code, a file or the shell history.** The script reads `GBIF_USER` and `GBIF_PASSWORD` from the environment (for CI). On a Mac it reads the password from the Keychain, with `security find-generic-password -s gbif-api -a <user> -w`.

## 2. The "small files problem": `bulk_store.compact`

GBIF sent the 4.78 million records as **7,852 Parquet pieces** of about 65 KB each, and **one of them was empty (0 bytes)**, which DuckDB refuses to read. Every file costs a request and a footer read before any data comes out, so thousands of tiny files are slow. This is the classic "small files problem" of data lakes.

`compact()` skips empty pieces and rewrites the rest with DuckDB as one zstd-compressed file. It sorts by species, because the rules check one species at a time, so each batch reads one contiguous stretch.

| | GBIF's pieces | compacted |
|---|---|---|
| files | 7,852 (one empty) | 1 |
| size | 507 MB | **161 MB** |
| time to rewrite | | 6 s |
| `count(*)` over everything | | 0.1 s |

The original zip is never changed: it is the raw copy.

## 3. Same rules, in batches: `bulk_parse` + `bulk_validate`

As one pandas table, 4.78 million rows take about 3 GB, more while the rules run. So species are grouped into **batches of up to 500,000 records**. A species is never split, because the duplicate rules must see all of its records together. That gives 11 batches. Each batch goes through these steps:

```
read (DuckDB -> pandas) -> map columns -> 26 rules -> verdicts -> Parquet
```

The output is a small lake next to the download: `checked/verdicts/` (every record), `checked/clean/` (pass + warn) and `checked/quarantine/` (warn + reject, with reasons). Each batch is checked like v1: every record lands exactly once.

**What's different in the bulk file**

- **Columns are already typed.** Numbers arrive as numbers, so there's no JSON parsing.
- **`eventDate` is still text, in 18 different shapes.** Examples: `2023-11-30`, `2025-01-24T13:20`, `2021-05-07/2021-06-25`, `2020`. v1's parser handles them all. It runs once per **distinct** value: 725,000 of them, not 4.78 million.
- **`recordedBy` is a list.** It's joined into one value.
- **No `sex` or `lifeStage`.** `SIMPLE_PARQUET` doesn't include them, so they're left empty, and the duplicate rule compares fewer fields.
- **No IUCN category column,** even though the download is filtered on it.

**Habitat for 4,751 species** (`habitat.py`)

- v1 typed the habitat of its ten species by hand. Here it comes from GBIF's species profiles (marine, freshwater and terrestrial flags). Any "yes" counts, and the result is cached.
- Profiles cover **86% of records**. For classes that only live in the sea, such as starfish and corals, a class fallback fills the gap. Everything else stays `unknown` and the map rules skip it, so nothing is guessed.
- Spot checks: abalone, sea stars, corals and sharks come out marine; sturgeon freshwater; the rabbit and whooping crane land.
- The lookup is 4,751 calls. Calls retry, the cache is saved every 200 species, and a species that keeps failing becomes `unknown` and is retried on the next run. (The first attempt died on one 60-second timeout and lost everything.)

## 4. What the data showed: two new rules

### `event_date_pileup` (warn)

- **One dataset is 38% of the whole download.** A kelp-forest survey in California ("Monitoring and Evaluation of Kelp Forest Ecosystems in the MLPA Marine Protected Area Network") holds 1,839,371 records.
- **1,784,961 of them (97%) have the same date, 2023-11-30,** though the surveys ran from 2020 to 2023. That looks like a publishing date stored as the sighting date.
- The rule flags any exact date that covers **over 50% of its dataset with 1,000+ records**. It needs the whole download, because a dataset spans many species, so these counts are computed once in DuckDB, before the batches.
- On this download it fires for that one dataset only.

### `introduced_population` (warn)

- **The most-recorded "endangered" animal is the European rabbit: 344,278 records.** IUCN lists it as Endangered for its native range (Spain, Portugal, south-west France). But most records come from Britain, Australia and Chile, where it was introduced and is a pest.
- IUCN rates a species once, for the whole world, so those records are real rabbits but not part of the endangered population.

**GBIF's range data couldn't decide this on its own.** Three attempts, each checked against species I could verify:

| attempt | what went wrong |
|---|---|
| any source saying "introduced" in a country | flagged the rabbit in Portugal (its native range: the entries were the Azores and Madeira) and the Egyptian vulture in France, where it breeds (the RINSE registry also logs escaped and stray animals) |
| only GRIIS (the Global Register of Introduced and Invasive Species), only whole-country statements | missed the rabbit in Australia (GRIIS wrote it `iso:AU`), and flagged the **Mauritius fody in Mauritius**, the only country it lives in |
| — | GRIIS lists a species for a whole country even when it was only moved *within* it: the fody onto an islet, the maleo between Indonesian islands, the black rhino within South Africa. No filter can fix that. |

**So the rule uses `config/native_ranges.yaml`: native countries reviewed by a person, with a source for each.**

- It starts with three species: the rabbit, the long-tailed macaque and the grey crowned crane.
- A record is flagged if its species has a reviewed range and its country is outside it, or if the record itself says `establishmentMeans = introduced`.
- GRIIS isn't thrown away. The report lists its biggest **unreviewed candidates** (species, country, records), so a person can review the next ones.

Result: **304,236 records** flagged, almost all rabbits outside Iberia and France.

### Found by the existing rules

- **The same sturgeon-tracking dataset is published twice.** "Large Scale Movements of Sturgeon in the St. Lawrence River System" appears under two keys, with all 145,111 records identical. `possible_duplicate_sighting` caught the second copy, which is why the two copies show different pass rates.
- **37% of all records are "not detected".** In v1 it was under 1%. Survey datasets record absences: divers looked for abalone and didn't find any. These records are rejected, which is why abalone's usable rate is so low.
- **656,457 records have no class.** These are ray-finned fishes such as sturgeon and eels, which have no class in GBIF's backbone taxonomy. The report shows them as "(none given)".

## 5. Making it fit: 9.4 GB → 2.8 GB

The first full run worked but peaked at **9.4 GB of memory** on a 16 GB laptop. Measuring each step of the heaviest batch:

| step (482,940 records) | memory |
|---|---|
| read the batch | 1.8 GB |
| map columns | 2.1 GB |
| **rules through Pandera** | **5.5 GB** |

- **The cause was Pandera's failure report.** For a check on the whole table, Pandera lists each failing record **once per column**, so 890,000 failures became about 26 million rows.
- **The fix:** `run_rules` now uses Pandera for what it's best at, the column-type contract, and runs each rule's own function directly on the table.
- **Same answers:** the Stage 3 version is kept as `run_rules_with_pandera`. A test, and a check on 200,000 real records, show identical results, with the direct version **20–40× faster**.
- **Pandera's NA handling:** it counts NA ("can't tell", e.g. a species with no known habitat) as a pass, so the new code does the same explicitly. Mixed with failures, Pandera's report even had a row with no index.

**Second fix:** `geo.add_geo_columns` looped over every record in Python to compare its point with the country it names. About 95% of records are simply inside that country, so those are now settled for the whole table at once, and only the other 5% go through the loop.

| full run, 4,778,040 records | time | peak memory |
|---|---|---|
| first run | 8.0 min | 9.4 GB |
| rules without Pandera's failure report | 6.1 min | 2.9 GB |
| **+ in-country records settled at once** | **4.8 min** | **2.8 GB** |

## 6. Results

| | records | share |
|---|---|---|
| passed | 1,925,997 | 40.31% |
| warned (kept) | 1,061,785 | 22.22% |
| rejected | 1,790,258 | 37.47% |
| **usable** | **2,987,782** | **62.53%** |

- **v1 was 97.5% usable and v2 is 62.5%.** The data didn't get worse: v2 includes survey datasets, mostly absences.
- **Birds are 99.7% usable** (eBird, the Southern African Bird Atlas). **Sea snails are 7.1% usable** (the kelp survey).
- **At this scale, one dataset decides the headline number.** That's why the report breaks results down by class, species and dataset.

## Tests

`tests/test_bulk_pipeline.py` builds a tiny GBIF-style zip, with several pieces and one empty one as GBIF really sends. It runs compact → batches → rules → split → report, with no network. Other tests cover:

- the download client;
- the habitat and native-range rules;
- both new rules;
- the fast-vs-Pandera equivalence.

171 tests, about 4 seconds.

## Not done yet

- **Runs on a laptop only.** The scheduled GitHub run still uses v1's ten species. Moving the bulk path onto a schedule is Stage 12 (Airflow).
- **Re-checks everything every time.** Stage 9 makes it incremental: only new, changed or removed records.
- **Results are Parquet files, not a warehouse.** Stages 10–11 model them with dbt and load them into BigQuery.
