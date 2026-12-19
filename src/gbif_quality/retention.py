"""Stage 6: keep the database small enough to commit to git.

Measured on the real data (one run of 48,449 records):
    newest run's full detail kept     24.9 MB file, ~19 MB per git commit
    + slim_for_commit()                6.8 MB file, ~1.7 MB per git commit
(git keeps every committed version, so the per-commit size is what the
repository grows by each day).

Each run adds about 28 MB to data/warehouse.duckdb, almost all of it
per-record DETAIL (the raw JSON, validation results, clean and quarantine
rows). The SUMMARY tables (one row per run, rule or species) are tiny.

Policy:
- DETAIL tables keep only the newest KEEP_DETAIL_RUNS successful runs.
- SUMMARY tables, record_first_seen and runs are kept forever: they're all
  the dashboard's trend charts and Stage 5's history checks need.

Deleting rows doesn't shrink a DuckDB file, so compact() rewrites it.
"""

import os
from pathlib import Path

import duckdb

KEEP_DETAIL_RUNS = 1

DETAIL_TABLES = ["raw_occurrences", "validation_results",
                 "clean_sightings", "quarantine_sightings"]


def runs_to_keep(con, keep):
    """The newest `keep` successful runs."""
    return [r[0] for r in con.execute(
        "SELECT run_id FROM runs WHERE status = 'success' ORDER BY run_id DESC LIMIT ?",
        [keep]).fetchall()]


def existing_tables(con):
    return {r[0] for r in con.execute("SELECT table_name FROM duckdb_tables()").fetchall()}


def prune_detail(con, keep=KEEP_DETAIL_RUNS):
    """Delete detail rows of every run except the newest `keep` successful ones.

    Returns {table: rows deleted}.
    """
    kept = runs_to_keep(con, keep)
    deleted = {}
    tables = existing_tables(con)
    for table in DETAIL_TABLES:
        if table not in tables:
            continue
        if kept:
            placeholders = ", ".join("?" for _ in kept)
            where, params = f"run_id NOT IN ({placeholders})", kept
        else:
            where, params = "TRUE", []
        deleted[table] = con.execute(
            f"SELECT count(*) FROM {table} WHERE {where}", params).fetchone()[0]
        con.execute(f"DELETE FROM {table} WHERE {where}", params)
    return deleted


def slim_for_commit(con):
    """Drop what's kept elsewhere or repeated, before committing the file.

    - raw_occurrences and validation_results: the raw JSON is saved as a
      workflow artifact (data/raw/...), and the validation results can be
      rebuilt from it.
    - quarantine rows with severity "warn": the same warnings are in
      clean_sightings.warnings. Rejects stay, with their original JSON.
    """
    tables = existing_tables(con)
    deleted = {}
    for table in ["raw_occurrences", "validation_results"]:
        if table in tables:
            deleted[table] = con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            con.execute(f"DELETE FROM {table}")
    if "quarantine_sightings" in tables:
        deleted["quarantine_sightings (warn)"] = con.execute(
            "SELECT count(*) FROM quarantine_sightings WHERE severity = 'warn'").fetchone()[0]
        con.execute("DELETE FROM quarantine_sightings WHERE severity = 'warn'")
    return deleted


def compact(db_path):
    """Rewrite the database file so the space of deleted rows is given back."""
    db_path = Path(db_path)
    compact_path = db_path.with_name(db_path.stem + ".compact.duckdb")
    if compact_path.exists():
        compact_path.unlink()
    con = duckdb.connect()
    con.execute(f"ATTACH '{db_path}' AS old (READ_ONLY)")
    con.execute(f"ATTACH '{compact_path}' AS new")
    con.execute("COPY FROM DATABASE old TO new")
    con.close()
    os.replace(compact_path, db_path)
    return db_path.stat().st_size
