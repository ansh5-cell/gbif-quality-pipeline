"""End-to-end test of the Stage 8 bulk path on a tiny fake download.

Builds a GBIF-style SIMPLE_PARQUET zip (several pieces, one empty, as GBIF
really sends), then runs compact -> read -> rules -> split. No network: the
habitat and range lookups and the country map are faked.
"""

import zipfile

import duckdb
import pandas as pd
import pytest

from gbif_quality import bulk_parse, bulk_report, bulk_store, bulk_validate

KEY = "0000001-000000000000000"


def make_rows():
    base = {"datasetkey": "d1", "class": "Mammalia", "order": "Lagomorpha",
            "species": "Oryctolagus cuniculus", "specieskey": "2436940",
            "decimallatitude": -33.0, "decimallongitude": 151.0,
            "coordinateuncertaintyinmeters": 30.0, "eventdate": "2023-01-05",
            "individualcount": 1, "occurrencestatus": "DETECTED",
            "basisofrecord": "HUMAN_OBSERVATION", "countrycode": "ES",
            "recordedby": ["someone"], "issue": [], "establishmentmeans": None}
    rows = []
    for i in range(6):
        row = dict(base, gbifid=str(100 + i), eventdate=f"2023-01-0{i + 1}")
        rows.append(row)
    rows[1]["countrycode"] = "AU"                        # introduced there
    rows[2]["occurrencestatus"] = "NOT_DETECTED"          # reject
    rows[3]["decimallatitude"] = None                     # reject
    rows[4]["eventdate"] = "2023-02"                      # imprecise: warn
    other = dict(base, gbifid="200", species="Panthera tigris", specieskey="5219416",
                 datasetkey="d2", countrycode="IN", **{"class": "Mammalia"})
    rows.append(other)
    return rows


@pytest.fixture
def download(tmp_path):
    pieces = tmp_path / "pieces"
    pieces.mkdir()
    con = duckdb.connect()
    rows = pd.DataFrame(make_rows())
    con.register("rows", rows)
    con.execute(f"COPY (SELECT * FROM rows WHERE specieskey = '2436940') TO '{pieces}/000001' (FORMAT parquet)")
    con.execute(f"COPY (SELECT * FROM rows WHERE specieskey = '5219416') TO '{pieces}/000002' (FORMAT parquet)")
    (pieces / "000000").write_bytes(b"")                  # GBIF really sends an empty piece
    with zipfile.ZipFile(tmp_path / f"{KEY}.zip", "w") as archive:
        for piece in pieces.iterdir():
            archive.write(piece, f"occurrence.parquet/{piece.name}")
    return tmp_path


def test_compact_skips_the_empty_piece_and_keeps_every_row(download):
    files, rows = bulk_store.compact(KEY, download)
    assert (files, rows) == (1, 7)


def test_batches_never_split_a_species(download):
    bulk_store.compact(KEY, download)
    con = bulk_store.open_records(KEY, download)
    assert list(bulk_parse.species_batches(con, max_rows=3)) == [[2436940], [5219416]]
    assert list(bulk_parse.species_batches(con, max_rows=100)) == [[2436940, 5219416]]


def test_read_batch_matches_the_parsed_table(download):
    bulk_store.compact(KEY, download)
    con = bulk_store.open_records(KEY, download)
    bulk_parse.add_dataset_date_stats(con)
    df = bulk_parse.read_batch(con, [2436940], {2436940: {"ES"}})
    assert len(df) == 6
    assert df["introduced_here"].tolist() == [False, True, False, False, False, False]
    assert df.loc[4, "date_precision"] == "month"
    assert df.loc[0, "recorded_by"] == "someone"
    assert str(df["gbif_record_key"].dtype) == "Int64"


def test_whole_download_lands_every_record_once(download, monkeypatch):
    bulk_store.compact(KEY, download)
    monkeypatch.setattr(bulk_validate.habitat, "lookup_habitats",
                        lambda species: {k: {"habitat": "land", "source": "test"} for k in species})
    monkeypatch.setattr(bulk_validate.native_range, "load_native_ranges", lambda: {2436940: {"ES"}})
    monkeypatch.setattr(bulk_validate.native_range, "review_candidates",
                        lambda keys, names, ranges: {5219416: ["IN"]})

    class NoMap:
        def country_at(self, lats, lons):
            return [None] * len(lats)

        def km_to_coast(self, lats, lons):
            return [0.0] * len(lats)

        def km_to_country(self, code, lat, lon):
            return 0.0

    monkeypatch.setattr(bulk_validate.geo, "GeoLookup", lambda countries: NoMap())
    monkeypatch.setattr(bulk_validate.geo, "load_countries", lambda path: {})
    monkeypatch.setattr(bulk_validate.geo, "download_country_borders", lambda: None)
    monkeypatch.setattr(bulk_validate.native_range, "country_names_from_borders", lambda path: {})

    summary = bulk_validate.validate_download(KEY, download, batch_rows=3)
    assert summary["records"] == 7 and summary["batches"] == 2
    out = bulk_validate.checked_folder(KEY, download)
    con = duckdb.connect()
    verdicts = con.execute(f"SELECT gbif_record_key, verdict, rules_failed FROM "
                           f"read_parquet('{out}/verdicts/*.parquet') ORDER BY 1").df()
    by_key = dict(zip(verdicts["gbif_record_key"], verdicts["verdict"]))
    assert by_key[101] == "warn" and by_key[102] == "reject" and by_key[103] == "reject"
    assert "introduced_population" in verdicts.set_index("gbif_record_key").loc[101, "rules_failed"]
    clean = con.execute(f"SELECT count(*) FROM read_parquet('{out}/clean/*.parquet')").fetchone()[0]
    quarantined = con.execute(f"SELECT count(*) FROM read_parquet('{out}/quarantine/*.parquet')").fetchone()[0]
    rejected = (verdicts["verdict"] == "reject").sum()
    warned = (verdicts["verdict"] == "warn").sum()
    assert clean + rejected == 7 and quarantined == warned + rejected

    report_con = bulk_report.open_checked(KEY, download)
    totals = bulk_report.summary(report_con)
    assert totals["records"] == 7 and totals["rejected"] == 2
    text = bulk_report.build_report(KEY, {"doi": "10.0/test"}, summary, report_con,
                                    titles={"d1": "Rabbit survey", "d2": "Tiger survey"})
    assert "`not_detected`" in text and "`introduced_population`" in text
    assert "Oryctolagus cuniculus" in text and "| Rabbit survey | `d1` |" in text
    assert "| Panthera tigris | IN | 1 |" in text           # unreviewed candidate listed
