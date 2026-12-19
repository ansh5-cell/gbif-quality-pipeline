# Stage 3: validation rules

Run with `python scripts/stage3_validate.py` on 2026-12-14 against run `20261213T043138Z` (48,449 records, 10 species). It takes about 8 seconds. The first run also downloads the country borders file (3 MB).

## How it works

1. **Parse** (`src/gbif_quality/parse.py`): turn each raw JSON record into one typed row. This step never drops a record. A value it can't read becomes empty, and the rules decide what that means. `eventDate` is parsed in every format seen in the data, including ranges like `2021-06-01/2021-08-11`, and gets a **precision** of day, month or year.
2. **Check** (`src/gbif_quality/rules.py`): each rule is a small function that returns True for each record that is fine. All rules run through one **Pandera** schema with `lazy=True`, so every failure is collected instead of stopping at the first. The same schema checks that our parsed columns have the types we expect. A wrong type there is a bug in *our* code, so it stops the run instead of blaming the data. (That check caught a real bug while building this stage: whole-number columns came out as int instead of float.)
3. **Map lookups** (`src/gbif_quality/geo.py`): for every located record, using **shapely** and the **Natural Earth** 1:50m country borders: is it on land, how far is it from the coast, which country is it in, and how far is it from the country the record names?
4. **Store**: one row per (record, broken rule) in DuckDB's `validation_results` table, with the severity and the value that broke the rule. Re-running replaces that run's results, with no duplicates.

**Severity:** `reject` means the record can't be trusted as a sighting (Stage 4 will quarantine it). `warn` means it's usable but the report should mention it. A record's verdict is reject if it broke any reject rule, else warn if it broke any warn rule, else pass. A rule skips empty values, so a record with no latitude is only blamed by `latitude_missing`.

## Results

```
rule                            severity  records      %
species_missing                 reject          0   0.00
latitude_missing                reject        977   2.02
longitude_missing               reject        977   2.02
event_date_missing              reject          0   0.00
latitude_not_a_number           reject          0   0.00
longitude_not_a_number          reject          0   0.00
latitude_out_of_range           reject          0   0.00
longitude_out_of_range          reject          0   0.00
event_date_unparseable          reject          0   0.00
event_date_in_future            reject          0   0.00
event_date_imprecise            warn         2435   5.03
individual_count_invalid        warn            0   0.00
coordinate_uncertainty_large    warn        27615  57.00
duplicate_gbif_key              reject          0   0.00
possible_duplicate_sighting     warn         1216   2.51
zero_zero_coordinates           reject          0   0.00
not_detected                    reject        225   0.46
wrong_species                   reject          0   0.00
not_a_field_record              warn          307   0.63
land_species_at_sea             warn            1   0.00
land_species_far_at_sea         reject          0   0.00
marine_species_far_inland       warn           21   0.04
country_coordinate_mismatch     warn            0   0.00
coordinates_swapped_or_negated  warn            0   0.00
```

Verdict per species:

