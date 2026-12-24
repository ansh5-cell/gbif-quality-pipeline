"""Stage 14: the published marts file and the v2 dashboard's data functions,
on a tiny hand-made marts database (no dbt, no network)."""

import sys
from pathlib import Path

import duckdb
import pytest

from gbif_quality import publish_marts

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "dashboard"))
import data_v2  # noqa: E402

RABBIT, CRANE, ABALONE = 2436940, 2474941, 5000001


def make_marts(path, drop_record=False):
    """Three species, two datasets, six records; the summaries agree with the facts."""
    con = duckdb.connect(str(path))
    con.execute("""CREATE TABLE fct_record_quality AS SELECT * FROM (VALUES
        (1, 2436940, 'd1', 2023, 'warn',   ['introduced_population']),
        (2, 2436940, 'd1', 2024, 'pass',   []::VARCHAR[]),
        (3, 2474941, 'd1', 2024, 'pass',   []::VARCHAR[]),
        (4, 5000001, 'kelp', 2023, 'reject', ['not_detected', 'event_date_pileup']),
        (5, 5000001, 'kelp', 2023, 'reject', ['not_detected']),
        (6, 5000001, 'kelp', NULL, 'warn',  ['event_date_pileup'])
        ) t(gbif_record_key, species_key, dataset_key, event_year, verdict, rules_failed)""")
    con.execute("""CREATE TABLE dim_species AS SELECT * FROM (VALUES
        (2436940, 'Oryctolagus cuniculus', 'Mammalia', 'land', 2),
        (2474941, 'Grus americana', 'Aves', 'land', 1),
        (5000001, 'Haliotis rufescens', 'Gastropoda', 'marine', 3)
        ) t(species_key, species_name, class_group, habitat, records)""")
    con.execute("""CREATE TABLE dim_datasets AS SELECT * FROM (VALUES
        ('d1', 'EOD – eBird Observation Dataset', 3),
        ('kelp', 'Monitoring and Evaluation of Kelp Forest Ecosystems', 3)
        ) t(dataset_key, title, records)""")
    con.execute("""CREATE TABLE agg_species_quality AS
        SELECT s.species_name, s.class_group, s.habitat, s.species_key,
               count(*) AS records,
               count(*) FILTER (verdict = 'pass') AS passed,
               count(*) FILTER (verdict = 'warn') AS warned,
               count(*) FILTER (verdict = 'reject') AS rejected,
               round(100.0 * count(*) FILTER (verdict = 'pass') / count(*), 2) AS pass_rate,
               round(100.0 * count(*) FILTER (verdict <> 'reject') / count(*), 2) AS usable_rate,
               NULL::VARCHAR AS most_common_rule, 0 AS most_common_rule_records
        FROM fct_record_quality f JOIN dim_species s USING (species_key) GROUP BY ALL""")
    con.execute("""CREATE TABLE agg_dataset_quality AS
        SELECT d.title, NULL AS publisher_key, count(DISTINCT species_key) AS species,
               dataset_key, count(*) AS records,
               count(*) FILTER (verdict = 'pass') AS passed,
               count(*) FILTER (verdict = 'warn') AS warned,
               count(*) FILTER (verdict = 'reject') AS rejected,
               round(100.0 * count(*) FILTER (verdict = 'pass') / count(*), 2) AS pass_rate,
               round(100.0 * count(*) FILTER (verdict <> 'reject') / count(*), 2) AS usable_rate,
               round(100.0 * count(*) / 6, 2) AS share_of_all_records
        FROM fct_record_quality f JOIN dim_datasets d USING (dataset_key) GROUP BY ALL""")
    for table, column in [("agg_class_quality", "class_group"),
                          ("agg_country_quality", "'US' AS country_code")]:
        source = "class_group" if column == "class_group" else column
        con.execute(f"""CREATE TABLE {table} AS
            SELECT {source}, count(DISTINCT species_key) AS species, count(*) AS records,
                   count(*) FILTER (verdict = 'pass') AS passed,
                   count(*) FILTER (verdict = 'warn') AS warned,
                   count(*) FILTER (verdict = 'reject') AS rejected,
                   round(100.0 * count(*) FILTER (verdict = 'pass') / count(*), 2) AS pass_rate,
                   round(100.0 * count(*) FILTER (verdict <> 'reject') / count(*), 2)
                       AS usable_rate
            FROM fct_record_quality f JOIN dim_species s USING (species_key) GROUP BY ALL""")
    con.execute("""CREATE TABLE agg_overall_quality AS
        SELECT 'snap-1' AS snapshot_key, 3 AS species, 2 AS datasets,
               count(*) - (CASE WHEN ? THEN 1 ELSE 0 END) AS records,
               count(*) FILTER (verdict = 'pass') AS passed,
               count(*) FILTER (verdict = 'warn') AS warned,
               count(*) FILTER (verdict = 'reject') AS rejected,
               33.33 AS pass_rate, 66.67 AS usable_rate
        FROM fct_record_quality""", [drop_record])
    con.execute("""CREATE TABLE agg_rule_summary AS SELECT * FROM (VALUES
        ('introduced_population', 'warn', 'domain', 'outside the native range', 1, 1, 16.67),
        ('event_date_pileup', 'warn', 'types and ranges', 'one date for half a dataset', 2, 1, 33.3),
        ('not_detected', 'reject', 'domain', 'the animal was NOT found', 2, 1, 33.3),
        ('zero_zero_coordinates', 'reject', 'domain', 'exactly (0, 0)', 0, 0, 0.0)
        ) t(rule_id, severity, category, why, records, species, share_of_records)""")
    con.execute("""CREATE TABLE agg_snapshot_history AS SELECT * FROM (VALUES
        ('snap-1', TIMESTAMP '2026-12-21 10:00', 'abc', true, 6, 6, 0, 0, 0, 6, 1.0, false, 100.0),
        ('snap-1-sim1', TIMESTAMP '2026-12-22 10:00', 'abc', false, 6, 1, 0, 0, 5, 1, 0.1,
         true, 16.7)
        ) t(snapshot_key, applied_at, ruleset, full_recheck, records, new_records,
            changed_records, removed_records, unchanged_records, rechecked_records, seconds,
            is_simulated, rechecked_share)""")
    con.close()


