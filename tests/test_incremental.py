"""Tests for incremental.py.

The core promise: applying snapshot A then snapshot B gives EXACTLY the same
state as checking B from scratch. Each test below builds two small fake
snapshots that differ in one tricky way, then checks that promise and that
only the records that had to be re-checked were.
"""

import duckdb
import pandas as pd
import pytest

from gbif_quality import bulk_store, incremental


class NoMap:
    def country_at(self, lats, lons):
        return ["ES"] * len(lats)

    def km_to_coast(self, lats, lons):
        return [5.0] * len(lats)

    def km_to_country(self, code, lat, lon):
        return 0.0


def context(habitat=None):
    return {"habitat_by_key": habitat or {}, "native_ranges": {}, "candidates": {},
            "lookup": NoMap()}


def record(key, **change):
    row = {"gbifid": str(key), "datasetkey": "d1", "class": "Mammalia", "order": "Carnivora",
           "species": "Lynx pardinus", "specieskey": "2435246",
           "decimallatitude": 37.0 + key / 1000, "decimallongitude": -6.0,
           "coordinateuncertaintyinmeters": 30.0, "eventdate": f"2023-01-{1 + key % 28:02d}",
           "individualcount": 1, "occurrencestatus": "DETECTED",
           "basisofrecord": "HUMAN_OBSERVATION", "countrycode": "ES",
           "recordedby": ["someone"], "issue": [], "establishmentmeans": None,
           "lastinterpreted": "2026-12-01"}
    row.update(change)
    return row


def write_snapshot(folder, key, rows):
    out = bulk_store.compacted_folder(key, folder)
    out.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    con.register("rows", pd.DataFrame(rows))
    con.execute(f"COPY (SELECT * FROM rows) TO '{out}/part-0.parquet' (FORMAT parquet)")


def state(path):
    con = duckdb.connect(str(path), read_only=True)
    found = {table: con.execute(f"SELECT * EXCLUDE (checked_in{', quarantined_at' if table == 'quarantine' else ''}) "
                                f"FROM {table} ORDER BY gbif_record_key").df()
             for table in ["verdicts", "clean", "quarantine"]}
    con.close()
    return found


def run(tmp_path, before, after, ctx_before=None, ctx_after=None, rules_before="r1", rules_after="r1"):
    """Apply before then after incrementally, and after alone from scratch."""
    write_snapshot(tmp_path, "A", before)
    write_snapshot(tmp_path, "B", after)
    quiet = lambda *a: None  # noqa: E731
    incremental.apply_snapshot("A", tmp_path, tmp_path / "inc.duckdb",
                               context=ctx_before or context(), ruleset=rules_before, log=quiet)
    summary = incremental.apply_snapshot("B", tmp_path, tmp_path / "inc.duckdb",
                                         context=ctx_after or context(), ruleset=rules_after, log=quiet)
    incremental.apply_snapshot("B", tmp_path, tmp_path / "full.duckdb",
                               context=ctx_after or context(), ruleset=rules_after, log=quiet)
    incremental_state, full_state = state(tmp_path / "inc.duckdb"), state(tmp_path / "full.duckdb")
    for table in full_state:
        pd.testing.assert_frame_equal(incremental_state[table], full_state[table], check_dtype=False)
    return summary, full_state["verdicts"].set_index("gbif_record_key")


BASE = [record(k) for k in range(1, 21)]


def test_nothing_changed_rechecks_nothing(tmp_path):
    summary, _ = run(tmp_path, BASE, BASE)
    assert (summary["new"], summary["changed"], summary["removed"], summary["rechecked"]) == (0, 0, 0, 0)


def test_only_lastinterpreted_changed_counts_as_unchanged(tmp_path):
    after = [dict(r, lastinterpreted="2026-12-20") for r in BASE]
    summary, _ = run(tmp_path, BASE, after)
    assert summary["changed"] == 0 and summary["rechecked"] == 0


