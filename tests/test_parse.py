"""Tests for parse.py: reading messy GBIF values into proper types."""

import json
from datetime import date

import pandas as pd
import pytest

from gbif_quality import parse


@pytest.mark.parametrize("text, expected", [
    ("2021-05-03", (date(2021, 5, 3), "day")),
    ("2026-01-29T14:08", (date(2026, 1, 29), "day")),
    ("2022-10-14T19:33:05.954Z", (date(2022, 10, 14), "day")),
    ("2021-01", (date(2021, 1, 1), "month")),
    ("2025", (date(2025, 1, 1), "year")),
    ("2021-02-30", (None, None)),          # looks like a date, isn't one
    ("last tuesday", (None, None)),
])
def test_parse_one_date(text, expected):
    assert parse.parse_event_date(text) == expected


@pytest.mark.parametrize("text, expected", [
    ("2021-08-09/2021-08-10", (date(2021, 8, 9), "day")),     # 1 day
    ("2023-12-03/2023-12-07", (date(2023, 12, 3), "month")),  # 4 days
    ("2021-06-01/2021-08-11", (date(2021, 6, 1), "year")),    # over 2 months
    ("2021-08-09/11", (date(2021, 8, 9), "month")),           # shortened end
    ("2021-08-11/2021-08-09", (None, None)),                  # ends before it starts
])
def test_parse_date_ranges(text, expected):
    assert parse.parse_event_date(text) == expected


def test_missing_date_is_none():
    assert parse.parse_event_date(None) == (None, None)


def make_rows(*records):
    return [(i + 1, 2435238, json.dumps(r)) for i, r in enumerate(records)]


def test_parse_records_types_and_bad_values():
    df = parse.parse_records(make_rows(
        {"species": "Uncia uncia", "decimalLatitude": 43.1, "decimalLongitude": 77.0,
         "eventDate": "2021-05-03", "speciesKey": 2435238, "individualCount": 2},
        {"decimalLatitude": "not a number", "eventDate": "2022"},
    ))

    assert df["latitude"].dtype == float
    assert df.loc[0, "latitude"] == 43.1
    assert pd.isna(df.loc[1, "latitude"])               # unreadable -> NaN
    assert df.loc[1, "latitude_raw"] == "not a number"  # but the raw value is kept
    assert df.loc[0, "event_date"] == pd.Timestamp("2021-05-03")
    assert df.loc[1, "date_precision"] == "year"
    assert df.loc[0, "record_species_key"] == 2435238
    assert pd.isna(df.loc[1, "record_species_key"])
    assert df.loc[1, "gbif_issues"] == []


def test_parse_no_records():
    assert len(parse.parse_records([])) == 0
