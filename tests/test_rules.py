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
    broken = check(GOOD, with_(individualCount=2, recordedBy="b"),
                   with_(individualCount=0, recordedBy="c"),
                   with_(individualCount=1.5, recordedBy="d"),
                   with_(individualCount="lots", recordedBy="e"))
    assert broken[0] == set() and broken[1] == set()
    for row in (2, 3, 4):
        assert "individual_count_invalid" in broken[row]


def test_large_coordinate_uncertainty_is_a_warning():
    broken = check(with_(coordinateUncertaintyInMeters=30000),
                   with_(coordinateUncertaintyInMeters=50, recordedBy="b"))
    assert broken[0] == {"coordinate_uncertainty_large"}
    assert broken[1] == set()


# ----------------------------------------------------------- duplicates ----

def check_with_keys(*keyed_records):
    """Like check(), but we choose each record's GBIF key."""
    rows = [(key, 2435238, json.dumps(r)) for key, r in keyed_records]
    results = rules.run_rules(parse.parse_records(rows))
    broken = {i: set() for i in range(len(keyed_records))}
    for row, rule_id in zip(results["row"], results["rule_id"]):
        broken[row].add(rule_id)
    return broken


def test_same_gbif_key_twice_rejects_only_the_second():
    broken = check_with_keys((5, GOOD), (5, GOOD), (6, with_(recordedBy="other")))
    assert "duplicate_gbif_key" not in broken[0]
    assert "duplicate_gbif_key" in broken[1]
    assert "duplicate_gbif_key" not in broken[2]


def test_same_sighting_under_two_keys_warns_on_the_second():
    broken = check_with_keys((1, GOOD), (2, GOOD))
    assert broken[0] == set()
    assert broken[1] == {"possible_duplicate_sighting"}


def test_different_observer_or_day_is_not_a_duplicate():
    broken = check_with_keys((1, GOOD), (2, with_(recordedBy="someone else")),
                             (3, with_(eventDate="2021-05-04")))
    assert all(found == set() for found in broken.values())


def test_unknown_observer_is_never_called_a_duplicate():
    broken = check_with_keys((1, without("recordedBy")), (2, without("recordedBy")))
    assert all(found == set() for found in broken.values())


def test_clearly_different_animals_are_not_duplicates():
    # Real case: a tiger survey files each tiger on its own record.
    broken = check_with_keys((1, with_(sex="Female", lifeStage="Adult")),
                             (2, with_(lifeStage="Subadult")))
    assert all(found == set() for found in broken.values())


# ----------------------------------------------------------- domain/geo ----

def test_zero_zero_is_rejected_but_zero_latitude_alone_is_fine():
    broken = check(with_(decimalLatitude=0, decimalLongitude=0),
                   with_(decimalLatitude=0, decimalLongitude=77, recordedBy="b"))
    assert "zero_zero_coordinates" in broken[0]
    assert "zero_zero_coordinates" not in broken[1]


def test_not_detected_is_rejected():
    assert "not_detected" in check(with_(occurrenceStatus="NOT_DETECTED"))[0]


def test_wrong_species_is_rejected():
    assert "wrong_species" in check(with_(speciesKey=999))[0]


def test_museum_specimen_is_a_warning():
    assert check(with_(basisOfRecord="PRESERVED_SPECIMEN"))[0] == {"not_a_field_record"}
    assert check(with_(basisOfRecord="HUMAN_OBSERVATION"))[0] == set()


def test_gbif_country_mismatch_flag_becomes_a_warning():
    assert check(with_(issues=["COUNTRY_COORDINATE_MISMATCH"]))[0] == {
        "country_coordinate_mismatch"}


def snow_leopards_plus(*extra):
    """40 normal snow leopard sightings in 4 spots around (40N, 80E), then the extras."""
    spots = [(40.5, 80.5), (41.5, 80.5), (40.5, 81.5), (41.5, 81.5)]
    normal = [with_(decimalLatitude=spots[i % 4][0], decimalLongitude=spots[i % 4][1],
                    recordedBy=f"p{i}") for i in range(40)]
    return check(*normal, *extra)


def test_swapped_coordinates_are_caught():
    broken = snow_leopards_plus(with_(decimalLatitude=80.5, decimalLongitude=40.5,
                                      recordedBy="typo"))
    assert "suspected_swapped_or_negated" in broken[40]
    assert all("suspected_swapped_or_negated" not in broken[i] for i in range(40))


def test_lost_minus_sign_is_caught():
    broken = snow_leopards_plus(with_(decimalLatitude=-40.5, decimalLongitude=80.5,
                                      recordedBy="typo"))
    assert "suspected_swapped_or_negated" in broken[40]


def test_far_away_but_no_fix_helps_is_not_flagged():
    # A zoo in the USA: odd, but swapping or flipping signs doesn't fix it.
    broken = snow_leopards_plus(with_(decimalLatitude=41.9, decimalLongitude=-87.6,
                                      recordedBy="zoo"))
    assert "suspected_swapped_or_negated" not in broken[40]


def test_a_little_outside_known_places_is_not_flagged():
    # 2 squares away from known places: a real animal wandering, not a typo.
    broken = snow_leopards_plus(with_(decimalLatitude=43.5, decimalLongitude=80.5,
                                      recordedBy="wanderer"))
    assert "suspected_swapped_or_negated" not in broken[40]


def test_small_species_has_no_usual_area():
    broken = check(GOOD, with_(decimalLatitude=77, decimalLongitude=43.1, recordedBy="b"))
    assert all("suspected_swapped_or_negated" not in found for found in broken.values())