def test_column_order_does_not_change_fingerprints(tmp_path):
    reordered = [dict(reversed(list(r.items()))) for r in BASE]
    summary, _ = run(tmp_path, BASE, reordered)
    assert summary["changed"] == 0 and summary["rechecked"] == 0


def test_a_new_record_rechecks_its_sighting_group_only(tmp_path):
    copy_of_5 = dict(record(5), gbifid="100")              # same sighting as record 5
    summary, verdicts = run(tmp_path, BASE, BASE + [copy_of_5])
    assert summary["new"] == 1 and summary["rechecked"] == 2          # 5 and 100
    assert "possible_duplicate_sighting" in verdicts.loc[100, "rules_failed"]


def test_removing_the_first_of_a_pair_clears_the_second(tmp_path):
    before = BASE + [dict(record(5), gbifid="100")]
    after = [r for r in before if r["gbifid"] != "5"]
    summary, verdicts = run(tmp_path, before, after)
    assert summary["removed"] == 1 and summary["rechecked"] == 1      # 100 only
    assert verdicts.loc[100, "verdict"] == "pass"


def test_a_record_that_moves_rechecks_old_and_new_group(tmp_path):
    before = BASE + [dict(record(5), gbifid="100")]                   # 100 repeats 5
    moved = [dict(r, decimallatitude=37.007) if r["gbifid"] == "5" else r for r in before]
    summary, verdicts = run(tmp_path, before, moved)                  # 5 joins 7's sighting
    assert summary["changed"] == 1
    assert verdicts.loc[100, "verdict"] == "pass"                     # its pair moved away


def test_a_date_pileup_switching_on_rechecks_its_records(tmp_path):
    big = [record(k, datasetkey="d2", eventdate="2023-11-30", decimallatitude=10 + k / 10_000)
           for k in range(1_000, 1_995)]
    before = BASE + big                                               # 995 records: not a pile-up
    after = before + [record(k, datasetkey="d2", eventdate="2023-11-30", decimallatitude=10 + k / 10_000)
                      for k in range(1_995, 2_005)]                   # 1,005: now it is
    summary, verdicts = run(tmp_path, before, after)
    assert summary["new"] == 10 and summary["rechecked"] == 1_005
    assert "event_date_pileup" in verdicts.loc[1_000, "rules_failed"]


def test_a_species_habitat_change_rechecks_that_species(tmp_path):
    other = [record(k, specieskey="999", species="Other") for k in range(50, 55)]
    summary, _ = run(tmp_path, BASE + other, BASE + other,
                     ctx_after=context(habitat={999: "marine"}))
    assert summary["rechecked"] == 5


def test_a_rule_change_rechecks_everything(tmp_path):
    summary, _ = run(tmp_path, BASE, BASE, rules_after="r2")
    assert summary["full_recheck"] and summary["rechecked"] == 20


def test_removed_records_keep_their_last_verdict(tmp_path):
    run(tmp_path, BASE, BASE[1:])
    con = duckdb.connect(str(tmp_path / "inc.duckdb"), read_only=True)
    assert con.execute("SELECT gbif_record_key, last_verdict, removed_in FROM removed_records").fetchall() == [
        (1, "pass", "B")]


def test_a_snapshot_with_repeated_keys_changes_nothing(tmp_path):
    write_snapshot(tmp_path, "A", BASE)
    write_snapshot(tmp_path, "B", BASE + [record(3)])
    path = tmp_path / "s.duckdb"
    incremental.apply_snapshot("A", tmp_path, path, context=context(), ruleset="r1", log=lambda *a: None)
    with pytest.raises(ValueError, match="repeats GBIF keys"):
        incremental.apply_snapshot("B", tmp_path, path, context=context(), ruleset="r1", log=lambda *a: None)
    con = duckdb.connect(str(path), read_only=True)
    assert con.execute("SELECT count(*) FROM snapshots").fetchone()[0] == 1


