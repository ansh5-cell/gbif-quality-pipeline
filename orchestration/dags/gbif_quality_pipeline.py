"""Stage 12: the whole version-2 pipeline as one Airflow DAG, once a week.

    request_download -> wait_for_download -> fetch_download -> apply_snapshot
        -> refresh_seeds -> dbt_build -> load_bigquery
                                     -> publish_dashboard_data

Every step runs one of the pipeline's own scripts with the PIPELINE'S
Python (.venv), not Airflow's. Airflow (in .venv-airflow) only schedules,
retries and watches. That keeps Airflow's several hundred pinned packages
out of the pipeline, the usual way to run an orchestrator.

Weekly, because GBIF refreshes its index about once a week: asking more
often returns the same download (Stage 9 found this).

Settings (Airflow Variables, set once with `airflow variables set`):
    gbif_user         GBIF username (password: macOS Keychain, never in Airflow)
    bigquery_project  Google Cloud project ID for Stage 11

Trigger with {"snapshot_key": "<key>"} to skip the GBIF request and process
a download you already have.
"""

from datetime import datetime, timedelta
from pathlib import Path

from airflow.providers.standard.operators.bash import BashOperator
from airflow.providers.standard.sensors.bash import BashSensor
from airflow.sdk import DAG, Param

ROOT = Path(__file__).resolve().parents[2]
PYTHON = ROOT / ".venv" / "bin" / "python"          # the pipeline's own environment
KEY = "{{ ti.xcom_pull(task_ids='request_download') }}"


def script(name, *args):
    return " ".join([str(PYTHON), str(ROOT / "scripts" / name), *args])


with DAG(
    dag_id="gbif_quality_pipeline",
    description="GBIF bulk download -> incremental checks -> dbt -> BigQuery",
    doc_md=__doc__,
    schedule="0 7 * * 1",                 # Mondays 07:00 UTC
    start_date=datetime(2026, 12, 21),
    catchup=False,                        # a missed week isn't worth re-running: the next snapshot has it
    max_active_runs=1,                    # two runs must never write the state database at once
    params={"snapshot_key": Param("", type="string",
                                  description="process this GBIF download key instead of requesting one")},
    default_args={
        "owner": "gbif-quality",
        "retries": 2,
        "retry_delay": timedelta(minutes=10),
        "cwd": str(ROOT),
    },
    tags=["gbif", "data-quality", "v2"],
) as dag:

    request_download = BashOperator(
        task_id="request_download",
        doc_md="Ask GBIF for a fresh bulk download; the key is the task's result (XCom).",
        bash_command=(
            "{% if params.snapshot_key %}echo {{ params.snapshot_key }}{% else %}"
            + script("stage8_bulk_download.py", "--user {{ var.value.gbif_user }}", "--request-only")
            + "{% endif %}"
        ),
        execution_timeout=timedelta(minutes=10),
    )

    wait_for_download = BashSensor(
        task_id="wait_for_download",
        doc_md="GBIF builds the file in the background (about an hour). Exit 99 = not yet.",
        bash_command=script("stage8_bulk_download.py", f"--key {KEY}", "--check"),
        retry_exit_code=99,               # not ready yet: look again; any other failure fails the run
        mode="reschedule",                # frees the worker slot between looks
        poke_interval=10 * 60,
        timeout=12 * 3600,
        retries=0,                        # the sensor's own timeout is the limit
    )

    fetch_download = BashOperator(
        task_id="fetch_download",
        doc_md="Download the zip (resumes a partial file; skips one already complete).",
        bash_command=script("stage8_bulk_download.py", f"--key {KEY}"),
        execution_timeout=timedelta(hours=1),
    )

    apply_snapshot = BashOperator(
        task_id="apply_snapshot",
        doc_md="Stage 9: combine the pieces, diff against the state, re-check only what changed.",
        bash_command=script("stage9_apply_snapshot.py", f"--key {KEY}"),
        execution_timeout=timedelta(hours=2),
    )

    refresh_seeds = BashOperator(
        task_id="refresh_seeds",
        doc_md="Rule catalogue from the code; titles for any new datasets (cached).",
        bash_command=script("stage10_build_seeds.py", f"--key {KEY}"),
        execution_timeout=timedelta(minutes=30),
    )

    dbt_build = BashOperator(
        task_id="dbt_build",
        doc_md="Stage 10: models + 39 data tests + unit tests. A failed test stops the run "
               "here, so nothing unchecked reaches BigQuery.",
        bash_command=script("stage10_dbt.py"),
        execution_timeout=timedelta(minutes=30),
        retries=0,                        # a failed data test won't pass on a retry
    )

    load_bigquery = BashOperator(
        task_id="load_bigquery",
        doc_md="Stage 11: load the marts, renew the 60-day expiry, check BigQuery = DuckDB.",
        bash_command=script("stage11_load_bigquery.py", "--project {{ var.value.bigquery_project }}"),
        execution_timeout=timedelta(minutes=30),
    )

    publish_dashboard_data = BashOperator(
        task_id="publish_dashboard_data",
        doc_md="Stage 14: rewrite published/marts_v2.duckdb (summaries only, a few MB) for "
               "the hosted dashboard. Committing it is left to a person.",
        bash_command=script("stage14_publish_marts.py"),
        execution_timeout=timedelta(minutes=10),
    )

    (request_download >> wait_for_download >> fetch_download >> apply_snapshot
     >> refresh_seeds >> dbt_build >> [load_bigquery, publish_dashboard_data])
