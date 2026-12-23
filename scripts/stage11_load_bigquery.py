"""Stage 11: load the dbt marts into your BigQuery sandbox, then check them.

    python scripts/stage11_load_bigquery.py --project <your project id>
    python scripts/stage11_load_bigquery.py --project <id> --measure

Needs a one-time sign-in: `gcloud auth application-default login`.
Steps: export each mart from data/warehouse/marts.duckdb to Parquet, load it
(replacing the old table, with a fresh 60-day expiry), then check BigQuery
holds exactly what DuckDB does: row counts for every table, and records per
(species, verdict) for the 4.8-million-row fact table.

--measure also runs the same queries on a copy of the fact table WITHOUT
clustering, reports the bytes each one read, then deletes the copy.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from gbif_quality import bigquery_load as bq  # noqa: E402

QUERIES = {
    "one species (European rabbit)":
        "SELECT verdict, count(*) FROM `{t}` WHERE species_key = 2436940 GROUP BY 1",
    "one year (2025)":
        "SELECT verdict, count(*) FROM `{t}` WHERE event_year = 2025 GROUP BY 1",
    "one dataset (eBird)":
        "SELECT count(*) FROM `{t}` WHERE dataset_key = '4fa7b334-ce0d-4e88-aaae-2e0c138d049e'",
    "whole table":
        "SELECT verdict, count(*) FROM `{t}` GROUP BY 1",
}


def measure(client, files, dataset):
    from google.cloud import bigquery
    flat = f"{client.project}.{dataset}.fct_record_quality_flat"
    config = bigquery.LoadJobConfig(source_format=bigquery.SourceFormat.PARQUET,
                                    write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE)
    with open(files["fct_record_quality"], "rb") as file:
        client.load_table_from_file(file, flat, job_config=config).result()
    laid_out = f"{client.project}.{dataset}.fct_record_quality"
    print(f"\n{'query':32s} {'flat table':>12s} {'clustered by species':>22s}")
    try:
        for name, sql in QUERIES.items():
            before = bq.bytes_read(client, sql.format(t=flat))
            after = bq.bytes_read(client, sql.format(t=laid_out))
            print(f"{name:32s} {before / 1e6:10.1f} MB {after / 1e6:19.1f} MB")
    finally:
        client.delete_table(flat, not_found_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project", required=True, help="your Google Cloud project ID")
    parser.add_argument("--dataset", default=bq.DATASET)
    parser.add_argument("--measure", action="store_true", help="compare bytes read with/without clustering")
    args = parser.parse_args()

    print(f"Exporting {len(bq.TABLES)} tables from {bq.MARTS_PATH}")
    files = bq.export_tables()
    client = bq.google_client(args.project)
    print(f"Loading into {args.project}.{args.dataset} ({bq.LOCATION})")
    loaded = bq.load(client, files, args.dataset)

    counts = bq.compare(bq.local_counts(), loaded)
    verdicts = bq.compare(bq.local_verdicts_by_species(), bq.remote_verdicts_by_species(client, args.dataset))
    if counts or verdicts:
        sys.exit(f"BigQuery does NOT match DuckDB: tables {counts}, (species, verdict) {len(verdicts)} differ")
    print(f"Checked: all {len(loaded)} tables have the same rows as DuckDB, and records per "
          f"(species, verdict) match for {sum(loaded[t] for t in ['fct_record_quality']):,} records.")
    if args.measure:
        measure(client, files, args.dataset)


if __name__ == "__main__":
    main()
