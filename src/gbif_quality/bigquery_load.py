"""Stage 11: load the dbt marts into BigQuery (sandbox).

The BigQuery sandbox is free, needs no card, and has three limits that
shape this design:

- **No DML.** INSERT, UPDATE, DELETE and MERGE are refused, so BigQuery
  can't do Stage 9's incremental work. The incremental part stays in DuckDB
  and finished tables are LOADED, replacing the old ones (WRITE_TRUNCATE).
  Load jobs are free.
- **Tables expire after 60 days.** Each load renews the expiry (59 days: the
  sandbox refused 59.9 when renewing), so
  a pipeline that runs at least every two months keeps them alive.
- **10 GB storage, 1 TB of queries a month.** The marts are about 100 MB.

BigQuery bills a query by the bytes it READS, so the big table is laid out
for the question this pipeline is about: "how good is the data for species
X?" It's CLUSTERED by species (then dataset, verdict), so a query on one
species reads only the blocks holding it. It is NOT partitioned by year:
measured on the real table, year partitions split every species seven ways
and made a species query read 4x more (docs/stage11_bigquery.md).

The plan (which tables, how they're laid out, what to check) is plain data,
so it's tested without Google's library or an account. Only
`google_client`, `load` and the checks talk to BigQuery.
"""

import datetime as dt
from pathlib import Path

import duckdb

MARTS_PATH = Path("data/warehouse/marts.duckdb")
EXPORT_DIR = Path("data/warehouse/export")
DATASET = "gbif_quality"
LOCATION = "US"
SANDBOX_MAX_DAYS = 60       # new tables get this from the dataset default
# Renewing an existing table's expiry is stricter than "under 60 days": on
# 24 Dec 2026 the sandbox refused now + 60 days and even now + 59.9 days for
# one table (403 "must be less than 60 days") but accepted now + 59 days.
# Google doesn't document the exact rule, so renewals use 59 days.
EXPIRY_DAYS = 59

# How each table is laid out in BigQuery. Small tables need nothing:
# partitioning or clustering only pays off on large tables.
LAYOUT = {
    "fct_record_quality": {"cluster": ["species_key", "dataset_key", "verdict"]},
}
TABLES = [
    "fct_record_quality", "dim_species", "dim_datasets", "agg_overall_quality",
    "agg_species_quality", "agg_dataset_quality", "agg_rule_summary",
    "agg_class_quality", "agg_country_quality", "agg_snapshot_history",
]


def export_tables(marts_path=MARTS_PATH, out_dir=EXPORT_DIR, tables=TABLES):
    """Write each mart to Parquet (what BigQuery loads). Returns {table: path}."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(marts_path), read_only=True)
    files = {}
    for table in tables:
        path = out_dir / f"{table}.parquet"
        con.execute(f"COPY {table} TO '{path}' (FORMAT parquet, COMPRESSION zstd)")
        files[table] = path
    con.close()
    return files


def local_counts(marts_path=MARTS_PATH, tables=TABLES):
    con = duckdb.connect(str(marts_path), read_only=True)
    counts = {t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in tables}
    con.close()
    return counts


def local_verdicts_by_species(marts_path=MARTS_PATH):
    """{(species_key, verdict): records}: the fingerprint compared after loading."""
    con = duckdb.connect(str(marts_path), read_only=True)
    found = con.execute("SELECT species_key, verdict, count(*) FROM fct_record_quality "
                        "GROUP BY ALL").fetchall()
    con.close()
    return {(s, v): n for s, v, n in found}


def compare(local, remote):
    """Keys whose values differ between two {key: value} dicts (missing counts too)."""
    return {key: (local.get(key), remote.get(key))
            for key in set(local) | set(remote) if local.get(key) != remote.get(key)}


def expires_at(now=None):
    now = now or dt.datetime.now(dt.timezone.utc)
    return now + dt.timedelta(days=EXPIRY_DAYS)


# ------------------------------------------------------- talks to BigQuery ----

def google_client(project):
    """A BigQuery client signed in with the user's Application Default
    Credentials (`gcloud auth application-default login`): no key file."""
    from google.cloud import bigquery
    return bigquery.Client(project=project, location=LOCATION)


def job_config(table):
    from google.cloud import bigquery
    config = bigquery.LoadJobConfig(
        source_format=bigquery.SourceFormat.PARQUET,
        write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
    )
    options = bigquery.ParquetOptions()
    options.enable_list_inference = True        # rules_failed: a list, not a nested record
    config.parquet_options = options
    layout = LAYOUT.get(table, {})
    if "partition" in layout:
        p = layout["partition"]
        config.range_partitioning = bigquery.RangePartitioning(
            field=p["field"], range_=bigquery.PartitionRange(p["start"], p["end"], p["interval"]))
    if "cluster" in layout:
        config.clustering_fields = layout["cluster"]
    return config


def ensure_dataset(client, dataset=DATASET):
    from google.cloud import bigquery
    ref = bigquery.Dataset(f"{client.project}.{dataset}")
    ref.location = LOCATION
    ref.default_table_expiration_ms = SANDBOX_MAX_DAYS * 24 * 3600 * 1000
    ref.description = ("GBIF data quality pipeline: verdicts for every Critically Endangered "
                       "and Endangered animal record since 2020. Built by dbt (Stage 10).")
    return client.create_dataset(ref, exists_ok=True)


def load(client, files, dataset=DATASET, log=print):
    """Load every exported table, replacing what's there. Returns {table: rows}."""
    ensure_dataset(client, dataset)
    loaded = {}
    for table, path in files.items():
        table_id = f"{client.project}.{dataset}.{table}"
        with open(path, "rb") as file:
            job = client.load_table_from_file(file, table_id, job_config=job_config(table))
        job.result()                                   # waits; raises if the load failed
        remote = client.get_table(table_id)
        remote.expires = expires_at()
        remote = client.update_table(remote, ["expires"])
        loaded[table] = remote.num_rows
        log(f"  {table}: {remote.num_rows:,} rows, {remote.num_bytes / 1e6:,.1f} MB")
    return loaded


def remote_verdicts_by_species(client, dataset=DATASET):
    rows = client.query(f"SELECT species_key, verdict, count(*) AS n "
                        f"FROM `{client.project}.{dataset}.fct_record_quality` GROUP BY 1, 2").result()
    return {(r["species_key"], r["verdict"]): r["n"] for r in rows}


def bytes_read(client, sql):
    """Bytes BigQuery actually read for a query (cache off, so it really runs)."""
    from google.cloud import bigquery
    job = client.query(sql, job_config=bigquery.QueryJobConfig(use_query_cache=False))
    job.result()
    return job.total_bytes_processed
