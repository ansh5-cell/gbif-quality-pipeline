# Stage 9: re-check only what changed

Stage 8 re-checks all 4.78 million records every time, in about 6 minutes. Most records don't change from one week to the next, so Stage 9 keeps a **state database** with every record's current verdict. When a new GBIF snapshot arrives, it re-checks only the records whose verdict could have changed.

| applying a week's changes to 4.8 million records | full re-check | incremental |
|---|---|---|
| records re-checked | 4,814,052 | **60,869** |
| time | 349 s | **7.8 s (45× faster)** |
| result differs from a full re-check | | **0 rows, in all 4 tables** |
| same snapshot applied again | | 0 re-checked, 3.7 s |

```bash
python scripts/stage9_apply_snapshot.py --key <download key>            # apply a snapshot
python scripts/stage9_apply_snapshot.py --key <download key> --verify   # ...and prove it
```

## Why GBIF makes this hard

- **There's no "changes since last week" feed.** Every bulk download is a full snapshot, so the pipeline has to work out the changes itself, by comparing snapshots.
- **The `lastInterpreted` date can't be used for that.** GBIF updates it every time it reprocesses a record, even when nothing in the record changed. The simulated week assumed about a million such records. The first real week had 263,894 records with a new date, and at least 200,836 of them had no other change.

## How it works: `src/gbif_quality/incremental.py`

**1. Fingerprint every record.**
- An MD5 hash of all its fields except `lastinterpreted`, computed in DuckDB. All 4.78 million take **2.6 seconds**.
- Fields are hashed in alphabetical order, so a file with the same columns in a different order gives the same fingerprints. (This came up for real, see below.)
- If GBIF adds a column, every fingerprint changes once and everything is re-checked, which is the right result.

**2. Compare with the state** to find the new, changed, removed and unchanged records.

**3. Work out what to re-check.** Most rules look at one record at a time, so a changed record only needs itself re-checked. Three rules look further:

| rule | depends on | re-checked when something changes |
|---|---|---|
| `possible_duplicate_sighting` | earlier records of the same *sighting* (species, place, date, observer, count) | the record itself, plus the **first two** records of its old and new sighting |
| `event_date_pileup` | how many records share a (dataset, date) across the whole download | every record whose (dataset, date) starts or stops being a pile-up |
| `duplicate_gbif_key` | the whole snapshot | GBIF keys must be unique, or nothing is applied |

Some changes affect more than one record:

- **A species' habitat or reviewed native range changes:** all of that species' records are re-checked.
- **The rule code or config changes:** everything is re-checked. The "ruleset" fingerprint is a hash of the files that decide verdicts: `rules.py`, `geo.py`, `native_ranges.yaml` and others.

**4. Write it all in one transaction:**
- Replace those records' rows in `verdicts`, `clean` and `quarantine`.
- Move removed records to `removed_records`, keeping their last verdict.
- Update the fingerprints and log the snapshot.

Before committing, the run checks that there's one verdict per record and that every record landed exactly once. If anything fails, it rolls back and the previous state is untouched. A test simulates a crash at the last step to prove this.

### The duplicate rule needs the most care

- A record is a repeat if an **earlier** record (smaller GBIF key) has the same sighting. So when one record is added, changed or removed, only the **first two** records of that sighting can change verdict: the second becomes the first, or stops being it.
- Each re-check batch must also contain the **first record** of every sighting it re-checks, so the rule has something to compare against.
  - Example: a date pile-up switches on in one dataset, while the first copy of the same sighting sits in another dataset.
  - There's a test for that case, and it fails if the first record is left out.
- This ties Stage 9 to exactly which fields the rule compares. So the sighting key is built from the same SQL the rule's columns come from (`bulk_parse.DUPLICATE_KEY_SQL`), and a test checks those keys are exactly `SAME_SIGHTING + SAME_ANIMAL`.

## Testing it on real data: a simulated week

**GBIF won't build a second snapshot yet.**
- Requesting the same download again a day later returned **the same download**: GBIF reuses an identical recent request.
- The matching record count was also unchanged at 4,778,040, because GBIF's index refreshes about weekly.

**So I made a test snapshot from the real records.** `scripts/stage9_make_test_snapshot.py` writes `data/bulk/<key>-sim1/` with a typical week of changes, using a fixed seed. The key ends in `-sim1`, so its results can't be mistaken for GBIF's.

| change | records | how |
|---|---|---|
| new | 40,000 | copies of real eBird, iNaturalist and Observation.org records (the busiest publishers), moved to December 2026 and nudged a few hundred metres |
| changed | 15,105 | 10,000 records get a new coordinate uncertainty, and 5,000 kelp-survey records get a real date instead of the pile-up date |
| removed | 3,988 | one small dataset withdrawn by its publisher, plus 3,000 random records |
| reprocessed only | ~1,000,000 | only `lastinterpreted` moves forward a week; **must count as unchanged** |

