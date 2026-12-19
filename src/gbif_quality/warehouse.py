"""Stage 2, step 2: load the raw JSON files into a DuckDB database.

DuckDB is a database that lives in a single file (data/warehouse.duckdb).
No server to install; you query it with SQL.

Two tables:
- runs: one row per pipeline run (when it started, how it went).
- raw_occurrences: one row per GBIF record per run. The whole record is kept
  in a JSON column, because Stage 1 showed records have up to 154 different
  fields and publishers add new ones. A fixed set of columns would break
  (or silently drop data) the first time GBIF sends a field we didn't expect.
  Stage 3 will pull out and check the fields we care about.
"""

import json
import os
from pathlib import Path

import duckdb
import pandas as pd

from gbif_quality import raw_store

# GBIF_DB_PATH lets the scheduled workflow use published/warehouse.duckdb
# (the copy it commits), so it never touches your local working database.
DB_PATH = Path(os.environ.get("GBIF_DB_PATH", "data/warehouse.duckdb"))


def connect(db_path=DB_PATH):
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(db_path))
    create_tables(con)
    return con


def create_tables(con):
    """Create the tables if they don't exist yet. Safe to call every run."""
    con.execute("""
        CREATE TABLE IF NOT EXISTS runs (
            run_id        VARCHAR PRIMARY KEY,
            started_at    TIMESTAMPTZ NOT NULL,
            finished_at   TIMESTAMPTZ,
            status        VARCHAR NOT NULL,   -- running / success / partial / failed
            species_count INTEGER,
            record_count  INTEGER
        )
    """)
    con.execute("""
        CREATE TABLE IF NOT EXISTS raw_occurrences (
            run_id          VARCHAR NOT NULL,
            species_key     BIGINT  NOT NULL,  -- GBIF's accepted species key
            searched_name   VARCHAR NOT NULL,  -- the name from watchlist.yaml
            gbif_record_key BIGINT,            -- the record's own "key" (can be missing in bad data)
            fetched_at      TIMESTAMPTZ NOT NULL,
            source_file     VARCHAR NOT NULL,  -- which raw JSON file this came from
            record          JSON NOT NULL      -- the full record, untouched
        )
    """)


def start_run(con, run_id, started_at):
    con.execute(
        "INSERT INTO runs (run_id, started_at, status) VALUES (?, ?, 'running')",
        [run_id, started_at],
    )


def finish_run(con, run_id, status, species_count, record_count, finished_at=None):
    con.execute(
        """UPDATE runs
           SET finished_at = ?, status = ?, species_count = ?, record_count = ?
           WHERE run_id = ?""",
        [finished_at or raw_store.utc_now(), status, species_count, record_count, run_id],
    )


def load_raw_file(con, path):
    """Load one raw JSON file into raw_occurrences. Returns rows loaded.

    Loading the same file twice does NOT create duplicates: we first delete
    any rows already loaded for this run + species, then insert. Doing both
    inside one transaction means a crash can't leave it half-done.
    """
    payload = raw_store.read_raw_json(path)
    species = payload["species"]
    records = payload["records"]

    rows = pd.DataFrame({
        "run_id": payload["run_id"],
        "species_key": species["species_key"],
        "searched_name": species["searched_name"],
        "gbif_record_key": pd.array([r.get("key") for r in records], dtype="Int64"),
        "fetched_at": pd.Timestamp(payload["fetched_at"]),
        "source_file": str(path),
        "record": [json.dumps(r) for r in records],
    })

    con.execute("BEGIN TRANSACTION")
    try:
        con.execute(
            "DELETE FROM raw_occurrences WHERE run_id = ? AND species_key = ?",
            [payload["run_id"], species["species_key"]],
        )
        if len(rows) > 0:
            con.register("incoming_rows", rows)
            con.execute("""
                INSERT INTO raw_occurrences
                SELECT run_id, species_key, searched_name, gbif_record_key,
                       fetched_at, source_file, CAST(record AS JSON)
                FROM incoming_rows
            """)
            con.unregister("incoming_rows")
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise

    return len(rows)


def count_by_species(con, run_id):
    """How many rows each species got in one run (for the end-of-run summary)."""
    return con.execute(
        """SELECT searched_name, count(*) AS records,
                  count(record->>'decimalLatitude') AS with_coordinates
           FROM raw_occurrences
           WHERE run_id = ?
           GROUP BY searched_name
           ORDER BY records DESC""",
        [run_id],
    ).fetchall()


# ------------------------------------------------------------ Stage 3 ----

def create_validation_table(con):
    """One row per (record, broken rule). A record with no rows passed everything."""
    con.execute("""
        CREATE TABLE IF NOT EXISTS validation_results (
            run_id          VARCHAR NOT NULL,
            searched_name   VARCHAR NOT NULL,
            gbif_record_key BIGINT,
            rule_id         VARCHAR NOT NULL,
            severity        VARCHAR NOT NULL,   -- reject / warn
            value           VARCHAR             -- the value that broke the rule
        )
    """)


def latest_successful_run(con):
    row = con.execute(
        "SELECT run_id FROM runs WHERE status = 'success' ORDER BY run_id DESC LIMIT 1"
    ).fetchone()
    return row[0] if row else None


def load_run_records(con, run_id):
    """All raw records of one run: (searched_name, gbif_record_key, species_key, record)."""
    return con.execute(
        """SELECT searched_name, gbif_record_key, species_key, CAST(record AS VARCHAR)
           FROM raw_occurrences WHERE run_id = ?
           ORDER BY searched_name, gbif_record_key""",
        [run_id],
    ).fetchall()


