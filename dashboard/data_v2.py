"""Data for the v2 page: every endangered animal, from published/marts_v2.duckdb.

Plain functions on a READ-ONLY DuckDB connection, tested in
tests/test_dashboard_data_v2.py without Streamlit.
"""

import os
from pathlib import Path

import duckdb
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PATH = ROOT / "published" / "marts_v2.duckdb"
VERDICTS = ["pass", "warn", "reject"]


def find_database():
    """$DASHBOARD_V2_DB, else the committed file; None if neither exists."""
    path = Path(os.environ.get("DASHBOARD_V2_DB", DEFAULT_PATH))
    return path if path.exists() else None


def open_read_only(path):
    return duckdb.connect(str(path), read_only=True)


def overall(con):
    """One row: snapshot, species, datasets, records, verdict counts and rates."""
    return con.execute("SELECT * FROM agg_overall_quality").df().iloc[0]


def citation_url(con, key):
    """The DOI link of the download shown, else GBIF's page for it."""
    try:
        rows = con.execute("SELECT doi FROM snapshot_meta WHERE snapshot_key = ?", [key]).fetchall()
    except duckdb.CatalogException:        # a file published before snapshot_meta existed
        rows = []
    if rows and rows[0][0]:
        return f"https://doi.org/{rows[0][0]}"
    return f"https://www.gbif.org/occurrence/download/{key}"


def species_list(con):
    """Every species, most records first, with a label for the picker."""
    df = con.execute("""
        SELECT species_key, species_name, class_group, habitat, records,
               passed, warned, rejected, pass_rate, usable_rate,
               most_common_rule, most_common_rule_records
        FROM agg_species_quality ORDER BY records DESC, species_name""").df()
    df["label"] = [f"{name} ({records:,} records)"
                   for name, records in zip(df["species_name"], df["records"])]
    return df


def species_rules(con, species_key):
    """Rules this species' records broke, most first, with severity and share."""
    return con.execute("""
        SELECT r.rule_id, s.severity, s.category, s.why, r.records,
               round(100.0 * r.records / q.records, 2) AS share
        FROM agg_species_rule r
        JOIN agg_rule_summary s USING (rule_id)
        JOIN agg_species_quality q USING (species_key)
        WHERE r.species_key = ? ORDER BY r.records DESC, r.rule_id""", [species_key]).df()


def verdict_long(df, label_column):
    """passed/warned/rejected columns -> one row per (label, verdict), with % share."""
    long = df.rename(columns={"passed": "pass", "warned": "warn", "rejected": "reject"}).melt(
        id_vars=[label_column, "records"], value_vars=VERDICTS,
        var_name="verdict", value_name="count")
    long["share"] = (long["count"] / long["records"].where(long["records"] > 0)).fillna(0) * 100
    long["verdict_order"] = long["verdict"].map(VERDICTS.index)
    return long


def classes(con, top=15):
    """The `top` classes by records; the rest folded into one 'Other classes' row."""
    df = con.execute("""
        SELECT class_group, species, records, passed, warned, rejected, usable_rate
        FROM agg_class_quality ORDER BY records DESC, class_group""").df()
    head, tail = df.head(top), df.iloc[top:]
    if len(tail):
        other = {"class_group": f"Other classes ({len(tail)})",
                 "species": int(tail["species"].sum()), "records": int(tail["records"].sum()),
                 "passed": int(tail["passed"].sum()), "warned": int(tail["warned"].sum()),
                 "rejected": int(tail["rejected"].sum())}
        other["usable_rate"] = round(100 * (other["passed"] + other["warned"])
                                     / other["records"], 2)
        head = pd.concat([head, pd.DataFrame([other])], ignore_index=True)
    return head


def rules(con):
    """All 26 rules (zeros included), most records first."""
    return con.execute("""
        SELECT rule_id, severity, category, why, records, species, share_of_records
        FROM agg_rule_summary ORDER BY records DESC, rule_id""").df()


def datasets(con, search=None, limit=25):
    """Biggest datasets, optionally filtered by a case-insensitive title search."""
    sql = """SELECT title, records, share_of_all_records, species, pass_rate, usable_rate,
                    dataset_key
             FROM agg_dataset_quality"""
    params = []
    if search:
        sql += " WHERE title ILIKE ?"
        params.append(f"%{search}%")
    sql += " ORDER BY records DESC, title LIMIT ?"
    params.append(limit)
    return con.execute(sql, params).df()


def countries(con, limit=25):
    return con.execute("""
        SELECT coalesce(country_code, '(none given)') AS country, records, species,
               pass_rate, usable_rate
        FROM agg_country_quality ORDER BY records DESC LIMIT ?""", [limit]).df()


def years(con):
    """Records per (event year, verdict), oldest year first."""
    df = con.execute("""
        SELECT event_year, verdict, sum(records) AS records
        FROM agg_year_class_verdict WHERE event_year IS NOT NULL
        GROUP BY ALL ORDER BY event_year""").df()
    df["year"] = df["event_year"].astype(int).astype(str)
    df["verdict_order"] = df["verdict"].map(VERDICTS.index)
    return df


def findings(con):
    """The three v2 findings, with their numbers read from the data (None if absent)."""
    total = int(overall(con)["records"])
    kelp = con.execute("""
        SELECT title, records, share_of_all_records, usable_rate FROM agg_dataset_quality
        WHERE title ILIKE '%Kelp Forest%' ORDER BY records DESC LIMIT 1""").df()
    rabbit = con.execute("""
        SELECT q.records, coalesce(r.records, 0) AS introduced
        FROM agg_species_quality q
        LEFT JOIN agg_species_rule r
          ON r.species_key = q.species_key AND r.rule_id = 'introduced_population'
        WHERE q.species_name = 'Oryctolagus cuniculus'""").df()
    sturgeon = con.execute("""
        SELECT count(*) AS copies, min(records) AS records FROM agg_dataset_quality
        WHERE title ILIKE 'Large Scale Movements of Sturgeon%'""").df()
    return {
        "total": total,
        "kelp": None if kelp.empty else kelp.iloc[0].to_dict(),
        "rabbit": None if rabbit.empty else rabbit.iloc[0].to_dict(),
        "sturgeon": None if sturgeon.empty or not sturgeon.iloc[0]["copies"]
        else sturgeon.iloc[0].to_dict(),
    }


def snapshots(con):
    """Snapshots applied (Stage 9), newest first, real ones only."""
    return con.execute("""
        SELECT snapshot_key, applied_at, full_recheck, records, new_records, changed_records,
               removed_records, rechecked_records, seconds
        FROM agg_snapshot_history WHERE NOT is_simulated ORDER BY applied_at DESC""").df()
