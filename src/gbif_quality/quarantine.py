"""Stage 4, step 1: split a validated run into clean and quarantined sightings.

    pass    -> clean_sightings only
    warn    -> clean_sightings (with its warnings listed) AND quarantine_sightings
               with severity "warn", so a reviewer sees everything that was flagged
    reject  -> quarantine_sightings only

Nothing is ever thrown away: every quarantine row keeps the original GBIF
record (raw JSON) and the rules it broke. "Not detected" survey records are
rejects with rule "not_detected", so they stay easy to find:
    SELECT * FROM quarantine_sightings WHERE list_contains(rules_failed, 'not_detected')
"""

import pandas as pd

from gbif_quality import rules, validate

CLEAN_COLUMNS = [
    "run_id", "gbif_record_key", "searched_name", "species_key", "species",
    "latitude", "longitude", "coordinate_uncertainty_m", "event_date",
    "date_precision", "country_code", "basis_of_record", "recorded_by",
    "individual_count", "verdict", "warnings",
]
QUARANTINE_COLUMNS = [
    "run_id", "gbif_record_key", "searched_name", "severity", "rules_failed",
    "reasons", "record", "quarantined_at",
]


def rules_failed_by_row(results, severity=None):
    """{row: sorted list of rule ids it broke} (optionally only one severity)."""
    if severity is not None:
        results = results[results["severity"] == severity]
    return {row: sorted(group) for row, group in results.groupby("row")["rule_id"]}


def split_run(run_id, df, results, raw_json, checked_at):
    """Return (clean, quarantine) DataFrames for one run."""
    verdict = pd.Series(validate.verdicts(df, results), index=df.index)
    all_failed = rules_failed_by_row(results)
    warnings = rules_failed_by_row(results, rules.WARN)

    keep = verdict.isin(["pass", "warn"])
    clean = pd.DataFrame({
        "run_id": run_id,
        "gbif_record_key": df["gbif_record_key"],
        "searched_name": df["searched_name"],
        "species_key": df["expected_species_key"],
        "species": df["species"],
        "latitude": df["latitude"],
        "longitude": df["longitude"],
        "coordinate_uncertainty_m": df["coordinate_uncertainty_m"],
        "event_date": df["event_date"],
        "date_precision": df["date_precision"],
        "country_code": df["country_code"],
        "basis_of_record": df["basis_of_record"],
        "recorded_by": df["recorded_by"],
        "individual_count": df["individual_count"],
        "verdict": verdict,
        "warnings": [warnings.get(row, []) for row in df.index],
    })[keep].reset_index(drop=True)

    flagged = verdict.isin(["warn", "reject"])
    flagged_rows = df.index[flagged]
    quarantine = pd.DataFrame({
        "run_id": run_id,
        "gbif_record_key": df.loc[flagged_rows, "gbif_record_key"].to_numpy(),
        "searched_name": df.loc[flagged_rows, "searched_name"].to_numpy(),
        "severity": verdict[flagged].to_numpy(),
        "rules_failed": [all_failed[row] for row in flagged_rows],
        "reasons": ["; ".join(rules.RULES_BY_ID[r].why for r in all_failed[row])
                    for row in flagged_rows],
        "record": [raw_json[row] for row in flagged_rows],
        "quarantined_at": checked_at,
    }, columns=QUARANTINE_COLUMNS)

    check_every_record_landed_once(df, verdict, clean, quarantine)
    return clean, quarantine


def check_every_record_landed_once(df, verdict, clean, quarantine):
    """The one promise this stage makes: no record lost, none double-counted.

    pulled = clean + rejected, and quarantine = warned + rejected.
    """
    rejected = int((verdict == "reject").sum())
    warned = int((verdict == "warn").sum())
    if len(clean) + rejected != len(df) or len(quarantine) != warned + rejected:
        raise AssertionError(
            f"split lost records: pulled {len(df)}, clean {len(clean)}, "
            f"quarantine {len(quarantine)}, warned {warned}, rejected {rejected}")
