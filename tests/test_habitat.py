"""Tests for habitat.py: turning species-profile flags into one habitat."""

import pytest

from gbif_quality import habitat


@pytest.mark.parametrize("marine, freshwater, terrestrial, expected", [
    (True, False, False, "marine"),
    (False, False, True, "land"),
    (False, True, False, "freshwater"),
    (True, False, True, "both"),          # e.g. seals, sea turtles that nest on beaches
    (True, True, False, "both"),          # e.g. salmon, some sharks
    (False, True, True, "land"),          # land and freshwater behave the same on our map
    (False, False, False, "unknown"),     # every source said "no": contradictory
    (None, None, None, None),             # no source said anything
])
def test_habitat_from_flags(marine, freshwater, terrestrial, expected):
    assert habitat.habitat_from_flags(marine, freshwater, terrestrial) == expected


def test_any_yes_wins_over_a_no():
    profiles = [{"marine": False}, {"marine": True}, {"terrestrial": False}]
    assert habitat.flags_from_profiles(profiles) == {
        "marine": True, "freshwater": None, "terrestrial": False}


def test_profiles_first_then_class_then_unknown():
    assert habitat.habitat_for([{"terrestrial": True}], "Aves") == (
        "land", "gbif_species_profiles")
    assert habitat.habitat_for([], "Asteroidea") == ("marine", "class Asteroidea")
    assert habitat.habitat_for([{"extinct": False}], "Insecta") == ("unknown", "no source")


def test_cache_means_no_second_lookup(tmp_path, monkeypatch):
    calls = []

    def fake_fetch(key):
        calls.append(key)
        return [{"marine": True}]

    monkeypatch.setattr(habitat, "fetch_profiles", fake_fetch)
    cache = tmp_path / "habitat.json"
    first = habitat.lookup_habitats({1: "Elasmobranchii"}, cache, workers=1)
    second = habitat.lookup_habitats({1: "Elasmobranchii", 2: "Aves"}, cache, workers=1)
    assert first[1]["habitat"] == "marine"
    assert set(second) == {1, 2}
    assert calls == [1, 2]                # species 1 came from the cache the second time


def test_a_failed_lookup_is_unknown_and_retried_next_time(tmp_path, monkeypatch):
    answers = iter([None, [{"terrestrial": True}]])
    monkeypatch.setattr(habitat, "fetch_profiles", lambda key: next(answers))
    cache = tmp_path / "habitat.json"
    assert habitat.lookup_habitats({7: "Aves"}, cache, workers=1)[7] == {
        "habitat": "unknown", "source": "lookup failed"}
    assert habitat.lookup_habitats({7: "Aves"}, cache, workers=1)[7]["habitat"] == "land"
