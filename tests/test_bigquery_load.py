"""Tests for bigquery_load.py. No account or network needed: the plan is
plain data, and the BigQuery calls go to a fake client."""

import datetime as dt

import duckdb
import pytest

from gbif_quality import bigquery_load as bq


@pytest.fixture
def marts(tmp_path):
    path = tmp_path / "marts.duckdb"
    con = duckdb.connect(str(path))
    con.execute("""CREATE TABLE fct_record_quality AS SELECT * FROM (VALUES
        (1, 7, 'd1', 2021, 'pass', ['x']), (2, 7, 'd1', 2022, 'reject', ['not_detected']),
        (3, 8, 'd2', 2023, 'pass', []::VARCHAR[])) t(gbif_record_key, species_key, dataset_key,
        event_year, verdict, rules_failed)""")
    con.execute("CREATE TABLE dim_species AS SELECT 7 AS species_key UNION ALL SELECT 8")
    con.close()
    return path


def test_export_writes_one_parquet_per_table(marts, tmp_path):
    files = bq.export_tables(marts, tmp_path / "out", ["fct_record_quality", "dim_species"])
    rows = duckdb.connect().execute(f"SELECT count(*) FROM '{files['fct_record_quality']}'").fetchone()[0]
    assert rows == 3 and files["dim_species"].exists()


def test_local_fingerprints(marts):
    assert bq.local_counts(marts, ["fct_record_quality", "dim_species"]) == {
        "fct_record_quality": 3, "dim_species": 2}
    assert bq.local_verdicts_by_species(marts) == {(7, "pass"): 1, (7, "reject"): 1, (8, "pass"): 1}


def test_compare_finds_differences_and_missing_keys():
    assert bq.compare({"a": 1, "b": 2}, {"a": 1, "b": 2}) == {}
    assert bq.compare({"a": 1, "b": 2}, {"a": 1, "c": 2}) == {"b": (2, None), "c": (None, 2)}


def test_every_laid_out_table_is_loaded_and_clustered_by_species_first():
    assert set(bq.LAYOUT) <= set(bq.TABLES)
    cluster = bq.LAYOUT["fct_record_quality"]["cluster"]
    assert cluster[0] == "species_key"           # a filter only prunes on the FIRST cluster column
    assert len(cluster) <= 4                     # BigQuery's limit
    assert "partition" not in bq.LAYOUT["fct_record_quality"]   # measured: it hurt species queries


def test_expiry_is_just_under_the_sandbox_maximum():
    # Renewing at 60 (and 59.9) days was refused by the real sandbox; 59 passed
    now = dt.datetime(2026, 12, 22, tzinfo=dt.timezone.utc)
    assert bq.expires_at(now) == dt.datetime(2027, 2, 19, tzinfo=dt.timezone.utc)
    assert bq.expires_at(now) - now < dt.timedelta(days=60)


def test_load_configs_match_the_layout():
    bigquery = pytest.importorskip("google.cloud.bigquery")
    fact = bq.job_config("fct_record_quality")
    assert fact.write_disposition == bigquery.WriteDisposition.WRITE_TRUNCATE
    assert fact.clustering_fields == ["species_key", "dataset_key", "verdict"]
    assert fact.range_partitioning is None
    assert fact.parquet_options.enable_list_inference
    small = bq.job_config("dim_species")
    assert small.clustering_fields is None and small.range_partitioning is None


def test_load_replaces_each_table_and_renews_its_expiry(tmp_path, monkeypatch):
    pytest.importorskip("google.cloud.bigquery")

    class Table:
        num_rows, num_bytes, expires = 3, 1000, None

    class FakeClient:
        project = "my-project"

        def __init__(self):
            self.loaded, self.updated = [], []

        def create_dataset(self, ref, exists_ok):
            assert exists_ok and ref.default_table_expiration_ms == 60 * 24 * 3600 * 1000

        def load_table_from_file(self, file, table_id, job_config):
            self.loaded.append(table_id)
            return type("Job", (), {"result": lambda self: None})()

        def get_table(self, table_id):
            return Table()

        def update_table(self, table, fields):
            assert fields == ["expires"] and table.expires is not None
            self.updated.append(table)
            return table

    path = tmp_path / "t.parquet"
    path.write_bytes(b"x")
    client = FakeClient()
    assert bq.load(client, {"dim_species": path}, log=lambda *a: None) == {"dim_species": 3}
    assert client.loaded == ["my-project.gbif_quality.dim_species"] and len(client.updated) == 1
