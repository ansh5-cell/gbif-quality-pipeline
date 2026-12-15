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

import math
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


FIELD_RECORD_TYPES = {"HUMAN_OBSERVATION", "MACHINE_OBSERVATION", "OBSERVATION", "OCCURRENCE"}


def is_a_field_record(df):
    # Museum specimens, lab samples and literature citations can be years
    # removed from where/when an animal was actually alive and seen.
    return df["basis_of_record"].isna() | df["basis_of_record"].isin(FIELD_RECORD_TYPES)


# A species' "known places" = 1-degree grid squares (about 110 km) holding at
# least MIN_RECORDS_PER_SQUARE of its records. A first version used a box
# around the middle 90% of records instead; on real data it flagged 185
# records, nearly all real animals (turtles in French Polynesia, elephants in
# Chad), because a box isn't a range. See docs/stage3_validation.md.
MIN_RECORDS_PER_SQUARE = 3
NEARBY_SQUARES = 3          # "far from known places" = no known square within 3


def grid_square(lat, lon):
    return (math.floor(lat), math.floor(lon))


def known_squares(df):
    """For each species: the set of grid squares where it is regularly recorded."""
    located = df.dropna(subset=["latitude", "longitude"])
    squares = {}
    for species_key, group in located.groupby("expected_species_key"):
        counts = pd.Series([grid_square(lat, lon) for lat, lon
                            in zip(group["latitude"], group["longitude"])]).value_counts()
        squares[species_key] = set(counts[counts >= MIN_RECORDS_PER_SQUARE].index)
    return squares


def near_known_square(known, lat, lon, distance):
    if not -90 <= lat <= 90:
        return False
    row, col = grid_square(lat, lon)
    return any((row + dr, col + dc) in known
               for dr in range(-distance, distance + 1)
               for dc in range(-distance, distance + 1))


def not_swapped_or_negated(df):
    """Catch typos like a swapped latitude/longitude or a lost minus sign.

    No map needed: if a point is far from every place its species is known
    from, but swapping the two numbers (or flipping a sign) would land it
    exactly on a known place, it was probably typed wrong.
    """
    squares = known_squares(df)
    suspicious = []
    for species_key, lat, lon in zip(df["expected_species_key"],
                                     df["latitude"], df["longitude"]):
        known = squares.get(species_key, set())
        if pd.isna(lat) or pd.isna(lon) or near_known_square(known, lat, lon, NEARBY_SQUARES):
            suspicious.append(False)
            continue
        fixes = [(lon, lat), (-lat, lon), (lat, -lon)]   # swapped, -lat, -lon
        suspicious.append(any(near_known_square(known, a, b, 0) for a, b in fixes))
    return ~pd.Series(suspicious, index=df.index)


def gbif_found_no_country_mismatch(df):
    # Stand-in until we have our own country borders check (that needs a map
    # library; see docs/stage3_validation.md). GBIF compares the country
    # the publisher wrote with the country the coordinates fall in.
    return ~df["gbif_issues"].apply(lambda issues: "COUNTRY_COORDINATE_MISMATCH" in issues)


DOMAIN_RULES = [
    Rule("zero_zero_coordinates", REJECT, "coordinates are exactly (0, 0)",
         not_null_island, "latitude"),
    Rule("not_detected", REJECT, "a survey record saying the animal was NOT found",
         is_a_presence_record, "occurrence_status"),
    Rule("wrong_species", REJECT, "GBIF filed it under a different species than we asked for",
         is_the_species_we_asked_for, "record_species_key"),
    Rule("suspected_swapped_or_negated", WARN,
         "far from where the species is known, but swapped/negated it lands on a known place",
         not_swapped_or_negated, "latitude"),
    Rule("not_a_field_record", WARN, "a museum specimen, lab sample or citation, not a sighting",
         is_a_field_record, "basis_of_record"),
    Rule("country_coordinate_mismatch", WARN,
         "GBIF says the coordinates are not in the stated country",
         gbif_found_no_country_mismatch, "country_code"),
]

RULES = NULL_RULES + TYPE_AND_RANGE_RULES + DUPLICATE_RULES + DOMAIN_RULES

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
}


def build_schema(rules=None):
    rules = RULES if rules is None else rules
    return pa.DataFrameSchema(
        columns=COLUMN_TYPES,
        checks=[pa.Check(rule.passes, name=rule.rule_id) for rule in rules],
    )


def run_rules(df, rules=None):
    """Check every record against every rule.

    Returns a DataFrame with one row per (record, broken rule):
        row, gbif_record_key, rule_id, severity, value
    A record that breaks no rule doesn't appear at all.
    """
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

    results = []
    for rule_id, row in zip(hits["check"], hits["index"]):
        rule = rules_by_id[rule_id]
        results.append({
            "row": int(row),
            "gbif_record_key": df.at[row, "gbif_record_key"],
            "rule_id": rule_id,
            "severity": rule.severity,
            "value": None if pd.isna(df.at[row, rule.show]) is True
                     else str(df.at[row, rule.show]),
        })
    return pd.DataFrame(results, columns=columns).sort_values(["row", "rule_id"],
                                                              ignore_index=True)
