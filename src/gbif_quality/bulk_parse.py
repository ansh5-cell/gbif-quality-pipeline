"""Stage 8: read bulk Parquet rows into the same typed table as parse.py.

parse.py reads one JSON record at a time, which is fine for 50,000 records.
The bulk file already has typed columns (numbers are numbers), so here we
read whole batches with DuckDB and only fix what's different:

- eventDate is still text, so it's parsed with parse.parse_event_date, but
  once per DISTINCT value (725,000 of them for 4.78 million records).
- recordedBy is a list of names: joined into one text value.
- sex and lifeStage are not in GBIF's SIMPLE_PARQUET format: left empty.
- The species we "asked for" is the record's own species (a bulk download
  is filtered by IUCN category, not searched by name).
"""

import pandas as pd

from gbif_quality import native_range, parse

BATCH_ROWS = 500_000

# The SQL for each column possible_duplicate_sighting compares, exactly as
# read_batch produces it (rules.SAME_SIGHTING + rules.SAME_ANIMAL). Stage 9
# hashes these to find a record's exact "sighting", so they must match.
DUPLICATE_KEY_SQL = {
    "expected_species_key": "CAST(specieskey AS BIGINT)",
    "latitude": "decimallatitude",
    "longitude": "decimallongitude",
    "event_date_raw": "eventdate",
    "recorded_by": "nullif(array_to_string(recordedby, ' | '), '')",
    "sex": "NULL",                      # not in SIMPLE_PARQUET
    "life_stage": "NULL",
    "individual_count": "CAST(individualcount AS DOUBLE)",
}

SELECT_COLUMNS = """
    CAST(gbifid AS BIGINT)                AS gbif_record_key,
    CAST(specieskey AS BIGINT)            AS expected_species_key,
    CAST(specieskey AS BIGINT)            AS record_species_key,
    species,
    decimallatitude                       AS latitude_raw,
    decimallongitude                      AS longitude_raw,
    decimallatitude                       AS latitude,
    decimallongitude                      AS longitude,
    eventdate                             AS event_date_raw,
    individualcount                       AS individual_count_raw,
    CAST(individualcount AS DOUBLE)       AS individual_count,
    coordinateuncertaintyinmeters         AS coordinate_uncertainty_m,
    occurrencestatus                      AS occurrence_status,
    basisofrecord                         AS basis_of_record,
    nullif(array_to_string(recordedby, ' | '), '') AS recorded_by,
    countrycode                           AS country_code,
    issue                                 AS gbif_issues,
    establishmentmeans                    AS establishment_means,
    datasetkey                            AS dataset_key,
    class                                 AS class_name,
    "order"                               AS order_name,
    species                               AS searched_name
"""


def record_filter(records_table):
    """SQL to keep only the GBIF keys listed in a table (Stage 9), or nothing."""
    if records_table is None:
        return ""
    return f"AND CAST(gbifid AS BIGINT) IN (SELECT gbif_record_key FROM {records_table})"


def species_batches(con, max_rows=BATCH_ROWS, only=None, records_table=None):
    """Group species into batches of at most max_rows records (a bigger species
    gets a batch of its own). A species is never split: the duplicate rules
    must see all of its records together. only: limit to these species keys;
    records_table: count only the records listed there."""
    counts = con.execute(f"SELECT CAST(specieskey AS BIGINT), count(*) FROM occ "
                         f"WHERE true {record_filter(records_table)} "
                         f"GROUP BY 1 ORDER BY 1").fetchall()
    if only is not None:
        only = set(only)
        counts = [(key, n) for key, n in counts if key in only]
    batch, size = [], 0
    for key, n in counts:
        if batch and size + n > max_rows:
            yield batch
            batch, size = [], 0
        batch.append(key)
        size += n
    if batch:
        yield batch


def add_dataset_date_stats(con):
    """For every (dataset, exact date): how many records share it, and what
    share of the dataset that is. Needed by rules.date_not_a_pileup, and only
    computable over the WHOLE download, since a dataset spans many species."""
    con.execute("""
        CREATE OR REPLACE TEMP TABLE dataset_dates AS
        WITH totals AS (SELECT datasetkey, count(*) AS total FROM occ GROUP BY 1)
        SELECT o.datasetkey, o.eventdate, count(*) AS dataset_date_records,
               count(*) / any_value(t.total) AS dataset_date_share
        FROM occ o JOIN totals t USING (datasetkey)
        WHERE length(o.eventdate) >= 10          -- exact days only
        GROUP BY ALL""")


def read_batch(con, species_keys, native_ranges=None, records_table=None):
    """One typed row per record for these species, columns as parse.parse_records.

    native_ranges: {species_key: native country codes} (native_range.py)
    records_table: only the GBIF keys listed in this table (Stage 9)
    """
    df = con.execute(f"SELECT {SELECT_COLUMNS}, d.dataset_date_records, d.dataset_date_share "
                     f"FROM occ LEFT JOIN dataset_dates d USING (datasetkey, eventdate) "
                     f"WHERE CAST(specieskey AS BIGINT) IN (SELECT unnest($keys)) "
                     f"{record_filter(records_table)} "
                     f"ORDER BY expected_species_key, gbif_record_key",
                     {"keys": species_keys}).df()
    df["introduced_here"] = native_range.outside_native_range(
        df["expected_species_key"], df["country_code"], native_ranges or {})
    dates = {text: parse.parse_event_date(text) for text in df["event_date_raw"].dropna().unique()}
    parsed = df["event_date_raw"].map(lambda t: dates.get(t, (None, None)))
    df["event_date"] = pd.to_datetime(parsed.str[0])
    df["date_precision"] = parsed.str[1]
    df["sex"] = None
    df["life_stage"] = None
    df["gbif_issues"] = df["gbif_issues"].map(lambda v: list(v) if v is not None else [])
    for column in ["gbif_record_key", "expected_species_key", "record_species_key"]:
        df[column] = df[column].astype("Int64")
    for column in ["latitude", "longitude", "individual_count", "coordinate_uncertainty_m"]:
        df[column] = df[column].astype(float)
    df["habitat"] = None
    df["on_land"] = pd.array([None] * len(df), dtype="boolean")
    df["km_to_coast"] = float("nan")
    df["country_at_point"] = None
    df["km_to_stated_country"] = float("nan")
    df["coordinate_fix"] = None
    for column in ["habitat", "country_at_point", "coordinate_fix", "searched_name"]:
        df[column] = df[column].astype(object)
    return df
