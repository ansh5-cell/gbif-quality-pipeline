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

from gbif_quality import ingest, warehouse  # noqa: E402
from gbif_quality.config import load_watchlist  # noqa: E402


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("species", nargs="*",
                        help="scientific names to pull (default: the whole watchlist)")
    parser.add_argument("--max-records", type=int, default=None,
                        help="optional cap per species, for quick test runs (default: no cap, pull everything)")
    return parser.parse_args()


def main():
    args = parse_args()
    config = load_watchlist()
    settings = config["settings"]
    start_year = settings["start_year"]
    max_records = args.max_records   # None means "no cap"
    names = args.species or [s["scientific_name"] for s in config["species"]]

    con = warehouse.connect()
    run_id, status, failures = ingest.run_ingest(con, names, start_year, max_records)
    loaded = warehouse.count_by_species(con, run_id)
    loaded_species = len(loaded)
    loaded_records = sum(records for _, records, _ in loaded)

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
