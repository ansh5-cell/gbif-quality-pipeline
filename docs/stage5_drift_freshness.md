# Stage 5: schema drift, freshness and volume

Run with `python scripts/run_checks.py` (one command for Stages 3–5; `scripts/stage4_split_and_report.py` still works and does the same). It adds two sections to `reports/run_<run_id>.md` and two DuckDB tables: `run_schema_drift` and `run_species_health`.

## Schema drift

**The problem:** GBIF records have no single shape. One run has **211 different field names**, many on just one record, because every publisher sends its own set. Flagging every field that comes and goes would raise false alarms every run.

**The choice:**
- **Alerts only cover the 15 fields our code reads** (`USED_FIELDS` in `drift.py`: key, speciesKey, species, decimalLatitude/Longitude, coordinateUncertaintyInMeters, eventDate, individualCount, occurrenceStatus, basisOfRecord, recordedBy, countryCode, issues, sex, lifeStage).
- They're compared with a committed **expected schema** (`schemas/expected_schema.json`), built from the trusted baseline run `20261213T043138Z`. It stores each field's JSON type(s) and its **presence rate**, the share of records that have it. Presence rates matter because optional fields are normally missing a lot (`sex` is on 6% of records, `individualCount` on 36.5%). "Missing" only means drift when the rate **falls**.
- **Whole numbers and decimals both count as `number`**, so 1 vs 1.0 isn't drift.
- **New field names are `info`**, unless one looks like the replacement of a used field that went missing.
- The schema file only changes on purpose (`scripts/update_expected_schema.py --run-id …`), and the git diff shows exactly what changed. Comparing with a fixed contract, not just the previous run, means slow drift over many runs is still caught.

| check | when | severity |
|---|---|---|
| `dropped` | a used field is on 0% of records | alert |
| `renamed` | a used field dropped (or fell ≥ 10 pts) **and** a new field with a similar name (difflib ≥ 0.6) covers at least half of what was lost | alert |
| `type_change` | a used field arrives with a JSON type it never had | alert |
| `presence_drop` | a used field's presence fell by ≥ 10 percentage points | warn |
| `new_field` | a field name not in the baseline's 211 | info |

## Freshness

"New" = a GBIF key that wasn't in **any earlier successful run**. A fixed "nothing new today" check would be wrong for this watchlist: 9 whooping crane records arrive per day on average, but giant panda has 14 records since 2020, about one every five months. So each species gets its own **quiet-period limit**:

```
rate          = records since start_year / days since then
allowed quiet = ln(100) / rate      (at least 30 days)
```

At the species' usual rate, going that long with nothing new happens less than 1 time in 100 (Poisson). The 30-day floor is there because GBIF's big sources publish in batches (eBird monthly, iNaturalist about weekly), so a few quiet days are normal even for common species. Current limits: 30 days for the 6 common species; snow leopard 57, red panda 186, giant panda 836, axolotl 1,462.

## Volume

A run pulls *everything* since 2020, so a species' count should only grow. It's compared with the **median of earlier successful runs** (the median ignores one odd run; failed runs don't count):

| change | status | severity | likely meaning |
|---|---|---|---|
| no earlier run | no history | info | |
| 0 records | missing | alert | species failed or vanished |
| down ≥ 20% | big drop | alert | download/paging problem |
| down ≥ 5% | drop | warn | a dataset withdrawn |
| up ≥ 50% | jump | info | a big new dataset |

## Real results

Both real runs (`20261213T043138Z`, and `20261215T215457Z` two days later):
- **Schema drift: none.** No used field dropped, renamed or changed type, and no new field names.
- **Volume: ok** for every species (+0.0%; the same 48,449 records).
- **Freshness:** the first run is "first run" (everything is new). In the second, every species got **0 new records** in 2.7 days, which is well inside every limit, so nothing is stale.

That's honest but not a real test of the detectors, since two runs two days apart barely differ. The tests (`tests/test_drift.py`, `tests/test_health.py`) and the simulation below show they work.

## Simulated example (problems planted on purpose)

`python scripts/simulate_drift.py --run-id 20261213T043138Z` copies the real baseline run into a **throwaway** database (the real one is only read) as SIM1, then makes SIM2 "45 days later" with these planted problems: `coordinateUncertaintyInMeters` renamed to `coordinateUncertaintyMeters`, `individualCount` sent as text, `recordedBy` removed, 60% of tiger records and all axolotl records gone, and no new records. Its real output:

SIMULATED DATA: problems planted on purpose in a copy of run 20261213T043138Z

### Schema drift

| field | change | severity | detail |
|---|---|---|---|
| `coordinateUncertaintyInMeters` | renamed | **alert** | coordinateUncertaintyInMeters fell from 60.29% to 0.0% and new field coordinateUncertaintyMeters appeared on 58.56%: probably renamed |
| `individualCount` | type_change | **alert** | individualCount arrived as string on 17,678 records (expected number) |
| `recordedBy` | dropped | **alert** | recordedBy is on no records (baseline 97.54%) |

No field names that weren't in the baseline.

### Freshness and volume

**7 species need a look:** Loxodonta africana, Pongo abelii, Panthera tigris, Eretmochelys imbricata, Ambystoma mexicanum, Grus americana, Neomonachus schauinslandi.

| species | rows | volume vs earlier runs | new records | quiet for / allowed | freshness | newest sighting |
|---|---|---|---|---|---|---|
| Panthera uncia | 204 | ok (+0.0%) | 0 | 45 / 58 days | ok | 2026-09-26 |
| Loxodonta africana | 15,191 | ok (+0.0%) | 0 | 45 / 30 days | stale | 2026-11-30 |
| Ailuropoda melanoleuca | 14 | ok (+0.0%) | 0 | 45 / 850 days | ok | 2026-03-27 |
| Pongo abelii | 429 | ok (+0.0%) | 0 | 45 / 30 days | stale | 2026-11-27 |
| Panthera tigris | 1,404 | big drop (-60.1%) | 0 | 45 / 30 days | stale | 2026-11-19 |
| Ailurus fulgens | 63 | ok (+0.0%) | 0 | 45 / 189 days | ok | 2026-11-17 |
| Eretmochelys imbricata | 7,272 | ok (+0.0%) | 0 | 45 / 30 days | stale | 2026-11-30 |
| Ambystoma mexicanum | 0 | missing (-100.0%) | 0 |  | no records |  |
| Grus americana | 19,686 | ok (+0.0%) | 0 | 45 / 30 days | stale | 2026-11-29 |
| Neomonachus schauinslandi | 2,067 | ok (+0.0%) | 0 | 45 / 30 days | stale | 2026-11-28 |

"New" = GBIF key not in any earlier run. "Allowed" = how long this species can go with nothing new before that would happen less than 1 time in 100 at its usual rate (at least 30 days).

Everything planted was found, with nothing extra: snow leopard, giant panda and red panda stay "ok" after 45 quiet days, because their limits are longer than that.
