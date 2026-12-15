"""Stage 4, step 2: per-run quality numbers and a Markdown report.

The numbers go into DuckDB (for the Stage 6 dashboard); the same numbers
are written as reports/run_<run_id>.md for a human to read.

    pass rate    = passed / pulled              (no rule broken at all)
    usable rate  = (passed + warned) / pulled   (what ends up in clean_sightings)
"""

from pathlib import Path

import pandas as pd

from gbif_quality import rules, validate

REPORTS_DIR = Path("reports")


def percent(part, whole):
    return round(100 * part / whole, 2) if whole else 0.0


def run_quality(run_id, df, results, checked_at):
    verdict = pd.Series(validate.verdicts(df, results))
    passed = int((verdict == "pass").sum())
    warned = int((verdict == "warn").sum())
    rejected = int((verdict == "reject").sum())
    not_detected = int((results["rule_id"] == "not_detected").sum())
    return pd.DataFrame([{
        "run_id": run_id, "checked_at": checked_at, "rows_pulled": len(df),
        "passed": passed, "warned": warned, "rejected": rejected,
        "not_detected": not_detected,
        "pass_rate": percent(passed, len(df)),
        "usable_rate": percent(passed + warned, len(df)),
    }])


def rule_counts(run_id, results):
    """Records per rule, for EVERY rule (0 included, so the dashboard sees it)."""
    counts = results["rule_id"].value_counts()
    return pd.DataFrame([{
        "run_id": run_id, "rule_id": rule.rule_id,
        "category": rules.CATEGORY_BY_RULE[rule.rule_id],
        "severity": rule.severity, "records": int(counts.get(rule.rule_id, 0)),
    } for rule in rules.RULES])


def species_quality(run_id, df, results):
    table = (df.assign(verdict=validate.verdicts(df, results))
               .groupby(["searched_name", "verdict"]).size()
               .unstack(fill_value=0)
               .reindex(columns=["pass", "warn", "reject"], fill_value=0))
    pulled = table.sum(axis=1)
    return pd.DataFrame({
        "run_id": run_id, "searched_name": table.index,
        "rows_pulled": pulled.to_numpy(), "passed": table["pass"].to_numpy(),
        "warned": table["warn"].to_numpy(), "rejected": table["reject"].to_numpy(),
        "pass_rate": [percent(p, n) for p, n in zip(table["pass"], pulled)],
    }).sort_values("rows_pulled", ascending=False, ignore_index=True)


# ----------------------------------------------------------- markdown ----

def markdown_table(headers, rows):
    lines = ["| " + " | ".join(headers) + " |",
             "|" + "|".join("---" for _ in headers) + "|"]
    lines += ["| " + " | ".join(str(cell) for cell in row) + " |" for row in rows]
    return "\n".join(lines)


def comparison_text(quality, previous):
    if previous is None:
        return "No previous run: this is the first run with a quality check."
    change = quality["pass_rate"] - previous["pass_rate"]
    usable_change = quality["usable_rate"] - previous["usable_rate"]
    return markdown_table(
        ["", "previous run", "this run", "change"],
        [["run", f"`{previous['run_id']}`", f"`{quality['run_id']}`", ""],
         ["rows pulled", f"{previous['rows_pulled']:,}", f"{quality['rows_pulled']:,}",
          f"{quality['rows_pulled'] - previous['rows_pulled']:+,}"],
         ["pass rate", f"{previous['pass_rate']:.2f}%", f"{quality['pass_rate']:.2f}%",
          f"{change:+.2f} pts"],
         ["usable rate", f"{previous['usable_rate']:.2f}%", f"{quality['usable_rate']:.2f}%",
          f"{usable_change:+.2f} pts"],
         ["rejected", f"{previous['rejected']:,}", f"{quality['rejected']:,}",
          f"{quality['rejected'] - previous['rejected']:+,}"]])


def top_warning_text(rule_table):
    """Name the warning that drags the pass rate down most, so 38% isn't read as 'broken'."""
    warns = rule_table[(rule_table["severity"] == rules.WARN) & (rule_table["records"] > 0)]
    if len(warns) == 0:
        return "No warnings in this run."
    top = warns.sort_values("records", ascending=False).iloc[0]
    return (f"Most common warning: `{top['rule_id']}` on {top['records']:,} records "
            f"({rules.RULES_BY_ID[top['rule_id']].why}).")


