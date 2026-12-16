"""Tests for retention.py: detail is pruned, history is kept."""

from datetime import datetime, timezone

import pytest

from gbif_quality import retention, warehouse

T = datetime(2026, 12, 1, tzinfo=timezone.utc)


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "test.duckdb"
    con = warehouse.connect(path)
    warehouse.create_stage4_tables(con)
    warehouse.create_stage5_tables(con)
    for run_id, status in [("R1", "success"), ("R2", "failed"), ("R3", "success"),
                           ("R4", "success")]:
        con.execute("INSERT INTO runs VALUES (?, ?, ?, ?, 1, 2)", [run_id, T, T, status])
        for key in (1, 2):
            con.execute("INSERT INTO raw_occurrences VALUES (?, 1, 'x', ?, ?, 'f', '{}')",
                        [run_id, key, T])
            con.execute("""INSERT INTO clean_sightings (run_id, gbif_record_key)
                           VALUES (?, ?)""", [run_id, key])
        con.execute("INSERT INTO run_quality (run_id, rows_pulled) VALUES (?, 2)", [run_id])
    con.execute("INSERT INTO record_first_seen VALUES ('x', 1, 'R1'), ('x', 2, 'R1')")
    yield path, con
    con.close()


def runs_in(con, table):
    return sorted(r[0] for r in con.execute(f"SELECT DISTINCT run_id FROM {table}").fetchall())


def test_keeps_only_newest_successful_runs_detail(db):
    _, con = db
    deleted = retention.prune_detail(con, keep=1)
    assert runs_in(con, "raw_occurrences") == ["R4"]
    assert runs_in(con, "clean_sightings") == ["R4"]
    assert deleted["raw_occurrences"] == 6        # R1, R2 (failed), R3 x 2 keys


def test_keep_two(db):
    _, con = db
    retention.prune_detail(con, keep=2)
    assert runs_in(con, "raw_occurrences") == ["R3", "R4"]


def test_history_tables_are_never_pruned(db):
    _, con = db
    retention.prune_detail(con, keep=1)
    assert runs_in(con, "run_quality") == ["R1", "R2", "R3", "R4"]
    assert runs_in(con, "runs") == ["R1", "R2", "R3", "R4"]
    assert con.execute("SELECT count(*) FROM record_first_seen").fetchone()[0] == 2


def test_keep_zero_removes_all_detail(db):
    _, con = db
    retention.prune_detail(con, keep=0)
    assert runs_in(con, "raw_occurrences") == []


def test_compact_shrinks_file_and_keeps_data(db):
    path, con = db
    con.execute("""INSERT INTO raw_occurrences
                   SELECT 'R0', 1, 'x', range, ?, 'f', '{"a": "' || repeat(md5(range::VARCHAR), 10) || '"}'
                   FROM range(20000)""", [T])
    con.execute("CHECKPOINT")
    retention.prune_detail(con, keep=1)
    con.execute("CHECKPOINT")
    con.close()
    before = path.stat().st_size
    after = retention.compact(path)
    assert after < before
    con = warehouse.connect(path)
    assert runs_in(con, "raw_occurrences") == ["R4"]
    assert runs_in(con, "run_quality") == ["R1", "R2", "R3", "R4"]
    con.close()


def test_slim_keeps_clean_rows_and_rejects_only(db):
    _, con = db
    con.execute("""INSERT INTO quarantine_sightings (run_id, gbif_record_key, severity)
                   VALUES ('R4', 1, 'warn'), ('R4', 2, 'reject')""")
    retention.slim_for_commit(con)
    assert con.execute("SELECT count(*) FROM raw_occurrences").fetchone()[0] == 0
    assert con.execute("SELECT severity FROM quarantine_sightings").fetchall() == [("reject",)]
    assert con.execute("SELECT count(*) FROM clean_sightings").fetchone()[0] == 8
    assert con.execute("SELECT count(*) FROM record_first_seen").fetchone()[0] == 2
