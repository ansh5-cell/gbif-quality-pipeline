"""Check one run end to end: rules, split, schema drift, freshness/volume, report.

Run from the project folder (after Stage 2 has loaded some data):
    python scripts/run_checks.py                       # latest successful run
    python scripts/run_checks.py --run-id 20261213T043138Z

Writes clean_sightings, quarantine_sightings, the run_* summary tables and
reports/run_<run_id>.md. Re-running for the same run replaces its rows.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from gbif_quality import (drift, health, quarantine, raw_store, report,  # noqa: E402
                          validate, warehouse)
from gbif_quality.config import load_watchlist  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run-id", help="which run (default: latest successful)")
    parser.add_argument("--fail-on-alert", action="store_true",
                        help="exit with code 2 if drift or volume raised an alert "
                             "(after everything is saved)")
    args = parser.parse_args(argv)

    con = warehouse.connect()
    run_id = args.run_id or warehouse.latest_successful_run(con)
    if run_id is None:
        print("No successful run found. Run scripts/stage2_ingest.py first.")
        return 1
    config = load_watchlist()
    checked_at = raw_store.utc_now()

    # Stage 3 + 4: rules, then clean / quarantine split.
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

    # Stage 5: schema drift, freshness and volume.
    drift_findings = drift.check_run(con, run_id, drift.load_schema())
    species_health = health.check_run(
        con, run_id, [s["scientific_name"] for s in config["species"]],
        config["settings"]["start_year"])
    warehouse.save_stage5_tables(con, run_id, {
        "run_schema_drift": drift_findings, "run_species_health": species_health})

    text = report.build_report(quality.iloc[0], rule_table, species_table, previous,
                               drift_findings, species_health)
    path = report.write_report(text, run_id)

    q = quality.iloc[0]
    alerts = drift_findings["severity"].isin(["alert", "warn"]).sum()
    health_flags = (species_health["volume_severity"].isin(["warn", "alert"])
                    | (species_health["freshness_severity"] == "warn")).sum()
    print(f"Run {run_id}: {q['rows_pulled']:,} pulled -> {len(clean):,} clean "
          f"({q['passed']:,} pass + {q['warned']:,} warn), "
          f"{len(flagged):,} in quarantine ({q['warned']:,} warn + {q['rejected']:,} reject)")
    print(f"Pass rate {q['pass_rate']:.2f}%, usable rate {q['usable_rate']:.2f}%")
    print(f"Schema drift: {alerts} alert/warn finding(s), "
          f"{(drift_findings['change'] == 'new_field').sum()} new field name(s)")
    print(f"Freshness/volume: {health_flags} species flagged")
    print(f"Report: {path}")
    con.close()

    has_alert = ((drift_findings["severity"] == "alert").any()
                 or (species_health["volume_severity"] == "alert").any())
    if args.fail_on_alert and has_alert:
        print("ALERT raised: see the report's drift / volume sections.")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