@pytest.fixture
def published(tmp_path):
    marts = tmp_path / "marts.duckdb"
    make_marts(marts)
    out = tmp_path / "published" / "marts_v2.duckdb"
    bulk = tmp_path / "bulk"
    bulk.mkdir()
    key = duckdb.connect(str(marts), read_only=True).execute(
        "SELECT snapshot_key FROM agg_overall_quality").fetchall()[0][0]
    (bulk / f"{key}.json").write_text('{"key": "%s", "doi": "10.15468/dl.test"}' % key)
    summary = publish_marts.publish(marts, out, bulk_dir=bulk)
    con = duckdb.connect(str(out), read_only=True)
    yield con, summary
    con.close()


def test_publish_copies_summaries_and_leaves_out_the_fact_table(published):
    con, summary = published
    tables = {t for (t,) in con.execute("SHOW TABLES").fetchall()}
    assert "fct_record_quality" not in tables                     # 4.78M rows stay out
    assert set(publish_marts.COPIED) | set(publish_marts.BREAKDOWNS) | {"snapshot_meta"} == tables
    assert summary["records"] == 6


def test_the_page_cites_the_download_it_shows(published, tmp_path):
    """Each snapshot has its own DOI: the page must cite the one its numbers came from."""
    con, _ = published
    key = data_v2.overall(con)["snapshot_key"]
    assert data_v2.citation_url(con, key) == "https://doi.org/10.15468/dl.test"
    # A snapshot with no metadata falls back to GBIF's page for that download
    marts = tmp_path / "marts2.duckdb"
    make_marts(marts)
    out = tmp_path / "nometa.duckdb"
    publish_marts.publish(marts, out, bulk_dir=tmp_path / "empty")
    con2 = duckdb.connect(str(out), read_only=True)
    assert data_v2.citation_url(con2, key) == f"https://www.gbif.org/occurrence/download/{key}"
    con2.close()


