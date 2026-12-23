"""Stage 14: publish a small copy of the v2 marts for the hosted dashboard.

    python scripts/stage14_publish_marts.py

Reads data/warehouse/marts.duckdb (Stage 10's dbt build) and writes
published/marts_v2.duckdb: every summary and dimension table, plus two small
breakdowns of the fact table. It does NOT copy the 4.78-million-row fact table,
so the file stays a few MB and can be committed. The hosted dashboard then needs
no database server and no cloud credentials.
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from gbif_quality import publish_marts  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--marts", default=str(publish_marts.MARTS_PATH))
    parser.add_argument("--out", default=str(publish_marts.PUBLISHED_PATH))
    args = parser.parse_args()
    summary = publish_marts.publish(Path(args.marts), Path(args.out))
    for table, rows in summary["tables"].items():
        print(f"  {table}: {rows:,} rows")
    print(f"Wrote {args.out}: {summary['bytes'] / 1e6:.1f} MB, "
          f"{summary['records']:,} records summarised")


if __name__ == "__main__":
    main()
