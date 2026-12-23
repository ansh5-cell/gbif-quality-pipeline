"""Tests for rules.py. Each test builds a few fake records and checks which
rules they break."""

import json

import pandas as pd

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


# ------------------------------------------------------ Stage 8 rules ----

def test_event_date_pileup_needs_both_size_and_share():
    df = pd.DataFrame({
        "dataset_date_records": [1_784_961, 999, 5_000, None],
        "dataset_date_share": [0.97, 0.99, 0.10, None],
    })
    assert rules.date_not_a_pileup(df).tolist() == [False, True, True, True]


def test_introduced_population_from_range_or_from_the_record():
    df = pd.DataFrame({
        "introduced_here": [True, False, False, None],
        "establishment_means": [None, "introduced", "native", None],
    })
    assert rules.not_an_introduced_population(df).tolist() == [False, False, True, True]


def test_stage8_rules_pass_everything_without_their_columns():
    df = pd.DataFrame({"latitude": [1.0, 2.0]})
    assert rules.date_not_a_pileup(df).all()
    assert rules.not_an_introduced_population(df).all()


def test_direct_rules_match_the_pandera_version():
    """run_rules (fast) and run_rules_with_pandera (Stage 3) must agree exactly."""
    changes = [{}, {"decimalLatitude": None}, {"decimalLongitude": "abc"},
               {"decimalLatitude": 95}, {"eventDate": None}, {"eventDate": "2021-05"},
               {"eventDate": "not a date"}, {"eventDate": "2999-01-01"},
               {"occurrenceStatus": "ABSENT"}, {"basisOfRecord": "PRESERVED_SPECIMEN"},
               {"individualCount": -2}, {"coordinateUncertaintyInMeters": 50_000},
               {"decimalLatitude": 0, "decimalLongitude": 0}, {"speciesKey": 1},
               {"species": None}, {}, {"recordedBy": "other"}]
    rows = [(i + 1, 2435238, json.dumps(dict(GOOD, **change))) for i, change in enumerate(changes)]
    rows.append(rows[0])                               # the same GBIF key twice
    df = parse.parse_records(rows)
    fast, pandera = rules.run_rules(df), rules.run_rules_with_pandera(df)
    assert fast["rule_id"].nunique() >= 10
    pd.testing.assert_frame_equal(fast.astype(str), pandera.astype(str))


def test_a_rule_answering_na_counts_as_a_pass():
    df = parse.parse_records([(1, 2435238, json.dumps(GOOD)), (2, 2435238, json.dumps(GOOD))])

    def rule(answers):
        return rules.Rule("unsure", rules.WARN, "test", lambda d: pd.Series(
            answers, index=d.index, dtype="boolean"), "species")

    assert rules.run_rules(df, [rule([pd.NA, False])])["row"].tolist() == [1]
    # Pandera agrees when nothing else fails. (Mixed with failures, its report
    # has a row with no index: one more reason run_rules no longer uses it.)
    assert rules.run_rules_with_pandera(df, [rule([pd.NA, True])]).empty


def test_dbt_rules_seed_matches_the_code():
    """dbt/seeds/rules.csv is generated from rules.py (stage10_build_seeds.py)."""
    import csv
    from pathlib import Path
    seed = Path(__file__).resolve().parent.parent / "dbt" / "seeds" / "rules.csv"
    with open(seed) as file:
        rows = list(csv.DictReader(file))
    assert [(r["rule_id"], r["severity"], r["category"], r["why"]) for r in rows] == [
        (r.rule_id, r.severity, rules.CATEGORY_BY_RULE[r.rule_id], r.why) for r in rules.RULES]
