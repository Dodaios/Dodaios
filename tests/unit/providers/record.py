"""Observations of the provider catalogue, taken by plain function calls.

The tests in this folder compare what these functions return with the JSON files
beside them. The files were written from the code as it stood before the catalogue
left ``dodaios.ui``; nothing here calls a provider, a login probe or a credential
store, and no value is a secret (only slot names appear, never what is stored).
"""

from __future__ import annotations

import contextlib
import dataclasses
import importlib
import json
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, get_args
from unittest import mock

HERE = Path(__file__).resolve().parent


def catalogue() -> Any:
    """The module that defines the catalogue (private names are read from here)."""
    return importlib.import_module("dodaios.ui.web.provider_spec")


def load(name: str) -> Any:
    return json.loads((HERE / name).read_text(encoding="utf-8"))


def jsonable(value: Any) -> Any:
    """Plain JSON data: tuples and sets become lists (sets sorted)."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: jsonable(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, (tuple, list)):
        return [jsonable(v) for v in value]
    if isinstance(value, (set, frozenset)):
        return sorted(jsonable(v) for v in value)
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    return value


def fields_of(cls: type) -> list[list[Any]]:
    """Field name, annotation text and default for each field, in order."""
    out: list[list[Any]] = []
    for f in dataclasses.fields(cls):
        default = "<no default>" if f.default is dataclasses.MISSING else repr(f.default)
        out.append([f.name, str(f.type), default])
    return out


def type_facts(cls: type, sample: Any, other: Any) -> dict[str, Any]:
    """Frozen, slotted, equality and hash of a record class."""
    params = vars(cls)["__dataclass_params__"]
    name = dataclasses.fields(sample)[0].name
    try:
        setattr(sample, name, getattr(sample, name))
        frozen_error = None
    except Exception as exc:  # noqa: BLE001 - the kind of error is what is recorded
        frozen_error = type(exc).__name__
    copy = dataclasses.replace(sample)
    return {
        "frozen": params.frozen,
        "eq": params.eq,
        "slots": hasattr(cls, "__slots__") and not hasattr(sample, "__dict__"),
        "assignment_error": frozen_error,
        "copy_equal": copy == sample,
        "copy_same_hash": hash(copy) == hash(sample),
        "other_not_equal": other != sample,
    }


def observe_catalogue() -> dict[str, Any]:
    ps = catalogue()
    specs = list(ps.PROVIDERS)
    card_text = ps._DICTATION_CARD_TEXT
    sample_spec, other_spec = specs[0], specs[1]
    sample_alt = ps._GEMINI_VERTEX
    sample_text = next(iter(card_text.values()))
    return {
        "literals": {
            "AuthMode": list(get_args(ps.AuthMode)),
            "Tier": list(get_args(ps.Tier)),
            "Billing": list(get_args(ps.Billing)),
        },
        "fields": {
            "ProviderSpec": fields_of(ps.ProviderSpec),
            "AltCredential": fields_of(ps.AltCredential),
            "_DictationCardText": fields_of(ps._DictationCardText),
        },
        "types": {
            "ProviderSpec": type_facts(ps.ProviderSpec, sample_spec, other_spec),
            "AltCredential": type_facts(ps.AltCredential, sample_alt, ps._VERTEX_PROJECT_PATH),
            "_DictationCardText": type_facts(
                ps._DictationCardText, sample_text, list(card_text.values())[1]
            ),
        },
        "container_types": {
            "PROVIDERS": type(ps.PROVIDERS).__name__,
            "DICTATION_SPEC_ID_BY_FAMILY": type(ps.DICTATION_SPEC_ID_BY_FAMILY).__name__,
            "DICTATION_FAMILY_BY_SPEC_ID": type(ps.DICTATION_FAMILY_BY_SPEC_ID).__name__,
            "_DICTATION_CARD_TEXT": type(card_text).__name__,
            "_DICTATION_PROVIDERS": type(ps._DICTATION_PROVIDERS).__name__,
        },
        "providers": [jsonable(spec) for spec in specs],
        "shared_alt_credentials": {
            "_GEMINI_VERTEX": jsonable(ps._GEMINI_VERTEX),
            "_VERTEX_PROJECT_PATH": jsonable(ps._VERTEX_PROJECT_PATH),
            "providers_using__GEMINI_VERTEX": [
                s.id for s in specs if s.alt_credential is ps._GEMINI_VERTEX
            ],
            "providers_using__VERTEX_PROJECT_PATH": [
                s.id for s in specs if s.alt_credential is ps._VERTEX_PROJECT_PATH
            ],
        },
        "dictation": {
            "suffix": ps._DICTATION_SPEC_SUFFIX,
            "spec_id_by_family": dict(ps.DICTATION_SPEC_ID_BY_FAMILY),
            "family_by_spec_id": dict(ps.DICTATION_FAMILY_BY_SPEC_ID),
            "card_text": {family: jsonable(text) for family, text in card_text.items()},
            "cards_are_the_ones_inside_PROVIDERS": [
                s.id for s in specs if any(s is d for d in ps._DICTATION_PROVIDERS)
            ],
        },
        "all_secret_keys": sorted(ps.all_secret_keys()),
    }


ODD_IDS = [
    "",
    " ",
    "Gemini",
    "GEMINI",
    " gemini",
    "gemini ",
    "gemini\n",
    "gemini-",
    "gem",
    "openai_live",
    "openai-live ",
    "groq",
    "groq-polish ",
    "-polish",
    "polish",
    "unknown",
    "claude",
    "claude_cli",
    "grok_build",
    "ollama-polish-polish",
    "\tgemini",
]


def observe_lookups() -> dict[str, Any]:
    """Every public function, for every id, family, slot and an odd spelling."""
    from dodaios.core.config import PROVIDER_SECRET_CANDIDATES

    ps = catalogue()
    ids = [s.id for s in ps.PROVIDERS]
    families = [f.id for f in importlib_polish_families()]
    slots = sorted(
        {slot for candidates in PROVIDER_SECRET_CANDIDATES.values() for slot, _env in candidates}
        | ps.all_secret_keys()
        | {"", "nope", " groq_api_key", "GROQ_API_KEY", "gemini_api_key "}
    )
    return {
        "get_spec": {
            pid: (ps.get_spec(pid).id if ps.get_spec(pid) is not None else None)
            for pid in [*ids, *ODD_IDS]
        },
        "get_spec_returns_the_listed_object": [
            pid for pid in ids if ps.get_spec(pid) is next(s for s in ps.PROVIDERS if s.id == pid)
        ],
        "dictation_spec_id": {fid: ps.dictation_spec_id(fid) for fid in [*families, *ODD_IDS]},
        "dictation_family_id": {
            sid: ps.dictation_family_id(sid) for sid in [*ids, *ODD_IDS, "cerebras-polish"]
        },
        "secret_slot_consumers": {slot: ps.secret_slot_consumers(slot) for slot in slots},
        "candidate_slot_families": {
            family: [slot for slot, _env in candidates]
            for family, candidates in PROVIDER_SECRET_CANDIDATES.items()
        },
    }


def importlib_polish_families() -> tuple[Any, ...]:
    return tuple(importlib.import_module("dodaios.dictation.polish_client").POLISH_FAMILIES)


@contextlib.contextmanager
def fake_endpoint(base_url: str | None, *, boom: bool = False) -> Iterator[None]:
    """Answer the config's endpoint lookup with a made-up address, or fail it."""

    def lookup(provider: str, **_kwargs: Any) -> Any:
        if boom:
            raise RuntimeError("config unreadable")
        return SimpleNamespace(base_url=base_url)

    with mock.patch("dodaios.core.config.resolve_provider_endpoint", lookup):
        yield


