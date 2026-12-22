"""Stage 9: apply a new GBIF snapshot by re-checking only what changed.

GBIF has no "changes since" feed for downloads: every bulk download is a
full snapshot. So we keep a STATE database (data/state/state.duckdb) with
the current verdict for every record, plus a fingerprint of each record,
and diff each new snapshot against it.

1. Fingerprint every incoming record: MD5 of all its fields except
   `lastinterpreted`. GBIF bumps that date whenever it reprocesses a
   record, even when nothing in it changed, so including it would make
   every reprocessed record look "changed".
2. Diff against the stored fingerprints: new, changed, removed, unchanged.
3. Work out which records must be re-checked. Most rules look at one record,
   but three look further:
     - possible_duplicate_sighting flags a record if an EARLIER record
       (smaller GBIF key) has the same species, place, date, observer and
       count (a "sighting"). When a record is new, changed or removed, only
       the first two records of its old and new sighting can change verdict,
       so only those are re-checked (plus each sighting's first record, for
       the rule to compare with). The first version re-checked whole
       sightings: one kelp-survey sighting has 6,000 records.
     - event_date_pileup counts records per (dataset, date) over the whole
       download. Records whose (dataset, date) starts or stops being a
       pile-up are re-checked.
     - duplicate_gbif_key: GBIF keys must be unique in the snapshot
       (checked before anything is written).
   Also re-checked: every record of a species whose habitat or reviewed
   native range changed, and EVERYTHING if the rule code or config changed
   (the "ruleset" fingerprint).
4. Replace those records' rows in verdicts / clean / quarantine, move removed
   records to removed_records, and log the snapshot. All in ONE transaction:
   a crash leaves the previous state untouched.

The promise, tested on real data: the state after applying A then B is
exactly the state of checking B from scratch.
"""

import hashlib
import json
import time
from pathlib import Path

import duckdb
import pandas as pd

from gbif_quality import bulk_parse, bulk_store, bulk_validate, rules

STATE_PATH = Path("data/state/state.duckdb")
SRC = Path(__file__).resolve().parent
ROOT = SRC.parent.parent

# Files whose change can change a verdict. If any changes, re-check everything.
RULESET_FILES = [SRC / name for name in [
    "rules.py", "parse.py", "geo.py", "bulk_parse.py", "bulk_validate.py",
    "native_range.py", "habitat.py", "validate.py", "quarantine.py"]] + [
    ROOT / "config" / "native_ranges.yaml"]

TABLES = """
CREATE TABLE IF NOT EXISTS snapshots (
    download_key VARCHAR, applied_at TIMESTAMPTZ, ruleset VARCHAR, full_recheck BOOLEAN,
    records BIGINT, new BIGINT, changed BIGINT, removed BIGINT, unchanged BIGINT,
    rechecked BIGINT, seconds DOUBLE);
CREATE TABLE IF NOT EXISTS records (
    gbif_record_key BIGINT, species_key BIGINT, dataset_key VARCHAR,
    fingerprint VARCHAR, sighting_group VARCHAR,
    first_seen VARCHAR, last_changed VARCHAR);
CREATE TABLE IF NOT EXISTS removed_records (
    gbif_record_key BIGINT, species_key BIGINT, dataset_key VARCHAR,
    first_seen VARCHAR, last_verdict VARCHAR, removed_in VARCHAR);
CREATE TABLE IF NOT EXISTS pileup_dates (datasetkey VARCHAR, eventdate VARCHAR);
CREATE TABLE IF NOT EXISTS species_context (species_key BIGINT, context VARCHAR);
CREATE TABLE IF NOT EXISTS verdicts (
    gbif_record_key BIGINT, species_key BIGINT, species VARCHAR, dataset_key VARCHAR,
    verdict VARCHAR, rules_failed VARCHAR[], checked_in VARCHAR);
CREATE TABLE IF NOT EXISTS clean (
    gbif_record_key BIGINT, species_key BIGINT, species VARCHAR, class_name VARCHAR,
    latitude DOUBLE, longitude DOUBLE, coordinate_uncertainty_m DOUBLE,
    event_date TIMESTAMP, date_precision VARCHAR, country_code VARCHAR,
    basis_of_record VARCHAR, dataset_key VARCHAR, habitat VARCHAR,
    verdict VARCHAR, warnings VARCHAR[], checked_in VARCHAR);
CREATE TABLE IF NOT EXISTS quarantine (
    gbif_record_key BIGINT, species_key BIGINT, species VARCHAR, severity VARCHAR,
    rules_failed VARCHAR[], reasons VARCHAR, quarantined_at TIMESTAMPTZ, checked_in VARCHAR);
"""

