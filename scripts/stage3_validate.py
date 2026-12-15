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

from gbif_quality import geo, parse, rules, warehouse  # noqa: E402
from gbif_quality.config import load_watchlist  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run-id", help="which run to check (default: latest successful)")
    args = parser.parse_args()

    con = warehouse.connect()
    run_id = args.run_id or warehouse.latest_successful_run(con)
    if run_id is None:
        print("No successful run found. Run scripts/stage2_ingest.py first.")
        return 1

    raw_rows = warehouse.load_run_records(con, run_id)
    print(f"Run {run_id}: checking {len(raw_rows)} records "
          f"against {len(rules.RULES)} rules\n")

    df = parse.parse_records((key, species_key, record)
                             for _, key, species_key, record in raw_rows)
    df["searched_name"] = [name for name, _, _, _ in raw_rows]
    df = add_map_columns(df)

    results = rules.run_rules(df)
    results["searched_name"] = df.loc[results["row"], "searched_name"].to_numpy()
    warehouse.save_validation_results(con, run_id, results)

    print_rule_summary(results, total=len(df))
    print_species_summary(df, results)
    print_gbif_comparison(df, results)
    con.close()
    return 0


def add_map_columns(df):
    """Look up land/sea, distance to coast and country for every record."""
    habitat_by_name = {s["scientific_name"]: s["habitat"]
                       for s in load_watchlist()["species"]}
    habitat_by_species_key = {key: habitat_by_name.get(name) for name, key
                              in zip(df["searched_name"], df["expected_species_key"])}
    lookup = geo.GeoLookup(geo.load_countries(geo.download_country_borders()))
    return geo.add_geo_columns(df, lookup, habitat_by_species_key, rules.GEO_BUFFER_KM)


def print_rule_summary(results, total):
    print(f"{'rule':34s} {'severity':8s} {'records':>8s} {'%':>6s}  why")
    for rule in rules.RULES:
        failed = int((results["rule_id"] == rule.rule_id).sum())
        print(f"{rule.rule_id:34s} {rule.severity:8s} {failed:8d} "
              f"{100 * failed / total:6.2f}  {rule.why}")


def print_species_summary(df, results):
    """Verdict per record: reject if it broke any reject rule, else warn, else pass."""
    rejected_rows = set(results.loc[results["severity"] == rules.REJECT, "row"])
    warned_rows = set(results.loc[results["severity"] == rules.WARN, "row"]) - rejected_rows
    verdict = verdicts_for(len(df), rejected_rows, warned_rows)

    table = (df.assign(verdict=verdict)
               .groupby(["searched_name", "verdict"]).size()
               .unstack(fill_value=0)
               .reindex(columns=["pass", "warn", "reject"], fill_value=0))
    table.loc["TOTAL"] = table.sum()
    print("\nVerdict per species (reject beats warn):")
    print(table.to_string())


def verdicts_for(n, rejected_rows, warned_rows):
    return ["reject" if i in rejected_rows else "warn" if i in warned_rows else "pass"
            for i in range(n)]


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
