"""Stage 3, step 2: the quality rules, checked with Pandera.

Every rule is a small function that looks at the whole parsed table and
returns True for each record that is FINE and False for each that breaks the
rule. Each rule has a severity:

    reject  the record can't be trusted as a sighting (Stage 4 quarantines it)
    warn    usable, but a report should mention it

Why Pandera? It's a standard library for "data contracts" on DataFrames. It
runs every check (lazy=True), collects every failure instead of stopping at
the first one, and also checks that each column has the type we expect.
"""

from dataclasses import dataclass
from typing import Callable

import pandas as pd
import pandera.pandas as pa

REJECT = "reject"
WARN = "warn"


@dataclass
class Rule:
    rule_id: str
    severity: str                                  # REJECT or WARN
    why: str                                       # one line, shown in reports
    passes: Callable[[pd.DataFrame], pd.Series]    # True = record is fine
    show: str                                      # column to show when it fails


# ---------------------------------------------------------------- nulls ----
# Without these four, a record isn't a usable sighting at all.

def has_species(df):
    return df["species"].notna()


def has_latitude(df):
    return df["latitude_raw"].notna()


def has_longitude(df):
    return df["longitude_raw"].notna()


def has_event_date(df):
    return df["event_date_raw"].notna()


NULL_RULES = [
    Rule("species_missing", REJECT, "no species name: we can't say what was seen",
         has_species, "species"),
    Rule("latitude_missing", REJECT, "no latitude: can't place it on a map",
         has_latitude, "latitude_raw"),
    Rule("longitude_missing", REJECT, "no longitude: can't place it on a map",
         has_longitude, "longitude_raw"),
    Rule("event_date_missing", REJECT, "no date: can't tell when it was seen",
         has_event_date, "event_date_raw"),
]

# ------------------------------------------------------- types + ranges ----
# Each of these skips empty values: "missing" is the null rules' job, so a
# record with no latitude isn't ALSO blamed for a bad one.

# iNaturalist hides the exact spot of threatened species (about 30 km), so
# this threshold is a warning, not a reject. See docs/stage3_validation.md.
MAX_COORDINATE_UNCERTAINTY_M = 10_000


def today():
    """Separate function so tests can pretend it's a different day."""
    return pd.Timestamp.today().normalize()


def latitude_is_a_number(df):
    return df["latitude_raw"].isna() | df["latitude"].notna()


def longitude_is_a_number(df):
    return df["longitude_raw"].isna() | df["longitude"].notna()


def latitude_in_range(df):
    return df["latitude"].isna() | df["latitude"].between(-90, 90)


def longitude_in_range(df):
    return df["longitude"].isna() | df["longitude"].between(-180, 180)


def event_date_parses(df):
    return df["event_date_raw"].isna() | df["event_date"].notna()


def event_date_not_in_future(df):
    return df["event_date"].isna() | (df["event_date"] <= today())


def event_date_exact_to_the_day(df):
    return df["date_precision"].isna() | (df["date_precision"] == "day")


def individual_count_is_whole_and_positive(df):
    # 99.5% of records have no count at all (Stage 1), so only check it when present.
    count = df["individual_count"]
    is_ok = count.notna() & (count > 0) & (count == count.round())
    return df["individual_count_raw"].isna() | is_ok


def coordinate_uncertainty_small(df):
    uncertainty = df["coordinate_uncertainty_m"]
    return uncertainty.isna() | (uncertainty <= MAX_COORDINATE_UNCERTAINTY_M)


TYPE_AND_RANGE_RULES = [
    Rule("latitude_not_a_number", REJECT, "latitude can't be read as a number",
         latitude_is_a_number, "latitude_raw"),
    Rule("longitude_not_a_number", REJECT, "longitude can't be read as a number",
         longitude_is_a_number, "longitude_raw"),
    Rule("latitude_out_of_range", REJECT, "latitude outside -90..90",
         latitude_in_range, "latitude"),
    Rule("longitude_out_of_range", REJECT, "longitude outside -180..180",
         longitude_in_range, "longitude"),
    Rule("event_date_unparseable", REJECT, "eventDate isn't a real date",
         event_date_parses, "event_date_raw"),
    Rule("event_date_in_future", REJECT, "eventDate is after today",
         event_date_not_in_future, "event_date_raw"),
    Rule("event_date_imprecise", WARN, "only the month or year is known (or a long range)",
         event_date_exact_to_the_day, "event_date_raw"),
    Rule("individual_count_invalid", WARN, "individualCount present but not a whole number > 0",
         individual_count_is_whole_and_positive, "individual_count_raw"),
    Rule("coordinate_uncertainty_large", WARN,
         f"location only known to within more than {MAX_COORDINATE_UNCERTAINTY_M // 1000} km",
         coordinate_uncertainty_small, "coordinate_uncertainty_m"),
]

