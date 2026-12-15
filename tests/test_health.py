"""Tests for health.py: freshness and volume, with simulated runs."""

from datetime import datetime, timedelta, timezone

import pytest

from gbif_quality import health, warehouse

START = datetime(2026, 12, 1, tzinfo=timezone.utc)
SPECIES = ["Panthera uncia", "Grus americana"]


@pytest.fixture
def con(tmp_path):
    connection = warehouse.connect(tmp_path / "test.duckdb")
    yield connection
    connection.close()


def add_run(con, run_id, day, keys_by_species, status="success"):
    """A fake run `day` days after START with the given GBIF keys per species."""
    started = START + timedelta(days=day)
    con.execute("INSERT INTO runs VALUES (?, ?, ?, ?, 0, 0)", [run_id, started, started, status])
    for name, keys in keys_by_species.items():
        for key in keys:
            con.execute("""INSERT INTO raw_occurrences
                           VALUES (?, 1, ?, ?, ?, 'test', '{"eventDate": "2026-11-30"}')""",
                        [run_id, name, key, started])


def check(con, run_id, start_year=2020):
    return health.check_run(con, run_id, SPECIES, start_year).set_index("searched_name")


def test_first_run_has_no_history(con):
    add_run(con, "R1", 0, {"Panthera uncia": range(100), "Grus americana": range(1000, 2000)})
    result = check(con, "R1")
    assert set(result["freshness_status"]) == {"first run"}
    assert set(result["volume_status"]) == {"no history"}
    assert result.at["Panthera uncia", "new_records"] == 100


def test_new_records_are_keys_never_seen_before(con):
    add_run(con, "R1", 0, {"Panthera uncia": range(100)})
    add_run(con, "R2", 1, {"Panthera uncia": range(103)})        # 3 new keys
    result = check(con, "R2")
    assert result.at["Panthera uncia", "new_records"] == 3
    assert result.at["Panthera uncia", "days_since_new_records"] == 0


def test_volume_drop_warns_then_alerts(con):
    add_run(con, "R1", 0, {"Panthera uncia": range(100), "Grus americana": range(1000, 2000)})
    add_run(con, "R2", 1, {"Panthera uncia": range(90),           # -10%
                           "Grus americana": range(1000, 1500)})  # -50%
    result = check(con, "R2")
    assert result.at["Panthera uncia", "volume_status"] == "drop"
    assert result.at["Panthera uncia", "volume_severity"] == "warn"
    assert result.at["Grus americana", "volume_status"] == "big drop"
    assert result.at["Grus americana", "volume_change_pct"] == -50.0


def test_missing_species_is_an_alert(con):
    add_run(con, "R1", 0, {"Panthera uncia": range(100), "Grus americana": range(1000, 2000)})
    add_run(con, "R2", 1, {"Grus americana": range(1000, 2000)})
    result = check(con, "R2")
    assert result.at["Panthera uncia", "volume_status"] == "missing"
    assert result.at["Panthera uncia", "volume_severity"] == "alert"
    assert result.at["Panthera uncia", "freshness_status"] == "no records"


def test_volume_uses_median_so_one_odd_run_does_not_count(con):
    add_run(con, "R1", 0, {"Panthera uncia": range(100)})
    add_run(con, "R2", 1, {"Panthera uncia": range(10)})          # one bad run
    add_run(con, "R3", 2, {"Panthera uncia": range(100)})
    add_run(con, "R4", 3, {"Panthera uncia": range(100)})
    assert check(con, "R4").at["Panthera uncia", "volume_status"] == "ok"


def test_failed_runs_are_not_history(con):
    add_run(con, "R1", 0, {"Panthera uncia": range(100)})
    add_run(con, "R2", 1, {"Panthera uncia": range(5)}, status="failed")
    add_run(con, "R3", 2, {"Panthera uncia": range(100)})
    result = check(con, "R3")
    assert result.at["Panthera uncia", "baseline_median_rows"] == 100
    assert result.at["Panthera uncia", "new_records"] == 0


def test_common_species_goes_stale_after_a_quiet_month(con):
    # 2,000 records since 2020 -> under a day between records -> 30-day floor.
    add_run(con, "R1", 0, {"Grus americana": range(2000)})
    add_run(con, "R2", 40, {"Grus americana": range(2000)})       # 40 days, nothing new
    assert check(con, "R2").at["Grus americana", "freshness_status"] == "stale"


def test_rare_species_quiet_for_months_is_normal(con):
    # 14 records since 2020 (giant panda): about one every 5 months.
    add_run(con, "R1", 0, {"Panthera uncia": range(14)})
    add_run(con, "R2", 120, {"Panthera uncia": range(14)})        # 4 months, nothing new
    result = check(con, "R2")
    assert result.at["Panthera uncia", "freshness_status"] == "ok"
    assert result.at["Panthera uncia", "expected_quiet_days"] > 120


@pytest.mark.parametrize("rows, baseline, status", [
    (100, None, "no history"), (0, 100, "missing"), (75, 100, "big drop"),
    (94, 100, "drop"), (96, 100, "ok"), (160, 100, "jump"),
])
def test_volume_thresholds(rows, baseline, status):
    assert health.volume_status(rows, baseline)[0] == status


def test_quiet_limit_formula():
    as_of = datetime(2026, 1, 1, tzinfo=timezone.utc)      # 2,192 days after 2020-01-01
    assert health.expected_quiet_days(2192, 2020, as_of) == 30          # 1/day -> floor
    assert health.expected_quiet_days(14, 2020, as_of) == round(4.60517 * 2192 / 14)
    assert health.expected_quiet_days(0, 2020, as_of) is None
