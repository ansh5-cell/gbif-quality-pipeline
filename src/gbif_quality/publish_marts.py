"""Stage 14: a small, committable copy of the v2 marts for the hosted dashboard.

The fact table (one row per record, 4.78 million) stays in DuckDB and
BigQuery. The published file holds what the dashboard shows: the summaries,
the dimensions, and two breakdowns of the fact table computed here.
Before it is replaced, the new file is checked: every breakdown must add up to
the same number of records as the overall summary.
"""

import json
from pathlib import Path

import duckdb

MARTS_PATH = Path("data/warehouse/marts.duckdb")
PUBLISHED_PATH = Path("published/marts_v2.duckdb")
BULK_DIR = Path("data/bulk")   # <key>.json: GBIF's metadata for each download

COPIED = [
    "agg_overall_quality", "agg_species_quality", "agg_dataset_quality",
    "agg_class_quality", "agg_country_quality", "agg_rule_summary",
    "agg_snapshot_history", "dim_species", "dim_datasets",
]

# Computed from the fact table. Both are small: (year x class x verdict) is
# about 1,000 rows, and (species x rule) about 10,000.
BREAKDOWNS = {
    "agg_year_class_verdict": """
        SELECT f.event_year, s.class_group, f.verdict, count(*) AS records
        FROM src.fct_record_quality f JOIN src.dim_species s USING (species_key)
        GROUP BY ALL""",
    "agg_species_rule": """
        SELECT species_key, rule_id, count(*) AS records
        FROM (SELECT species_key, unnest(rules_failed) AS rule_id FROM src.fct_record_quality)
        GROUP BY species_key, rule_id""",
}

# Every one of these must sum to agg_overall_quality.records.
ADDS_UP = {
    "agg_species_quality": "records",
    "agg_dataset_quality": "records",
    "agg_class_quality": "records",
    "agg_country_quality": "records",
    "agg_year_class_verdict": "records",
}


def snapshot_doi(key, bulk_dir=BULK_DIR):
    """The DOI GBIF gave a download (from data/bulk/<key>.json), or None."""
    path = Path(bulk_dir) / f"{key}.json"
    return json.loads(path.read_text()).get("doi") if path.exists() else None


def publish(marts=MARTS_PATH, out=PUBLISHED_PATH, bulk_dir=BULK_DIR):
    """Write the published file (via a temporary file, so a failure leaves the old one)."""
    marts, out = Path(marts), Path(out)
    if not marts.exists():
        raise FileNotFoundError(f"{marts} not found: run scripts/stage10_dbt.py first")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp.duckdb")
    tmp.unlink(missing_ok=True)

    con = duckdb.connect(str(tmp))
    try:
        con.execute(f"ATTACH '{marts}' AS src (READ_ONLY)")
        for table in COPIED:
            con.execute(f"CREATE TABLE {table} AS SELECT * FROM src.{table}")
        for table, sql in BREAKDOWNS.items():
            con.execute(f"CREATE TABLE {table} AS {sql}")
        con.execute("DETACH src")
        # The page cites the download it shows, so the DOI travels with the data
        key = con.execute("SELECT snapshot_key FROM agg_overall_quality").fetchall()[0][0]
        con.execute("CREATE TABLE snapshot_meta AS SELECT ? AS snapshot_key, ? AS doi",
                    [key, snapshot_doi(key, bulk_dir)])
        summary = check(con)
    finally:
        con.close()
    tmp.replace(out)
    summary["bytes"] = out.stat().st_size
    return summary


def check(con):
    """Row counts, and every breakdown adds up to the overall record count."""
    total = con.execute("SELECT records FROM agg_overall_quality").fetchall()[0][0]
    for table, column in ADDS_UP.items():
        got = con.execute(f"SELECT sum({column}) FROM {table}").fetchall()[0][0]
        if got != total:
            raise ValueError(f"{table} adds up to {got:,} records, not {total:,}")
    species = con.execute("SELECT count(*) FROM dim_species").fetchall()[0][0]
    quality = con.execute("SELECT count(*) FROM agg_species_quality").fetchall()[0][0]
    if species != quality:
        raise ValueError(f"{quality:,} species summarised but {species:,} in dim_species")
    tables = {t: con.execute(f"SELECT count(*) FROM {t}").fetchall()[0][0]
              for t in COPIED + list(BREAKDOWNS)}
    return {"records": total, "tables": tables}