```
species                     pass   warn  reject
Ailuropoda melanoleuca         0     14       0
Ailurus fulgens                0     57       6
Ambystoma mexicanum            1      2       5
Eretmochelys imbricata      1446   5493     333
Grus americana             16863   2772      51
Loxodonta africana           195  14277     719
Neomonachus schauinslandi     16   2036      15
Panthera tigris               86   3386      43
Panthera uncia                 5    182      17
Pongo abelii                   1    415      13
TOTAL                      18613  28634    1202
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
- **Swapped/negated coordinates (0): no real typos in this data.** Two versions with no map failed first. A box around the middle 90% of each species' records flagged **185**, nearly all real animals (hawksbills in French Polynesia and Mexico, elephants in Chad, snow leopards in Mongolia): a box isn't a range. A grid of the squares where each species is recorded flagged 5, which also looked real. The map version only claims a typo if the point is far from the country the record names (at sea: beyond its 370 km of waters) **and** swapping or flipping a sign puts it properly inside that country. Its first real run flagged 12 Maldives hawksbills at latitude −0.3 to −0.6. Those are real (the southern atolls are south of the equator). The cause was a bug: the fixed point only had to land within 370 km of the Maldives. After the fix it flags 0, and the tests show it still catches real swaps. GBIF's own flag marks 3 Kenyan elephants at −1.56 as "negated latitude", but the Maasai Mara really is just south of the equator, so those are false too.
- **GBIF's date flags vs ours:** GBIF flags 240 records `RECORDED_DATE_INVALID`. 210 of them are our "imprecise" dates (ranges and month-only). GBIF dislikes the format, but the date is still usable.

## Map checks (shapely + Natural Earth)

**Map data:** Natural Earth admin-0 countries, 1:50m, release v5.1.2, public domain. It's **not committed**: `geo.download_country_borders()` fetches it once into `data/reference/` (gitignored) and checks its SHA-256 fingerprint. That keeps binary data out of git while everyone still gets the exact same borders. 1:50m was picked to keep the file at 3 MB; the trade-off is that tiny islands are missing (see below).

**Allowance:** a point may be up to **10 km** on the wrong side of a coast or border (1:50m lines are rough), or up to its **own stated uncertainty** if that's bigger. Without the second part, every iNaturalist record blurred ~30 km near a coast or border would be flagged.

**Habitat rules** (from `habitat` in watchlist.yaml):
- `land` and `freshwater` (lakes are land on this map): **warn** at sea past the allowance, **reject** if more than 50 km past it. 50 km past an already generous allowance is not rounding; the coordinates are wrong.
- `marine`: **warn** only if well inland, since turtles nest on beaches. Never flagged at sea.
- `both` (monk seal): never flagged.

**Real results:**
- `land_species_at_sea` (1): a giant panda recorded in the German North Sea (54.2 N, 7.9 E, next to the island of Heligoland). Whatever it is, it isn't a wild panda. 17 other land-animal points at sea (elephants off South Africa, tigers in the Sundarbans, whooping cranes on the Texas coast) are within their own blur, so they're correctly let through.
- `marine_species_far_inland` (21): mostly Brazilian hawksbill records 10–45 km inland at the location of a nearby town, which looks like records georeferenced to a municipality. One is 224 km inland in central Madagascar, which is clearly wrong for a turtle.
- `country_coordinate_mismatch` (0): of 32,448 land records with a country code, 604 aren't exactly inside the named country, 125 are more than 10 km out, and **none** is more than 30 km out. All of them are inside their own blur. GBIF flags 44: 40 are these blurred border elephants (Botswana/Namibia/Zambia/Zimbabwe), 8–22 km from the named country, and 4 are sea turtles, which we don't judge (at sea a country code usually means its waters, which this map doesn't have). So 0 is the blur allowance working, not a broken check; the tests show it flags real mismatches.
- Real data also showed that GBIF uses separate codes for French and Dutch overseas regions (RE, MQ, GF, GP, YT, BQ), while Natural Earth draws them as part of France and the Netherlands. 59 records would have gone unchecked, so those codes are mapped.

**Limits:** 1:50m leaves out small islands, so a point on a small island reads as "at sea". The panda next to Heligoland is one example. That's harmless for marine species and rare for land species. Distances are in degrees × 111 km, which overstates east–west distances away from the equator. That errs towards "far", which is why the allowances are generous.

## Our rules vs GBIF's flags

```
check                                ours   GBIF   both
coordinates missing or out of range   977      3      3
(0, 0) coordinates                      0      0      0
swapped / negated coordinates           0      3      0
country vs coordinates                  0     44      0
bad or imprecise date                2435    240    210
```

GBIF's 3 `COORDINATE_OUT_OF_RANGE` records reach us with the coordinates removed, so we count them as missing.
