"""Tests for gbif_client.py.

These tests never touch the real internet. We replace get_json (or
requests.get) with fake versions so the tests are fast and always give
the same answer, even if GBIF is down.
"""

import pytest
import requests

from gbif_quality import gbif_client


class FakeResponse:
    def __init__(self, status_code, body=None):
        self.status_code = status_code
        self.body = body

    def json(self):
        return self.body

    def raise_for_status(self):
        raise requests.exceptions.HTTPError(f"HTTP {self.status_code}")


@pytest.fixture(autouse=True)
def no_sleeping(monkeypatch):
    # Skip the real waiting so the tests run instantly.
    monkeypatch.setattr(gbif_client.time, "sleep", lambda seconds: None)


def test_synonym_resolves_to_accepted_key(monkeypatch):
    # Real GBIF answer for "Panthera uncia" (Dec 2026), shortened.
    fake_match = {"usageKey": 5787213, "acceptedUsageKey": 2435238,
                  "status": "SYNONYM", "matchType": "EXACT", "species": "Uncia uncia"}
    monkeypatch.setattr(gbif_client, "get_json", lambda url, params: fake_match)

    result = gbif_client.resolve_species_key("Panthera uncia")

    assert result["species_key"] == 2435238
    assert result["gbif_accepted_name"] == "Uncia uncia"


def test_accepted_name_keeps_its_own_key(monkeypatch):
    fake_match = {"usageKey": 111, "status": "ACCEPTED", "matchType": "EXACT"}
    monkeypatch.setattr(gbif_client, "get_json", lambda url, params: fake_match)

    assert gbif_client.resolve_species_key("Some name")["species_key"] == 111


def test_unknown_name_raises(monkeypatch):
    monkeypatch.setattr(gbif_client, "get_json", lambda url, params: {"matchType": "NONE"})

    with pytest.raises(ValueError):
        gbif_client.resolve_species_key("Not a real animal")


def test_paging_collects_every_page(monkeypatch):
    # Pretend GBIF has 650 records: pages of 300, 300 and 50.
    pages_requested = []

    def fake_get_json(url, params):
        pages_requested.append(params["offset"])
        remaining = 650 - params["offset"]
        size = min(300, remaining)
        return {"count": 650,
                "endOfRecords": params["offset"] + size >= 650,
                "results": [{"key": params["offset"] + i} for i in range(size)]}

    monkeypatch.setattr(gbif_client, "get_json", fake_get_json)

    records, total = gbif_client.fetch_occurrences(species_key=1, start_year=2020)

    assert total == 650
    assert len(records) == 650
    assert pages_requested == [0, 300, 600]


def test_max_records_stops_early(monkeypatch):
    def fake_get_json(url, params):
        return {"count": 5000, "endOfRecords": False,
                "results": [{"key": i} for i in range(300)]}

    monkeypatch.setattr(gbif_client, "get_json", fake_get_json)

    records, total = gbif_client.fetch_occurrences(1, 2020, max_records=400)

    assert len(records) == 400
    assert total == 5000


def test_get_json_retries_then_succeeds(monkeypatch):
    # First call: server busy (503). Second call: success.
    responses = [FakeResponse(503), FakeResponse(200, {"ok": True})]
    monkeypatch.setattr(gbif_client.requests, "get",
                        lambda url, params, timeout: responses.pop(0))

    assert gbif_client.get_json("https://example.org", {}) == {"ok": True}


def test_get_json_does_not_retry_bad_request(monkeypatch):
    calls = []

    def fake_get(url, params, timeout):
        calls.append(1)
        return FakeResponse(400)

    monkeypatch.setattr(gbif_client.requests, "get", fake_get)

    with pytest.raises(requests.exceptions.HTTPError):
        gbif_client.get_json("https://example.org", {})
    assert len(calls) == 1   # a 400 is our mistake, so retrying is pointless


def test_get_json_gives_up_after_max_retries(monkeypatch):
    monkeypatch.setattr(gbif_client.requests, "get",
                        lambda url, params, timeout: FakeResponse(503))

    with pytest.raises(RuntimeError):
        gbif_client.get_json("https://example.org", {})
