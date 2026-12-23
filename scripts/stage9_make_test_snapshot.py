"""Stage 9: make a SIMULATED next snapshot from a real one, for testing.

    python scripts/stage9_make_test_snapshot.py --from 0011978-261214114630708

GBIF only builds a new snapshot after its index refreshes (about weekly),
and asking again sooner returns the same download. This writes
data/bulk/<key>-sim1/ with a week's typical changes applied to the REAL
records, so the incremental path can be measured on real data:

    new       40,000 records: copies of real eBird, iNaturalist and
              Observation.org records (the busiest publishers), moved to
              December 2026 and nudged a few hundred metres
    changed   10,000 random records get a new coordinate uncertainty;
              5,000 kelp-survey records get their real date back
    removed   one small dataset withdrawn, plus 3,000 random records
    no-op     1,000,000 records reprocessed: only `lastinterpreted` changes

Fixed random seed, so the same snapshot every time. Never mistake its
results for GBIF's: the key ends in -sim1.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from gbif_quality import bulk_store  # noqa: E402

BUSY_DATASETS = ["4fa7b334-ce0d-4e88-aaae-2e0c138d049e",   # eBird
                 "50c9509d-22c7-4a22-a47d-8c48425ef4a7",   # iNaturalist
                 "8a863029-f435-446a-821e-275f4f641165"]   # Observation.org
KELP = "154d6192-bea0-4bcb-ab58-1c573081591d"


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--from", dest="base", required=True)
    args = parser.parse_args()
    key = f"{args.base}-sim1"
    out = bulk_store.compacted_folder(key)
    out.mkdir(parents=True, exist_ok=True)

    con = bulk_store.open_records(args.base)
    con.execute("SET enable_progress_bar = false")
    con.execute("SELECT setseed(0.42)")
    busy = ", ".join(f"'{d}'" for d in BUSY_DATASETS)
    # The smallest dataset with 1,000+ records: withdrawn by its publisher.
    withdrawn = con.execute("""SELECT datasetkey FROM occ GROUP BY 1 HAVING count(*) >= 1000
                               ORDER BY count(*), datasetkey LIMIT 1""").fetchone()[0]
    con.execute(f"""
        CREATE TEMP TABLE base AS
        SELECT *, hash(gbifid || 'sim') % 1000000 AS r FROM occ
        WHERE datasetkey <> '{withdrawn}'""")
    con.execute(f"""
        CREATE TEMP TABLE next AS
        SELECT * EXCLUDE (r, coordinateuncertaintyinmeters, eventdate, lastinterpreted) ,
               CASE WHEN r BETWEEN 0 AND 2099 THEN coalesce(coordinateuncertaintyinmeters, 0) + 25
                    ELSE coordinateuncertaintyinmeters END AS coordinateuncertaintyinmeters,
               CASE WHEN datasetkey = '{KELP}' AND eventdate = '2023-11-30' AND r % 357 = 0
                    THEN '2022-08-15' ELSE eventdate END AS eventdate,
               CASE WHEN r BETWEEN 500000 AND 709999 THEN lastinterpreted + INTERVAL 7 DAY
                    ELSE lastinterpreted END AS lastinterpreted
        FROM base WHERE r NOT BETWEEN 900000 AND 900627""")
    max_key = con.execute("SELECT max(CAST(gbifid AS BIGINT)) FROM occ").fetchone()[0]
    con.execute(f"""
        INSERT INTO next BY NAME
        SELECT * EXCLUDE (gbifid, eventdate, decimallatitude, r),
               CAST({max_key} + row_number() OVER (ORDER BY gbifid) AS VARCHAR) AS gbifid,
               '2026-12-' || lpad(CAST(1 + r % 20 AS VARCHAR), 2, '0') AS eventdate,
               decimallatitude + 0.003 AS decimallatitude
        FROM (SELECT * FROM base WHERE datasetkey IN ({busy}) ORDER BY r LIMIT 40000)""")
    con.execute(f"COPY (SELECT * FROM next ORDER BY specieskey, gbifid) TO '{out}/part-0.parquet' "
                f"(FORMAT parquet, COMPRESSION zstd)")
    print(f"Wrote {key}: {con.execute('SELECT count(*) FROM next').fetchone()[0]:,} records "
          f"(withdrawn dataset {withdrawn})")


if __name__ == "__main__":
    main()
