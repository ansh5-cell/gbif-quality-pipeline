"""Tests for bulk_download.py, with GBIF faked (tests never use the network)."""

import pytest

from gbif_quality import bulk_download

SETTINGS = {"start_year": 2020, "kingdom_key": 1, "iucn_categories": ["CR", "EN"],
            "format": "SIMPLE_PARQUET"}


def test_predicate_matches_the_config():
    predicate = bulk_download.build_predicate(SETTINGS)
    assert predicate["type"] == "and"
    assert {"type": "equals", "key": "TAXON_KEY", "value": "1"} in predicate["predicates"]
    assert {"type": "in", "key": "IUCN_RED_LIST_CATEGORY",
            "values": ["CR", "EN"]} in predicate["predicates"]
    assert {"type": "greaterThanOrEquals", "key": "YEAR",
            "value": "2020"} in predicate["predicates"]


def test_credentials_prefer_environment(monkeypatch):
    monkeypatch.setenv("GBIF_USER", "someone")
    monkeypatch.setenv("GBIF_PASSWORD", "from-env")
    assert bulk_download.credentials() == ("someone", "from-env")


def test_credentials_missing_password_explains_the_fix(monkeypatch):
    monkeypatch.delenv("GBIF_PASSWORD", raising=False)

    class NotFound:
        returncode, stdout = 44, ""

    monkeypatch.setattr(bulk_download.subprocess, "run", lambda *a, **k: NotFound())
    with pytest.raises(RuntimeError, match="security add-generic-password"):
        bulk_download.credentials("someone")


def test_wait_until_ready_stops_on_failure(monkeypatch):
    states = iter(["PREPARING", "RUNNING", "FAILED"])
    monkeypatch.setattr(bulk_download, "download_status",
                        lambda key: {"status": next(states)})
    with pytest.raises(RuntimeError, match="FAILED"):
        bulk_download.wait_until_ready("k", seconds_between_checks=0)


def test_wait_until_ready_returns_info(monkeypatch):
    states = iter(["RUNNING", "SUCCEEDED"])
    monkeypatch.setattr(bulk_download, "download_status",
                        lambda key: {"status": next(states), "key": key})
    assert bulk_download.wait_until_ready("k", seconds_between_checks=0)["key"] == "k"
