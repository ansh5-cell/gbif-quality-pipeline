"""Stage 8: summary numbers and a Markdown report for a checked bulk download.

Everything is computed with DuckDB straight from the Parquet files that
bulk_validate.py wrote, so the 4.78 million rows never sit in pandas at once.
"""

import json
from pathlib import Path

from gbif_quality import bulk_store, bulk_validate, rules
from gbif_quality.gbif_client import BASE_URL, get_json
from gbif_quality.report import markdown_table, percent

REPORTS_DIR = Path("reports")
TITLES_PATH = Path("data/reference/dataset_titles.json")


def dataset_titles(keys, cache_path=TITLES_PATH):
    """{dataset key: title}, from GBIF's dataset API (cached). A failed lookup
    falls back to the key, so a report never fails over a name."""
    cache_path = Path(cache_path)
    cache = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    for key in keys:
        if key not in cache:
            try:
                cache[key] = get_json(f"{BASE_URL}/dataset/{key}", {})["title"]
            except Exception as error:               # noqa: BLE001 - reported, not hidden
                print(f"  no title for dataset {key}: {error}")
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(cache, indent=1, sort_keys=True))
    return {key: cache.get(key, key) for key in keys}


def open_checked(download_key, folder=bulk_store.BULK_DIR):
    out = bulk_validate.checked_folder(download_key, folder)
    con = bulk_store.open_records(download_key, folder)
    con.execute(f"CREATE VIEW verdicts AS SELECT * FROM read_parquet('{out}/verdicts/*.parquet')")
    return con


def summary(con):
    total, passed, warned, rejected = con.execute("""
        SELECT count(*), count(*) FILTER (WHERE verdict = 'pass'),
               count(*) FILTER (WHERE verdict = 'warn'),
               count(*) FILTER (WHERE verdict = 'reject') FROM verdicts""").fetchone()
    return {"records": total, "passed": passed, "warned": warned, "rejected": rejected,
            "pass_rate": percent(passed, total), "usable_rate": percent(passed + warned, total)}


def rule_table(con):
    counts = dict(con.execute("SELECT rule, count(*) FROM (SELECT unnest(rules_failed) AS rule "
                              "FROM verdicts) GROUP BY 1").fetchall())
    return [(rule.rule_id, rule.severity, rules.CATEGORY_BY_RULE[rule.rule_id],
             counts.get(rule.rule_id, 0), rule.why) for rule in rules.RULES]


def group_table(con, column, limit):
    return con.execute(f"""
        SELECT coalesce({column}, '(none given)') AS name, count(*) AS records,
               round(100 * count(*) FILTER (WHERE v.verdict = 'pass') / count(*), 1),
               round(100 * count(*) FILTER (WHERE v.verdict <> 'reject') / count(*), 1)
        FROM verdicts v JOIN occ o ON CAST(o.gbifid AS BIGINT) = v.gbif_record_key
        GROUP BY 1 ORDER BY records DESC LIMIT {limit}""").fetchall()


def candidate_table(con, candidates, limit=15):
    """Records per (species, country) that GRIIS lists as introduced, unreviewed."""
    pairs = [(int(k), c) for k, codes in candidates.items() for c in codes]
    if not pairs:
        return []
    con.execute("CREATE OR REPLACE TEMP TABLE candidates (k BIGINT, c VARCHAR)")
    con.executemany("INSERT INTO candidates VALUES (?, ?)", pairs)
    return con.execute(f"""
        SELECT any_value(o.species), o.countrycode, count(*) AS n FROM occ o
        JOIN candidates ON CAST(o.specieskey AS BIGINT) = k AND o.countrycode = c
        GROUP BY CAST(o.specieskey AS BIGINT), o.countrycode ORDER BY n DESC LIMIT {limit}""").fetchall()


def build_report(download_key, info, run_summary, con, titles=None):
    s = summary(con)
    datasets = group_table(con, "o.datasetkey", 10)
    titles = titles if titles is not None else dataset_titles([n for n, *_ in datasets])
    lines = [
        f"# Bulk quality report: GBIF download `{download_key}`",
        "",
        f"Critically Endangered and Endangered animals, records since 2020. "
        f"Data: GBIF.org, https://doi.org/{info.get('doi')}",
        f"Checked {run_summary['checked_at']:%Y-%m-%d %H:%M} UTC against {len(rules.RULES)} rules "
        f"in {run_summary['batches']} batches ({run_summary['seconds']:,} s).",
        "",
        "## Summary",
        "",
        markdown_table(["", "records", "share"], [
            ["records checked", f"{s['records']:,}", "100%"],
            ["passed", f"{s['passed']:,}", f"{s['pass_rate']}%"],
            ["warned (kept, with warnings)", f"{s['warned']:,}", f"{percent(s['warned'], s['records'])}%"],
            ["rejected (quarantined)", f"{s['rejected']:,}", f"{percent(s['rejected'], s['records'])}%"],
        ]),
        "",
        f"**Usable rate: {s['usable_rate']}%.**",
        "",
        "## By rule",
        "",
        markdown_table(["rule", "severity", "category", "records", "share", "why"],
                       [[f"`{r}`", sev, cat, f"{n:,}", f"{percent(n, s['records'])}%", why]
                        for r, sev, cat, n, why in rule_table(con) if n]),
        "",
        "Rules that found nothing: " + ", ".join(f"`{r}`" for r, _, _, n, _ in rule_table(con) if not n) + ".",
        "",
        "## Native ranges to review",
        "",
        "The `introduced_population` rule only checks species with a reviewed native range "
        "(`config/native_ranges.yaml`). These are the biggest groups the Global Register of "
        "Introduced and Invasive Species lists as introduced. Some are real, some aren't "
        "(it also lists species moved *within* a country), so review before adding.",
        "",
        markdown_table(["species", "country", "records"],
                       [[sp, cc, f"{n:,}"] for sp, cc, n in
                        candidate_table(con, run_summary.get("review_candidates", {}))]),
        "",
        "## By animal class",
        "",
        markdown_table(["class", "records", "pass %", "usable %"],
                       [[n, f"{r:,}", p, u] for n, r, p, u in group_table(con, "o.class", 15)]),
        "",
        "## Biggest species",
        "",
        markdown_table(["species", "records", "pass %", "usable %"],
                       [[n, f"{r:,}", p, u] for n, r, p, u in group_table(con, "o.species", 15)]),
        "",
        "## Biggest datasets",
        "",
        markdown_table(["dataset", "key", "records", "pass %", "usable %"],
                       [[titles[n], f"`{n[:8]}`", f"{r:,}", p, u] for n, r, p, u in datasets]),
        "",
    ]
    return "\n".join(lines)


def write_report(text, download_key, reports_dir=REPORTS_DIR):
    path = Path(reports_dir) / f"bulk_{download_key}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path
