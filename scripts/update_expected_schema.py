"""Rebuild schemas/expected_schema.json from a run you've checked and trust.

    python scripts/update_expected_schema.py --run-id 20261213T043138Z

Do this on purpose, not every run: the file is the contract later runs are
compared against. Review the git diff before committing it.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from gbif_quality import drift, warehouse  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run-id", required=True, help="the baseline run")
    args = parser.parse_args()
    con = warehouse.connect()
    schema = drift.build_expected_schema(con, args.run_id)
    drift.save_schema(schema)
    print(f"Wrote {drift.SCHEMA_PATH} from run {args.run_id}: "
          f"{len(schema['used_fields'])} used fields, {len(schema['known_fields'])} known fields")
    for field, info in schema["used_fields"].items():
        print(f"  {field:32s} {'/'.join(info['types']):14s} on {info['presence_pct']}%")


if __name__ == "__main__":
    main()
