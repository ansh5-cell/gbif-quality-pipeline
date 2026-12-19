"""Make the slim database copy that gets committed: published/warehouse.duckdb.

    python scripts/make_published_db.py

Copies data/warehouse.duckdb (your working database is only read), keeps
per-record rows for just the newest successful run, drops what's stored
elsewhere (see retention.slim_for_commit) and compacts the file.
The scheduled workflow does the same after each run; this script is for
seeding the first copy, or refreshing it by hand.
"""

import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import duckdb  # noqa: E402

from gbif_quality import retention  # noqa: E402

SOURCE = Path("data/warehouse.duckdb")
TARGET = Path("published/warehouse.duckdb")


def main():
    TARGET.parent.mkdir(exist_ok=True)
    shutil.copy(SOURCE, TARGET)
    con = duckdb.connect(str(TARGET))
    print("Pruned:", retention.prune_detail(con, retention.KEEP_DETAIL_RUNS))
    print("Slimmed:", retention.slim_for_commit(con))
    con.close()
    size = retention.compact(TARGET)
    print(f"{TARGET}: {size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
