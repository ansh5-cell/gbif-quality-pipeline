"""Stage 8: land / marine / freshwater / both for thousands of species.

Stages 1-7 had 10 species, each marked by hand in watchlist.yaml. The bulk
download has about 4,750, so the habitat comes from data instead:

1. GBIF's species profiles, which collect "isMarine", "isFreshwater" and
   "isTerrestrial" flags from checklists such as WoRMS and IUCN.
2. If those say nothing: a few animal classes that live only in the sea
   (sea stars, sea cucumbers, sea urchins, corals and anemones, squid and
   octopuses).
3. Otherwise "unknown". The map rules then skip the species instead of guessing.
"""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from gbif_quality.gbif_client import BASE_URL, get_json

CACHE_PATH = Path("data/reference/species_habitat.json")

# Classes with no land or freshwater species at all.
MARINE_ONLY_CLASSES = {"Asteroidea", "Holothuroidea", "Echinoidea", "Anthozoa",
                       "Cephalopoda", "Crinoidea", "Ophiuroidea"}


def habitat_from_flags(marine, freshwater, terrestrial):
    """Combine the three yes/no/unknown flags into one habitat."""
    water = freshwater or False
    if marine and (terrestrial or water):
        return "both"
    if marine:
        return "marine"
    if terrestrial:
        return "land"
    if water:
        return "freshwater"
    if marine is False and terrestrial is False and freshwater is False:
        return "unknown"
    return None                     # the profiles said nothing


def flags_from_profiles(profiles):
    """True if any source says yes; False only if a source said no and none said yes."""
    flags = {}
    for name in ("marine", "freshwater", "terrestrial"):
        values = [p[name] for p in profiles if name in p]
        flags[name] = True if any(values) else (False if values else None)
    return flags


def habitat_for(profiles, class_name):
    """(habitat, source) for one species."""
    flags = flags_from_profiles(profiles)
    habitat = habitat_from_flags(flags["marine"], flags["freshwater"], flags["terrestrial"])
    if habitat and habitat != "unknown":
        return habitat, "gbif_species_profiles"
    if class_name in MARINE_ONLY_CLASSES:
        return "marine", f"class {class_name}"
    return "unknown", "no source"


SAVE_EVERY = 200


def fetch_profiles(species_key):
    """GBIF's species profiles (with get_json's retries and time limit).

    Returns None if GBIF still fails after the retries: one slow species
    shouldn't stop the other 4,750.
    """
    try:
        return get_json(f"{BASE_URL}/species/{species_key}/speciesProfiles",
                        {"limit": 100})["results"]
    except Exception as error:                      # noqa: BLE001 - reported, not hidden
        print(f"  habitat lookup failed for species {species_key}: {error}")
        return None


def save_cache(cache, cache_path):
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = cache_path.with_suffix(".tmp")
    temporary.write_text(json.dumps(cache, indent=1, sort_keys=True))
    temporary.replace(cache_path)            # never leaves a half-written file


def lookup_habitats(species, cache_path=CACHE_PATH, workers=4):
    """species: {species_key: class_name}. Returns {species_key: {habitat, source}}.

    Results are cached and saved every 200 species, so an interrupted lookup
    picks up where it stopped, and later runs only look up new species.
    """
    cache_path = Path(cache_path)
    cache = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    missing = [key for key in species if str(key) not in cache]
    failed = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for done, (key, profiles) in enumerate(zip(missing, pool.map(fetch_profiles, missing)), 1):
            if profiles is None:
                failed[key] = {"habitat": "unknown", "source": "lookup failed"}
                continue                     # not cached, so the next run tries again
            habitat, source = habitat_for(profiles, species[key])
            cache[str(key)] = {"habitat": habitat, "source": source}
            if done % SAVE_EVERY == 0:
                save_cache(cache, cache_path)
    save_cache(cache, cache_path)
    return {key: cache.get(str(key)) or failed[key] for key in species}
