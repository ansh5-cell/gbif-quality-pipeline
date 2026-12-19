"""Load the watchlist config file."""

import yaml


def load_watchlist(path="config/watchlist.yaml"):
    """Read the YAML watchlist and return it as a Python dictionary."""
    with open(path) as file:
        config = yaml.safe_load(file)

    # Fail early with a clear message instead of a confusing error later.
    if "species" not in config or len(config["species"]) == 0:
        raise ValueError("watchlist.yaml must list at least one species")

    return config
