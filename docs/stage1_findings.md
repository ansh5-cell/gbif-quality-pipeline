# Stage 1 findings: what real GBIF data looks like

Run on 2026-12-12 with `python scripts/stage1_explore.py` (snow leopard, records from 2020 onward).
All numbers below come from that run. GBIF data changes daily, so your run may differ slightly.

## Raw output

```
1) Looking up 'Panthera uncia' in GBIF's species list...
   GBIF says: status=SYNONYM, accepted name='Uncia uncia', key=2435238

2) Downloading records from 2020 onward...
  page at offset 0: got 204 records (204 of 204 so far)
   DataFrame shape: 204 rows x 154 columns (GBIF reported 204 matching records)

3) Key fields: % missing and the Python types found
                        field  missing_pct python_types                                                                      example
                          key          0.0          int                                                                   6133326372
                      species          0.0          str                                                                  Uncia uncia
               scientificName          0.0          str                                              Panthera uncia (Schreber, 1775)
              decimalLatitude          8.3        float                                                                    43.103908
             decimalLongitude          8.3        float                                                                    76.998859
coordinateUncertaintyInMeters          9.3        float                                                                      27537.0
                    eventDate          0.0          str                                                             2026-01-29T14:08
                         year          0.0          int                                                                         2026
                  countryCode          2.0          str                                                                           KZ
              individualCount         99.5        float                                                                          1.0
                basisOfRecord          0.0          str                                                            HUMAN_OBSERVATION
             occurrenceStatus          0.0          str                                                                     DETECTED
                   recordedBy          3.9          str                                                                     mylabris
                       issues          0.5         list [COORDINATE_ROUNDED, CONTINENT_DERIVED_FROM_COORDINATES, TAXON_ID_NOT_FOUND]

4) eventDate formats (one column, many formats):
   date + time          163
   date                 37
   year only            4

5) basisOfRecord (how the record was made):
   HUMAN_OBSERVATION    171
   PRESERVED_SPECIMEN   20
   MATERIAL_SAMPLE      10
   MACHINE_OBSERVATION  3

6) Countries (top 10):
   IN                   62
   CN                   45
   MN                   39
   US                   16
   KG                   9
   UZ                   6
   KZ                   5
   NP                   5
   RU                   4
   (missing)            4

7) Names on the records (same animal, different labels?):
   Panthera uncia (Schreber, 1775)               202
   Uncia uncia (Schreber, 1775)                  2

8) GBIF's own issue flags:
   CONTINENT_DERIVED_FROM_COORDINATES            184
   TAXON_ID_NOT_FOUND                            179
   COORDINATE_ROUNDED                            168
   INSTITUTION_MATCH_FUZZY                       17
   INSTITUTION_COLLECTION_MISMATCH               16
   TAXON_CONCEPT_ID_NOT_FOUND                    12
   CONTINENT_DERIVED_FROM_COUNTRY                10
   GEODETIC_DATUM_ASSUMED_WGS84                  3
   IDENTIFIED_DATE_INVALID                       2
   COUNTRY_DERIVED_FROM_COORDINATES              1
   MODIFIED_DATE_INVALID                         1
   MULTIMEDIA_URI_INVALID                        1
   OCCURRENCE_STATUS_INFERRED_FROM_INDIVIDUAL_COUNT 1
   COLLECTION_MATCH_NONE                         1

9) Column count varies by record: the DataFrame has 154 columns,
   because different publishers send different fields.
```

## Watchlist record counts (same day)

```
Snow leopard               SYNONYM   Uncia uncia                  key=2435238   2020+=    204  all-time=     890
African savanna elephant   ACCEPTED  Loxodonta africana           key=2435350   2020+=  15191  all-time=   32584
Giant panda                ACCEPTED  Ailuropoda melanoleuca       key=2433399   2020+=     14  all-time=     305
Sumatran orangutan         ACCEPTED  Pongo abelii                 key=5707420   2020+=    429  all-time=    1025
Tiger                      ACCEPTED  Panthera tigris              key=5219416   2020+=   3515  all-time=    8432
Red panda                  ACCEPTED  Ailurus fulgens              key=5219446   2020+=     63  all-time=     801
Hawksbill sea turtle       ACCEPTED  Eretmochelys imbricata       key=8841716   2020+=   7272  all-time=   31005
Axolotl                    ACCEPTED  Ambystoma mexicanum          key=2431950   2020+=      8  all-time=    1118
Whooping crane             ACCEPTED  Grus americana               key=2474941   2020+=  19686  all-time=   76928
Hawaiian monk seal         ACCEPTED  Neomonachus schauinslandi    key=8646426   2020+=   2067  all-time=    3132
```

## What's messy, and what we'll do about it

| Finding | Why it matters | Planned handling |
|---|---|---|
| "Panthera uncia" is a **synonym**; GBIF's accepted name is *Uncia uncia*. 202 of 204 records still carry the old name. | Searching by name can miss records. | Resolve every watchlist name to the accepted species key once, then search by key. (Done in Stage 1.) |
| `decimalLatitude` / `decimalLongitude` missing on **8.3%** of rows. | Can't map or range-check them. | Null rule → `reject` (Stage 3). |
| `individualCount` missing on **99.5%**, and stored as float (1.0) not int. | pandas turns an int column into float as soon as one value is missing. | Optional field: only range-check when present; cast with care (Stage 3). |
| `eventDate` has 3 formats: date+time (163), date (37), year only (4). | A "year only" date can't be checked for exact freshness or duplicates. | Parse all formats; flag year-only as `warn` (Stage 3). |
| `countryCode` missing on 2%. Also **16 records in the US**, outside the wild range. | Likely zoo or museum records. | Country/coordinate checks + `basisOfRecord` (Stage 3). |
| `basisOfRecord` mixes field sightings (171) with museum specimens (20) and lab samples (10). | "Sightings" should arguably mean observations only. | Decide a rule in Stage 3. |
| `coordinateUncertaintyInMeters` can be huge (example: 27,537 m). | A point "accurate" to 27 km is weak evidence. | Candidate `warn` rule. |
| 154 columns for snow leopard, 146 for orangutan. | Different publishers send different fields: real schema drift between datasets. | Schema drift check compares only the fields we use (Stage 5). |
| GBIF's own flags: `COORDINATE_ROUNDED` on 168 of 204, `TAXON_ID_NOT_FOUND` on 179. | GBIF already flags some problems. | Compare our rules against GBIF's flags. |

## A prediction that was wrong

I expected giant panda and axolotl to have lots of zoo/pet records. They have very **few** since 2020
(14 and 8). Most likely reason: iNaturalist (a large GBIF source) does not share observations of captive
animals with GBIF. Our "captive record" rules will matter less than expected.

## Paging check

The largest watchlist species (whooping crane, 76,928 all-time) is under GBIF's 100,000 paging cap,
so the plain search API can pull full history for every species on today's list.
