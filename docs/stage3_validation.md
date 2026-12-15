# Stage 3: validation rules

Run with `python scripts/stage3_validate.py` on 2026-12-14 against run `20261213T043138Z` (48,449 records, 10 species). It takes about 5 seconds.

## How it works

1. **Parse** (`src/gbif_quality/parse.py`): turn each raw JSON record into one typed row. This step never drops a record. A value it can't read becomes empty, and the rules decide what that means. `eventDate` is parsed in every format seen in the data, including ranges like `2021-06-01/2021-08-11`, and gets a **precision** of day, month or year.
2. **Check** (`src/gbif_quality/rules.py`): each rule is a small function that returns True for each record that is fine. All rules run through one **Pandera** schema with `lazy=True`, so every failure is collected instead of stopping at the first. The same schema checks that our parsed columns have the types we expect. A wrong type there is a bug in *our* code, so it stops the run instead of blaming the data. (That check caught a real bug while building this stage: whole-number columns came out as int instead of float.)
3. **Store**: one row per (record, broken rule) in DuckDB's `validation_results` table, with the severity and the value that broke the rule. Re-running replaces that run's results, with no duplicates.

**Severity:** `reject` means the record can't be trusted as a sighting (Stage 4 will quarantine it). `warn` means it's usable but the report should mention it. A record's verdict is reject if it broke any reject rule, else warn if it broke any warn rule, else pass. A rule skips empty values, so a record with no latitude is only blamed by `latitude_missing`.

## Results

```
rule                          severity  records      %
species_missing               reject          0   0.00
latitude_missing              reject        977   2.02
longitude_missing             reject        977   2.02
event_date_missing            reject          0   0.00
latitude_not_a_number         reject          0   0.00
longitude_not_a_number        reject          0   0.00
latitude_out_of_range         reject          0   0.00
longitude_out_of_range        reject          0   0.00
event_date_unparseable        reject          0   0.00
event_date_in_future          reject          0   0.00
event_date_imprecise          warn         2435   5.03
individual_count_invalid      warn            0   0.00
coordinate_uncertainty_large  warn        27615  57.00
duplicate_gbif_key            reject          0   0.00
possible_duplicate_sighting   warn         1216   2.51
zero_zero_coordinates         reject          0   0.00
not_detected                  reject        225   0.46
wrong_species                 reject          0   0.00
suspected_swapped_or_negated  warn            5   0.01
not_a_field_record            warn          307   0.63
country_coordinate_mismatch   warn           44   0.09
```

Verdict per species:

```
species                     pass   warn  reject
Ailuropoda melanoleuca         1     13       0
Ailurus fulgens                0     57       6
Ambystoma mexicanum            1      2       5
Eretmochelys imbricata      1439   5500     333
Grus americana             16863   2772      51
Loxodonta africana           195  14277     719
Neomonachus schauinslandi     16   2036      15
Panthera tigris               86   3386      43
Panthera uncia                 5    182      17
Pongo abelii                   1    415      13
TOTAL                      18630  28617    1202
```

**1,202 records (2.5%) are rejected:** 977 have no coordinates and 225 are "not detected" survey records.

## What the numbers mean

- **Most "zero" rules are guards, not dead code.** GBIF already cleans a lot: it never sent an out-of-range latitude, an unparseable date or a (0, 0) point. These rules protect us if a publisher or GBIF changes. `duplicate_gbif_key` is what would catch a paging bug in Stage 2.
- **57% of records have coordinates blurred by more than 10 km, and that's on purpose.** 26,000 of the 27,615 come from iNaturalist, which hides the exact location of threatened species. Records say, for example, "Coordinate uncertainty increased to 29656m to protect threatened taxon". So this is a **warn**, never a reject. Otherwise we'd throw away most sightings of the animals we care about. It also means the 10 km threshold is really "is this a protected location", and any map built later must draw circles, not pins.
- **Elephant, orangutan and tiger are mostly "warn"** for that reason. Whooping crane is mostly "pass": eBird doesn't blur it.
- **225 "not detected" records** are surveys saying "we looked and it wasn't there". They're real science, but they aren't sightings, so they're rejected here. Stage 4 should keep them in their own bucket, not throw them away.
- **Dates:** 5% are only known to the month or year, or are a long range. Example: 200 hawksbill records share `2021-06-01/2021-08-11`, which is a nesting season, not a day.

## Rules that work poorly on real data (honest notes)

- **`possible_duplicate_sighting` (1,216, warn): mostly false positives.** Same species, place, date and observer under different keys is how surveys work. A tiger-monitoring project and turtle nesting projects file each animal on its own record. The first version flagged 1,745. Also comparing sex, life stage and count brought it to 1,216, but most of what's left is still survey data. It stays a **warn**.
- **`suspected_swapped_or_negated` (5, warn): no confirmed typos.** A first version used a box around the middle 90% of each species' records and flagged **185**. Almost all were real animals: hawksbills in French Polynesia and Mexico, elephants in Chad (flipping the latitude's sign lands in southern Africa, where most elephant records are), and snow leopards in Mongolia. A box isn't a range. The current version uses the 1° grid squares where the species is actually recorded and flags 5, but those also look real (hawksbills off Djibouti and in the Bay of Bengal, elephants in Ethiopia). GBIF's own flag is no better: it marks 3 Kenyan elephants at latitude −1.56 as "negated latitude", but the Maasai Mara really is just south of the equator. A real swap check needs country borders or a land/sea map; see below.
- **GBIF's date flags vs ours:** GBIF flags 240 records `RECORDED_DATE_INVALID`. 210 of them are our "imprecise" dates (ranges and month-only). GBIF dislikes the format, but the date is still usable.

## Our rules vs GBIF's flags

```
check                                ours   GBIF   both
coordinates missing or out of range   977      3      3
(0, 0) coordinates                      0      0      0
swapped / negated coordinates           5      3      0
bad or imprecise date                2435    240    210
```

GBIF's 3 `COORDINATE_OUT_OF_RANGE` records reach us with the coordinates removed, so we count them as missing.

## Not built yet: needs a dependency decision

- **Land species in the ocean / marine species far inland** (uses the `habitat` field in watchlist.yaml).
- **Our own country-vs-coordinates check.** For now, GBIF's `COUNTRY_COORDINATE_MISMATCH` flag (44 records) stands in.

Both need map data. The options are in the Stage 3 report.