# ----------------------------------------------------------- duplicates ----
# In both rules the FIRST copy passes and every later copy fails, so a
# duplicated sighting is still counted once.

def gbif_key_is_unique(df):
    key = df["gbif_record_key"]
    return key.isna() | ~key.duplicated(keep="first")


# These five must be known for two records to count as the same sighting.
SAME_SIGHTING = ["expected_species_key", "latitude", "longitude",
                 "event_date_raw", "recorded_by"]
# ...and these must not differ. Real data showed why: a tiger-monitoring
# project files each tiger separately (same place, day and team), and an
# adult female and a subadult are clearly two animals, not one uploaded twice.
SAME_ANIMAL = ["sex", "life_stage", "individual_count"]


def not_a_repeat_sighting(df):
    """Same species, spot, date and observer (and nothing saying it's a
    different animal), under a different key.

    Usually the same sighting uploaded twice (e.g. to two websites). We only
    compare records that have all five SAME_SIGHTING fields: if the observer
    is unknown we can't tell two people seeing one animal from one upload twice.
    """
    has_all_fields = df[SAME_SIGHTING].notna().all(axis=1)
    repeat = df[SAME_SIGHTING + SAME_ANIMAL].duplicated(keep="first")
    return ~(has_all_fields & repeat)


DUPLICATE_RULES = [
    Rule("duplicate_gbif_key", REJECT, "the same GBIF record appears twice in this run",
         gbif_key_is_unique, "gbif_record_key"),
    Rule("possible_duplicate_sighting", WARN,
         "same species, place, date and observer as an earlier record",
         not_a_repeat_sighting, "recorded_by"),
]

# ----------------------------------------------------------- domain/geo ----

def not_null_island(df):
    # (0, 0) is in the Gulf of Guinea. It's almost always a blank form field
    # saved as zero, not a real sighting.
    return ~((df["latitude"] == 0) & (df["longitude"] == 0))


def is_a_presence_record(df):
    # Surveys also file "we looked and did NOT find it". That's useful
    # science, but it is not a sighting.
    return df["occurrence_status"] != "NOT_DETECTED"


def is_the_species_we_asked_for(df):
    return (df["record_species_key"].isna()
            | (df["record_species_key"] == df["expected_species_key"]))


# Stage 8 rules. They need columns only the bulk pipeline adds
# (bulk_parse.py), so with no such column every record passes.

# Found in real data: a kelp-forest survey files 1.78 million records (97%
# of the dataset) under one date, 2023-11-30, though it ran 2020-2023.
PILEUP_MIN_RECORDS = 1_000
PILEUP_MIN_SHARE = 0.5


def date_not_a_pileup(df):
    if "dataset_date_records" not in df:
        return pd.Series(True, index=df.index)
    pileup = ((df["dataset_date_records"] >= PILEUP_MIN_RECORDS)
              & (df["dataset_date_share"] >= PILEUP_MIN_SHARE))
    return ~pileup.fillna(False).astype(bool)


def not_an_introduced_population(df):
    """IUCN rates a species for the whole world. The European rabbit is
    Endangered where it's native (Spain, Portugal) and a pest where it was
    introduced (Australia), so those sightings aren't the endangered population."""
    if "introduced_here" not in df:
        return pd.Series(True, index=df.index)
    said_introduced = df.get("establishment_means", pd.Series(None, index=df.index)) == "introduced"
    return ~(df["introduced_here"].fillna(False).astype(bool) | said_introduced)


FIELD_RECORD_TYPES = {"HUMAN_OBSERVATION", "MACHINE_OBSERVATION", "OBSERVATION", "OCCURRENCE"}


def is_a_field_record(df):
    # Museum specimens, lab samples and literature citations can be years
    # removed from where/when an animal was actually alive and seen.
    return df["basis_of_record"].isna() | df["basis_of_record"].isin(FIELD_RECORD_TYPES)


DOMAIN_RULES = [
    Rule("zero_zero_coordinates", REJECT, "coordinates are exactly (0, 0)",
         not_null_island, "latitude"),
    Rule("not_detected", REJECT, "a survey record saying the animal was NOT found",
         is_a_presence_record, "occurrence_status"),
    Rule("wrong_species", REJECT, "GBIF filed it under a different species than we asked for",
         is_the_species_we_asked_for, "record_species_key"),
    Rule("not_a_field_record", WARN, "a museum specimen, lab sample or citation, not a sighting",
         is_a_field_record, "basis_of_record"),
    Rule("event_date_pileup", WARN,
         f"one date covers over {PILEUP_MIN_SHARE:.0%} of its dataset "
         f"({PILEUP_MIN_RECORDS:,}+ records): likely a publishing date, not the sighting date",
         date_not_a_pileup, "event_date_raw"),
    Rule("introduced_population", WARN,
         "outside the species' native range (introduced): not part of the endangered population",
         not_an_introduced_population, "country_code"),
]


