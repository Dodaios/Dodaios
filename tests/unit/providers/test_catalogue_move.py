"""The catalogue lives in ``dodaios.providers``; the old UI path gives the same objects.

Every public name must be the very same object through both paths, in a fresh
interpreter and in every import order, and nothing may exist twice: no copy of a table,
no wrapper, no second class. The new package must depend on core and nothing above it.
"""

from __future__ import annotations

import itertools
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.unit.providers import record

_REPO = Path(__file__).resolve().parents[3]

OLD = "dodaios.ui.web.provider_spec"
NEW = "dodaios.providers.catalog"
FAMILIES = "dodaios.providers.polish_families"
CLIENT = "dodaios.dictation.polish_client"

PUBLIC = [
    "DICTATION_FAMILY_BY_SPEC_ID",
    "DICTATION_SPEC_ID_BY_FAMILY",
    "PROVIDERS",
    "AltCredential",
    "AuthMode",
    "Billing",
    "ProviderSpec",
    "Tier",
    "all_secret_keys",
    "dictation_family_id",
    "dictation_spec_id",
    "get_spec",
    "provider_billing",
    "secret_slot_consumers",
]

_PROBE = """
import importlib, json, sys
for name in {order!r}:
    importlib.import_module(name)
old = sys.modules[{old!r}]
new = sys.modules[{new!r}]
client = sys.modules[{client!r}]
families = sys.modules[{families!r}]
print("PROBE " + json.dumps({{
    "same": [n for n in {public!r} if getattr(old, n) is getattr(new, n)],
    "families": client.POLISH_FAMILIES is families.POLISH_FAMILIES,
    "family_class": client.PolishFamily is families.PolishFamily,
    "rows": all(a is b for a, b in zip(client.POLISH_FAMILIES, families.POLISH_FAMILIES)),
    "catalog_uses_the_rows": new.POLISH_FAMILIES is families.POLISH_FAMILIES,
    "get_spec_module": new.get_spec.__module__,
    "provider_spec_module": old.ProviderSpec.__module__,
    "family_module": families.PolishFamily.__module__,
}}))
"""


def _run(code: str) -> object:
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(_REPO),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=dict(os.environ, PYTHONIOENCODING="utf-8"),
        timeout=300,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    line = next(x for x in proc.stdout.splitlines() if x.startswith("PROBE "))
    return json.loads(line[len("PROBE ") :])


@pytest.mark.parametrize(
    "order",
    [
        pytest.param(order, id=" > ".join(n.rsplit(".", 1)[1] for n in order))
        for order in itertools.permutations((OLD, NEW, CLIENT, FAMILIES))
    ],
)
def test_both_paths_give_the_same_objects_in_every_import_order(order: tuple[str, ...]) -> None:
    probe = _run(
        _PROBE.format(
            order=list(order), old=OLD, new=NEW, client=CLIENT, families=FAMILIES, public=PUBLIC
        )
    )
    assert isinstance(probe, dict)
    assert probe["same"] == PUBLIC
    assert probe["families"] is True
    assert probe["family_class"] is True
    assert probe["rows"] is True
    assert probe["catalog_uses_the_rows"] is True
    assert probe["get_spec_module"] == NEW
    assert probe["provider_spec_module"] == NEW
    assert probe["family_module"] == FAMILIES


def test_the_old_module_holds_no_state_of_its_own() -> None:
    import dodaios.providers.catalog as new
    import dodaios.ui.web.provider_spec as old

    own = {n for n in vars(old) if not n.startswith("__")}
    assert own == set(PUBLIC) | {"annotations"}
    assert set(old.__all__) == set(PUBLIC)
    for name in PUBLIC:
        assert getattr(old, name) is getattr(new, name), name
    for name in PUBLIC:
        owner = getattr(getattr(old, name), "__module__", None)
        assert owner in (None, NEW, "typing", "builtins"), (name, owner)


def test_a_change_through_one_path_is_seen_through_the_other(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import dodaios.providers.catalog as new
    import dodaios.ui.web.provider_spec as old

    monkeypatch.setitem(old.DICTATION_SPEC_ID_BY_FAMILY, "made-up", "made-up-polish")
    assert new.DICTATION_SPEC_ID_BY_FAMILY["made-up"] == "made-up-polish"
    monkeypatch.setitem(new.DICTATION_FAMILY_BY_SPEC_ID, "made-up-polish", "made-up")
    assert old.dictation_family_id("made-up-polish") == "made-up"
    first_two = new.PROVIDERS[:2]
    monkeypatch.setattr(new, "PROVIDERS", first_two)
    assert new.get_spec(first_two[0].id) is first_two[0]
    assert new.get_spec("claude-api") is None
    assert old.get_spec("claude-api") is None
    assert old.all_secret_keys() == {k for s in first_two for k in s.secret_keys}
    # the old name still holds the unpatched tuple: a patch must target the catalogue module
    # (upstream pins 44; this fork ships omniroute and kokoro-local on top)
    assert len(old.PROVIDERS) == 46


def test_the_catalogue_needs_core_and_nothing_above_it() -> None:
    show = (
        "print('PROBE ' + json.dumps(sorted({n.split('.')[1] for n in sys.modules"
        " if n.startswith('dodaios.') and n.count('.') >= 1})))"
    )
    plain = f"import sys, json; import {NEW}; {show}"
    after_a_call = (
        f"import sys, json; import {NEW} as m; m.secret_slot_consumers('openai_api_key'); {show}"
    )
    lower_layers = {"core", "providers", "platform", "i18n", "assets"}
    for probe in (plain, after_a_call):
        loaded = _run(probe)
        assert isinstance(loaded, list)
        assert set(loaded) <= lower_layers, loaded
        assert "providers" in loaded


def test_every_definition_exists_once() -> None:
    import dodaios.dictation.polish_client as client
    import dodaios.providers.catalog as new
    import dodaios.providers.polish_families as families
    import dodaios.ui.web.provider_spec as old

    for name in ("ProviderSpec", "AltCredential", "get_spec", "provider_billing"):
        assert getattr(new, name).__module__ == NEW, name
    assert families.PolishFamily.__module__ == FAMILIES
    owners = {
        name: getattr(value, "__module__", None)
        for module in (old, client)
        for name, value in vars(module).items()
        if name in ("ProviderSpec", "AltCredential", "PolishFamily", "get_spec")
    }
    assert set(owners.values()) <= {NEW, FAMILIES}, owners
    assert vars(client)["POLISH_FAMILIES"] is families.POLISH_FAMILIES
    assert vars(client)["PolishFamily"] is families.PolishFamily
    assert vars(old)["PROVIDERS"] is new.PROVIDERS


def test_the_records_were_taken_from_the_catalogue_module() -> None:
    assert record.catalogue().__name__ == NEW
