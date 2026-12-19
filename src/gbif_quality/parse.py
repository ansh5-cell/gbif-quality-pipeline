"""Stage 3, step 1: turn raw GBIF JSON records into a table with proper types.

The raw records are messy (Stage 1): numbers can be missing, eventDate comes
in many formats. Parsing NEVER throws a record away. A value it can't read
becomes empty (NaN / NaT / None), and the rules in rules.py decide what that
means. Keeping "read the data" and "judge the data" apart makes both simpler.
"""

import json
import re
from datetime import date

import pandas as pd

# eventDate pieces we accept: "2021", "2021-05", "2021-05-03", optionally
# followed by a time ("T14:08", "T14:08:00Z", "T14:08:00.954+02:00").
DATE_PATTERN = re.compile(r"^(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?(?:T.*)?$")


def parse_one_date(text):
    """Parse the start of one ISO date. Returns (date, precision) or (None, None).

    precision is "day", "month" or "year": how exact the date really is.
    "2021" becomes (2021-01-01, "year"), so we know not to trust the Jan 1.
    """
    match = DATE_PATTERN.match(text.strip())
    if not match:
        return None, None
    year, month, day = match.groups()
    try:
        if day:
            return date(int(year), int(month), int(day)), "day"
        if month:
            return date(int(year), int(month), 1), "month"
        return date(int(year), 1, 1), "year"
    except ValueError:
        # Looks like a date but isn't one, e.g. "2021-02-30".
        return None, None


def parse_event_date(value):
    """Parse a GBIF eventDate, including ranges like "2021-06-01/2021-08-11".

    For a range we keep the START date, and set the precision from how long
    the range is: a 2-month range is only as exact as "year" for our purposes.
    """
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None, None
    text = str(value)

    if "/" not in text:
        return parse_one_date(text)

    start_text, end_text = text.split("/", 1)
    start, start_precision = parse_one_date(start_text)
    # The end can be shortened: "2021-08-09/11" means "until the 11th".
    if len(end_text) < len(start_text.split("T")[0]):
        end_text = start_text[: len(start_text.split("T")[0]) - len(end_text)] + end_text
    end, _ = parse_one_date(end_text)
    if start is None or end is None or end < start:
        return None, None

    span_days = (end - start).days
    if span_days <= 1:
        precision = "day"
    elif span_days <= 31:
        precision = "month"
    else:
        precision = "year"
    # A range can't be MORE exact than its start date.
    order = ["day", "month", "year"]
    precision = max(precision, start_precision, key=order.index)
    return start, precision


def to_number(value):
    """Turn a value into a float, or NaN if it isn't a number.

    Always a float, even for 30000: otherwise a column of whole numbers
    would come out as int and break the column types rules.py expects.
    """
    return float(pd.to_numeric(pd.Series([value]), errors="coerce").iloc[0])


def parse_records(rows):
    """Build the typed table the rules check.

    rows: an iterable of (gbif_record_key, species_key, record_json_text),
    straight from the raw_occurrences table. species_key is the species we
    SEARCHED for, so we can check GBIF sent us the right animal.
    """
    parsed = []
    for gbif_record_key, species_key, record_text in rows:
        record = json.loads(record_text)
        event_date, date_precision = parse_event_date(record.get("eventDate"))
        parsed.append({
            "gbif_record_key": gbif_record_key,
            "expected_species_key": species_key,
            "record_species_key": record.get("speciesKey"),
            "species": record.get("species"),
            "latitude_raw": record.get("decimalLatitude"),
            "longitude_raw": record.get("decimalLongitude"),
            "latitude": to_number(record.get("decimalLatitude")),
            "longitude": to_number(record.get("decimalLongitude")),
            "event_date_raw": record.get("eventDate"),
            "event_date": event_date,
            "date_precision": date_precision,
            "individual_count_raw": record.get("individualCount"),
            "individual_count": to_number(record.get("individualCount")),
            "coordinate_uncertainty_m": to_number(record.get("coordinateUncertaintyInMeters")),
            "occurrence_status": record.get("occurrenceStatus"),
            "basis_of_record": record.get("basisOfRecord"),
            "recorded_by": record.get("recordedBy"),
            "sex": record.get("sex"),
            "life_stage": record.get("lifeStage"),
            "country_code": record.get("countryCode"),
            "gbif_issues": record.get("issues") or [],
            # Map columns: left empty here, filled by geo.add_geo_columns.
            "habitat": None,
            "on_land": None,
            "km_to_coast": float("nan"),
            "country_at_point": None,
            "km_to_stated_country": float("nan"),
            "coordinate_fix": None,
        })

    df = pd.DataFrame(parsed)
    if len(df) == 0:
        return df
    df["event_date"] = pd.to_datetime(df["event_date"])
    df["expected_species_key"] = df["expected_species_key"].astype("Int64")
    df["record_species_key"] = pd.array(df["record_species_key"], dtype="Int64")
    df["gbif_record_key"] = pd.array(df["gbif_record_key"], dtype="Int64")
    df["on_land"] = df["on_land"].astype("boolean")
    for column in ["habitat", "country_at_point", "coordinate_fix"]:
        df[column] = df[column].astype(object)
    return df
