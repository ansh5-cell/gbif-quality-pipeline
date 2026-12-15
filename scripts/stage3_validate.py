"""Stage 3: check every record of a run against the quality rules.

Run from the project folder (after Stage 2 has loaded some data):
    python scripts/stage3_validate.py                       # latest successful run
    python scripts/stage3_validate.py --run-id 20261213T043138Z

Writes the results to the validation_results table in data/warehouse.duckdb
and prints how often each rule failed.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from gbif_quality import rules, validate, warehouse  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run-id", help="which run to check (default: latest successful)")
    args = parser.parse_args()

    con = warehouse.connect()
    run_id = args.run_id or warehouse.latest_successful_run(con)
    if run_id is None:
        print("No successful run found. Run scripts/stage2_ingest.py first.")
        return 1

    df, results, _ = validate.validate_run(con, run_id)
    print(f"Run {run_id}: checked {len(df)} records against {len(rules.RULES)} rules\n")

    print_rule_summary(results, total=len(df))
    print_species_summary(df, results)
    print_gbif_comparison(df, results)
    con.close()
    return 0


def print_rule_summary(results, total):
    print(f"{'rule':34s} {'severity':8s} {'records':>8s} {'%':>6s}  why")
    for rule in rules.RULES:
        failed = int((results["rule_id"] == rule.rule_id).sum())
        print(f"{rule.rule_id:34s} {rule.severity:8s} {failed:8d} "
              f"{100 * failed / total:6.2f}  {rule.why}")


def print_species_summary(df, results):
    """Verdict per record: reject if it broke any reject rule, else warn, else pass."""
    table = (df.assign(verdict=validate.verdicts(df, results))
               .groupby(["searched_name", "verdict"]).size()
               .unstack(fill_value=0)
               .reindex(columns=["pass", "warn", "reject"], fill_value=0))
    table.loc["TOTAL"] = table.sum()
    print("\nVerdict per species (reject beats warn):")
    print(table.to_string())


# Our rules next to the GBIF issue flags that check something similar.
GBIF_EQUIVALENTS = {
    "coordinates missing or out of range": (
        ["latitude_missing", "longitude_missing", "latitude_out_of_range",
         "longitude_out_of_range"],
        ["COORDINATE_OUT_OF_RANGE", "COORDINATE_INVALID"]),
    "(0, 0) coordinates": (["zero_zero_coordinates"], ["ZERO_COORDINATE"]),
    "swapped / negated coordinates": (
        ["coordinates_swapped_or_negated"],
        ["PRESUMED_SWAPPED_COORDINATE", "PRESUMED_NEGATED_LATITUDE",
         "PRESUMED_NEGATED_LONGITUDE", "SUSPECTED_NEGATED_LATITUDE",
         "SUSPECTED_NEGATED_LONGITUDE"]),
    "country vs coordinates": (["country_coordinate_mismatch"],
                               ["COUNTRY_COORDINATE_MISMATCH"]),
    "bad or imprecise date": (
        ["event_date_unparseable", "event_date_in_future", "event_date_imprecise"],
        ["RECORDED_DATE_INVALID", "RECORDED_DATE_UNLIKELY"]),
}


def print_gbif_comparison(df, results):
    print("\nOur rules vs GBIF's own issue flags (records):")
    print(f"{'check':38s} {'ours':>6s} {'GBIF':>6s} {'both':>6s}")
    for label, (our_rules, gbif_flags) in GBIF_EQUIVALENTS.items():
        ours = set(results.loc[results["rule_id"].isin(our_rules), "row"])
        gbif = set(df.index[df["gbif_issues"].apply(
            lambda issues: any(flag in issues for flag in gbif_flags))])
        print(f"{label:38s} {len(ours):6d} {len(gbif):6d} {len(ours & gbif):6d}")


if __name__ == "__main__":
    sys.exit(main())
