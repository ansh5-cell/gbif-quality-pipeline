"""Stage 8: turn GBIF's bulk download into a few well-organised Parquet files.

GBIF's SIMPLE_PARQUET zip holds the records split into thousands of tiny
pieces (7,852 for our download, about 65 KB each, one of them empty).
Thousands of tiny files are slow to read: every file costs a request and a
footer read before any data comes out. This is the "small files problem".

compact() rewrites them into a handful of files, sorted by species so that
one species' records sit together (the rules check one species at a time).
The original zip is never changed: it is the raw copy.
"""

import glob
import os
import zipfile
from pathlib import Path

import duckdb

BULK_DIR = Path("data/bulk")
ROWS_PER_FILE = 1_000_000


def unzip(download_key, folder=BULK_DIR):
    """Unpack <key>.zip once. Returns the folder of GBIF's Parquet pieces."""
    target = Path(folder) / download_key
    pieces = target / "occurrence.parquet"
    if not pieces.exists():
        with zipfile.ZipFile(Path(folder) / f"{download_key}.zip") as archive:
            archive.extractall(target)
    return pieces


def non_empty_pieces(pieces_folder):
    """GBIF's pieces minus the empty ones (DuckDB refuses to read a 0-byte file)."""
    files = sorted(glob.glob(str(Path(pieces_folder) / "*")))
    return [f for f in files if os.path.getsize(f) > 0]


def compacted_folder(download_key, folder=BULK_DIR):
    return Path(folder) / download_key / "compacted"


def compact(download_key, folder=BULK_DIR, rows_per_file=ROWS_PER_FILE):
    """Rewrite the pieces as a few zstd-compressed files sorted by species.

    Returns (number of files, number of rows). Safe to re-run: it starts over.
    """
    pieces = non_empty_pieces(unzip(download_key, folder))
    out = compacted_folder(download_key, folder)
    if out.exists():
        for old in out.glob("*.parquet"):
            old.unlink()
    out.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    con.execute("SET enable_progress_bar = false")
    con.read_parquet(pieces).create_view("pieces")
    con.execute(f"""
        COPY (SELECT * FROM pieces ORDER BY specieskey, gbifid)
        TO '{out}' (FORMAT parquet, COMPRESSION zstd, PER_THREAD_OUTPUT false,
                    FILE_SIZE_BYTES '200MB', FILENAME_PATTERN 'part-{{i}}',
                    ROW_GROUP_SIZE 122880, OVERWRITE_OR_IGNORE true)""")
    rows = con.execute(f"SELECT count(*) FROM read_parquet('{out}/*.parquet')").fetchone()[0]
    con.close()
    return len(list(out.glob("*.parquet"))), rows


def open_records(download_key, folder=BULK_DIR):
    """A DuckDB connection with a view `occ` over the compacted files."""
    con = duckdb.connect()
    con.execute(f"CREATE VIEW occ AS SELECT * FROM "
                f"read_parquet('{compacted_folder(download_key, folder)}/*.parquet')")
    return con