def test_a_crash_mid_update_leaves_the_previous_state(tmp_path, monkeypatch):
    write_snapshot(tmp_path, "A", BASE)
    write_snapshot(tmp_path, "B", BASE + [record(77)])
    path = tmp_path / "s.duckdb"
    incremental.apply_snapshot("A", tmp_path, path, context=context(), ruleset="r1", log=lambda *a: None)

    def crash(*args, **kwargs):
        raise RuntimeError("power cut")

    monkeypatch.setattr(incremental, "check_state", crash)
    with pytest.raises(RuntimeError):
        incremental.apply_snapshot("B", tmp_path, path, context=context(), ruleset="r1", log=lambda *a: None)
    con = duckdb.connect(str(path), read_only=True)
    assert con.execute("SELECT count(*) FROM verdicts").fetchone()[0] == 20
    assert con.execute("SELECT count(*) FROM snapshots").fetchone()[0] == 1


def test_ruleset_fingerprint_changes_with_any_file(tmp_path):
    a, b = tmp_path / "a.py", tmp_path / "b.yaml"
    a.write_text("x = 1")
    b.write_text("y: 1")
    before = incremental.ruleset_fingerprint([a, b])
    b.write_text("y: 2")
    assert incremental.ruleset_fingerprint([a, b]) != before
    assert len(incremental.ruleset_fingerprint()) == 16


def test_a_change_in_a_big_sighting_rechecks_only_its_first_records(tmp_path):
    crowd = [record(500, gbifid=str(k)) for k in range(500, 530)]   # 30 copies of one sighting
    before = BASE + crowd
    after = [dict(r, coordinateuncertaintyinmeters=99.0) if r["gbifid"] == "520" else r for r in before]
    summary, verdicts = run(tmp_path, before, after)
    assert summary["changed"] == 1 and summary["rechecked"] == 3      # 520, plus 500 and 501
    assert verdicts.loc[500, "verdict"] == "pass" and verdicts.loc[520, "verdict"] == "warn"


def test_a_new_first_record_makes_the_old_first_a_repeat(tmp_path):
    crowd = [record(500, gbifid=str(k)) for k in range(500, 510)]
    earlier = dict(record(500), gbifid="499")                          # smaller key, same sighting
    summary, verdicts = run(tmp_path, BASE + crowd, BASE + crowd + [earlier])
    assert summary["rechecked"] == 2                                    # 499 and 500
    assert verdicts.loc[499, "verdict"] == "pass"
    assert "possible_duplicate_sighting" in verdicts.loc[500, "rules_failed"]


def test_sighting_key_covers_exactly_what_the_duplicate_rule_compares():
    from gbif_quality import bulk_parse, rules
    assert list(bulk_parse.DUPLICATE_KEY_SQL) == rules.SAME_SIGHTING + rules.SAME_ANIMAL


def test_a_record_rechecked_for_a_pileup_is_compared_with_its_sightings_first_record(tmp_path):
    # Record 900 (dataset d1) and 901 (dataset d2) are the same sighting.
    # d2 then becomes a date pile-up, so 901 is re-checked: it must still be
    # compared with 900, which did NOT change, to stay a repeat.
    pair = [record(900, gbifid="900", eventdate="2023-11-30"),
            record(900, gbifid="901", eventdate="2023-11-30", datasetkey="d2")]
    filler = [record(k, datasetkey="d2", eventdate="2023-11-30", decimallatitude=10 + k / 10_000)
              for k in range(1_000, 1_998)]                             # 999 in d2 with 901
    new = [record(k, datasetkey="d2", eventdate="2023-11-30", decimallatitude=10 + k / 10_000)
           for k in range(1_998, 2_010)]
    summary, verdicts = run(tmp_path, BASE + pair + filler, BASE + pair + filler + new)
    assert "possible_duplicate_sighting" in verdicts.loc[901, "rules_failed"]
    assert "event_date_pileup" in verdicts.loc[901, "rules_failed"]