# ------------------------------------------------------------ map rules ----
# These read the columns geo.add_geo_columns fills in from Natural Earth
# country borders. When those columns are empty (no map loaded, or no
# coordinates), the rules pass: they only judge what they can see.

# Coastlines and borders on a 1:50m map are rough, so a point must be more
# than this far on the wrong side before we say anything.
GEO_BUFFER_KM = 10
# A land animal more than this far past the allowed distance is not a
# rounding issue: the coordinates are simply wrong.
FAR_OFFSHORE_KM = 50

LAND_HABITATS = {"land", "freshwater"}   # lakes count as land on this map


def allowed_km(df):
    """Per record: GEO_BUFFER_KM, or the record's own uncertainty if bigger.

    iNaturalist blurs threatened species by ~30 km on purpose; a point blurred
    30 km can honestly land 30 km out to sea.
    """
    uncertainty_km = df["coordinate_uncertainty_m"] / 1000
    return uncertainty_km.where(uncertainty_km > GEO_BUFFER_KM, GEO_BUFFER_KM)


def km_past_allowed(df, at_sea):
    """How far past the allowed distance from the coast a point is, on one side.

    NaN for points on the other side of the coast (or with no coordinates).
    """
    on_that_side = (df["on_land"] == (not at_sea)).fillna(False)
    return (df["km_to_coast"] - allowed_km(df)).where(on_that_side)


def land_species_not_at_sea(df):
    over = km_past_allowed(df, at_sea=True)
    is_land_species = df["habitat"].isin(LAND_HABITATS)
    return ~(is_land_species & (over > 0) & (over <= FAR_OFFSHORE_KM))


def land_species_not_far_at_sea(df):
    over = km_past_allowed(df, at_sea=True)
    return ~(df["habitat"].isin(LAND_HABITATS) & (over > FAR_OFFSHORE_KM))


def marine_species_not_far_inland(df):
    # Turtles nest on beaches, so only "well inland" counts.
    over = km_past_allowed(df, at_sea=False)
    return ~((df["habitat"] == "marine") & (over > 0))


def in_or_near_stated_country(df):
    # Only judged on land: at sea, a country code usually means that
    # country's waters (up to 370 km out), which this map doesn't have.
    on_land = (df["on_land"] == True).fillna(False)  # noqa: E712
    too_far = df["km_to_stated_country"] > allowed_km(df)
    return ~(on_land & too_far)


def no_coordinate_typo_found(df):
    return df["coordinate_fix"].isna()


MAP_RULES = [
    Rule("land_species_at_sea", WARN,
         f"land/freshwater species at sea, up to {FAR_OFFSHORE_KM} km past the allowance",
         land_species_not_at_sea, "km_to_coast"),
    Rule("land_species_far_at_sea", REJECT,
         f"land/freshwater species at sea, over {FAR_OFFSHORE_KM} km past the allowance",
         land_species_not_far_at_sea, "km_to_coast"),
    Rule("marine_species_far_inland", WARN, "marine species well inland",
         marine_species_not_far_inland, "km_to_coast"),
    Rule("country_coordinate_mismatch", WARN,
         "on land, but not in (or near) the country the record names",
         in_or_near_stated_country, "country_at_point"),
    Rule("coordinates_swapped_or_negated", WARN,
         "not in its stated country, but swapping lat/lon or flipping a sign puts it there",
         no_coordinate_typo_found, "coordinate_fix"),
]

RULES = NULL_RULES + TYPE_AND_RANGE_RULES + DUPLICATE_RULES + DOMAIN_RULES + MAP_RULES

# Which group each rule belongs to, for reports ("missing values", ...).
CATEGORY_BY_RULE = {
    rule.rule_id: category
    for category, group in [("missing values", NULL_RULES),
                            ("types and ranges", TYPE_AND_RANGE_RULES),
                            ("duplicates", DUPLICATE_RULES),
                            ("domain", DOMAIN_RULES),
                            ("map", MAP_RULES)]
    for rule in group
}
RULES_BY_ID = {rule.rule_id: rule for rule in RULES}

