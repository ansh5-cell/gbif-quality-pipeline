"""Tests for the Stage 4 split: where each record ends up."""

import json
from datetime import datetime, timezone

import pandas as pd
import pytest

from gbif_quality import parse, quarantine, rules

CHECKED_AT = datetime(2026, 12, 15, tzinfo=timezone.utc)
GOOD = {"species": "Uncia uncia", "decimalLatitude": 43.1, "decimalLongitude": 77.0,
        "eventDate": "2021-05-03", "speciesKey": 2435238, "recordedBy": "a"}


def split(*records):
    raw_json = [json.dumps(r) for r in records]
    rows = [(i + 1, 2435238, text) for i, text in enumerate(raw_json)]
    df = parse.parse_records(rows)
    df["searched_name"] = "Panthera uncia"
    results = rules.run_rules(df)
    return quarantine.split_run("RUN1", df, results, raw_json, CHECKED_AT)


PASS = GOOD
WARN = {**GOOD, "eventDate": "2021", "recordedBy": "b"}              # year-only date
REJECT = {**GOOD, "occurrenceStatus": "NOT_DETECTED", "recordedBy": "c"}


def test_pass_goes_to_clean_only():
    clean, flagged = split(PASS)
    assert list(clean["verdict"]) == ["pass"]
    assert clean.loc[0, "warnings"] == []
    assert len(flagged) == 0


def test_warn_goes_to_both_with_its_warnings():
    clean, flagged = split(WARN)
    assert list(clean["verdict"]) == ["warn"]
    assert clean.loc[0, "warnings"] == ["event_date_imprecise"]
    assert list(flagged["severity"]) == ["warn"]


def test_reject_goes_to_quarantine_only_with_original_record():
    clean, flagged = split(REJECT)
    assert len(clean) == 0
    row = flagged.iloc[0]
    assert row["severity"] == "reject"
    assert row["rules_failed"] == ["not_detected"]
    assert json.loads(row["record"]) == REJECT          # the untouched original
    assert row["run_id"] == "RUN1" and row["quarantined_at"] == CHECKED_AT
    assert "NOT found" in row["reasons"]


def test_reject_lists_warnings_too():
    clean, flagged = split({**REJECT, "eventDate": "2021"})
    assert flagged.iloc[0]["rules_failed"] == ["event_date_imprecise", "not_detected"]
    assert flagged.iloc[0]["severity"] == "reject"


def test_every_record_lands_exactly_once():
    clean, flagged = split(PASS, WARN, REJECT, {**PASS, "recordedBy": "d"})
    assert len(clean) == 3                      # 2 pass + 1 warn
    assert len(flagged) == 2                    # 1 warn + 1 reject
    assert sorted(clean["gbif_record_key"]) == [1, 2, 4]


def test_clean_columns_are_typed():
    clean, _ = split(PASS)
    assert clean.loc[0, "event_date"] == pd.Timestamp("2021-05-03")
    assert clean.loc[0, "latitude"] == 43.1
    assert list(clean.columns) == quarantine.CLEAN_COLUMNS


def test_bookkeeping_error_is_caught():
    verdict = pd.Series(["pass", "reject"])
    with pytest.raises(AssertionError):
        quarantine.check_every_record_landed_once(
            pd.DataFrame(index=[0, 1]), verdict,
            clean=pd.DataFrame(index=[0, 1]), quarantine=pd.DataFrame(index=[0]))
