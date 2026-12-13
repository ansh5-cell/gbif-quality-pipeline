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
from pathlib import Path

import duckdb
import pandas as pd

from gbif_quality import raw_store

DB_PATH = Path("data/warehouse.duckdb")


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
