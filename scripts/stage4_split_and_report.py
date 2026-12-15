"""Stage 4: split a run into clean / quarantined sightings and write its quality report.

Run from the project folder (after Stage 2 has loaded some data):
    python scripts/stage4_split_and_report.py                       # latest successful run
    python scripts/stage4_split_and_report.py --run-id 20261213T043138Z

Re-running for the same run replaces that run's rows: nothing is duplicated.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from gbif_quality import quarantine, raw_store, report, validate, warehouse  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run-id", help="which run (default: latest successful)")
    args = parser.parse_args()

    con = warehouse.connect()
    run_id = args.run_id or warehouse.latest_successful_run(con)
    if run_id is None:
        print("No successful run found. Run scripts/stage2_ingest.py first.")
        return 1

    checked_at = raw_store.utc_now()
    df, results, raw_json = validate.validate_run(con, run_id)
    clean, flagged = quarantine.split_run(run_id, df, results, raw_json, checked_at)

    quality = report.run_quality(run_id, df, results, checked_at)
    rule_table = report.rule_counts(run_id, results)
    species_table = report.species_quality(run_id, df, results)
    previous = warehouse.previous_run_quality(con, run_id)

    warehouse.save_stage4_tables(con, run_id, {
        "clean_sightings": clean[quarantine.CLEAN_COLUMNS],
        "quarantine_sightings": flagged[quarantine.QUARANTINE_COLUMNS],
        "run_quality": quality,
        "run_rule_counts": rule_table,
        "run_species_quality": species_table,
    })
    text = report.build_report(quality.iloc[0], rule_table, species_table, previous)
    path = report.write_report(text, run_id)

    q = quality.iloc[0]
    print(f"Run {run_id}: {q['rows_pulled']:,} pulled -> {len(clean):,} clean "
          f"({q['passed']:,} pass + {q['warned']:,} warn), "
          f"{len(flagged):,} in quarantine ({q['warned']:,} warn + {q['rejected']:,} reject)")
    print(f"Pass rate {q['pass_rate']:.2f}%, usable rate {q['usable_rate']:.2f}%")
    print(f"Report: {path}")
    con.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
