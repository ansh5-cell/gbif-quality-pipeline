"""Tests for native_range.py."""

from gbif_quality import native_range

GRIIS = "Global Register of Introduced and Invasive Species - Australia"


def entry(code, means, place=None, locality=None, source=GRIIS):
    return {"country": code, "establishmentMeans": means, "locationId": place,
            "locality": locality, "source": source}


def test_only_whole_country_griis_statements_count():
    distributions = [
        entry("AU", "INTRODUCED"),                                  # whole country
        entry("BE", "INTRODUCED", "ISO_3166:BE"),                   # bare ISO code
        entry("NZ", "INTRODUCED", "iso:NZ"),                        # lower-case form
        entry("JP", "INTRODUCED", "JAPAN"),                         # country name
        entry("PT", "INTRODUCED", "Madeira"),                       # an island: no
        entry("CL", "INTRODUCED", None, "Juan Fernandez"),          # a locality: no
        entry("FR", "INTRODUCED", "ISO_3166-2:FR", source="RINSE"),  # untrusted source
        entry("ES", "INTRODUCED"),
        entry("ES", "NATIVE", "DonanaBR", source="Donana checklist"),  # native anywhere wins
    ]
    assert native_range.introduced_countries(distributions, {"JP": {"JAPAN"}}) == ["AU", "BE", "JP", "NZ"]


def test_a_reviewed_native_range_removes_candidates():
    distributions = [entry("PT", "INTRODUCED"), entry("AU", "INTRODUCED")]
    assert native_range.introduced_countries(distributions, {}, {"PT"}) == ["AU"]


def test_shipped_native_ranges_load():
    ranges = native_range.load_native_ranges()
    assert {"ES", "PT"} <= ranges[2436940] and "AU" not in ranges[2436940]


def test_outside_native_range_only_for_reviewed_species():
    ranges = {1: {"ES", "PT"}}
    assert native_range.outside_native_range([1, 1, 1, 2], ["AU", "ES", None, "AU"], ranges) == [
        True, False, False, False]


def test_reviewed_species_are_not_candidates(tmp_path, monkeypatch):
    monkeypatch.setattr(native_range, "fetch_distributions", lambda key: [entry("AU", "INTRODUCED")])
    cache = tmp_path / "range.json"
    assert native_range.review_candidates([1, 2], {}, {1: {"ES"}}, cache) == {2: ["AU"]}


def test_failed_lookup_is_not_cached(tmp_path, monkeypatch):
    answers = iter([None, [entry("AU", "INTRODUCED")]])
    monkeypatch.setattr(native_range, "fetch_distributions", lambda key: next(answers))
    cache = tmp_path / "range.json"
    assert native_range.review_candidates([5], {}, {}, cache) == {5: []}
    assert native_range.review_candidates([5], {}, {}, cache) == {5: ["AU"]}
