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

RULES = NULL_RULES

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
