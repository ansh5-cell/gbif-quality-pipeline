"""Stage 10: build and test the dbt models on the current state.

    python scripts/stage10_dbt.py                 # dbt build (models + tests)
    python scripts/stage10_dbt.py --full-refresh  # rebuild incremental models
    python scripts/stage10_dbt.py docs            # dbt docs generate

Reads which snapshot the state database was last brought up to, so the raw
fields (class, family, publisher...) come from the same snapshot as the
verdicts. Runs from the repository root, where dbt/profiles.yml's paths point.
"""

import json
import subprocess
import sys
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "data" / "state" / "state.duckdb"


def latest_snapshot():
    con = duckdb.connect(str(STATE), read_only=True)
    found = con.execute("SELECT download_key FROM snapshots ORDER BY applied_at DESC LIMIT 1").fetchone()
    con.close()
    if not found:
        sys.exit("The state database has no snapshot yet: run scripts/stage9_apply_snapshot.py first")
    return found[0]


def main():
    args = sys.argv[1:]
    command = ["docs", "generate"] if args[:1] == ["docs"] else ["build", *args]
    if args[:1] == ["docs"]:
        command += args[1:]
    (ROOT / "data" / "warehouse").mkdir(parents=True, exist_ok=True)
    dbt = Path(sys.executable).with_name("dbt")
    full = [str(dbt), *command, "--project-dir", "dbt", "--profiles-dir", "dbt",
            "--vars", json.dumps({"snapshot": latest_snapshot()})]
    print("$", " ".join(full))
    sys.exit(subprocess.run(full, cwd=ROOT).returncode)


if __name__ == "__main__":
    main()
