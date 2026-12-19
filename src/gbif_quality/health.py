"""Stage 5, part 2: freshness and volume, per species.

FRESHNESS: is new data still arriving?
    A record is "new" in a run if its GBIF key wasn't in ANY earlier run.
    "Nothing new since yesterday" means nothing for a giant panda (14 records
    since 2020: about one every five months) but would be odd for whooping
    cranes (about 9 a day). So each species gets its own quiet-period limit:

        rate              = records since start_year / days since then
        expected_quiet    = ln(100) / rate days

    At that rate, going expected_quiet days with nothing new happens less
    than 1 time in 100 (Poisson). It's never below MIN_QUIET_DAYS, because
    GBIF's big sources publish in batches (eBird monthly, iNaturalist about
    weekly), so a few quiet days are normal even for common species.

VOLUME: did the number of records drop?
    Runs pull EVERYTHING since start_year, so a species' count should only
    grow: GBIF rarely deletes records. Compare with the median of earlier
    runs (the median ignores one odd run):
        down 5% or more   -> warn   (a dataset may have been withdrawn)
        down 20% or more  -> alert  (likely a download or paging problem)
        zero records      -> alert  (species missing from the run)
        up 50% or more    -> info   (a big new dataset; good, but worth knowing)
"""

import math
from datetime import datetime, timezone

import pandas as pd

from gbif_quality import warehouse

MIN_QUIET_DAYS = 30
CHANCE = 100                 # "less than 1 time in 100"
VOLUME_WARN_DROP_PCT = 5
VOLUME_ALERT_DROP_PCT = 20
VOLUME_JUMP_PCT = 50


def expected_quiet_days(rows, start_year, as_of):
    """How long a species can go without new records before it's suspicious."""
    days_covered = (as_of - datetime(start_year, 1, 1, tzinfo=timezone.utc)).days
    if rows == 0 or days_covered <= 0:
        return None
    rate_per_day = rows / days_covered
    return max(MIN_QUIET_DAYS, round(math.log(CHANCE) / rate_per_day))


def volume_status(rows, baseline_median):
    """Returns (status, severity, change_pct)."""
    if baseline_median is None or pd.isna(baseline_median):
        return "no history", "info", None
    if rows == 0:
        return "missing", "alert", -100.0
    change = round(100 * (rows - baseline_median) / baseline_median, 1)
    if change <= -VOLUME_ALERT_DROP_PCT:
        return "big drop", "alert", change
    if change <= -VOLUME_WARN_DROP_PCT:
        return "drop", "warn", change
    if change >= VOLUME_JUMP_PCT:
        return "jump", "info", change
    return "ok", "ok", change


def freshness_status(is_first_run, days_since_new, quiet_limit, rows=1):
    if rows == 0:
        return "no records", "info"       # the volume check already raises the alert
    if is_first_run:
        return "first run", "info"
    if quiet_limit is not None and days_since_new is not None and days_since_new > quiet_limit:
        return "stale", "warn"
    return "ok", "ok"


# ------------------------------------------------------------ queries ----

def earlier_runs(con, run_id):
    return [r[0] for r in con.execute(
        "SELECT run_id FROM runs WHERE status = 'success' AND run_id < ? ORDER BY run_id",
        [run_id]).fetchall()]


def run_started_at(con, run_id):
    return con.execute("SELECT started_at FROM runs WHERE run_id = ?", [run_id]).fetchone()[0]


def sync_first_seen(con, run_id):
    """Record the first run each GBIF key appeared in (this run and successful earlier ones)."""
    warehouse.create_stage5_tables(con)
    con.execute(
        """INSERT INTO record_first_seen
           SELECT r.searched_name, r.gbif_record_key, min(r.run_id)
           FROM raw_occurrences r JOIN runs USING (run_id)
           WHERE r.gbif_record_key IS NOT NULL
             AND ((runs.status = 'success' AND r.run_id < ?) OR r.run_id = ?)
           GROUP BY ALL
           ON CONFLICT DO UPDATE
               SET first_run_id = least(first_run_id, excluded.first_run_id)""",
        [run_id, run_id])


def species_history(con, run_id):
    """Per species: rows this run, newest sighting, new keys, last run that brought new keys."""
    sync_first_seen(con, run_id)
    return con.execute(
        """
        WITH this_run AS (
            SELECT searched_name, count(*) AS rows,
                   max(left(record->>'eventDate', 10)) AS newest_event
            FROM raw_occurrences WHERE run_id = ? GROUP BY ALL
        ),
        firsts AS (
            SELECT r.searched_name,
                   count(*) FILTER (WHERE f.first_run_id = ?) AS new_records,
                   max(f.first_run_id) FILTER (WHERE f.first_run_id <= ?) AS last_run_with_new
            FROM raw_occurrences r
            JOIN record_first_seen f USING (searched_name, gbif_record_key)
            WHERE r.run_id = ? GROUP BY ALL
        )
        SELECT t.searched_name, t.rows, t.newest_event,
               coalesce(f.new_records, 0) AS new_records, f.last_run_with_new
        FROM this_run t LEFT JOIN firsts f USING (searched_name)
        """, [run_id, run_id, run_id, run_id]).df()


def baseline_rows(con, runs):
    """{species: median rows over the given earlier runs}.

    Counts come from run_species_health (kept forever), or from the raw rows
    for an earlier run that was never checked.
    """
    if not runs:
        return {}
    warehouse.create_stage5_tables(con)
    placeholders = ", ".join("?" for _ in runs)
    rows = con.execute(
        f"""WITH from_health AS (
                SELECT run_id, searched_name, rows AS n FROM run_species_health
                WHERE run_id IN ({placeholders})),
            from_raw AS (
                SELECT run_id, searched_name, count(*) AS n FROM raw_occurrences
                WHERE run_id IN ({placeholders})
                  AND run_id NOT IN (SELECT run_id FROM from_health)
                GROUP BY ALL)
            SELECT searched_name, median(n) FROM (
                SELECT * FROM from_health UNION ALL SELECT * FROM from_raw)
            GROUP BY searched_name""", runs + runs).fetchall()
    return dict(rows)


# ---------------------------------------------------------- the check ----

def check_run(con, run_id, species_names, start_year):
    """One row per watchlist species with its freshness and volume verdicts."""
    previous = earlier_runs(con, run_id)
    started = run_started_at(con, run_id)
    history = species_history(con, run_id).set_index("searched_name")
    medians = baseline_rows(con, previous)

    rows_out = []
    for name in species_names:
        found = name in history.index
        rows = int(history.at[name, "rows"]) if found else 0
        new = int(history.at[name, "new_records"]) if found else 0
        last_new_run = history.at[name, "last_run_with_new"] if found else None

        days_since_new = None
        if last_new_run is not None:
            days_since_new = round((started - run_started_at(con, last_new_run))
                                   .total_seconds() / 86400, 1)
        quiet_limit = expected_quiet_days(rows, start_year, started)
        fresh, fresh_severity = freshness_status(not previous, days_since_new, quiet_limit,
                                                  rows)
        volume, volume_severity, change = volume_status(rows, medians.get(name))

        rows_out.append({
            "run_id": run_id, "searched_name": name, "rows": rows,
            "baseline_median_rows": medians.get(name),
            "volume_change_pct": change, "volume_status": volume,
            "volume_severity": volume_severity,
            "new_records": new, "days_since_new_records": days_since_new,
            "expected_quiet_days": quiet_limit,
            "freshness_status": fresh, "freshness_severity": fresh_severity,
            "newest_event_date": history.at[name, "newest_event"] if found else None,
        })
    return pd.DataFrame(rows_out)
