"""Stage 5, part 1: schema drift. Has the SHAPE of GBIF's data changed?

GBIF records don't have one fixed shape: a run has about 210 different field
names, because every publisher sends a different set (Stage 1: 154 columns
for snow leopard, 146 for orangutan). Flagging every field that comes and
goes would raise alarms every run. So:

- We only ALERT about the fields our code actually reads (USED_FIELDS).
  For those, the expected schema file stores their JSON types and how often
  each one was present in a baseline run.
- A used field is compared by its PRESENCE RATE (share of records that have
  it), not "is it there or not", because optional fields like individualCount
  are missing on most records and that's normal.
- Brand-new field names are reported as INFO only, unless one looks like the
  replacement of a used field that went missing (a likely rename).

Checks, per run, against schemas/expected_schema.json:
    dropped        a used field is on 0 records now            -> alert
    presence_drop  present on PRESENCE_DROP_POINTS fewer % of records -> warn
    type_change    a used field arrives with a JSON type it never had -> alert
    renamed        a used field dropped, and a similar NEW field took its place -> alert
    new_field      a field name never seen in the baseline     -> info
"""

import difflib
import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

SCHEMA_PATH = Path("schemas/expected_schema.json")

# Every raw GBIF field parse.py, rules.py or clean_sightings read.
USED_FIELDS = [
    "key", "speciesKey", "species", "decimalLatitude", "decimalLongitude",
    "coordinateUncertaintyInMeters", "eventDate", "individualCount",
    "occurrenceStatus", "basisOfRecord", "recordedBy", "countryCode",
    "issues", "sex", "lifeStage",
]

PRESENCE_DROP_POINTS = 10     # e.g. 98% -> 87% of records: worth a look
RENAME_NAME_SIMILARITY = 0.6  # how alike two names must be (0..1, difflib)
RENAME_MIN_SHARE = 0.5        # new field must cover >= half of what was lost

# DuckDB's json_type() names, grouped into plain JSON types. Whole numbers
# and decimals are both "number": 1 vs 1.0 isn't drift.
JSON_TYPE_SQL = """
    CASE json_type(record->'{field}')
        WHEN 'VARCHAR' THEN 'string'
        WHEN 'DOUBLE' THEN 'number' WHEN 'UBIGINT' THEN 'number'
        WHEN 'BIGINT' THEN 'number'
        WHEN 'BOOLEAN' THEN 'boolean'
        WHEN 'ARRAY' THEN 'array'
        WHEN 'OBJECT' THEN 'object'
        ELSE NULL       -- missing or JSON null: that's "not present"
    END
"""


# ---------------------------------------------------- measuring a run ----

def profile_fields(con, run_id, fields=USED_FIELDS):
    """For each field: % of records that have it, and {json type: records}."""
    total = con.execute("SELECT count(*) FROM raw_occurrences WHERE run_id = ?",
                        [run_id]).fetchone()[0]
    profile = {}
    for field in fields:
        type_sql = JSON_TYPE_SQL.format(field=field)
        counts = dict(con.execute(
            f"""SELECT {type_sql} AS t, count(*) FROM raw_occurrences
                WHERE run_id = ? AND {type_sql} IS NOT NULL GROUP BY t""",
            [run_id]).fetchall())
        present = sum(counts.values())
        profile[field] = {
            "presence_pct": round(100 * present / total, 2) if total else 0.0,
            "types": counts,
        }
    return profile


def field_presence(con, run_id):
    """{every field name in the run: % of records that have it}."""
    total = con.execute("SELECT count(*) FROM raw_occurrences WHERE run_id = ?",
                        [run_id]).fetchone()[0]
    rows = con.execute(
        """SELECT k, count(*) FROM (SELECT unnest(json_keys(record)) AS k
                                    FROM raw_occurrences WHERE run_id = ?)
           GROUP BY k""", [run_id]).fetchall()
    return {name: round(100 * n / total, 2) for name, n in rows}