Results:
- It counted **0 of the million reprocessed records as changed**. Including `lastinterpreted` in the fingerprint would have counted all of them.
- With `--verify`, the state after applying Stage 8's snapshot and then this one is compared with checking this one from scratch. **0 rows differ** in `verdicts`, `clean`, `quarantine` and `records`.

## The first real week

On 24 Dec 2026 GBIF built a **new** download for the same request, key `0015457-261214114630708` ([DOI 10.15468/dl.qcxttj](https://doi.org/10.15468/dl.qcxttj)), because its index had refreshed since the 14 Dec snapshot.

| | records |
|---|---|
| in the new snapshot | 4,779,707 (1,667 more) |
| new | 1,680 |
| changed | 63,058 |
| removed | 13 |
| unchanged | 4,714,969 |
| **re-checked** (changed + new + records whose verdict could depend on them) | **66,868 (1.4%)** |

- **Applied in 7.4 s.** Checking everything from scratch takes about 5 minutes (284 s in Stage 8).
- **`--verify`: 0 differences** in `verdicts`, `clean`, `quarantine` and `records` between the incremental state and a full re-check.
- **A separate full Stage 8 check agrees too:** 1,926,848 passed, 1,062,601 warned, 1,790,258 rejected ([report](../reports/bulk_0015457-261214114630708.md)).
- **The `lastInterpreted` decision paid off for real.** 263,894 records came back with a new `lastInterpreted` date. At most 63,058 of them changed anything else, so at least **200,836** were only re-stamped by GBIF and were correctly left alone.
- What actually changed: `possible_duplicate_sighting` +2,804 (new records that repeat earlier ones), `introduced_population` +205, `land_species_at_sea` -37. The kelp survey's piled-up date didn't move.

Then dbt (58 models and tests, all pass), the BigQuery load (all 10 tables and every (species, verdict) count checked), and the dashboard file were rebuilt from it.

## Three things the real data caught

1. **A whole sighting is too much to re-check.**
   - The first version re-checked every record of a touched sighting. That was correct (0 differences), but it re-checked **1.8 million** records to handle 59,000 changes, and took 141 s instead of 349 s.
   - The kelp survey files up to **6,000 records under one sighting** (same place, date and team), and the simulated week touched most of them.
   - Re-checking only the first two records of each sighting brought it down to 60,869 records and 7.8 s.
2. **Column order.** The test snapshot came out with its columns in a different order, and the first fingerprint (a hash of the row as written) would have marked every record as changed. Fingerprints now hash fields alphabetically, and a test covers it.
3. **The tests needed testing too.** All 12 first tests passed on the first run, so I broke the logic on purpose four ways:
   - forgetting a record's old sighting;
   - forgetting removed records' sightings;
   - ignoring date pile-ups;
   - fingerprinting `lastinterpreted`.

   Each break made a test fail.

## The state database: `data/state/state.duckdb` (400 MB)

| table | one row per | what for |
|---|---|---|
| `records` | current record | fingerprint, sighting key, first seen, last changed |
| `verdicts` | current record | verdict, rules failed, which snapshot last checked it |
| `clean` | usable record | pass + warn, ready to model in Stage 10 |
| `quarantine` | flagged record | warn + reject, with reasons |
| `removed_records` | removed record | its last verdict and when it left (a soft delete: never lost) |
| `pileup_dates` | (dataset, date) | pile-ups at the last snapshot, to spot ones that switch on or off |
| `species_context` | species | habitat and native range used, to spot changes |
| `snapshots` | applied snapshot | counts, ruleset, full or incremental, seconds |

The state database isn't committed to git: it's rebuilt from the snapshots. Stage 11 loads its finished tables into BigQuery.

## Tests

`tests/test_incremental.py` has 17 tests. Each one builds two small snapshots that differ in one tricky way, and checks two things: that applying the first and then the second gives exactly the same state as checking the second from scratch, and that only the expected records were re-checked. The cases:

- nothing changed;
- only `lastinterpreted` changed;
- column order changed;
- a new repeat of an existing sighting;
- the first record of a pair removed;
- a record moving to another place;
- a new record that comes **before** the old first one;
- one change inside a 30-record sighting (re-checks 3);
- a date pile-up switching on;
- the cross-dataset first-record case;
- a habitat change;
- a rule change (full re-check);
- removed records keeping their last verdict;
- repeated GBIF keys (nothing applied);
- a crash before commit (nothing changed);
- the ruleset fingerprint;
- the sighting key matching the rule.

188 tests in total, about 6 seconds.

## Not done yet

- **One real week so far.** It changed 1.4% of records. A week in which a big publisher re-issues its dataset would re-check much more; it would still be correct, just slower.
- **No scheduling yet.** Stage 12 (Airflow) runs download → compact → apply each week.
