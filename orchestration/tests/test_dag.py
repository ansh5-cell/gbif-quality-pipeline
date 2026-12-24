"""Tests for the Stage 12 DAG. Run with Airflow's own environment:

    .venv-airflow/bin/python -m pytest orchestration/tests
"""

from pathlib import Path

import pytest

pytest.importorskip("airflow")

from airflow.dag_processing.dagbag import DagBag  # noqa: E402

DAGS = Path(__file__).resolve().parents[1] / "dags"
ORDER = ["request_download", "wait_for_download", "fetch_download", "apply_snapshot",
         "refresh_seeds", "dbt_build", "load_bigquery"]


@pytest.fixture(scope="module")
def dag():
    bag = DagBag(dag_folder=str(DAGS))
    assert bag.import_errors == {}
    return bag.dags["gbif_quality_pipeline"]          # from the parsed file; no database needed


def test_steps_run_in_order(dag):
    for before, after in zip(ORDER, ORDER[1:]):
        assert dag.get_task(after).upstream_task_ids == {before}
    # Both publishing steps wait for dbt's tests; neither waits for the other.
    assert dag.get_task("publish_dashboard_data").upstream_task_ids == {"dbt_build"}
    assert {t.task_id for t in dag.tasks} == set(ORDER) | {"publish_dashboard_data"}


def test_schedule_and_safety(dag):
    assert dag.max_active_runs == 1 and dag.catchup is False


def test_every_step_uses_the_pipelines_python_not_airflows(dag):
    for task in dag.tasks:
        assert "/.venv/bin/python" in task.bash_command
        assert ".venv-airflow" not in task.bash_command


def test_sensor_waits_politely_and_fails_on_a_gbif_failure(dag):
    sensor = dag.get_task("wait_for_download")
    assert sensor.mode == "reschedule" and sensor.retry_exit_code == 99   # NOT 1: a crash exits 1
    assert sensor.timeout == 12 * 3600


def test_failed_data_tests_are_not_retried(dag):
    assert dag.get_task("dbt_build").retries == 0
    assert dag.get_task("load_bigquery").upstream_task_ids == {"dbt_build"}
    assert dag.get_task("publish_dashboard_data").upstream_task_ids == {"dbt_build"}


def test_no_secrets_in_the_dag():
    text = (DAGS / "gbif_quality_pipeline.py").read_text().lower()
    for word in ["password=", "secret", "token=", "private_key"]:
        assert word not in text
