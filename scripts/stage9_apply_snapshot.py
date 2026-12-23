"""Stage 9: bring the state database up to a GBIF snapshot, re-checking only what changed.

    python scripts/stage9_apply_snapshot.py --key 0011978-261214114630708
    python scripts/stage9_apply_snapshot.py --key <key> --verify

The first snapshot is checked in full. After that, only new, changed and
removed records (and the records they could affect) are re-checked.
--verify also checks the snapshot from scratch into a second database and
confirms both hold exactly the same verdicts.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from gbif_quality import bulk_store, incremental  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--key", required=True, help="GBIF download key (in data/bulk/)")
    parser.add_argument("--state", default=str(incremental.STATE_PATH), help="state database")
    parser.add_argument("--verify", action="store_true",
                        help="also check from scratch and compare (slow: a full run)")
    args = parser.parse_args()

    if not list(bulk_store.compacted_folder(args.key).glob("*.parquet")):
        files, rows = bulk_store.compact(args.key)
        print(f"Combined GBIF's pieces into {files} file(s), {rows:,} rows")
    summary = incremental.apply_snapshot(args.key, state_path=args.state)
    print(f"Applied in {summary['seconds']:,} s: re-checked {summary['rechecked']:,} "
          f"of {summary['records']:,} records")

    if args.verify:
        scratch = Path(args.state).with_name(f"verify_{args.key}.duckdb")
        scratch.unlink(missing_ok=True)
        print("Checking the same snapshot from scratch to compare...")
        incremental.apply_snapshot(args.key, state_path=scratch)
        differences = incremental.compare_states(args.state, scratch)
        print("Differences:", differences)
        if any(differences.values()):
            sys.exit("Incremental state does NOT match a full re-check")
        print("Incremental state matches a full re-check exactly.")
        scratch.unlink()


if __name__ == "__main__":
    main()
