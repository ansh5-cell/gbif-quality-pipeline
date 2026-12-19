"""Tests for raw_store.py and warehouse.py.

Everything is written to pytest's tmp_path (a throwaway folder), so the
tests never touch your real data/ folder and never use the internet.
"""

from datetime import datetime, timezone

import pytest

from gbif_quality import raw_store, warehouse

SNOW_LEOPARD = {"species_key": 2435238, "searched_name": "Panthera uncia",
                "gbif_accepted_name": "Uncia uncia", "name_status": "SYNONYM",
                "match_type": "EXACT"}

# Three records with DIFFERENT fields, like real GBIF data.
RECORDS = [
    {"key": 1, "decimalLatitude": 43.1, "decimalLongitude": 77.0, "eventDate": "2021-05-03"},
    {"key": 2, "eventDate": "2022", "issues": ["COORDINATE_ROUNDED"]},   # no coordinates
    {"key": 3, "decimalLatitude": 30.0, "decimalLongitude": 80.0,
     "someNewFieldGbifAddedLater": "surprise"},
]

FETCHED_AT = datetime(2026, 12, 13, 0, 22, tzinfo=timezone.utc)


@pytest.fixture
def con(tmp_path):
    connection = warehouse.connect(tmp_path / "test.duckdb")
    yield connection
    connection.close()


def save(tmp_path, records=RECORDS, run_id="RUN1"):
    return raw_store.save_raw_json(records, run_id, SNOW_LEOPARD, total_count=len(records),
                                   fetched_at=FETCHED_AT, raw_dir=tmp_path / "raw")


def test_run_id_is_sortable_utc_time():
    assert raw_store.new_run_id(FETCHED_AT) == "20261213T002200Z"


def test_slugify_makes_safe_file_names():
    assert raw_store.slugify("Panthera uncia") == "panthera_uncia"
    assert raw_store.slugify("Grus americana (L.)") == "grus_americana_l"


def test_raw_file_keeps_records_exactly(tmp_path):
    path = save(tmp_path)

    assert path == tmp_path / "raw" / "RUN1" / "panthera_uncia.json.gz"
    payload = raw_store.read_raw_json(path)
    assert payload["records"] == RECORDS
    assert payload["record_count"] == 3
    assert payload["species"]["gbif_accepted_name"] == "Uncia uncia"
    # No leftover temporary file.
    assert list(path.parent.glob("*.tmp")) == []


def test_load_puts_one_row_per_record(tmp_path, con):
    rows = warehouse.load_raw_file(con, save(tmp_path))

    assert rows == 3
    keys = con.execute(
        "SELECT gbif_record_key FROM raw_occurrences ORDER BY 1").fetchall()
    assert keys == [(1,), (2,), (3,)]


def test_fields_inside_json_can_be_queried(tmp_path, con):
    warehouse.load_raw_file(con, save(tmp_path))

    # A field only one record has is still there, not dropped.
    surprise = con.execute(
        "SELECT record->>'someNewFieldGbifAddedLater' FROM raw_occurrences "
        "WHERE gbif_record_key = 3").fetchone()[0]
    assert surprise == "surprise"

    summary = warehouse.count_by_species(con, "RUN1")
    assert summary == [("Panthera uncia", 3, 2)]   # 3 records, 2 with coordinates


def test_loading_same_file_twice_makes_no_duplicates(tmp_path, con):
    path = save(tmp_path)
    warehouse.load_raw_file(con, path)
    warehouse.load_raw_file(con, path)

    assert con.execute("SELECT count(*) FROM raw_occurrences").fetchone()[0] == 3


def test_separate_runs_are_kept_side_by_side(tmp_path, con):
    warehouse.load_raw_file(con, save(tmp_path, run_id="RUN1"))
    warehouse.load_raw_file(con, save(tmp_path, records=RECORDS[:1], run_id="RUN2"))

    counts = dict(con.execute(
        "SELECT run_id, count(*) FROM raw_occurrences GROUP BY run_id").fetchall())
    assert counts == {"RUN1": 3, "RUN2": 1}


def test_record_without_key_still_loads(tmp_path, con):
    rows = warehouse.load_raw_file(con, save(tmp_path, records=[{"eventDate": "2021"}]))

    assert rows == 1
    assert con.execute("SELECT gbif_record_key FROM raw_occurrences").fetchone()[0] is None


def test_species_with_zero_records_loads_nothing(tmp_path, con):
    assert warehouse.load_raw_file(con, save(tmp_path, records=[])) == 0


def test_run_status_is_recorded(con):
    warehouse.start_run(con, "RUN1", FETCHED_AT)
    warehouse.finish_run(con, "RUN1", "success", species_count=1, record_count=3)

    status, species, records = con.execute(
        "SELECT status, species_count, record_count FROM runs").fetchone()
    assert (status, species, records) == ("success", 1, 3)