def build_report(quality, rule_table, species_table, previous, drift=None, health=None):
    """The whole report as one Markdown string."""
    q = quality
    failing = rule_table[rule_table["records"] > 0].sort_values(
        ["severity", "records"], ascending=[True, False])
    quiet = rule_table.loc[rule_table["records"] == 0, "rule_id"]

    rule_rows = [[f"`{r.rule_id}`", r.severity, r.category, f"{r.records:,}",
                  f"{percent(r.records, q['rows_pulled']):.2f}%",
                  rules.RULES_BY_ID[r.rule_id].why] for r in failing.itertuples()]
    species_rows = [[s.searched_name, f"{s.rows_pulled:,}", f"{s.passed:,}",
                     f"{s.warned:,}", f"{s.rejected:,}", f"{s.pass_rate:.1f}%"]
                    for s in species_table.itertuples()]

    return f"""# Quality report: run `{q['run_id']}`

Checked {q['checked_at']:%Y-%m-%d %H:%M} UTC against {len(rule_table)} rules.

## Summary

{markdown_table(["", "records", "share"], [
    ["rows pulled", f"{q['rows_pulled']:,}", "100%"],
    ["passed (no rule broken)", f"{q['passed']:,}", f"{q['pass_rate']:.2f}%"],
    ["warned (kept, with warnings)", f"{q['warned']:,}",
     f"{percent(q['warned'], q['rows_pulled']):.2f}%"],
    ["rejected (quarantined)", f"{q['rejected']:,}",
     f"{percent(q['rejected'], q['rows_pulled']):.2f}%"],
])}

- **Pass rate: {q['pass_rate']:.2f}%.** **Usable rate** (passed + warned, the rows in `clean_sightings`): **{q['usable_rate']:.2f}%**.
- {top_warning_text(rule_table)}
- {q['not_detected']:,} of the rejected records are "not detected" survey records (the animal was looked for and not found). They're kept in `quarantine_sightings` under rule `not_detected`.

## Compared with the previous run

{comparison_text(q, previous)}

## By rule

{markdown_table(["rule", "severity", "category", "records", "share", "why"], rule_rows)}

{len(quiet)} rules found nothing: {", ".join(f"`{r}`" for r in quiet)}.

A record can break several rules, so these counts add up to more than the number of flagged records.

## By species

{markdown_table(["species", "pulled", "passed", "warned", "rejected", "pass rate"], species_rows)}

## Schema drift

{drift_text(drift)}

## Freshness and volume

{health_text(health)}

## Where the data is

- `clean_sightings`: {q['passed'] + q['warned']:,} usable rows, with a `warnings` column
- `quarantine_sightings`: {q['warned'] + q['rejected']:,} flagged rows (severity `warn` or `reject`) with the original record
- `run_quality`, `run_rule_counts`, `run_species_quality`: the numbers above
"""


def drift_text(drift):
    if drift is None:
        return "_Not checked for this run._"
    important = drift[drift["severity"].isin(["alert", "warn"])]
    new_fields = drift[drift["change"] == "new_field"]
    lines = []
    if len(important) == 0:
        lines.append("**No drift** in the fields this pipeline uses: none dropped, renamed "
                     "or changed type, and no presence rate fell by 10 points or more.")
    else:
        lines.append(markdown_table(
            ["field", "change", "severity", "detail"],
            [[f"`{d.field}`", d.change, f"**{d.severity}**", d.detail]
             for d in important.itertuples()]))
    if len(new_fields) > 0:
        common = new_fields[new_fields["found"].str.rstrip("%").astype(float) >= 1]
        listed = ", ".join(f"`{f}` ({p})" for f, p in zip(common["field"], common["found"]))
        lines.append(f"\nInfo: {len(new_fields)} field name(s) not in the baseline."
                     + (f" On 1% of records or more: {listed}." if listed else
                        " All on under 1% of records (one-off publisher fields)."))
    else:
        lines.append("\nNo field names that weren't in the baseline.")
    return "\n".join(lines)


def health_text(health):
    if health is None:
        return "_Not checked for this run._"
    rows = []
    for h in health.itertuples():
        change = "" if pd.isna(h.volume_change_pct) else f" ({h.volume_change_pct:+.1f}%)"
        since = ("" if pd.isna(h.days_since_new_records)
                 else f"{h.days_since_new_records:g} / {int(h.expected_quiet_days)} days")
        rows.append([h.searched_name, f"{h.rows:,}", f"{h.volume_status}{change}",
                     f"{h.new_records:,}", since, h.freshness_status,
                     "" if pd.isna(h.newest_event_date) else h.newest_event_date])
    problems = health[health["volume_severity"].isin(["warn", "alert"])
                      | (health["freshness_severity"] == "warn")]
    summary = ("**No volume drops and no stale species.**" if len(problems) == 0 else
               f"**{len(problems)} species need a look:** "
               + ", ".join(problems["searched_name"]) + ".")
    return (summary + "\n\n" + markdown_table(
        ["species", "rows", "volume vs earlier runs", "new records",
         "quiet for / allowed", "freshness", "newest sighting"], rows)
        + "\n\n\"New\" = GBIF key not in any earlier run. \"Allowed\" = how long this "
          "species can go with nothing new before that would happen less than 1 time in 100 "
          "at its usual rate (at least 30 days).")


def write_report(text, run_id, reports_dir=REPORTS_DIR):
    path = Path(reports_dir) / f"run_{run_id}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path
