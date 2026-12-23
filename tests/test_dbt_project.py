"""The dbt project (Stage 10) must parse, with no data present (as in CI).

Building it needs the state database, which CI doesn't have, so the full
`dbt build` (models, 39 data tests, 2 unit tests) runs locally via
scripts/stage10_dbt.py. Parsing still catches broken SQL references, bad
YAML and missing refs.
"""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DBT = Path(sys.executable).with_name("dbt")

EXPECTED_MODELS = {
    "stg_verdicts", "stg_rule_failures", "stg_occurrences", "stg_snapshots", "stg_species_context",
    "fct_record_quality", "dim_species", "dim_datasets", "agg_overall_quality",
    "agg_species_quality", "agg_dataset_quality", "agg_rule_summary", "agg_class_quality",
    "agg_country_quality", "agg_snapshot_history",
}


@pytest.mark.skipif(not DBT.exists(), reason="dbt is not installed")
def test_dbt_project_parses_without_data(tmp_path):
    shutil.copytree(ROOT / "dbt", tmp_path / "dbt", ignore=shutil.ignore_patterns("target", "logs"))
    result = subprocess.run([str(DBT), "parse", "--project-dir", "dbt", "--profiles-dir", "dbt"],
                            cwd=tmp_path, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
    manifest = json.loads((tmp_path / "dbt" / "target" / "manifest.json").read_text())
    models = {n["name"] for n in manifest["nodes"].values() if n["resource_type"] == "model"}
    assert models == EXPECTED_MODELS
    unit_tests = manifest.get("unit_tests", {})
    assert len(unit_tests) == 2
    fct = next(n for n in manifest["nodes"].values() if n["name"] == "fct_record_quality")
    assert fct["config"]["materialized"] == "incremental"
