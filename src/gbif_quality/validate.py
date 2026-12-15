"""Run Stage 3's checks on one run: parse, add map columns, apply the rules.

Lives in its own module so Stage 3's script (print the rule counts) and
Stage 4's script (split + report) do exactly the same thing.
"""

from gbif_quality import geo, parse, rules, warehouse
from gbif_quality.config import load_watchlist


def validate_run(con, run_id):
    """Returns (df, results, raw_json).

    df:       one typed row per record (parse.py + map columns), plus searched_name
    results:  one row per (record, broken rule) from rules.run_rules
    raw_json: the original record text for each row of df, same order
    """
    raw_rows = warehouse.load_run_records(con, run_id)
    df = parse.parse_records((key, species_key, record)
                             for _, key, species_key, record in raw_rows)
    df["searched_name"] = [name for name, _, _, _ in raw_rows]
    df = add_map_columns(df)

    results = rules.run_rules(df)
    results["searched_name"] = df.loc[results["row"], "searched_name"].to_numpy()
    warehouse.save_validation_results(con, run_id, results)

    raw_json = [record for _, _, _, record in raw_rows]
    return df, results, raw_json


def add_map_columns(df):
    """Look up land/sea, distance to coast and country for every record."""
    if len(df) == 0:
        return df
    habitat_by_name = {s["scientific_name"]: s["habitat"]
                       for s in load_watchlist()["species"]}
    habitat_by_species_key = {key: habitat_by_name.get(name) for name, key
                              in zip(df["searched_name"], df["expected_species_key"])}
    lookup = geo.GeoLookup(geo.load_countries(geo.download_country_borders()))
    return geo.add_geo_columns(df, lookup, habitat_by_species_key, rules.GEO_BUFFER_KM)


def verdicts(df, results):
    """One verdict per record: reject if it broke any reject rule, else warn, else pass."""
    rejected = set(results.loc[results["severity"] == rules.REJECT, "row"])
    warned = set(results.loc[results["severity"] == rules.WARN, "row"])
    return ["reject" if row in rejected else "warn" if row in warned else "pass"
            for row in range(len(df))]
