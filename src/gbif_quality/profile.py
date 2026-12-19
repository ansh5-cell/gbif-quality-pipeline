"""Simple helpers that describe how messy a DataFrame of GBIF records is."""

import pandas as pd

# The fields our quality rules will care about later.
KEY_FIELDS = [
    "key",
    "species",
    "scientificName",
    "decimalLatitude",
    "decimalLongitude",
    "coordinateUncertaintyInMeters",
    "eventDate",
    "year",
    "countryCode",
    "individualCount",
    "basisOfRecord",
    "occurrenceStatus",
    "recordedBy",
    "issues",
]


def records_to_dataframe(records):
    """Turn a list of GBIF JSON records into a DataFrame.

    Records don't all have the same fields. pandas fills in NaN where a
    record is missing a field, which is exactly what we want to measure.
    """
    return pd.DataFrame(records)


def profile_fields(df, fields=KEY_FIELDS):
    """For each field, report how often it's missing and what types appear."""
    rows = []
    total = len(df)

    for field in fields:
        if field not in df.columns:
            rows.append({"field": field, "missing_pct": 100.0,
                         "python_types": "(field never appears)", "example": None})
            continue

        column = df[field]
        missing = 0
        type_names = set()
        example = None

        for value in column:
            if is_missing(value):
                missing = missing + 1
            else:
                type_names.add(type(value).__name__)
                if example is None:
                    example = value

        rows.append({
            "field": field,
            "missing_pct": round(100 * missing / total, 1) if total else 0.0,
            "python_types": ", ".join(sorted(type_names)),
            "example": example,
        })

    return pd.DataFrame(rows)


def is_missing(value):
    """True for None, NaN, and empty strings/lists."""
    if value is None:
        return True
    if isinstance(value, (list, str)):
        return len(value) == 0
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


def classify_event_date(value):
    """Label the format of one eventDate string, e.g. "2021-05-03" -> "date"."""
    if is_missing(value):
        return "missing"
    text = str(value)
    if "/" in text:
        return "range (start/end)"
    if "T" in text:
        return "date + time"
    if len(text) == 10:
        return "date"
    if len(text) == 7:
        return "year-month only"
    if len(text) == 4:
        return "year only"
    return "other"


def count_event_date_formats(df):
    counts = {}
    for value in df.get("eventDate", []):
        label = classify_event_date(value)
        counts[label] = counts.get(label, 0) + 1
    return counts


def count_issue_flags(df):
    """Count how many records carry each GBIF issue flag."""
    counts = {}
    for issue_list in df.get("issues", []):
        if is_missing(issue_list):
            continue
        for issue in issue_list:
            counts[issue] = counts.get(issue, 0) + 1
    # Sort biggest first so the report is easy to read.
    return dict(sorted(counts.items(), key=lambda item: item[1], reverse=True))


def count_values(df, field):
    """Like value_counts(), but missing values get their own "(missing)" label."""
    counts = {}
    for value in df.get(field, []):
        label = "(missing)" if is_missing(value) else str(value)
        counts[label] = counts.get(label, 0) + 1
    return dict(sorted(counts.items(), key=lambda item: item[1], reverse=True))
