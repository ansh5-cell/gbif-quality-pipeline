"""Stage 8: is a record inside its species' native range?

IUCN rates a species once, for the whole world. The European rabbit is
Endangered in Spain and Portugal, where it's native, and a pest in
Australia, where it was introduced. A sighting in Australia is a real
rabbit, but it says nothing about the endangered population.

Two sources, used for different jobs:

1. config/native_ranges.yaml: native countries, reviewed by a person. The
   `introduced_population` rule uses ONLY this.
2. GBIF's species distributions, from the Global Register of Introduced and
   Invasive Species (GRIIS). Too coarse to decide on its own: GRIIS lists a
   species for a whole country even when it was only moved within it (the
   Mauritius fody onto an islet off Mauritius, the one country it lives in),
   so these become review candidates in the report, not rule failures.
"""

import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

from gbif_quality.gbif_client import BASE_URL, get_json

CACHE_PATH = Path("data/reference/species_distributions.json")
RANGES_PATH = Path("config/native_ranges.yaml")
INTRODUCED = {"INTRODUCED", "NATURALISED", "INVASIVE", "MANAGED"}
TRUSTED_SOURCE = "Global Register of Introduced and Invasive Species"
BARE_ISO = re.compile(r"^(ISO_3166(-2)?|iso):[A-Z]{2}$", re.IGNORECASE)
SAVE_EVERY = 200
KEEP_FIELDS = ["country", "establishmentMeans", "locationId", "locality", "source"]


def is_whole_country(entry, country_names):
    """True if the entry is about the whole country, not an island or region.

    GRIIS writes the place several ways: a bare ISO code ("ISO_3166:BE"),
    the country's name ("JAPAN"), or nothing at all. Anything else, or any
    locality, names a part of the country ("Madeira", "Kerguelen Islands").
    """
    if (entry.get("locality") or "").strip():
        return False
    place = (entry.get("locationId") or "").strip()
    return not place or bool(BARE_ISO.match(place)) or place.upper() in country_names


def introduced_countries(distributions, country_names=None, native_override=()):
    """Candidate codes where GRIIS says the species is introduced, for review.

    Only GRIIS statements about a whole country count. (Other registries such
    as RINSE also log escaped or stray animals, e.g. a wild Egyptian vulture in
    France, where it breeds natively.) Any source calling the species native
    there, or a reviewed native range, removes the country.
    """
    country_names = country_names or {}
    introduced, native = set(), set(native_override)
    for d in distributions:
        code = d.get("country")
        if not code or len(code) != 2:
            continue
        means = (d.get("establishmentMeans") or "").upper()
        if means == "NATIVE":
            native.add(code)
        elif (means in INTRODUCED and TRUSTED_SOURCE in (d.get("source") or "")
              and is_whole_country(d, country_names.get(code, set()))):
            introduced.add(code)
    return sorted(introduced - native)


def load_native_ranges(path=RANGES_PATH):
    """{species_key: set of native country codes}, from the reviewed file."""
    path = Path(path)
    if not path.exists():
        return {}
    found = yaml.safe_load(path.read_text()) or {}
    return {int(key): set(value["native"]) for key, value in found.items()}


def outside_native_range(species_keys, country_codes, native_ranges):
    """True where the species has a reviewed range and the country is outside it."""
    return [key in native_ranges and isinstance(code, str) and code not in native_ranges[key]
            for key, code in zip(species_keys, country_codes)]


def country_names_from_borders(geojson_path):
    """{ISO code: upper-case names}, from the Natural Earth borders file."""
    names = {}
    for feature in json.loads(Path(geojson_path).read_text())["features"]:
        p = feature["properties"]
        code = p.get("ISO_A2_EH") or p.get("ISO_A2")
        names.setdefault(code, set()).update(
            str(p[k]).upper() for k in ["ADMIN", "NAME", "NAME_LONG", "NAME_EN", "BRK_NAME"] if p.get(k))
    return names


def fetch_distributions(species_key):
    """GBIF's distribution entries, slimmed to the fields we use (cached raw,
    so changing the rules above never needs a new lookup)."""
    try:
        results = get_json(f"{BASE_URL}/species/{species_key}/distributions", {"limit": 1000})["results"]
        return [{k: d.get(k) for k in KEEP_FIELDS} for d in results
                if d.get("establishmentMeans")]
    except Exception as error:                      # noqa: BLE001 - reported, not hidden
        print(f"  range lookup failed for species {species_key}: {error}")
        return None


def save_cache(cache, cache_path):
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = cache_path.with_suffix(".tmp")
    temporary.write_text(json.dumps(cache, indent=1, sort_keys=True))
    temporary.replace(cache_path)


def lookup_distributions(species_keys, cache_path=CACHE_PATH, workers=4):
    """{species_key: [distribution entries]}, cached like habitat.py."""
    cache_path = Path(cache_path)
    cache = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    missing = [key for key in species_keys if str(key) not in cache]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for done, (key, found) in enumerate(zip(missing, pool.map(fetch_distributions, missing)), 1):
            if found is not None:
                cache[str(key)] = found
            if done % SAVE_EVERY == 0:
                save_cache(cache, cache_path)
    save_cache(cache, cache_path)
    return {key: cache.get(str(key), []) for key in species_keys}


def review_candidates(species_keys, country_names=None, native_ranges=None, cache_path=CACHE_PATH):
    """{species_key: [countries GRIIS lists as introduced, not yet reviewed]}."""
    native_ranges = load_native_ranges() if native_ranges is None else native_ranges
    found = lookup_distributions(species_keys, cache_path)
    return {key: introduced_countries(found[key], country_names, native_ranges.get(int(key), ()))
            for key in species_keys if int(key) not in native_ranges}
