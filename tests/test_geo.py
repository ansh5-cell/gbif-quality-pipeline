"""Tests for geo.py and the map rules, on a tiny made-up map (no download):

      latitude
        10 +---------+---------+
           |   AA    |   BB    |
         0 +---------+---------+
           0        10        20   longitude

Everything outside the two squares is sea. 1 degree is about 111 km.
"""

import json

import pandas as pd
import pytest
from shapely.geometry import box

from gbif_quality import geo, parse, rules

FAKE_MAP = geo.GeoLookup({"AA": box(0, 0, 10, 10), "BB": box(10, 0, 20, 10)})
SPECIES_KEY = 1


def records_on_map(habitat, *records):
    """Parse fake records, add map columns, return (table, {row: broken rule ids})."""
    rows = [(i + 1, SPECIES_KEY, json.dumps(r)) for i, r in enumerate(records)]
    df = parse.parse_records(rows)
    df = geo.add_geo_columns(df, FAKE_MAP, {SPECIES_KEY: habitat}, rules.GEO_BUFFER_KM)
    results = rules.run_rules(df, rules.MAP_RULES)
    broken = {i: set() for i in range(len(records))}
    for row, rule_id in zip(results["row"], results["rule_id"]):
        broken[row].add(rule_id)
    return df, broken


def at(lat, lon, country=None, uncertainty_m=None):
    record = {"decimalLatitude": lat, "decimalLongitude": lon}
    if country:
        record["countryCode"] = country
    if uncertainty_m:
        record["coordinateUncertaintyInMeters"] = uncertainty_m
    return record


# ---------------------------------------------------------- the lookup ----

def test_country_and_land_lookup():
    df, _ = records_on_map("land", at(5, 5), at(5, 15), at(-5, 5))
    assert list(df["country_at_point"]) == ["AA", "BB", None]
    assert list(df["on_land"]) == [True, True, False]


def test_distance_to_coast_ignores_inland_borders():
    # (5, 9.9) is next to the AA/BB border but 5 degrees from the sea.
    df, _ = records_on_map("land", at(5, 9.9), at(-1, 5))
    assert df.loc[0, "km_to_coast"] == pytest.approx(5 * 111)
    assert df.loc[1, "km_to_coast"] == pytest.approx(111)


def test_missing_coordinates_get_no_map_values():
    df, broken = records_on_map("land", {"decimalLatitude": None})
    assert pd.isna(df.loc[0, "on_land"]) and pd.isna(df.loc[0, "km_to_coast"])
    assert broken[0] == set()


def test_tolerance_is_the_bigger_of_buffer_and_uncertainty():
    assert geo.tolerance_km(None, 10) == 10
    assert geo.tolerance_km(2_000, 10) == 10
    assert geo.tolerance_km(30_000, 10) == 30


# ----------------------------------------------------- habitat rules ----

def test_land_species_just_off_the_coast_is_fine():
    _, broken = records_on_map("land", at(-0.05, 5))              # ~6 km out
    assert broken[0] == set()


def test_land_species_at_sea_warns_then_rejects():
    _, broken = records_on_map("land", at(-0.5, 5),               # ~55 km out
                               at(-3, 5))                         # ~333 km out
    assert broken[0] == {"land_species_at_sea"}
    assert broken[1] == {"land_species_far_at_sea"}


def test_blurred_location_gets_more_room():
    # 55 km out, but the record says it's only known to within 60 km.
    _, broken = records_on_map("land", at(-0.5, 5, uncertainty_m=60_000))
    assert broken[0] == set()


def test_freshwater_species_counts_as_land():
    _, broken = records_on_map("freshwater", at(-3, 5))
    assert broken[0] == {"land_species_far_at_sea"}


def test_marine_species_on_the_beach_is_fine_but_not_far_inland():
    _, broken = records_on_map("marine", at(0.05, 5), at(5, 5), at(-3, 5))
    assert broken[0] == set()                                     # beach
    assert broken[1] == {"marine_species_far_inland"}             # 555 km inland
    assert broken[2] == set()                                     # at sea: home


def test_both_habitat_is_never_flagged():
    _, broken = records_on_map("both", at(5, 5), at(-3, 5))
    assert broken == {0: set(), 1: set()}


# ---------------------------------------------------- country + typos ----

def test_point_in_the_wrong_country_warns():
    _, broken = records_on_map("land", at(5, 15, country="AA"))
    assert broken[0] == {"country_coordinate_mismatch"}


def test_point_just_over_the_border_is_fine():
    _, broken = records_on_map("land", at(5, 10.05, country="AA"))   # ~6 km into BB
    assert broken[0] == set()


def test_country_is_not_judged_at_sea():
    # At sea, "AA" probably means AA's waters, which the map doesn't have.
    _, broken = records_on_map("marine", at(-1, 5, country="AA"))
    assert broken[0] == set()


def test_unknown_country_code_is_not_judged():
    _, broken = records_on_map("land", at(5, 5, country="ZZ"))
    assert broken[0] == set()


@pytest.mark.parametrize("lat, lon, fix", [
    (15, 5, "swapped"),                # meant (5, 15): in AA, says BB
    (-5, 15, "latitude sign lost"),    # 555 km out to sea
    (5, -15, "longitude sign lost"),   # 1,665 km out to sea
])
def test_coordinate_typos_are_recognised(lat, lon, fix):
    df, broken = records_on_map("both", at(lat, lon, country="BB"))
    assert df.loc[0, "coordinate_fix"] == fix
    assert "coordinates_swapped_or_negated" in broken[0]


def test_sea_record_within_country_waters_is_not_called_a_typo():
    # Real-world case: near the equator, flipping the latitude sign barely
    # moves a point. 111 km off AA's coast is just AA's waters.
    df, broken = records_on_map("marine", at(-1, 5, country="AA"))
    assert pd.isna(df.loc[0, "coordinate_fix"])


def test_no_typo_claimed_when_no_fix_helps():
    df, broken = records_on_map("both", at(-30, -30, country="BB"))
    assert pd.isna(df.loc[0, "coordinate_fix"])
    assert broken[0] == set()


def test_a_fix_must_land_in_the_country_not_just_near_it():
    # Real case: Maldives turtles south of the equator. 400 km off "AA" at
    # sea; flipping the sign only gets within ~150 km of AA. Not a typo.
    df, _ = records_on_map("marine", at(-4.6, -4, country="AA"))
    assert df.loc[0, "km_to_stated_country"] > geo.COUNTRY_WATERS_KM
    assert pd.isna(df.loc[0, "coordinate_fix"])


def test_overseas_region_is_checked_against_its_home_country():
    lookup = geo.GeoLookup({"FR": box(0, 0, 10, 10)})
    assert lookup.km_to_country("RE", 5, 5) == 0            # Reunion is filed under FR
    assert lookup.km_to_country("ZZ", 5, 5) != lookup.km_to_country("ZZ", 5, 5)  # NaN