def test_breakdowns_add_up(published):
    con, _ = published
    assert con.execute("SELECT sum(records) FROM agg_year_class_verdict").fetchall()[0][0] == 6
    rules = dict(con.execute("""SELECT rule_id, sum(records) FROM agg_species_rule
                                GROUP BY 1""").fetchall())
    assert rules == {"introduced_population": 1, "event_date_pileup": 2, "not_detected": 2}


def test_publish_refuses_a_file_that_does_not_add_up_and_keeps_the_old_one(tmp_path):
    good, bad = tmp_path / "good.duckdb", tmp_path / "bad.duckdb"
    make_marts(good)
    make_marts(bad, drop_record=True)
    out = tmp_path / "marts_v2.duckdb"
    publish_marts.publish(good, out)
    before = out.read_bytes()
    with pytest.raises(ValueError, match="adds up to"):
        publish_marts.publish(bad, out)
    assert out.read_bytes() == before                     # the published file is untouched


def test_species_picker_and_rules(published):
    con, _ = published
    species = data_v2.species_list(con)
    assert species.iloc[0]["species_name"] == "Haliotis rufescens"       # most records first
    assert species.iloc[0]["label"] == "Haliotis rufescens (3 records)"
    rules = data_v2.species_rules(con, ABALONE)
    assert rules["rule_id"].tolist() == ["event_date_pileup", "not_detected"]
    assert rules["share"].tolist() == [66.67, 66.67]
    assert data_v2.species_rules(con, CRANE).empty                       # passed everything


def test_verdict_shares_add_to_100(published):
    con, _ = published
    long = data_v2.verdict_long(data_v2.species_list(con), "species_name")
    totals = long.groupby("species_name")["share"].sum().round(6)
    assert (totals == 100).all()
    assert long["verdict_order"].isin([0, 1, 2]).all()


def test_classes_fold_the_tail_into_other(published):
    con, _ = published
    groups = data_v2.classes(con, top=2)
    assert len(groups) == 3 and groups.iloc[-1]["class_group"] == "Other classes (1)"
    assert groups["records"].sum() == 6


def test_findings_are_read_from_the_data(published):
    con, _ = published
    found = data_v2.findings(con)
    assert found["kelp"]["records"] == 3
    assert found["rabbit"] == {"records": 2, "introduced": 1}
    assert found["sturgeon"] is None                                    # not in this data


def test_years_skip_missing_and_snapshots_hide_simulated(published):
    con, _ = published
    years = data_v2.years(con)
    assert years["records"].sum() == 5 and set(years["year"]) == {"2023", "2024"}
    assert data_v2.snapshots(con)["snapshot_key"].tolist() == ["snap-1"]


def test_dataset_search(published):
    con, _ = published
    assert data_v2.datasets(con, "kelp")["records"].tolist() == [3]
    assert len(data_v2.datasets(con)) == 2


def test_the_committed_file_is_complete():
    """published/marts_v2.duckdb in the repo must hold every table the page reads."""
    path = data_v2.DEFAULT_PATH
    if not path.exists():
        pytest.skip("published/marts_v2.duckdb not built")
    con = duckdb.connect(str(path), read_only=True)
    tables = {t for (t,) in con.execute("SHOW TABLES").fetchall()}
    assert set(publish_marts.COPIED) | set(publish_marts.BREAKDOWNS) <= tables
    assert data_v2.overall(con)["records"] > 0
    key = data_v2.overall(con)["snapshot_key"]
    assert data_v2.citation_url(con, key).startswith("https://doi.org/10.15468/")
    con.close()
