"""Tests for drift.py: simulated dropped, renamed and retyped fields.

Each test writes a few fake raw records to a throwaway DuckDB file, builds
the expected schema from a "baseline" run, then checks a changed run.
"""

import json
from datetime import datetime, timezone

import pytest

from gbif_quality import drift, warehouse

GOOD = {"key": 1, "speciesKey": 7, "species": "Uncia uncia", "decimalLatitude": 43.1,
        "decimalLongitude": 77.0, "coordinateUncertaintyInMeters": 30,
        "eventDate": "2021-05-03", "individualCount": 1, "occurrenceStatus": "PRESENT",
        "basisOfRecord": "HUMAN_OBSERVATION", "recordedBy": "a", "countryCode": "KZ",
        "issues": [], "sex": "Female", "lifeStage": "Adult", "publisherExtra": "x"}


@pytest.fixture
def con(tmp_path):
    connection = warehouse.connect(tmp_path / "test.duckdb")
    yield connection
    connection.close()


def add_run(con, run_id, records):
    for i, record in enumerate(records):
        con.execute(
            """INSERT INTO raw_occurrences VALUES (?, 7, 'Panthera uncia', ?, ?, 'test', ?)""",
            [run_id, i, datetime(2026, 12, 1, tzinfo=timezone.utc), json.dumps(record)])


def changed(**changes):
    """GOOD with some fields changed; a value of DROP removes the field."""
    record = {**GOOD, **changes}
    return {k: v for k, v in record.items() if v is not DROP}


DROP = object()


def findings_for(con, new_records, baseline=None):
    add_run(con, "BASE", baseline or [GOOD] * 10)
    schema = drift.build_expected_schema(con, "BASE")
    add_run(con, "NEW", new_records)
    found = drift.check_run(con, "NEW", schema)
    return {(f.field, f.change): f for f in found.itertuples()}


def test_identical_run_has_no_findings(con):
    assert findings_for(con, [GOOD] * 10) == {}


def test_dropped_field_is_an_alert(con):
    found = findings_for(con, [changed(recordedBy=DROP)] * 10)
    assert found[("recordedBy", "dropped")].severity == "alert"
    assert len(found) == 1


def test_renamed_field_is_recognised(con):
    record = changed(coordinateUncertaintyInMeters=DROP, coordinateUncertaintyMeters=30)
    found = findings_for(con, [record] * 10)
    rename = found[("coordinateUncertaintyInMeters", "renamed")]
    assert rename.severity == "alert" and rename.found == "coordinateUncertaintyMeters"
    # The new name is explained by the rename, so it isn't ALSO reported as new.
    assert ("coordinateUncertaintyMeters", "new_field") not in found


def test_unrelated_new_field_is_not_called_a_rename(con):
    found = findings_for(con, [changed(recordedBy=DROP, waterTemperature=21)] * 10)
    assert ("recordedBy", "dropped") in found
    assert found[("waterTemperature", "new_field")].severity == "info"


def test_type_change_is_an_alert(con):
    found = findings_for(con, [changed(decimalLatitude="43.1")] * 10)
    change = found[("decimalLatitude", "type_change")]
    assert change.severity == "alert"
    assert change.expected == "number" and change.found == "string"


def test_whole_number_vs_decimal_is_not_drift(con):
    assert findings_for(con, [changed(individualCount=1.0)] * 10) == {}


def test_presence_drop_is_a_warning(con):
    # recordedBy on 10/10 records in the baseline, on 8/10 now: -20 points.
    records = [changed(recordedBy=DROP)] * 2 + [GOOD] * 8
    found = findings_for(con, records)
    assert found[("recordedBy", "presence_drop")].severity == "warn"


def test_small_presence_wobble_is_ignored(con):
    # 1 record in 20 missing: -5 points, under the 10-point threshold.
    records = [changed(recordedBy=DROP)] + [GOOD] * 19
    assert findings_for(con, records, baseline=[GOOD] * 20) == {}


def test_optional_field_missing_on_most_records_is_normal(con):
    # sex is on only 1 in 10 records in both runs: no drift.
    sparse = [GOOD] + [changed(sex=DROP)] * 9
    assert findings_for(con, sparse, baseline=sparse) == {}


def test_schema_file_round_trip(tmp_path, con):
    add_run(con, "BASE", [GOOD] * 3)
    schema = drift.build_expected_schema(con, "BASE")
    drift.save_schema(schema, tmp_path / "schema.json")
    loaded = drift.load_schema(tmp_path / "schema.json")
    assert loaded["used_fields"]["decimalLatitude"] == {"types": ["number"],
                                                        "presence_pct": 100.0}
    assert "publisherExtra" in loaded["known_fields"]
