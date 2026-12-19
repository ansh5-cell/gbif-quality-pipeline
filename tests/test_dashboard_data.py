"""Tests for the dashboard's data functions (dashboard/data.py), on a tiny database."""

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from gbif_quality import warehouse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "dashboard"))
import data  # noqa: E402

T = datetime(2026, 12, 1, tzinfo=timezone.utc)


@pytest.fixture
def con(tmp_path):
    path = tmp_path / "dash.duckdb"
    con = warehouse.connect(path)
    warehouse.create_stage4_tables(con)
    warehouse.create_stage5_tables(con)
    for run_id, pass_rate in [("20261201T060000Z", 40.0), ("20261202T060000Z", 50.0)]:
        con.execute("INSERT INTO runs VALUES (?, ?, ?, 'success', 1, 10)", [run_id, T, T])
        con.execute("""INSERT INTO run_quality (run_id, rows_pulled, passed, warned, rejected,
                       pass_rate, usable_rate) VALUES (?, 10, ?, 4, 1, ?, 90.0)""",
                    [run_id, int(pass_rate / 10), pass_rate])
    run = "20261202T060000Z"
    con.execute("""INSERT INTO run_rule_counts VALUES
                   (?, 'latitude_missing', 'missing values', 'reject', 1),
                   (?, 'event_date_imprecise', 'types and ranges', 'warn', 4),
                   (?, 'not_detected', 'domain', 'reject', 0)""", [run] * 3)
    con.execute("""INSERT INTO run_species_quality VALUES
                   (?, 'Panthera tigris', 10, 5, 4, 1, 50.0),
                   (?, 'Ailurus fulgens', 0, 0, 0, 0, 0.0)""", [run, run])
    con.execute("""INSERT INTO run_species_health (run_id, searched_name, rows, volume_status,
                   volume_severity, freshness_status, freshness_severity)
                   VALUES (?, 'Panthera tigris', 10, 'big drop (-60.0%)', 'alert', 'ok', NULL)""",
                [run])
    con.execute("""INSERT INTO clean_sightings (run_id, gbif_record_key, searched_name,
                   latitude, longitude, verdict) VALUES
                   (?, 1, 'Panthera tigris', 20.0, 80.0, 'pass'),
                   (?, 2, 'Panthera tigris', 21.0, 81.0, 'warn'),
                   (?, 3, 'Ailurus fulgens', NULL, NULL, 'warn')""", [run] * 3)
    yield con
    con.close()


def test_run_label():
    assert data.run_label("20261213T043138Z") == "2026-12-13 04:31"
    assert data.run_label("SIM1") == "SIM1"


def test_runs_overview_is_oldest_first(con):
    overview = data.runs_overview(con)
    assert overview["run_id"].tolist() == ["20261201T060000Z", "20261202T060000Z"]
    assert overview["pass_rate"].tolist() == [40.0, 50.0]


def test_rates_long_has_two_measures_per_run(con):
    long = data.rates_long(data.runs_overview(con))
    assert len(long) == 4
    assert set(long["measure"]) == {"Pass rate", "Usable rate"}


def test_rule_counts_drop_zero_and_sort(con):
    rules = data.rule_counts(con, "20261202T060000Z")
    assert rules["rule_id"].tolist() == ["event_date_imprecise", "latitude_missing"]


def test_species_quality_shares_and_empty_species(con):
    quality = data.species_quality(con, "20261202T060000Z")
    tiger = quality[quality["searched_name"] == "Panthera tigris"].set_index("verdict")
    assert tiger.loc["pass", "share"] == 50.0
    assert tiger["share"].sum() == 100.0
    panda = quality[quality["searched_name"] == "Ailurus fulgens"]
    assert (panda["share"] == 0).all()                 # 0 records: no divide-by-zero


def test_health_status_has_icon_not_colour_only(con):
    health = data.species_health(con, "20261202T060000Z")
    assert health.loc[0, "volume"] == "🔴 big drop (-60.0%)"
    assert health.loc[0, "freshness"] == "🟢 ok"


def test_map_skips_missing_coordinates_and_filters_species(con):
    assert len(data.map_sightings(con, "20261202T060000Z")) == 2
    assert len(data.map_sightings(con, "20261202T060000Z", "Ailurus fulgens")) == 0


def test_find_database_prefers_env(monkeypatch, tmp_path):
    monkeypatch.setenv("DASHBOARD_DB", str(tmp_path / "x.duckdb"))
    assert data.find_database() == tmp_path / "x.duckdb"


def test_open_read_only_cannot_write(con, tmp_path):
    path = tmp_path / "dash.duckdb"
    con.close()
    ro = data.open_read_only(path)
    with pytest.raises(Exception):
        ro.execute("DELETE FROM run_quality")
    ro.close()
