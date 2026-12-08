"""The provider catalogue, record for record, as it was before it left ``dodaios.ui``.

``catalogue_record.json`` holds every provider with every field in catalogue order,
the record classes' fields and frozen/slots/equality facts, the dictation cards and
their id translations, and the answer of every public lookup for every provider, every
dictation family and a set of oddly written ids. ``families_record.json`` holds the
dictation families the cards are derived from. A change here changes what a person
sees in Settings, so any difference is a failure, never a thing to refresh.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from tests.unit.providers import record


def _same(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False))


@pytest.fixture(scope="module")
def observed() -> dict[str, Any]:
    return _same(record.observe_catalogue())


@pytest.fixture(scope="module")
def recorded() -> dict[str, Any]:
    return record.load("catalogue_record.json")


@pytest.mark.parametrize(
    "key",
    [
        "literals",
        "fields",
        "types",
        "container_types",
        "shared_alt_credentials",
        "dictation",
        "all_secret_keys",
    ],
)
def test_the_catalogue_part_matches_the_record(
    key: str, observed: dict[str, Any], recorded: dict[str, Any]
) -> None:
    assert observed[key] == recorded[key]


def test_every_provider_matches_the_record_in_order(
    observed: dict[str, Any], recorded: dict[str, Any]
) -> None:
    assert [p["id"] for p in observed["providers"]] == [p["id"] for p in recorded["providers"]]
    for now, then in zip(observed["providers"], recorded["providers"], strict=True):
        assert now == then, now["id"]
    assert len(recorded["providers"]) == 44


def test_the_record_has_every_field_of_every_provider(recorded: dict[str, Any]) -> None:
    names = [name for name, _type, _default in recorded["fields"]["ProviderSpec"]]
    for provider in recorded["providers"]:
        assert list(provider) == names


def test_every_lookup_matches_the_record() -> None:
    assert _same(record.observe_lookups()) == record.load("lookups_record.json")


def test_the_dictation_families_match_the_record() -> None:
    assert _same(record.observe_families()) == record.load("families_record.json")


def test_unknown_and_oddly_written_ids_find_nothing() -> None:
    ps = record.catalogue()
    for odd in record.ODD_IDS:
        assert ps.get_spec(odd) is None, repr(odd)
        assert ps.dictation_family_id(odd) == "", repr(odd)


def test_dictation_ids_translate_both_ways() -> None:
    ps = record.catalogue()
    for family, spec_id in ps.DICTATION_SPEC_ID_BY_FAMILY.items():
        assert spec_id == ps.dictation_spec_id(family)
        assert ps.dictation_family_id(spec_id) == family
        assert ps.get_spec(spec_id) is not None
