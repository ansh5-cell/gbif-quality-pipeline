"""Stage 8: check every record of a bulk download and write its report.

    python scripts/stage8_check_bulk.py --key 0011978-261214114630708

Run scripts/stage8_bulk_download.py first. Steps: combine GBIF's small
Parquet pieces (once), look up habitats and introduced ranges (cached),
check every batch of species, then summarise with DuckDB.
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from gbif_quality import bulk_report, bulk_store, bulk_validate  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--key", required=True, help="GBIF download key")
    args = parser.parse_args()

    if not list(bulk_store.compacted_folder(args.key).glob("*.parquet")):
        files, rows = bulk_store.compact(args.key)
        print(f"Combined GBIF's pieces into {files} file(s), {rows:,} rows")
    run_summary = bulk_validate.validate_download(args.key)
    info = json.loads((bulk_store.BULK_DIR / f"{args.key}.json").read_text())
    con = bulk_report.open_checked(args.key)
    path = bulk_report.write_report(bulk_report.build_report(args.key, info, run_summary, con), args.key)
    s = bulk_report.summary(con)
    print(f"\n{s['records']:,} records: pass rate {s['pass_rate']}%, usable rate {s['usable_rate']}%")
    print(f"Report: {path}")


if __name__ == "__main__":
    main()
