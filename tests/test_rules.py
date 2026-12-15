"""Tests for rules.py. Each test builds a few fake records and checks which
rules they break."""

import json

from gbif_quality import parse, rules

GOOD = {"species": "Uncia uncia", "decimalLatitude": 43.1, "decimalLongitude": 77.0,
        "eventDate": "2021-05-03", "speciesKey": 2435238,
        "occurrenceStatus": "PRESENT", "recordedBy": "someone", "countryCode": "KZ"}


def check(*records):
    """Parse fake records and return {row number: set of broken rule ids}."""
    rows = [(i + 1, 2435238, json.dumps(r)) for i, r in enumerate(records)]
    results = rules.run_rules(parse.parse_records(rows))
    broken = {i: set() for i in range(len(records))}
    for row, rule_id in zip(results["row"], results["rule_id"]):
        broken[row].add(rule_id)
    return broken


def without(field):
    record = dict(GOOD)
    del record[field]
    return record


def test_good_record_breaks_nothing():
    assert check(GOOD) == {0: set()}


def test_each_missing_field_is_caught():
    broken = check(without("species"), without("decimalLatitude"),
                   without("decimalLongitude"), without("eventDate"))
    assert "species_missing" in broken[0]
    assert "latitude_missing" in broken[1]
    assert "longitude_missing" in broken[2]
    assert "event_date_missing" in broken[3]


def test_results_have_severity_and_value():
    results = rules.run_rules(parse.parse_records(
        [(7, 2435238, json.dumps(without("decimalLatitude")))]))
    row = results[results["rule_id"] == "latitude_missing"].iloc[0]
    assert row["severity"] == rules.REJECT
    assert row["gbif_record_key"] == 7


def test_wrong_column_type_is_a_bug_not_bad_data():
    df = parse.parse_records([(1, 2435238, json.dumps(GOOD))])
    df["latitude"] = df["latitude"].astype(str)        # simulate a bug in parse.py
    try:
        rules.run_rules(df)
    except TypeError as error:
        assert "latitude" in str(error)
    else:
        raise AssertionError("expected a TypeError")


# ------------------------------------------------------- types + ranges ----

def with_(**changes):
    return {**GOOD, **changes}


def test_numbers_that_are_not_numbers():
    broken = check(with_(decimalLatitude="north-ish"), with_(decimalLongitude=""))
    assert "latitude_not_a_number" in broken[0]
    assert "longitude_not_a_number" in broken[1]


def test_coordinates_out_of_range():
    broken = check(with_(decimalLatitude=91), with_(decimalLongitude=-180.5),
                   with_(decimalLatitude=-90, decimalLongitude=180))   # edges are fine
    assert "latitude_out_of_range" in broken[0]
    assert "longitude_out_of_range" in broken[1]
    assert broken[2] == set()


def test_missing_latitude_is_only_blamed_once():
    assert check(without("decimalLatitude"))[0] == {"latitude_missing"}


def test_bad_and_future_dates(monkeypatch):
    import pandas as pd
    monkeypatch.setattr(rules, "today", lambda: pd.Timestamp("2026-12-14"))
    broken = check(with_(eventDate="2021-13-45"), with_(eventDate="2027-01-01"),
                   with_(eventDate="2026-12-14"))
    assert "event_date_unparseable" in broken[0]
    assert "event_date_in_future" in broken[1]
    assert broken[2] == set()


def test_year_only_date_is_a_warning():
    results = rules.run_rules(parse.parse_records(
        [(1, 2435238, json.dumps(with_(eventDate="2022")))]))
    assert list(results["rule_id"]) == ["event_date_imprecise"]
    assert list(results["severity"]) == [rules.WARN]


def test_individual_count_only_checked_when_present():
    broken = check(GOOD, with_(individualCount=2), with_(individualCount=0),
                   with_(individualCount=1.5), with_(individualCount="lots"))
    assert broken[0] == set() and broken[1] == set()
    for row in (2, 3, 4):
        assert "individual_count_invalid" in broken[row]


def test_large_coordinate_uncertainty_is_a_warning():
    broken = check(with_(coordinateUncertaintyInMeters=30000),
                   with_(coordinateUncertaintyInMeters=50))
    assert broken[0] == {"coordinate_uncertainty_large"}
    assert broken[1] == set()
