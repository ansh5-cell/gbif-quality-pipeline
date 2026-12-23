"""Stage 8: run every rule on a bulk download, one batch of species at a time.

4.78 million records won't fit comfortably in memory as one pandas table
(about 3 GB, more while the rules run), so species are grouped into batches
of about 500,000 records (bulk_parse.species_batches). Each batch is:

    read -> map columns -> 26 rules -> verdicts -> written to Parquet

The output is a small "lake" of Parquet files next to the download:

    checked/verdicts/   one row per record: key, species, verdict, rules broken
    checked/clean/      pass + warn records (the usable sightings)
    checked/quarantine/ warn + reject records, with the reasons

Quarantine rows point back to the raw record by GBIF key instead of copying
it: the original is kept, unchanged, in the downloaded Parquet file.
"""

import time
from pathlib import Path

import pandas as pd

from gbif_quality import bulk_parse, bulk_store, geo, habitat, native_range, quarantine, rules, validate


def checked_folder(download_key, folder=bulk_store.BULK_DIR):
    return Path(folder) / download_key / "checked"


def write_part(df, folder, part):
    folder.mkdir(parents=True, exist_ok=True)
    df.to_parquet(folder / f"part-{part:03d}.parquet", index=False)


def check_batch(df, lookup, habitat_by_key):
    """Map columns + rules for one batch. Returns (df, results, verdict)."""
    df = geo.add_geo_columns(df, lookup, habitat_by_key, rules.GEO_BUFFER_KM)
    results = rules.run_rules(df)
    verdict = pd.Series(validate.verdicts(df, results), index=df.index)
    return df, results, verdict


def split_batch(df, results, verdict, checked_at):
    all_failed = quarantine.rules_failed_by_row(results)
    warnings = quarantine.rules_failed_by_row(results, rules.WARN)
    verdicts = pd.DataFrame({
        "gbif_record_key": df["gbif_record_key"], "species_key": df["expected_species_key"],
        "species": df["species"], "dataset_key": df["dataset_key"], "verdict": verdict,
        "rules_failed": [all_failed.get(row, []) for row in df.index]})
    keep = verdict.isin(["pass", "warn"])
    clean = df.loc[keep, ["gbif_record_key", "expected_species_key", "species", "class_name",
                          "latitude", "longitude", "coordinate_uncertainty_m", "event_date",
                          "date_precision", "country_code", "basis_of_record", "dataset_key",
                          "habitat"]].rename(columns={"expected_species_key": "species_key"})
    clean["verdict"] = verdict[keep]
    clean["warnings"] = [warnings.get(row, []) for row in clean.index]
    flagged = verdict.isin(["warn", "reject"])
    quarantined = pd.DataFrame({
        "gbif_record_key": df.loc[flagged, "gbif_record_key"],
        "species_key": df.loc[flagged, "expected_species_key"],
        "species": df.loc[flagged, "species"],
        "severity": verdict[flagged],
        "rules_failed": [all_failed[row] for row in df.index[flagged]],
        "reasons": ["; ".join(rules.RULES_BY_ID[r].why for r in all_failed[row])
                    for row in df.index[flagged]],
        "quarantined_at": checked_at})
    return verdicts, clean.reset_index(drop=True), quarantined.reset_index(drop=True)


def prepare(con):
    """Reference data for checking a download: habitats, native ranges, the map."""
    species = dict(con.execute("SELECT CAST(specieskey AS BIGINT), "
                               "any_value(coalesce(class, \"order\")) FROM occ GROUP BY 1").fetchall())
    habitat_by_key = {k: v["habitat"] for k, v in habitat.lookup_habitats(species).items()
                      if v["habitat"] != "unknown"}
    borders = geo.download_country_borders()
    native_ranges = native_range.load_native_ranges()
    candidates = native_range.review_candidates(
        list(species), native_range.country_names_from_borders(borders), native_ranges)
    return {"habitat_by_key": habitat_by_key, "native_ranges": native_ranges,
            "candidates": candidates, "lookup": geo.GeoLookup(geo.load_countries(borders))}


def check_species(con, context, checked_at, batch_rows=bulk_parse.BATCH_ROWS, only=None,
                  records_table=None):
    """Check these species (all if only is None), one batch at a time.

    Yields (verdicts, clean, quarantined, records in batch). The view `occ`
    and table `dataset_dates` must exist (bulk_parse.add_dataset_date_stats).
    """
    for keys in bulk_parse.species_batches(con, batch_rows, only, records_table):
        df = bulk_parse.read_batch(con, keys, context["native_ranges"], records_table)
        df, results, verdict = check_batch(df, context["lookup"], context["habitat_by_key"])
        verdicts, clean, quarantined = split_batch(df, results, verdict, checked_at)
        quarantine.check_every_record_landed_once(df, verdict, clean, quarantined)
        yield verdicts, clean, quarantined, len(df)


def validate_download(download_key, folder=bulk_store.BULK_DIR, batch_rows=bulk_parse.BATCH_ROWS):
    """Check every record of a compacted download into Parquet. Returns a summary dict."""
    con = bulk_store.open_records(download_key, folder)
    bulk_parse.add_dataset_date_stats(con)
    context = prepare(con)

    out = checked_folder(download_key, folder)
    for sub in ["verdicts", "clean", "quarantine"]:
        for old in (out / sub).glob("*.parquet"):
            old.unlink()
    checked_at = pd.Timestamp.now(tz="UTC")
    total, part = 0, 0
    started = time.monotonic()
    batches = len(list(bulk_parse.species_batches(con, batch_rows)))
    for part, (verdicts, clean, quarantined, n) in enumerate(
            check_species(con, context, checked_at, batch_rows)):
        write_part(verdicts, out / "verdicts", part)
        write_part(clean, out / "clean", part)
        write_part(quarantined, out / "quarantine", part)
        total += n
        print(f"  batch {part + 1}/{batches}: {n:,} records "
              f"({total:,} so far, {time.monotonic() - started:,.0f} s)")
    con.close()
    return {"records": total, "batches": batches, "review_candidates": context["candidates"],
            "seconds": round(time.monotonic() - started), "checked_at": checked_at}
