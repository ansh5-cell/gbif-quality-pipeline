"""Stage 2: download every watchlist species, save the raw JSON, load it into DuckDB.

Run from the project folder:
    python scripts/stage2_ingest.py                      # every species in watchlist.yaml
    python scripts/stage2_ingest.py "Panthera uncia"     # just one (or several) species
    python scripts/stage2_ingest.py --max-records 500    # quick test run

Output:
    data/raw/<run_id>/<species>.json.gz   exactly what GBIF sent (gzip-compressed)
    data/warehouse.duckdb              tables: runs, raw_occurrences
"""

import argparse
import sys
from pathlib import Path

# Let this script import our package from src/ without installing it.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from gbif_quality import gbif_client, raw_store, warehouse  # noqa: E402
from gbif_quality.config import load_watchlist  # noqa: E402


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("species", nargs="*",
                        help="scientific names to pull (default: the whole watchlist)")
    parser.add_argument("--max-records", type=int, default=None,
                        help="cap per species (default: max_records_per_species in watchlist.yaml)")
    return parser.parse_args()


def main():
    args = parse_args()
    config = load_watchlist()
    settings = config["settings"]
    start_year = settings["start_year"]
    max_records = args.max_records or settings.get("max_records_per_species")
    names = args.species or [s["scientific_name"] for s in config["species"]]

    started_at = raw_store.utc_now()
    run_id = raw_store.new_run_id(started_at)
    con = warehouse.connect()
    warehouse.start_run(con, run_id, started_at)

    print(f"Run {run_id}: {len(names)} species, records from {start_year} onward, "
          f"cap {max_records or 'none'} per species\n")

    loaded_species = 0
    loaded_records = 0
    failures = []

    for name in names:
        print(f"== {name}")
        # One species failing (GBIF hiccup, typo in the name) shouldn't
        # throw away the others. We note it and keep going.
        try:
            species_info = gbif_client.resolve_species_key(name)
            records, total_count = gbif_client.fetch_occurrences(
                species_info["species_key"], start_year, max_records=max_records)
            path = raw_store.save_raw_json(records, run_id, species_info, total_count)
            rows = warehouse.load_raw_file(con, path)
        except Exception as error:
            print(f"   FAILED: {error}\n")
            failures.append((name, str(error)))
            continue

        loaded_species += 1
        loaded_records += rows
        print(f"   saved {path}  |  loaded {rows} rows (GBIF has {total_count})\n")

    if not failures:
        status = "success"
    elif loaded_species > 0:
        status = "partial"
    else:
        status = "failed"
    warehouse.finish_run(con, run_id, status, loaded_species, loaded_records)

    print(f"Run {run_id} finished: status={status}, "
          f"{loaded_species} species, {loaded_records} records\n")
    print(f"{'species':30s} {'records':>8s} {'with coords':>12s}")
    for searched_name, records, with_coords in warehouse.count_by_species(con, run_id):
        print(f"{searched_name:30s} {records:8d} {with_coords:12d}")
    for name, error in failures:
        print(f"{name:30s}   FAILED: {error}")

    con.close()
    return 0 if status == "success" else 1


if __name__ == "__main__":
    sys.exit(main())
