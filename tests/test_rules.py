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
