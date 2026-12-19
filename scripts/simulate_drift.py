"""SIMULATION: break a copy of a real run on purpose and show what Stage 5 reports.

    python scripts/simulate_drift.py --run-id 20261213T043138Z

Copies the run's raw records into a THROWAWAY database (your real
data/warehouse.duckdb is only read, never changed) as two fake runs:

    SIM1  the real records, unchanged                          (day 0)
    SIM2  45 days later, with these problems planted:
          - coordinateUncertaintyInMeters renamed to coordinateUncertaintyMeters
          - individualCount sent as text ("2") instead of a number
          - recordedBy removed from every record
          - 60% of tiger records gone, every axolotl record gone
          - no new records for any species

Then runs the same drift + freshness/volume checks as run_checks.py.
"""

import argparse
import json
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from gbif_quality import drift, health, report, warehouse  # noqa: E402
from gbif_quality.config import load_watchlist  # noqa: E402


def break_record(record):
    record = dict(record)
    if "coordinateUncertaintyInMeters" in record:
        record["coordinateUncertaintyMeters"] = record.pop("coordinateUncertaintyInMeters")
    if record.get("individualCount") is not None:
        record["individualCount"] = str(int(record["individualCount"]))
    record.pop("recordedBy", None)
    return record


def copy_run(sim, rows, run_id, started_at, change=None):
    sim.execute("INSERT INTO runs VALUES (?, ?, ?, 'success', 0, 0)",
                [run_id, started_at, started_at])
    records = [json.loads(r) for r in rows["record"]]
    if change:
        records = [change(r) for r in records]
    copy = rows.assign(run_id=run_id, fetched_at=started_at,
                       record=[json.dumps(r) for r in records])
    sim.register("incoming", copy)
    sim.execute("""INSERT INTO raw_occurrences SELECT run_id, species_key, searched_name,
                   gbif_record_key, fetched_at, source_file, record FROM incoming""")
    sim.unregister("incoming")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()

    real = warehouse.connect()
    rows = real.execute("""SELECT run_id, species_key, searched_name, gbif_record_key,
                                  fetched_at, source_file, CAST(record AS VARCHAR) AS record
                           FROM raw_occurrences WHERE run_id = ?""", [args.run_id]).df()
    started = real.execute("SELECT started_at FROM runs WHERE run_id = ?",
                           [args.run_id]).fetchone()[0]
    real.close()

    with tempfile.TemporaryDirectory() as folder:
        sim = warehouse.connect(Path(folder) / "simulation.duckdb")
        copy_run(sim, rows, "SIM1", started)

        tiger = rows["searched_name"] == "Panthera tigris"
        drop = tiger & (rows.groupby("searched_name").cumcount() % 10 < 6)
        drop |= rows["searched_name"] == "Ambystoma mexicanum"
        copy_run(sim, rows[~drop], "SIM2", started + timedelta(days=45), break_record)

        schema = drift.build_expected_schema(sim, "SIM1")
        findings = drift.check_run(sim, "SIM2", schema)
        config = load_watchlist()
        species_health = health.check_run(
            sim, "SIM2", [s["scientific_name"] for s in config["species"]],
            config["settings"]["start_year"])
        sim.close()

    print("SIMULATED DATA: problems planted on purpose in a copy of run", args.run_id)
    print("\n## Schema drift\n")
    print(report.drift_text(findings))
    print("\n## Freshness and volume\n")
    print(report.health_text(species_health))


if __name__ == "__main__":
    pd.set_option("display.width", 200)
    main()
