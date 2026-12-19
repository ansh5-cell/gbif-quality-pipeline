"""Data loading for the dashboard. Plain functions, so they can be tested
without Streamlit (tests/test_dashboard_data.py).

Every function takes an open, READ-ONLY DuckDB connection.
"""

import os
from datetime import datetime
from pathlib import Path

import duckdb

# The dashboard reads the committed copy (updated daily by the scheduled
# workflow). If it's missing, fall back to your local working database.
DEFAULT_PATHS = [Path("published/warehouse.duckdb"), Path("data/warehouse.duckdb")]

VERDICT_ORDER = ["pass", "warn", "reject"]

# Shown next to every status, so it is never colour alone.
SEVERITY_ICON = {"alert": "🔴", "warn": "🟡", "info": "⚪", "ok": "🟢"}


def find_database():
    """The database to read: $DASHBOARD_DB, else the first default that exists."""
    if os.environ.get("DASHBOARD_DB"):
        return Path(os.environ["DASHBOARD_DB"])
    for path in DEFAULT_PATHS:
        if path.exists():
            return path
    return None


def open_read_only(path):
    return duckdb.connect(str(path), read_only=True)


def run_label(run_id):
    """'20261213T043138Z' -> '2026-12-13 04:31' (UTC)."""
    try:
        return datetime.strptime(run_id, "%Y%m%dT%H%M%SZ").strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return run_id


def runs_overview(con):
    """One row per checked run, oldest first: counts, pass rate, usable rate."""
    df = con.execute("""
        SELECT q.run_id, r.status AS ingest_status, q.rows_pulled, q.passed,
               q.warned, q.rejected, q.pass_rate, q.usable_rate
        FROM run_quality q LEFT JOIN runs r USING (run_id)
        ORDER BY q.run_id""").df()
    df["run"] = df["run_id"].map(run_label)
    return df


def rates_long(overview):
    """Pass rate and usable rate stacked into one column, for a two-line chart."""
    long = overview.melt(id_vars=["run_id", "run"], value_vars=["pass_rate", "usable_rate"],
                         var_name="measure", value_name="percent")
    long["measure"] = long["measure"].map({"pass_rate": "Pass rate",
                                           "usable_rate": "Usable rate"})
    return long


def rule_counts(con, run_id):
    """Records flagged by each rule in a run, biggest first (rules that flagged nothing left out)."""
    return con.execute("""
        SELECT rule_id, category, severity, records FROM run_rule_counts
        WHERE run_id = ? AND records > 0 ORDER BY records DESC""", [run_id]).df()


def species_quality(con, run_id):
    """Per species: pass / warn / reject counts and shares, in long form for a stacked bar."""
    df = con.execute("""
        SELECT searched_name, rows_pulled, passed AS pass, warned AS warn,
               rejected AS reject, pass_rate
        FROM run_species_quality WHERE run_id = ? ORDER BY pass_rate DESC""",
                     [run_id]).df()
    long = df.melt(id_vars=["searched_name", "rows_pulled", "pass_rate"],
                   value_vars=VERDICT_ORDER, var_name="verdict", value_name="records")
    long["share"] = (long["records"] / long["rows_pulled"].where(long["rows_pulled"] > 0)
                     ).fillna(0) * 100
    long["verdict_order"] = long["verdict"].map(VERDICT_ORDER.index)
    return long


def species_health(con, run_id):
    """Stage 5 freshness and volume per species, with an icon on each status."""
    df = con.execute("""
        SELECT searched_name, rows, volume_status, volume_severity, new_records,
               days_since_new_records, expected_quiet_days, freshness_status,
               freshness_severity, newest_event_date
        FROM run_species_health WHERE run_id = ? ORDER BY searched_name""", [run_id]).df()
    for column in ["volume", "freshness"]:
        severity = df[f"{column}_severity"].fillna("ok")
        df[column] = [f"{SEVERITY_ICON.get(s, '')} {status}"
                      for s, status in zip(severity, df[f"{column}_status"])]
    return df


def schema_drift(con, run_id):
    """Stage 5 drift findings for a run (empty table means no drift)."""
    df = con.execute("""
        SELECT field, change, severity, detail FROM run_schema_drift
        WHERE run_id = ? ORDER BY severity, field""", [run_id]).df()
    df["severity"] = [f"{SEVERITY_ICON.get(s, '')} {s}" for s in df["severity"]]
    return df


def map_sightings(con, run_id, species=None):
    """Clean sightings with coordinates for the map (pass and warn only)."""
    sql = """SELECT searched_name, latitude, longitude, verdict, event_date,
                    coalesce(array_to_string(warnings, ', '), '') AS warnings
             FROM clean_sightings
             WHERE run_id = ? AND latitude IS NOT NULL AND longitude IS NOT NULL"""
    params = [run_id]
    if species:
        sql += " AND searched_name = ?"
        params.append(species)
    df = con.execute(sql, params).df()
    df["warnings"] = df["warnings"].astype(str)
    return df


def runs_with_sightings(con):
    """Runs whose clean sightings are still in the database (retention keeps the newest)."""
    return [r[0] for r in con.execute(
        "SELECT DISTINCT run_id FROM clean_sightings ORDER BY run_id DESC").fetchall()]