def fingerprint_sql(con):
    """SQL that fingerprints every record in `occ`.

    Columns are packed in ALPHABETICAL order, so a file that lists the same
    columns in another order gives the same fingerprints. (A column GBIF adds
    changes every fingerprint once: everything is re-checked, which is right.)
    """
    columns = sorted(name for name, *_ in con.execute("DESCRIBE occ").fetchall()
                     if name != "lastinterpreted")
    packed = ", ".join(f'"{c}" := t."{c}"' for c in columns)
    # Exactly the values possible_duplicate_sighting compares (not a superset:
    # plan() relies on "the first record of a sighting" being the same one).
    sighting = ", ".join(f"{name} := {sql}" for name, sql in bulk_parse.DUPLICATE_KEY_SQL.items())
    return f"""
CREATE OR REPLACE TEMP TABLE incoming AS
SELECT CAST(t.gbifid AS BIGINT)     AS gbif_record_key,
       CAST(t.specieskey AS BIGINT) AS species_key,
       t.datasetkey                 AS dataset_key,
       t.eventdate                  AS eventdate,
       md5(to_json(struct_pack({packed}))::VARCHAR) AS fingerprint,
       md5(to_json(struct_pack({sighting}))::VARCHAR) AS sighting_group
FROM occ t
"""


def ruleset_fingerprint(files=None):
    digest = hashlib.sha256()
    for path in sorted(files or RULESET_FILES):
        digest.update(path.name.encode())
        digest.update(Path(path).read_bytes())
    return digest.hexdigest()[:16]


def species_contexts(context):
    """{species_key: text of everything species-level a verdict depends on}."""
    keys = set(context["habitat_by_key"]) | set(context["native_ranges"])
    return {key: json.dumps({"habitat": context["habitat_by_key"].get(key),
                             "native": sorted(context["native_ranges"].get(key, []))})
            for key in keys}


def open_state(path=STATE_PATH):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(path))
    con.execute("SET enable_progress_bar = false")
    con.execute(TABLES)
    return con