# The types parse.py promises. If one is wrong, that's a bug in OUR code,
# not bad data, so run_rules stops with an error instead of flagging records.
COLUMN_TYPES = {
    "gbif_record_key": pa.Column("Int64", nullable=True),
    "expected_species_key": pa.Column("Int64"),
    "record_species_key": pa.Column("Int64", nullable=True),
    "latitude": pa.Column(float, nullable=True),
    "longitude": pa.Column(float, nullable=True),
    "event_date": pa.Column("datetime64[ns]", nullable=True),
    "individual_count": pa.Column(float, nullable=True),
    "coordinate_uncertainty_m": pa.Column(float, nullable=True),
    "on_land": pa.Column("boolean", nullable=True),
    "km_to_coast": pa.Column(float, nullable=True),
    "km_to_stated_country": pa.Column(float, nullable=True),
}


def build_schema(rules=None):
    rules = RULES if rules is None else rules
    return pa.DataFrameSchema(
        columns=COLUMN_TYPES,
        checks=[pa.Check(rule.passes, name=rule.rule_id) for rule in rules],
    )


def check_column_types(df):
    """The column types parse.py promises, checked with Pandera. A wrong type is
    a bug in OUR code, not bad data, so this stops with an error."""
    try:
        pa.DataFrameSchema(columns=COLUMN_TYPES).validate(df, lazy=True)
    except pa.errors.SchemaErrors as errors:
        problems = errors.failure_cases[["column", "check"]].drop_duplicates()
        raise TypeError(f"parsed table has the wrong column types:\n{problems}") from None


def shown_value(value):
    return None if pd.isna(value) is True else str(value)


def run_rules(df, rules=None):
    """Check every record against every rule.

    Returns a DataFrame with one row per (record, broken rule):
        row, gbif_record_key, rule_id, severity, value
    A record that breaks no rule doesn't appear at all.

    Pandera checks the column types; each rule's own function then runs on
    the whole table at once. (Stage 3 ran the rules through Pandera too. On
    the 4.78-million-record download that used 3.5 GB per 480,000 records,
    because Pandera's failure report lists a failing record once per COLUMN
    for table-wide checks: 890,000 failures became ~26 million rows. The
    results are identical: see run_rules_with_pandera and its test.)
    """
    rules = RULES if rules is None else rules
    columns = ["row", "gbif_record_key", "rule_id", "severity", "value"]
    if len(df) == 0:
        return pd.DataFrame(columns=columns)
    check_column_types(df)

    parts = []
    for rule in rules:
        # NA means "can't tell" (e.g. a species with no known habitat), which
        # passes, exactly as it does in Pandera.
        failing = df.index[~rule.passes(df).fillna(True).to_numpy(dtype=bool)]
        if len(failing):
            parts.append(pd.DataFrame({
                "row": failing.astype(int),
                "gbif_record_key": df.loc[failing, "gbif_record_key"].to_numpy(),
                "rule_id": rule.rule_id,
                "severity": rule.severity,
                "value": [shown_value(v) for v in df.loc[failing, rule.show]],
            }))
    if not parts:
        return pd.DataFrame(columns=columns)
    return pd.concat(parts, ignore_index=True).sort_values(["row", "rule_id"], ignore_index=True)


def run_rules_with_pandera(df, rules=None):
    """The Stage 3 version: every rule as a Pandera check. Kept so a test can
    prove run_rules gives the same answer."""
    rules = RULES if rules is None else rules
    columns = ["row", "gbif_record_key", "rule_id", "severity", "value"]
    if len(df) == 0:
        return pd.DataFrame(columns=columns)

    try:
        build_schema(rules).validate(df, lazy=True)
        return pd.DataFrame(columns=columns)          # everything passed
    except pa.errors.SchemaErrors as errors:
        failures = errors.failure_cases

    rules_by_id = {rule.rule_id: rule for rule in rules}
    is_rule_failure = failures["check"].isin(rules_by_id.keys())
    if not is_rule_failure.all():
        problems = failures.loc[~is_rule_failure, ["column", "check"]].drop_duplicates()
        raise TypeError(f"parsed table has the wrong column types:\n{problems}")

    # Pandera lists a failing row once per column for table-wide checks,
    # so keep one row per (record, rule).
    hits = failures[["check", "index"]].drop_duplicates()
    results = [{"row": int(row), "gbif_record_key": df.at[row, "gbif_record_key"],
                "rule_id": rule_id, "severity": rules_by_id[rule_id].severity,
                "value": shown_value(df.at[row, rules_by_id[rule_id].show])}
               for rule_id, row in zip(hits["check"], hits["index"])]
    return pd.DataFrame(results, columns=columns).sort_values(["row", "rule_id"],
                                                              ignore_index=True)
