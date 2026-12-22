"""Stage 10: write dbt's seed files (reference tables) from the code and GBIF.

    python scripts/stage10_build_seeds.py --key 0011978-261214114630708

dbt/seeds/rules.csv           every rule in rules.py: id, severity, category, why
dbt/seeds/dataset_titles.csv  the title of every dataset in the snapshot (GBIF API, cached)

rules.csv is generated, never edited by hand: a test fails if it falls
behind rules.py.
"""

import argparse
import csv
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from gbif_quality import bulk_report, bulk_store, rules  # noqa: E402

SEEDS = ROOT / "dbt" / "seeds"


def rule_rows():
    return [{"rule_id": r.rule_id, "severity": r.severity,
             "category": rules.CATEGORY_BY_RULE[r.rule_id], "why": r.why} for r in rules.RULES]


def write_csv(path, rows, columns):
    with open(path, "w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--key", required=True)
    args = parser.parse_args()
    SEEDS.mkdir(parents=True, exist_ok=True)

    write_csv(SEEDS / "rules.csv", rule_rows(), ["rule_id", "severity", "category", "why"])
    print(f"rules.csv: {len(rules.RULES)} rules")

    con = bulk_store.open_records(args.key)
    keys = sorted(k for (k,) in con.execute("SELECT DISTINCT datasetkey FROM occ").fetchall())
    known = json.loads(bulk_report.TITLES_PATH.read_text()) if bulk_report.TITLES_PATH.exists() else {}
    titles = {k: known[k] for k in keys if k in known}
    todo = [k for k in keys if k not in known]
    chunks = [todo[i::8] for i in range(8)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for found in pool.map(bulk_report.dataset_titles, chunks,
                              [ROOT / f"data/reference/dataset_titles_{i}.json" for i in range(8)]):
            titles.update(found)
    # One shared cache, so the next run (and bulk_report) only looks up new datasets.
    cache = bulk_report.TITLES_PATH
    merged = json.loads(cache.read_text()) if cache.exists() else {}
    for i in range(8):
        shard = ROOT / f"data/reference/dataset_titles_{i}.json"
        merged.update(json.loads(shard.read_text()))
        shard.unlink()
    cache.write_text(json.dumps(merged, indent=1, sort_keys=True))
    write_csv(SEEDS / "dataset_titles.csv",
              [{"dataset_key": k, "title": " ".join(titles[k].split())} for k in keys if titles[k] != k],
              ["dataset_key", "title"])
    missing = sum(1 for k in keys if titles[k] == k)
    print(f"dataset_titles.csv: {len(keys) - missing:,} of {len(keys):,} datasets named")


if __name__ == "__main__":
    main()
