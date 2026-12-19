"""Tests for profile.py, using tiny hand-made records."""

from gbif_quality import profile

RECORDS = [
    {"key": 1, "decimalLatitude": 43.1, "eventDate": "2026-01-29T14:08",
     "issues": ["COORDINATE_ROUNDED"], "basisOfRecord": "HUMAN_OBSERVATION"},
    {"key": 2, "decimalLatitude": None, "eventDate": "2021-05-03",
     "issues": [], "basisOfRecord": "HUMAN_OBSERVATION", "individualCount": 2},
    {"key": 3, "eventDate": "2020-01/2020-03",
     "issues": ["COORDINATE_ROUNDED", "ZERO_COORDINATE"]},
]


def test_missing_percent_counts_absent_and_none():
    df = profile.records_to_dataframe(RECORDS)
    table = profile.profile_fields(df, fields=["decimalLatitude", "individualCount"])
    lat_row = table[table["field"] == "decimalLatitude"].iloc[0]
    count_row = table[table["field"] == "individualCount"].iloc[0]

    assert lat_row["missing_pct"] == 66.7     # one None, one absent
    assert count_row["missing_pct"] == 66.7


def test_field_that_never_appears_is_100_percent_missing():
    df = profile.records_to_dataframe(RECORDS)
    table = profile.profile_fields(df, fields=["recordedBy"])
    assert table.iloc[0]["missing_pct"] == 100.0


def test_event_date_formats():
    assert profile.classify_event_date("2021-05-03") == "date"
    assert profile.classify_event_date("2026-01-29T14:08") == "date + time"
    assert profile.classify_event_date("2020-01/2020-03") == "range (start/end)"
    assert profile.classify_event_date("2020-01") == "year-month only"
    assert profile.classify_event_date("2020") == "year only"
    assert profile.classify_event_date(None) == "missing"


def test_issue_flags_are_counted_and_sorted():
    df = profile.records_to_dataframe(RECORDS)
    counts = profile.count_issue_flags(df)
    assert counts == {"COORDINATE_ROUNDED": 2, "ZERO_COORDINATE": 1}
    assert list(counts)[0] == "COORDINATE_ROUNDED"


def test_count_values_labels_missing():
    df = profile.records_to_dataframe(RECORDS)
    assert profile.count_values(df, "basisOfRecord") == {
        "HUMAN_OBSERVATION": 2, "(missing)": 1}
