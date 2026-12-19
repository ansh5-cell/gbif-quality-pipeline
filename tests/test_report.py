"""Tests for Stage 4's numbers, the Markdown report and the DuckDB tables."""

import json
from datetime import datetime, timezone

import pandas as pd

from gbif_quality import parse, quarantine, report, rules, warehouse

CHECKED_AT = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
GOOD = {"species": "Uncia uncia", "decimalLatitude": 43.1, "decimalLongitude": 77.0,
        "eventDate": "2021-05-03", "speciesKey": 2435238, "recordedBy": "a"}
RECORDS = [GOOD,
           {**GOOD, "recordedBy": "b"},
           {**GOOD, "eventDate": "2021", "recordedBy": "c"},              # warn
           {**GOOD, "occurrenceStatus": "NOT_DETECTED", "recordedBy": "d"}]  # reject


def validated(run_id="RUN2", records=RECORDS):
    raw_json = [json.dumps(r) for r in records]
    df = parse.parse_records([(i + 1, 2435238, t) for i, t in enumerate(raw_json)])
    df["searched_name"] = "Panthera uncia"
    return df, rules.run_rules(df), raw_json


def test_quality_numbers():
    df, results, _ = validated()
    q = report.run_quality("RUN2", df, results, CHECKED_AT).iloc[0]
    assert (q["rows_pulled"], q["passed"], q["warned"], q["rejected"]) == (4, 2, 1, 1)
    assert q["not_detected"] == 1
    assert q["pass_rate"] == 50.0 and q["usable_rate"] == 75.0


def test_rule_counts_include_rules_that_found_nothing():
    df, results, _ = validated()
    counts = report.rule_counts("RUN2", results).set_index("rule_id")["records"]
    assert len(counts) == len(rules.RULES)
    assert counts["not_detected"] == 1 and counts["species_missing"] == 0


def make_report(previous):
    df, results, _ = validated()
    quality = report.run_quality("RUN2", df, results, CHECKED_AT)
    return report.build_report(quality.iloc[0], report.rule_counts("RUN2", results),
                               report.species_quality("RUN2", df, results), previous)


def test_report_says_honestly_when_there_is_no_previous_run():
    text = make_report(previous=None)
    assert "No previous run" in text
    assert "Pass rate: 50.00%" in text
    assert "## Schema drift" in text           # placeholder for Stage 5
    assert "| Panthera uncia | 4 | 2 | 1 | 1 | 50.0% |" in text


def test_report_compares_with_previous_run():
    previous = {"run_id": "RUN1", "rows_pulled": 3, "pass_rate": 40.0,
                "usable_rate": 80.0, "rejected": 2}
    text = make_report(previous)
    assert "| pass rate | 40.00% | 50.00% | +10.00 pts |" in text
    assert "| rejected | 2 | 1 | -1 |" in text


def test_write_report_names_file_by_run(tmp_path):
    path = report.write_report("# hi", "RUN2", reports_dir=tmp_path)
    assert path.name == "run_RUN2.md" and path.read_text() == "# hi"


def save_run(con, run_id):
    df, results, raw_json = validated(run_id)
    clean, flagged = quarantine.split_run(run_id, df, results, raw_json, CHECKED_AT)
    warehouse.save_stage4_tables(con, run_id, {
        "clean_sightings": clean[quarantine.CLEAN_COLUMNS],
        "quarantine_sightings": flagged[quarantine.QUARANTINE_COLUMNS],
        "run_quality": report.run_quality(run_id, df, results, CHECKED_AT),
        "run_rule_counts": report.rule_counts(run_id, results),
        "run_species_quality": report.species_quality(run_id, df, results),
    })


def test_saving_twice_does_not_duplicate(tmp_path):
    con = warehouse.connect(tmp_path / "test.duckdb")
    save_run(con, "RUN2")
    save_run(con, "RUN2")
    counts = {t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
              for t in warehouse.STAGE4_TABLES}
    assert counts == {"clean_sightings": 3, "quarantine_sightings": 2, "run_quality": 1,
                      "run_rule_counts": len(rules.RULES), "run_species_quality": 1}
    warnings = con.execute(
        "SELECT warnings FROM clean_sightings WHERE verdict = 'warn'").fetchone()[0]
    assert warnings == ["event_date_imprecise"]
    found = con.execute("""SELECT count(*) FROM quarantine_sightings
                           WHERE list_contains(rules_failed, 'not_detected')""").fetchone()[0]
    assert found == 1
    con.close()


def test_previous_run_is_the_latest_earlier_one(tmp_path):
    con = warehouse.connect(tmp_path / "test.duckdb")
    assert warehouse.previous_run_quality(con, "RUN2") is None
    save_run(con, "RUN1")
    save_run(con, "RUN3")
    assert warehouse.previous_run_quality(con, "RUN2")["run_id"] == "RUN1"
    assert warehouse.previous_run_quality(con, "RUN9")["run_id"] == "RUN3"
    con.close()


# ------------------------------------------------------ Stage 5 sections ----

def test_report_without_stage5_checks_says_so():
    text = make_report(previous=None)
    assert "## Schema drift\n\n_Not checked for this run._" in text


def test_report_shows_drift_and_health():
    drift_findings = pd.DataFrame([
        {"field": "recordedBy", "change": "dropped", "severity": "alert",
         "detail": "recordedBy is on no records", "expected": "97%", "found": "0%"},
        {"field": "newThing", "change": "new_field", "severity": "info",
         "detail": "", "expected": None, "found": "0.5%"}])
    species_health = pd.DataFrame([{
        "searched_name": "Panthera uncia", "rows": 90, "baseline_median_rows": 100.0,
        "volume_change_pct": -10.0, "volume_status": "drop", "volume_severity": "warn",
        "new_records": 0, "days_since_new_records": 3.0, "expected_quiet_days": 57,
        "freshness_status": "ok", "freshness_severity": "ok",
        "newest_event_date": "2026-11-30"}])
    df, results, _ = validated()
    quality = report.run_quality("RUN2", df, results, CHECKED_AT)
    text = report.build_report(quality.iloc[0], report.rule_counts("RUN2", results),
                               report.species_quality("RUN2", df, results), None,
                               drift_findings, species_health)
    assert "| `recordedBy` | dropped | **alert** |" in text
    assert "1 field name(s) not in the baseline" in text
    assert "1 species need a look:** Panthera uncia" in text
    assert "| Panthera uncia | 90 | drop (-10.0%) | 0 | 3 / 57 days | ok | 2026-11-30 |" in text