def observe_families() -> dict[str, Any]:
    """The dictation families row by row, including what they derive."""
    client = importlib.import_module("dodaios.dictation.polish_client")
    rows = []
    for family in client.POLISH_FAMILIES:
        row = jsonable(family)
        row["needs_key"] = family.needs_key
        if family.endpoint_provider is None:
            row["effective_base_url"] = family.effective_base_url
            row["runs_on_device"] = family.runs_on_device
        rows.append(row)
    on_device = [f.id for f in client.POLISH_FAMILIES if f.id == "ollama"]
    ollama = next(f for f in client.POLISH_FAMILIES if f.id == "ollama")
    with fake_endpoint("http://127.0.0.1:9999"):
        followed = [ollama.effective_base_url, ollama.runs_on_device]
    with fake_endpoint("http://example.invalid:80"):
        elsewhere = [ollama.effective_base_url, ollama.runs_on_device]
    with fake_endpoint(None, boom=True):
        broken = [ollama.effective_base_url, ollama.runs_on_device]
    return {
        "rows": rows,
        "ids": [f.id for f in client.POLISH_FAMILIES],
        "transports": list(client.POLISH_TRANSPORTS),
        "family_by_id": {
            fid: (client.family_by_id(fid).id if client.family_by_id(fid) else None)
            for fid in [f.id for f in client.POLISH_FAMILIES] + ODD_IDS
        },
        "keyless_local_ids": on_device,
        "ollama_follows_its_card": followed,
        "ollama_other_host": elsewhere,
        "ollama_unreadable_config": broken,
        "needs_key_by_card": {
            spec.id: spec.auth_mode for spec in catalogue().PROVIDERS if spec.tier == "dictation"
        },
    }
