"""The whole pipeline in one command: what the scheduled GitHub workflow runs.

    python scripts/run_pipeline.py                         # ingest + checks, keep everything
    python scripts/run_pipeline.py --keep-detail-runs 1 --slim   # what CI does

1. Stage 2: download every watchlist species into a new run
2. Stages 3-5: rules, clean/quarantine split, drift, freshness/volume, report
3. Retention (optional): prune old detail rows, slim, compact the file

Exit codes: 0 ok, 1 ingest failed or partial, 2 an alert was raised.
Everything is saved before exiting, so a failing run still leaves its report.
"""

import argparse
import os
import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import run_checks  # noqa: E402
from gbif_quality import ingest, retention, warehouse  # noqa: E402
from gbif_quality.config import load_watchlist  # noqa: E402


def write_github_output(**values):
    """Hand values to later workflow steps (only when running in GitHub Actions)."""
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a") as file:
            for name, value in values.items():
                file.write(f"{name}={value}\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--keep-detail-runs", type=int, default=None,
                        help="keep per-record rows for only this many newest runs")
    parser.add_argument("--slim", action="store_true",
                        help="also drop raw JSON rows and warn-quarantine rows (for committing)")
    args = parser.parse_args()

    config = load_watchlist()
    con = warehouse.connect()
    run_id, status, failures = ingest.run_ingest(
        con, [s["scientific_name"] for s in config["species"]],
        config["settings"]["start_year"])
    con.close()
    print(f"\nIngest {run_id}: {status}"
          + "".join(f"\n  FAILED {name}: {error}" for name, error in failures))
    # Tell the workflow the run id now, so it can still upload the raw JSON
    # and commit what exists if a later step crashes.
    write_github_output(run_id=run_id, ingest_status=status)

    checks_code = run_checks.main(["--run-id", run_id, "--fail-on-alert"])

    if args.keep_detail_runs is not None or args.slim:
        con = warehouse.connect()
        if args.keep_detail_runs is not None:
            print("Pruned:", retention.prune_detail(con, args.keep_detail_runs))
        if args.slim:
            print("Slimmed:", retention.slim_for_commit(con))
        con.close()
        size = retention.compact(warehouse.DB_PATH)
        print(f"Database compacted: {size / 1e6:.1f} MB")

    quality = duckdb.connect(str(warehouse.DB_PATH), read_only=True).execute(
        "SELECT pass_rate, usable_rate FROM run_quality WHERE run_id = ?", [run_id]).fetchone()
    write_github_output(pass_rate=quality[0] if quality else "",
                        usable_rate=quality[1] if quality else "")

    if status != "success":
        return 1
    return checks_code


if __name__ == "__main__":
    sys.exit(main())
