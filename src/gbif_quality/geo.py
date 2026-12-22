"""Stage 3: answer map questions about each record's coordinates.

    Is the point on land or at sea?  How far from the coast?
    Which country is it in?  How far from the country the record claims?

Map data: Natural Earth "admin 0 countries" at 1:50 million scale, version
5.1.2. It's public domain (naturalearthdata.com). The file (3 MB) is NOT
committed to git: download_country_borders() fetches it once into
data/reference/ and checks its fingerprint (SHA-256), so everyone gets the
exact same borders.

A note on distances: we measure in degrees and multiply by 111 km. That's
exact north-south, but a degree of longitude shrinks away from the equator
(about 70 km at 50 degrees north). Our thresholds are 10 km or more, and our
species live mostly between 40 S and 55 N, so this is close enough and keeps
the code simple. It errs towards calling things far, so the buffers below
are generous on purpose.
"""

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import requests
import shapely
from shapely.geometry import shape

BORDERS_URL = ("https://raw.githubusercontent.com/nvkelso/natural-earth-vector/"
               "v5.1.2/geojson/ne_50m_admin_0_countries.geojson")
BORDERS_SHA256 = "3e458fc036ad0a66411f2c1e6cac49c5d7bfb81cb1123bc513b22511a2b7fdeb"
BORDERS_PATH = Path("data/reference/ne_50m_admin_0_countries.geojson")

KM_PER_DEGREE = 111.0

# A country's waters reach 200 nautical miles (370 km) out to sea. A sea
# record up to that far from its stated country can be perfectly fine.
COUNTRY_WATERS_KM = 370

# Natural Earth gives a few disputed areas no ISO code. GBIF files records
# there under the internationally recognised country.
DISPUTED_AREAS = {"Somaliland": "SO", "N. Cyprus": "CY"}

# GBIF gives overseas regions their own code; Natural Earth draws them as part
# of the home country. Found on real data: 59 records would go unchecked.
OVERSEAS_REGIONS = {"RE": "FR", "MQ": "FR", "GF": "FR", "GP": "FR", "YT": "FR",
                    "BQ": "NL"}


def download_country_borders(path=BORDERS_PATH):
    """Download the borders file once. Later calls reuse the saved copy."""
    path = Path(path)
    if not path.exists():
        print(f"Downloading country borders (3 MB, once) to {path}")
        response = requests.get(BORDERS_URL, timeout=60)
        response.raise_for_status()
        path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = path.with_name(path.name + ".tmp")
        temp_path.write_bytes(response.content)
        temp_path.replace(path)

    fingerprint = hashlib.sha256(path.read_bytes()).hexdigest()
    if fingerprint != BORDERS_SHA256:
        raise ValueError(f"{path} is not the expected file (SHA-256 {fingerprint}). "
                         "Delete it and run again to re-download.")
    return path


def load_countries(path=BORDERS_PATH):
    """Read the borders file into {two-letter country code: shape}."""
    with open(path) as file:
        features = json.load(file)["features"]

    parts_by_code = {}
    for feature in features:
        properties = feature["properties"]
        code = properties.get("ISO_A2_EH")
        if code in (None, "-99"):
            code = DISPUTED_AREAS.get(properties.get("NAME"))
        if code is None:
            continue        # e.g. Siachen Glacier: no agreed country
        parts_by_code.setdefault(code, []).append(shape(feature["geometry"]))

    # Some codes have several pieces (Australia has outlying islands).
    return {code: shapely.union_all(parts) for code, parts in parts_by_code.items()}


