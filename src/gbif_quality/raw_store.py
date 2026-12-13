"""Stage 2, step 1: save exactly what GBIF sent us, before we change anything.

Why keep the raw JSON?
- If a later stage has a bug, we can re-run it from these files
  without downloading everything again.
- It's proof of what GBIF really said on that day, which matters when
  a quality report says "40 records had bad coordinates".

Layout on disk (one folder per run, one file per species):
    data/raw/20261213T002200Z/panthera_uncia.json.gz

Files are gzip-compressed (about 10x smaller). It's still plain JSON inside:
open one with  gunzip -c data/raw/<run>/<species>.json.gz | head
"""

import gzip
import json
import re
from datetime import datetime, timezone
from pathlib import Path

RAW_DIR = Path("data/raw")


def utc_now():
    return datetime.now(timezone.utc)


def new_run_id(now=None):
    """A run id is just the UTC start time, e.g. "20261213T002200Z".

    It sorts in time order and tells you when the run happened.
    """
    now = now or utc_now()
    return now.strftime("%Y%m%dT%H%M%SZ")


def slugify(name):
    """"Panthera uncia" -> "panthera_uncia" (safe to use as a file name)."""
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def save_raw_json(records, run_id, species_info, total_count,
                  fetched_at=None, raw_dir=RAW_DIR):
    """Write one species' records, untouched, plus a little context about them.

    species_info is the dictionary returned by gbif_client.resolve_species_key.
    Returns the path of the file written.
    """
    fetched_at = fetched_at or utc_now()
    folder = Path(raw_dir) / run_id
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{slugify(species_info['searched_name'])}.json.gz"

    payload = {
        "run_id": run_id,
        "fetched_at": fetched_at.isoformat(),
        "species": species_info,
        "gbif_total_count": total_count,   # what GBIF said exists
        "record_count": len(records),      # what we actually downloaded
        "records": records,                # exactly as GBIF sent them
    }

    # Write to a temporary file first, then rename. If the program crashes
    # halfway through, we never leave a half-written file behind.
    temp_path = path.with_name(path.name + ".tmp")
    with gzip.open(temp_path, "wt", encoding="utf-8") as file:
        json.dump(payload, file)
    temp_path.replace(path)

    return path


def read_raw_json(path):
    with gzip.open(path, "rt", encoding="utf-8") as file:
        return json.load(file)
