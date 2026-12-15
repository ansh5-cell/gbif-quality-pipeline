# Stage 4: quarantine split + per-run quality report

Run with `python scripts/stage4_split_and_report.py` (about 9 seconds per run). It runs Stage 3's checks, splits the run, saves the tables and writes `reports/run_<run_id>.md`.

## Where each record goes

| verdict | `clean_sightings` | `quarantine_sightings` |
|---|---|---|
| pass | yes (`warnings` = empty) | no |
| warn | yes (`warnings` lists the rules) | yes, severity `warn` |
| reject | no | yes, severity `reject` |

- **`clean_sightings`** has tidy typed columns: species, latitude/longitude, `event_date` (DATE) with its `date_precision`, country, basis of record, observer, count, `verdict` and `warnings`.
- **`quarantine_sightings`** keeps the **original GBIF record** (JSON), every rule it broke (`rules_failed`, a list), a readable `reasons` line, the severity, `run_id` and `quarantined_at`.
- **"Not detected" survey records** are rejects under rule `not_detected`, so they're never lost:
  `SELECT * FROM quarantine_sightings WHERE list_contains(rules_failed, 'not_detected')`
- **Nothing lost, nothing counted twice:** the split checks that pulled = clean + rejected and quarantine = warned + rejected, and stops with an error if not.
- **Re-running is safe:** all five tables are replaced for that `run_id` in one transaction.

## Numbers for the dashboard (Stage 6)

| table | one row per |
|---|---|
| `run_quality` | run: pulled, passed, warned, rejected, not detected, pass rate, usable rate |
| `run_rule_counts` | run × rule (all 24, zeros included), with category and severity |
| `run_species_quality` | run × species |

**Pass rate** = passed / pulled. **Usable rate** = (passed + warned) / pulled = what's in `clean_sightings`. Both are reported: the pass rate alone (38%) looks alarming, but it's mostly iNaturalist's deliberate ~30 km location blurring, which the report names as the most common warning.

## Two real runs

| run | pulled | pass rate | usable rate | rejected |
|---|---|---|---|---|
| `20261213T043138Z` | 48,449 | 38.42% | 97.52% | 1,202 |
| `20261215T215457Z` | 48,449 | 38.42% | 97.52% | 1,202 |

The second run (fresh full download, 5 min 40 s, two days later) has the **same 48,449 records**: none added or removed. GBIF only re-crawled 270 of them (new `lastCrawled` / `lastInterpreted` timestamps) and updated the taxonomy `classifications` on 35. None of the fields our rules read changed, so identical numbers is the correct result. The report shows the comparison with "+0" changes. On the first run it says "No previous run".

`reports/` is gitignored because reports are rebuilt from the database. Below is the real report for the second run.

---

## Sample: quality report: run `20261215T215457Z`

Checked 2026-12-15 22:00 UTC against 24 rules.

### Summary

|  | records | share |
|---|---|---|
| rows pulled | 48,449 | 100% |
| passed (no rule broken) | 18,613 | 38.42% |
| warned (kept, with warnings) | 28,634 | 59.10% |
| rejected (quarantined) | 1,202 | 2.48% |

- **Pass rate: 38.42%.** **Usable rate** (passed + warned, the rows in `clean_sightings`): **97.52%**.
- Most common warning: `coordinate_uncertainty_large` on 27,615 records (location only known to within more than 10 km).
- 225 of the rejected records are "not detected" survey records (the animal was looked for and not found). They're kept in `quarantine_sightings` under rule `not_detected`.

### Compared with the previous run

|  | previous run | this run | change |
|---|---|---|---|
| run | `20261213T043138Z` | `20261215T215457Z` |  |
| rows pulled | 48,449 | 48,449 | +0 |
| pass rate | 38.42% | 38.42% | +0.00 pts |
| usable rate | 97.52% | 97.52% | +0.00 pts |
| rejected | 1,202 | 1,202 | +0 |

### By rule

| rule | severity | category | records | share | why |
|---|---|---|---|---|---|
| `latitude_missing` | reject | missing values | 977 | 2.02% | no latitude: can't place it on a map |
| `longitude_missing` | reject | missing values | 977 | 2.02% | no longitude: can't place it on a map |
| `not_detected` | reject | domain | 225 | 0.46% | a survey record saying the animal was NOT found |
| `coordinate_uncertainty_large` | warn | types and ranges | 27,615 | 57.00% | location only known to within more than 10 km |
| `event_date_imprecise` | warn | types and ranges | 2,435 | 5.03% | only the month or year is known (or a long range) |
| `possible_duplicate_sighting` | warn | duplicates | 1,216 | 2.51% | same species, place, date and observer as an earlier record |
| `not_a_field_record` | warn | domain | 307 | 0.63% | a museum specimen, lab sample or citation, not a sighting |
| `marine_species_far_inland` | warn | map | 21 | 0.04% | marine species well inland |
| `land_species_at_sea` | warn | map | 1 | 0.00% | land/freshwater species at sea, up to 50 km past the allowance |

15 rules found nothing: `species_missing`, `event_date_missing`, `latitude_not_a_number`, `longitude_not_a_number`, `latitude_out_of_range`, `longitude_out_of_range`, `event_date_unparseable`, `event_date_in_future`, `individual_count_invalid`, `duplicate_gbif_key`, `zero_zero_coordinates`, `wrong_species`, `land_species_far_at_sea`, `country_coordinate_mismatch`, `coordinates_swapped_or_negated`.

A record can break several rules, so these counts add up to more than the number of flagged records.

### By species

| species | pulled | passed | warned | rejected | pass rate |
|---|---|---|---|---|---|
| Grus americana | 19,686 | 16,863 | 2,772 | 51 | 85.7% |
| Loxodonta africana | 15,191 | 195 | 14,277 | 719 | 1.3% |
| Eretmochelys imbricata | 7,272 | 1,446 | 5,493 | 333 | 19.9% |
| Panthera tigris | 3,515 | 86 | 3,386 | 43 | 2.5% |
| Neomonachus schauinslandi | 2,067 | 16 | 2,036 | 15 | 0.8% |
| Pongo abelii | 429 | 1 | 415 | 13 | 0.2% |
| Panthera uncia | 204 | 5 | 182 | 17 | 2.5% |
| Ailurus fulgens | 63 | 0 | 57 | 6 | 0.0% |
| Ailuropoda melanoleuca | 14 | 0 | 14 | 0 | 0.0% |
| Ambystoma mexicanum | 8 | 1 | 2 | 5 | 12.5% |

### Schema drift

_Placeholder: Stage 5 will compare this run's fields with the previous run's and report new, missing or changed fields here._

### Where the data is

- `clean_sightings`: 47,247 usable rows, with a `warnings` column
- `quarantine_sightings`: 29,836 flagged rows (severity `warn` or `reject`) with the original record
- `run_quality`, `run_rule_counts`, `run_species_quality`: the numbers above