class GeoLookup:
    """Built once per run from {country code: shape}; then answers questions fast.

    STRtree is shapely's spatial index: instead of testing every point
    against all 240 countries, it only tests the few countries nearby.
    """

    def __init__(self, countries):
        self.countries = countries
        self.codes = list(countries)
        self.country_tree = shapely.STRtree([countries[c] for c in self.codes])
        # The coastline = the outline of all land merged together, cut into
        # pieces so the index can find the nearest piece quickly.
        land = shapely.union_all(list(countries.values()))
        coast_pieces = shapely.get_parts(shapely.get_parts(land.boundary))
        self.coast_tree = shapely.STRtree(coast_pieces)

    def country_at(self, lats, lons):
        """Country code for each point, or None at sea."""
        points = shapely.points(lons, lats)          # x = longitude, y = latitude
        found = np.full(len(points), None, dtype=object)
        point_index, country_index = self.country_tree.query(points, predicate="within")
        for p, c in zip(point_index, country_index):
            found[p] = self.codes[c]
        return found

    def km_to_coast(self, lats, lons):
        points = shapely.points(lons, lats)
        (point_index, _), distances = self.coast_tree.query_nearest(
            points, return_distance=True)
        km = np.full(len(points), np.nan)
        # A point can tie between two pieces; keep the smallest distance.
        for p, d in zip(point_index, distances):
            if np.isnan(km[p]) or d < km[p]:
                km[p] = d
        return km * KM_PER_DEGREE

    def km_to_country(self, code, lat, lon):
        """Distance from a point to a country (0 if inside). NaN if we don't know the code."""
        country = self.countries.get(code)
        if country is None:
            country = self.countries.get(OVERSEAS_REGIONS.get(code))
        if country is None:
            return np.nan
        return country.distance(shapely.Point(lon, lat)) * KM_PER_DEGREE


# The typos we can undo, and how to undo each one.
COORDINATE_FIXES = {
    "swapped": lambda lat, lon: (lon, lat),
    "latitude sign lost": lambda lat, lon: (-lat, lon),
    "longitude sign lost": lambda lat, lon: (lat, -lon),
}


def tolerance_km(uncertainty_m, buffer_km):
    """How far "off" a point may be before we call it wrong.

    At least buffer_km (coastlines and borders on a 1:50m map are a bit
    rough), and never less than the record's own stated uncertainty:
    iNaturalist blurs threatened species by about 30 km on purpose.
    """
    if pd.isna(uncertainty_m):
        return buffer_km
    return max(buffer_km, uncertainty_m / 1000)


def add_geo_columns(df, lookup, habitat_by_species_key, buffer_km):
    """Fill in the map columns parse.py leaves empty. Returns a new DataFrame."""
    df = df.copy()
    df["habitat"] = df["expected_species_key"].map(habitat_by_species_key)

    located = df["latitude"].notna() & df["longitude"].notna()
    lats = df.loc[located, "latitude"].to_numpy()
    lons = df.loc[located, "longitude"].to_numpy()
    country = lookup.country_at(lats, lons)

    df.loc[located, "country_at_point"] = country
    df.loc[located, "on_land"] = pd.array([c is not None for c in country], dtype="boolean")
    df.loc[located, "km_to_coast"] = lookup.km_to_coast(lats, lons)

    # Most records sit in the country they name: settle those for the whole
    # table at once, and only loop over the rest (about 5% of the bulk data).
    stated_codes = df["country_code"]
    overseas = stated_codes.map(OVERSEAS_REGIONS).fillna(stated_codes)
    checkable = located & stated_codes.notna()
    in_stated = checkable & ((df["country_at_point"] == stated_codes)
                             | (df["country_at_point"] == overseas))
    df.loc[in_stated, "km_to_stated_country"] = 0.0

    for row in df.index[checkable & ~in_stated]:
        stated = df.at[row, "country_code"]
        lat, lon = df.at[row, "latitude"], df.at[row, "longitude"]
        distance = lookup.km_to_country(stated, lat, lon)
        df.at[row, "km_to_stated_country"] = distance

        # Far from the country it claims? See if undoing a typo puts it there.
        # At sea, "far" means beyond the country's waters. Otherwise a turtle
        # just off an equator coast "becomes" a typo: flipping a small
        # latitude's sign barely moves it, and lands it on the beach.
        allowed = tolerance_km(df.at[row, "coordinate_uncertainty_m"], buffer_km)
        suspicious_beyond = allowed
        if df.at[row, "country_at_point"] is None:
            suspicious_beyond = max(allowed, COUNTRY_WATERS_KM)
        if pd.isna(distance) or distance <= suspicious_beyond:
            continue
        # The fixed point must land properly in the country: within the
        # normal allowance, NOT within 370 km of it.
        for fix_name, fix in COORDINATE_FIXES.items():
            fixed_lat, fixed_lon = fix(lat, lon)
            if -90 <= fixed_lat <= 90 and \
                    lookup.km_to_country(stated, fixed_lat, fixed_lon) <= allowed:
                df.at[row, "coordinate_fix"] = fix_name
                break
    return df