# ------------------------------------------------ the expected schema ----

def build_expected_schema(con, run_id):
    """Make the expected schema from a run we've checked and trust (the baseline)."""
    profile = profile_fields(con, run_id)
    return {
        "about": "Expected shape of GBIF records. Built from a baseline run by "
                 "scripts/update_expected_schema.py; review the diff before committing.",
        "baseline_run": run_id,
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "used_fields": {
            field: {"types": sorted(info["types"]), "presence_pct": info["presence_pct"]}
            for field, info in profile.items()
        },
        "known_fields": sorted(field_presence(con, run_id)),
    }


def save_schema(schema, path=SCHEMA_PATH):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(schema, indent=2) + "\n")


def load_schema(path=SCHEMA_PATH):
    return json.loads(Path(path).read_text())


# ------------------------------------------------------- comparing ----

def finding(field, change, severity, detail, expected=None, found=None):
    return {"field": field, "change": change, "severity": severity, "detail": detail,
            "expected": None if expected is None else str(expected),
            "found": None if found is None else str(found)}


def likely_rename(field, lost_points, new_fields):
    """The new field that most likely replaced `field`, or None.

    It must look like the old name AND be on enough records to explain the loss.
    """
    best, best_score = None, 0.0
    for name, presence in new_fields.items():
        score = difflib.SequenceMatcher(None, field.lower(), name.lower()).ratio()
        if score >= RENAME_NAME_SIMILARITY and presence >= RENAME_MIN_SHARE * lost_points \
                and score > best_score:
            best, best_score = name, score
    return best


def compare(schema, profile, presence_of_all_fields):
    """All drift findings for one run, as a DataFrame (empty if nothing changed)."""
    known = set(schema["known_fields"])
    new_fields = {name: pct for name, pct in presence_of_all_fields.items()
                  if name not in known}
    explained_new = set()
    findings = []

    for field, expected in schema["used_fields"].items():
        now = profile[field]
        lost = expected["presence_pct"] - now["presence_pct"]

        if expected["presence_pct"] > 0 and (now["presence_pct"] == 0
                                             or lost >= PRESENCE_DROP_POINTS):
            replacement = likely_rename(field, lost, new_fields)
            if replacement:
                explained_new.add(replacement)
                findings.append(finding(
                    field, "renamed", "alert",
                    f"{field} fell from {expected['presence_pct']}% to "
                    f"{now['presence_pct']}% and new field {replacement} appeared on "
                    f"{new_fields[replacement]}%: probably renamed",
                    expected=field, found=replacement))
            elif now["presence_pct"] == 0:
                findings.append(finding(
                    field, "dropped", "alert",
                    f"{field} is on no records (baseline {expected['presence_pct']}%)",
                    expected=f"{expected['presence_pct']}%", found="0%"))
            else:
                findings.append(finding(
                    field, "presence_drop", "warn",
                    f"{field} on {now['presence_pct']}% of records "
                    f"(baseline {expected['presence_pct']}%, -{lost:.1f} pts)",
                    expected=f"{expected['presence_pct']}%", found=f"{now['presence_pct']}%"))

        unexpected = {t: n for t, n in now["types"].items() if t not in expected["types"]}
        for json_type, records in unexpected.items():
            findings.append(finding(
                field, "type_change", "alert",
                f"{field} arrived as {json_type} on {records:,} records "
                f"(expected {'/'.join(expected['types'])})",
                expected="/".join(expected["types"]), found=json_type))

    for name in sorted(set(new_fields) - explained_new):
        findings.append(finding(name, "new_field", "info",
                                f"new field {name} on {new_fields[name]}% of records",
                                found=f"{new_fields[name]}%"))

    columns = ["field", "change", "severity", "detail", "expected", "found"]
    return pd.DataFrame(findings, columns=columns)


def check_run(con, run_id, schema):
    return compare(schema, profile_fields(con, run_id), field_presence(con, run_id))