def plan(con, download_key, ruleset, contexts):
    """Diff the snapshot in `occ` against the state. Creates temp table `todo`
    (records to re-check) and `gone` (removed records); returns the counts."""
    con.execute(fingerprint_sql(con))
    total, distinct = con.execute(
        "SELECT count(*), count(DISTINCT gbif_record_key) FROM incoming").fetchone()
    if total != distinct:
        raise ValueError(f"snapshot {download_key} repeats GBIF keys: "
                         f"{total - distinct:,} duplicates; nothing applied")

    previous = con.execute("SELECT ruleset FROM snapshots ORDER BY applied_at DESC LIMIT 1").fetchone()
    full = previous is None or previous[0] != ruleset

    con.execute("""
        CREATE OR REPLACE TEMP TABLE diff AS
        SELECT i.gbif_record_key,
               CASE WHEN r.gbif_record_key IS NULL THEN 'new'
                    WHEN r.fingerprint <> i.fingerprint THEN 'changed'
                    ELSE 'unchanged' END AS status
        FROM incoming i LEFT JOIN records r USING (gbif_record_key)""")
    con.execute("""
        CREATE OR REPLACE TEMP TABLE gone AS
        SELECT r.* FROM records r ANTI JOIN incoming i USING (gbif_record_key)""")

    # Pile-up dates now, the same thresholds as the rule.
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE pileups_now AS
        SELECT datasetkey, eventdate FROM dataset_dates
        WHERE dataset_date_records >= {rules.PILEUP_MIN_RECORDS}
          AND dataset_date_share >= {rules.PILEUP_MIN_SHARE}""")

    con.execute("CREATE OR REPLACE TEMP TABLE context_now (species_key BIGINT, context VARCHAR)")
    if contexts:
        con.executemany("INSERT INTO context_now VALUES (?, ?)", list(contexts.items()))

    if full:
        con.execute("CREATE OR REPLACE TEMP TABLE todo AS SELECT gbif_record_key FROM incoming")
    else:
        con.execute("""
            CREATE OR REPLACE TEMP TABLE touched_groups AS
            SELECT i.sighting_group FROM incoming i JOIN diff d USING (gbif_record_key)
            WHERE d.status <> 'unchanged'
            UNION SELECT r.sighting_group FROM records r JOIN diff d USING (gbif_record_key)
            WHERE d.status = 'changed'
            UNION SELECT sighting_group FROM gone""")
        con.execute("""
            CREATE OR REPLACE TEMP TABLE pileup_flips AS
            (SELECT * FROM pileups_now EXCEPT SELECT * FROM pileup_dates)
            UNION (SELECT * FROM pileup_dates EXCEPT SELECT * FROM pileups_now)""")
        con.execute("""
            CREATE OR REPLACE TEMP TABLE context_flips AS
            SELECT species_key FROM (
                (SELECT * FROM context_now EXCEPT SELECT * FROM species_context)
                UNION (SELECT * FROM species_context EXCEPT SELECT * FROM context_now))""")
        # A record is a repeat if an EARLIER record (smaller key) has the same
        # sighting. So a new, changed or removed record can only change the
        # verdict of itself and of the first two records of its sighting
        # (the second becomes, or stops being, the first). Each batch must
        # also hold the first record of every sighting it re-checks, so the
        # rule has the record to compare with.
        con.execute("""
            CREATE OR REPLACE TEMP TABLE ranked AS
            SELECT gbif_record_key, sighting_group,
                   row_number() OVER (PARTITION BY sighting_group ORDER BY gbif_record_key) AS place
            FROM incoming""")
        con.execute("""
            CREATE OR REPLACE TEMP TABLE must_check AS
            SELECT gbif_record_key FROM diff WHERE status <> 'unchanged'
            UNION SELECT gbif_record_key FROM incoming
                  WHERE (dataset_key, eventdate) IN (SELECT * FROM pileup_flips)
            UNION SELECT gbif_record_key FROM incoming
                  WHERE species_key IN (SELECT * FROM context_flips)
            UNION SELECT gbif_record_key FROM ranked
                  WHERE place <= 2 AND sighting_group IN (SELECT * FROM touched_groups)""")
        con.execute("""
            CREATE OR REPLACE TEMP TABLE todo AS
            SELECT gbif_record_key FROM must_check
            UNION SELECT r.gbif_record_key FROM ranked r
                  WHERE r.place = 1 AND r.sighting_group IN (
                      SELECT sighting_group FROM ranked JOIN must_check USING (gbif_record_key))""")

    counts = dict(con.execute("SELECT status, count(*) FROM diff GROUP BY 1").fetchall())
    return {"full_recheck": full, "records": total,
            "new": counts.get("new", 0), "changed": counts.get("changed", 0),
            "unchanged": counts.get("unchanged", 0),
            "removed": con.execute("SELECT count(*) FROM gone").fetchone()[0],
            "rechecked": con.execute("SELECT count(*) FROM todo").fetchone()[0]}


def insert_frame(con, table, df, download_key):
    if len(df):
        con.register("frame", df)
        con.execute(f"INSERT INTO {table} BY NAME SELECT *, ? AS checked_in FROM frame", [download_key])
        con.unregister("frame")


def apply_snapshot(download_key, folder=bulk_store.BULK_DIR, state_path=STATE_PATH,
                   batch_rows=bulk_parse.BATCH_ROWS, context=None, ruleset=None, log=print):
    """Bring the state database up to this (compacted) snapshot. Returns the counts."""
    started = time.monotonic()
    con = open_state(state_path)
    compacted = bulk_store.compacted_folder(download_key, folder)
    con.execute(f"CREATE OR REPLACE TEMP VIEW occ AS SELECT * FROM read_parquet('{compacted}/*.parquet')")
    bulk_parse.add_dataset_date_stats(con)
    context = context or bulk_validate.prepare(con)
    ruleset = ruleset or ruleset_fingerprint()

    summary = plan(con, download_key, ruleset, species_contexts(context))
    log(f"  {download_key}: {summary['records']:,} records: {summary['new']:,} new, "
        f"{summary['changed']:,} changed, {summary['removed']:,} removed -> "
        f"re-checking {summary['rechecked']:,}" + (" (full: first snapshot, or the rules changed)"
                                                  if summary["full_recheck"] else ""))

    # Only the species with records to re-check, then only those records.
    con.execute("""CREATE OR REPLACE TEMP TABLE todo_species AS
                   SELECT DISTINCT species_key FROM incoming WHERE gbif_record_key IN (SELECT * FROM todo)""")
    only = [k for (k,) in con.execute("SELECT * FROM todo_species").fetchall()]
    checked_at = pd.Timestamp.now(tz="UTC")

    con.execute("BEGIN TRANSACTION")
    try:
        con.execute("""INSERT INTO removed_records
                       SELECT g.gbif_record_key, g.species_key, g.dataset_key, g.first_seen,
                              v.verdict, ? FROM gone g LEFT JOIN verdicts v USING (gbif_record_key)""",
                    [download_key])
        for table in ["verdicts", "clean", "quarantine"]:
            con.execute(f"""DELETE FROM {table} WHERE gbif_record_key IN (SELECT * FROM todo)
                            OR gbif_record_key IN (SELECT gbif_record_key FROM gone)""")
        for verdicts, clean, quarantined, _ in bulk_validate.check_species(
                con, context, checked_at, batch_rows, only=only, records_table="todo"):
            insert_frame(con, "verdicts", verdicts, download_key)
            insert_frame(con, "clean", clean, download_key)
            insert_frame(con, "quarantine", quarantined, download_key)

        con.execute("DELETE FROM records WHERE gbif_record_key IN (SELECT gbif_record_key FROM gone)")
        con.execute("""UPDATE records SET fingerprint = i.fingerprint, sighting_group = i.sighting_group,
                              species_key = i.species_key, dataset_key = i.dataset_key, last_changed = ?
                       FROM incoming i JOIN diff d USING (gbif_record_key)
                       WHERE records.gbif_record_key = i.gbif_record_key AND d.status = 'changed'""",
                    [download_key])
        con.execute("""INSERT INTO records
                       SELECT i.gbif_record_key, i.species_key, i.dataset_key, i.fingerprint,
                              i.sighting_group, ?, ? FROM incoming i JOIN diff d USING (gbif_record_key)
                       WHERE d.status = 'new'""", [download_key, download_key])
        con.execute("DELETE FROM pileup_dates; INSERT INTO pileup_dates SELECT * FROM pileups_now")
        con.execute("DELETE FROM species_context; INSERT INTO species_context SELECT * FROM context_now")

        check_state(con, summary["records"])
        summary["seconds"] = round(time.monotonic() - started, 1)
        con.execute("INSERT INTO snapshots VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [download_key, checked_at, ruleset, summary["full_recheck"], summary["records"],
                     summary["new"], summary["changed"], summary["removed"], summary["unchanged"],
                     summary["rechecked"], summary["seconds"]])
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise
    finally:
        con.close()
    return summary


def check_state(con, records):
    """Before committing: one verdict per record, and every record landed once."""
    verdicts, distinct, state = con.execute(
        "SELECT count(*), count(DISTINCT gbif_record_key), (SELECT count(*) FROM records) FROM verdicts").fetchone()
    if not (verdicts == distinct == state == records):
        raise AssertionError(f"state is inconsistent: {verdicts:,} verdicts ({distinct:,} distinct), "
                             f"{state:,} records tracked, snapshot has {records:,}")
    clean, quarantined, rejected, warned = con.execute("""
        SELECT (SELECT count(*) FROM clean), (SELECT count(*) FROM quarantine),
               count(*) FILTER (WHERE verdict = 'reject'), count(*) FILTER (WHERE verdict = 'warn')
        FROM verdicts""").fetchone()
    if clean + rejected != records or quarantined != warned + rejected:
        raise AssertionError(f"split lost records: {records:,} records, clean {clean:,}, "
                             f"quarantine {quarantined:,}, warned {warned:,}, rejected {rejected:,}")


def compare_states(path_a, path_b):
    """{table: rows in one state but not the other}, ignoring when/where a row
    was checked. All zeros = the two states hold the same verdicts."""
    con = duckdb.connect()
    con.execute(f"ATTACH '{path_a}' AS a (READ_ONLY)")
    con.execute(f"ATTACH '{path_b}' AS b (READ_ONLY)")
    differences = {}
    for table, skip in [("verdicts", "checked_in"), ("clean", "checked_in"),
                        ("quarantine", "checked_in, quarantined_at"), ("records", "first_seen, last_changed")]:
        differences[table] = con.execute(f"""
            SELECT (SELECT count(*) FROM (SELECT * EXCLUDE ({skip}) FROM a.{table}
                                          EXCEPT ALL SELECT * EXCLUDE ({skip}) FROM b.{table}))
                 + (SELECT count(*) FROM (SELECT * EXCLUDE ({skip}) FROM b.{table}
                                          EXCEPT ALL SELECT * EXCLUDE ({skip}) FROM a.{table}))""").fetchone()[0]
    con.close()
    return differences