def save_validation_results(con, run_id, results):
    """Replace this run's validation results (re-running never duplicates)."""
    create_validation_table(con)
    con.execute("BEGIN TRANSACTION")
    try:
        con.execute("DELETE FROM validation_results WHERE run_id = ?", [run_id])
        if len(results) > 0:
            rows = results.assign(run_id=run_id)[
                ["run_id", "searched_name", "gbif_record_key", "rule_id", "severity", "value"]]
            con.register("incoming_results", rows)
            con.execute("INSERT INTO validation_results SELECT * FROM incoming_results")
            con.unregister("incoming_results")
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise


# ------------------------------------------------------------ Stage 4 ----

STAGE4_TABLES = {
    # One tidy row per usable sighting (pass or warn).
    "clean_sightings": """
        run_id VARCHAR NOT NULL, gbif_record_key BIGINT, searched_name VARCHAR,
        species_key BIGINT, species VARCHAR, latitude DOUBLE, longitude DOUBLE,
        coordinate_uncertainty_m DOUBLE, event_date DATE, date_precision VARCHAR,
        country_code VARCHAR, basis_of_record VARCHAR, recorded_by VARCHAR,
        individual_count DOUBLE, verdict VARCHAR, warnings VARCHAR[]""",
    # One row per flagged record (warn or reject), with the original record.
    "quarantine_sightings": """
        run_id VARCHAR NOT NULL, gbif_record_key BIGINT, searched_name VARCHAR,
        severity VARCHAR, rules_failed VARCHAR[], reasons VARCHAR, record JSON,
        quarantined_at TIMESTAMPTZ""",
    # Headline numbers per run: what the Stage 6 dashboard will chart.
    "run_quality": """
        run_id VARCHAR PRIMARY KEY, checked_at TIMESTAMPTZ, rows_pulled INTEGER,
        passed INTEGER, warned INTEGER, rejected INTEGER, not_detected INTEGER,
        pass_rate DOUBLE, usable_rate DOUBLE""",
    "run_rule_counts": """
        run_id VARCHAR NOT NULL, rule_id VARCHAR, category VARCHAR,
        severity VARCHAR, records INTEGER""",
    "run_species_quality": """
        run_id VARCHAR NOT NULL, searched_name VARCHAR, rows_pulled INTEGER,
        passed INTEGER, warned INTEGER, rejected INTEGER, pass_rate DOUBLE""",
}


def create_stage4_tables(con):
    for name, columns in STAGE4_TABLES.items():
        con.execute(f"CREATE TABLE IF NOT EXISTS {name} ({columns})")


def save_stage4_tables(con, run_id, tables):
    """Replace one run's rows in every Stage 4 table, all or nothing.

    tables: {table name: DataFrame whose columns match the table, in order}.
    """
    create_stage4_tables(con)
    con.execute("BEGIN TRANSACTION")
    try:
        for name in STAGE4_TABLES:
            con.execute(f"DELETE FROM {name} WHERE run_id = ?", [run_id])
            rows = tables[name]
            if len(rows) > 0:
                con.register("incoming", rows)
                con.execute(f"INSERT INTO {name} SELECT * FROM incoming")
                con.unregister("incoming")
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise


def previous_run_quality(con, run_id):
    """The run_quality row of the latest run before this one, or None."""
    create_stage4_tables(con)
    row = con.execute(
        """SELECT run_id, rows_pulled, pass_rate, usable_rate, rejected
           FROM run_quality WHERE run_id < ? ORDER BY run_id DESC LIMIT 1""",
        [run_id],
    ).fetchone()
    if row is None:
        return None
    return dict(zip(["run_id", "rows_pulled", "pass_rate", "usable_rate", "rejected"], row))


# ------------------------------------------------------------ Stage 5 ----

STAGE5_TABLES = {
    "run_schema_drift": """
        run_id VARCHAR NOT NULL, field VARCHAR, change VARCHAR, severity VARCHAR,
        detail VARCHAR, expected VARCHAR, found VARCHAR""",
    "run_species_health": """
        run_id VARCHAR NOT NULL, searched_name VARCHAR, rows INTEGER,
        baseline_median_rows DOUBLE, volume_change_pct DOUBLE, volume_status VARCHAR,
        volume_severity VARCHAR, new_records INTEGER, days_since_new_records DOUBLE,
        expected_quiet_days INTEGER, freshness_status VARCHAR,
        freshness_severity VARCHAR, newest_event_date VARCHAR""",
}


def create_stage5_tables(con):
    for name, columns in STAGE5_TABLES.items():
        con.execute(f"CREATE TABLE IF NOT EXISTS {name} ({columns})")
    # Kept forever (small: one row per GBIF key), so freshness still works
    # after old runs' raw rows are deleted by retention.py.
    con.execute("""
        CREATE TABLE IF NOT EXISTS record_first_seen (
            searched_name VARCHAR NOT NULL, gbif_record_key BIGINT NOT NULL,
            first_run_id VARCHAR NOT NULL,
            PRIMARY KEY (searched_name, gbif_record_key))""")


def save_stage5_tables(con, run_id, tables):
    """Replace one run's drift and health rows, all or nothing."""
    con.execute("BEGIN TRANSACTION")
    try:
        create_stage5_tables(con)
        for name in STAGE5_TABLES:
            con.execute(f"DELETE FROM {name} WHERE run_id = ?", [run_id])
            rows = tables[name].assign(run_id=run_id)
            rows = rows[["run_id"] + [c for c in rows.columns if c != "run_id"]]
            if len(rows) > 0:
                con.register("incoming", rows)
                con.execute(f"INSERT INTO {name} SELECT * FROM incoming")
                con.unregister("incoming")
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
