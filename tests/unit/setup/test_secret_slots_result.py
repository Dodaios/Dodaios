"""The complete set of credential names, source by source, and how a failing source is skipped.

``tests/unit/setup/test_secret_slots_coverage.py`` checks that every saved name is
listed. This pins the other side: what the listing returns. The expected names
are in ``secret_slots_names.json`` (names only, never values).
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from dodaios.core import secret_slots as core_slots
from dodaios.setup import secret_slot_sources as secret_slots

_GOLDEN = json.loads((Path(__file__).parent / "secret_slots_names.json").read_text("utf-8"))


@pytest.fixture
def sources(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two computers and one paired server stand in for the per-install records."""
    from dodaios.computers import pairing, store

    monkeypatch.setattr(
        store.ComputerStore,
        "all",
        lambda self: [SimpleNamespace(id="c1"), SimpleNamespace(id="c2")],
    )
    fake = SimpleNamespace(servers=lambda: [SimpleNamespace(id="s1")])
    monkeypatch.setattr(pairing, "get_pairing", lambda: fake)


def test_known_names_are_unchanged() -> None:
    assert sorted(core_slots.KNOWN_SECRET_KEYS) == _GOLDEN["known"]


def test_source_table_is_unchanged() -> None:
    table = {m: s.shape for m, s in secret_slots.DYNAMIC_SLOT_SOURCES.items()}
    assert table == _GOLDEN["shapes"]
    listed = sorted(m for m, s in secret_slots.DYNAMIC_SLOT_SOURCES.items() if s.lister)
    assert listed == _GOLDEN["listed_modules"]


def test_each_source_lists_its_names(sources) -> None:
    found = {}
    for module, source in secret_slots.DYNAMIC_SLOT_SOURCES.items():
        if source.lister is not None:
            found[module] = sorted(set(source.lister()))
    assert found == _GOLDEN["by_source"]


def test_all_names_are_known_plus_dynamic(sources) -> None:
    everything = secret_slots.all_secret_keys()
    assert sorted(everything) == _GOLDEN["all"]
    assert everything == core_slots.KNOWN_SECRET_KEYS | secret_slots.dynamic_secret_keys()


@pytest.mark.parametrize("module", _GOLDEN["listed_modules"])
def test_a_failing_source_is_skipped_and_the_rest_count(
    module: str, sources, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def boom() -> list[str]:
        raise RuntimeError("source is broken")

    broken = core_slots.SlotSource("broken", boom)
    monkeypatch.setitem(secret_slots._SOURCES, module, broken)
    with caplog.at_level("INFO", logger=secret_slots.log.name):
        got = secret_slots.dynamic_secret_keys()
    expected = {
        key for other, keys in _GOLDEN["by_source"].items() if other != module for key in keys
    }
    assert got == frozenset(expected)
    assert any(
        module in rec.getMessage() and "RuntimeError" in rec.getMessage() for rec in caplog.records
    )


def test_a_source_that_lists_a_blank_name_drops_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        secret_slots, "_SOURCES", {"x": core_slots.SlotSource("x", lambda: ["a", ""])}
    )
    monkeypatch.setattr(secret_slots, "DYNAMIC_SLOT_SOURCES", secret_slots._SOURCES)
    assert secret_slots.dynamic_secret_keys() == frozenset({"a"})
