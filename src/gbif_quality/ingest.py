"""Stage 2 as a function: download every species, save raw JSON, load DuckDB.

Used by scripts/stage2_ingest.py (by hand) and scripts/run_pipeline.py
(the scheduled run).
"""

from gbif_quality import gbif_client, raw_store, warehouse


def run_ingest(con, names, start_year, max_records=None):
    """Pull each species into a new run. Returns (run_id, status, failures).

    status is "success", "partial" (some species failed) or "failed".
    One species failing (GBIF hiccup, typo in the name) doesn't throw away
    the others: we note it and keep going.
    """
    started_at = raw_store.utc_now()
    run_id = raw_store.new_run_id(started_at)
    warehouse.start_run(con, run_id, started_at)

    print(f"Run {run_id}: {len(names)} species, records from {start_year} onward, "
          f"cap per species: {max_records or 'none'}\n")

    loaded_species = 0
    loaded_records = 0
    failures = []
    for name in names:
        print(f"== {name}")
        try:
            species_info = gbif_client.resolve_species_key(name)
            records, total_count = gbif_client.fetch_occurrences(
                species_info["species_key"], start_year, max_records=max_records)
            path = raw_store.save_raw_json(records, run_id, species_info, total_count)
            rows = warehouse.load_raw_file(con, path)
        except Exception as error:
            print(f"   FAILED: {error}\n")
            failures.append((name, str(error)))
            continue
        loaded_species += 1
        loaded_records += rows
        print(f"   saved {path}  |  loaded {rows} rows (GBIF has {total_count})\n")

    if not failures:
        status = "success"
    elif loaded_species > 0:
        status = "partial"
    else:
        status = "failed"
    warehouse.finish_run(con, run_id, status, loaded_species, loaded_records)
    return run_id, status, failures
