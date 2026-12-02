"""What the code below the UI layer decides from the provider catalogue.

Every function that reads the catalogue to choose between a subscription, a paid key
and a local model is called here for every provider and every login or key state, with
scripted logins, a scripted brain registry and made-up credentials. Nothing starts a
program, reaches a provider or reads a real store; the results are compared with
``callers_record.json``, which was written from the code before the catalogue moved.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import sys
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, get_args

import pytest

from tests.fakes.fake_background_billing import isolate_background_billing
from tests.unit.providers import record

#: Every name the catalogue module has had; blocking both makes any import of it fail.
CATALOGUE_MODULES = ("dodaios.ui.web.provider_spec", "dodaios.providers.catalog")

ODD = [*record.ODD_IDS, "codex-subscription-realtime", "claude", "openai-api"]


@contextlib.contextmanager
def catalogue_import_fails(mp: pytest.MonkeyPatch) -> Iterator[None]:
    for name in CATALOGUE_MODULES:
        mp.setitem(sys.modules, name, None)
    yield


def _all_ids() -> list[str]:
    return [spec.id for spec in record.catalogue().PROVIDERS]


def _brain_ids() -> list[str]:
    return [spec.id for spec in record.catalogue().PROVIDERS if spec.tier == "brain"]


def observe_billing_rule() -> dict[str, Any]:
    ps = record.catalogue()
    matrix: dict[str, str] = {}
    for auth_mode in get_args(ps.AuthMode):
        for keys in ((), ("a_key",), ("a_key", "b_key")):
            for tier in get_args(ps.Tier):
                spec = ps.ProviderSpec(
                    id="synthetic",
                    label="Synthetic",
                    tier=tier,
                    auth_mode=auth_mode,
                    secret_keys=keys,
                    dashboard_url=None,
                )
                matrix[f"{auth_mode}|{len(keys)} keys|{tier}"] = ps.provider_billing(spec)
    return {
        "matrix": matrix,
        "by_provider": {s.id: ps.provider_billing(s) for s in ps.PROVIDERS},
        "alt_credential_billing": {
            s.id: s.alt_credential.billing for s in ps.PROVIDERS if s.alt_credential
        },
        "auth_mode_by_provider": {s.id: s.auth_mode for s in ps.PROVIDERS},
        "secret_keys_by_provider": {s.id: list(s.secret_keys) for s in ps.PROVIDERS},
    }


# ---------------------------------------------------------------- background policy


def _scenario(
    mp: pytest.MonkeyPatch,
    root: Path,
    name: str,
    *,
    logins: dict[str, bool | None],
    remembered: bool,
) -> None:
    billing = isolate_background_billing(mp, root / name)
    billing.logins.update(logins)
    if remembered:
        billing.remember_subscription("claude-cli")


def _login_scenarios() -> dict[str, tuple[dict[str, bool | None], bool]]:
    from dodaios.brain import background_policy as policy

    subscription = [b for b in _brain_ids() if policy.subscription_capable(b)]
    out: dict[str, tuple[dict[str, bool | None], bool]] = {
        "nothing signed in, nothing remembered": ({}, False),
        "everything signed in": ({b: True for b in subscription}, False),
        "everything signed out, remembered": ({b: False for b in subscription}, True),
        "login unknown, remembered": ({}, True),
        "signed in, remembered": ({b: True for b in subscription}, True),
    }
    for only in subscription:
        out[f"only {only} signed in"] = ({only: True}, False)
        out[f"only {only} signed out, remembered"] = (
            {b: (b != only) for b in subscription},
            True,
        )
    return out


def observe_background_policy() -> dict[str, Any]:
    from dodaios.brain import background_policy as policy

    with pytest.MonkeyPatch.context() as mp, tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _scenario(mp, root, "plain", logins={}, remembered=False)
        per_id = {
            pid: {
                "billing": policy._billing(pid),
                "subscription_capable": policy.subscription_capable(pid),
                "keyless_local": policy.keyless_local(pid),
            }
            for pid in [*_all_ids(), *ODD]
        }
        candidates = [*_brain_ids(), "", _brain_ids()[0], "unknown-provider"]
        scenarios: dict[str, Any] = {}
        for name, (logins, remembered) in _login_scenarios().items():
            _scenario(mp, root, f"s{len(scenarios)}", logins=logins, remembered=remembered)
            result = policy.background_providers(candidates)
            scenarios[name] = {
                "subscription_mode": result.subscription_mode,
                "allowed": list(result.allowed),
                "reason": result.reason,
            }
        _scenario(mp, root, "mode", logins={}, remembered=False)
        mode_without = policy.subscription_mode(_brain_ids())
        _scenario(mp, root, "mode2", logins={"claude-cli": True}, remembered=False)
        mode_with = policy.subscription_mode(_brain_ids())
        _scenario(mp, root, "mode3", logins={"claude-cli": True}, remembered=False)
        mode_api_only = policy.subscription_mode(["openai-api", "gemini", "claude-api"])
    return {
        "per_id": per_id,
        "scenarios": scenarios,
        "subscription_mode": [mode_without, mode_with, mode_api_only],
    }


# ---------------------------------------------------------------- resolver


def observe_resolver() -> dict[str, Any]:
    from dodaios.brain import resolver

    class Registry:
        def __init__(self, names: set[str]) -> None:
            self._names = names

        def available(self) -> set[str]:
            return set(self._names)

    brain = _brain_ids()
    availability: dict[str, set[str]] = {
        "all brains": set(brain),
        "none": set(),
        "every id of every tier": set(_all_ids()),
        "only api-key brains": {"gemini", "openai", "claude-api"},
    }
    availability.update({f"only {b}": {b} for b in brain})
    out: dict[str, Any] = {}
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(resolver, "_deep_model_for", lambda _config, provider: f"model-of-{provider}")
        for name, names in availability.items():
            mp.setattr(resolver, "_get_registry", lambda names=names: Registry(names))
            out[name] = {
                "subscription_candidates": resolver._subscription_candidates(SimpleNamespace()),
                "local_tail": resolver._local_tail(SimpleNamespace()),
                "local_tail_excluding_ollama": resolver._local_tail(
                    SimpleNamespace(), exclude=frozenset({"ollama"})
                ),
            }
    return out


# ---------------------------------------------------------------- voice key


def observe_voice_key() -> dict[str, Any]:
    from dodaios.brain import voice_key

    out: dict[str, Any] = {}
    ids = [*_all_ids(), *ODD]
    brain = _brain_ids()
    with pytest.MonkeyPatch.context() as mp:
        for state in ("rescued", "not rescued", "raises"):
            if state == "raises":

                def probe(_provider: str) -> bool:
                    raise RuntimeError("probe failed")

            else:
                answer = state == "rescued"

                def probe(_provider: str, answer: bool = answer) -> bool:
                    return answer

            mp.setattr("dodaios.brain.manager._keyless_provider_is_rescued_by_oauth", probe)
            out[state] = {pid: voice_key._signed_in_on_subscription(pid) for pid in ids}
        mp.setattr("dodaios.brain.manager._keyless_provider_is_rescued_by_oauth", lambda _p: True)
        with catalogue_import_fails(mp):
            out["catalogue cannot be imported"] = {
                pid: voice_key._signed_in_on_subscription(pid) for pid in brain
            }
    return out


# ---------------------------------------------------------------- judge, self build, board


def observe_brain_seats() -> dict[str, Any]:
    from dodaios.board import bio_brain
    from dodaios.brain import resolver
    from dodaios.orchestrator.watchdog import judge
    from dodaios.self_build import brain as self_build_brain

    class Registry:
        def available(self) -> set[str]:
            return set(_all_ids())

    out: dict[str, Any] = {
        "bio_brain_provider_ids": bio_brain._brain_provider_ids(),
        "self_build_provider_ids": self_build_brain._brain_provider_ids(),
        "judge": {},
        "self_build_seats": {},
    }
    with pytest.MonkeyPatch.context() as mp, tempfile.TemporaryDirectory() as tmp:
        mp.setattr(resolver, "_get_registry", lambda: Registry())
        mp.setattr(resolver, "_deep_model_for", lambda _config, provider: f"model-of-{provider}")
        root = Path(tmp)
        for index, (name, (logins, remembered)) in enumerate(_login_scenarios().items()):
            _scenario(mp, root, f"j{index}", logins=logins, remembered=remembered)
            out["judge"][name] = judge.judge_seats()
            _scenario(mp, root, f"b{index}", logins=logins, remembered=remembered)
            out["self_build_seats"][name] = [
                [seat.provider, seat.model, seat.billing]
                for seat in self_build_brain.seats(SimpleNamespace(brain=None))
            ]
        _scenario(mp, root, "broken-registry", logins={"claude-cli": True}, remembered=False)

        def broken() -> Any:
            raise RuntimeError("no registry")

        mp.setattr(resolver, "_get_registry", broken)
        out["self_build_seats"]["registry unavailable"] = [
            [seat.provider, seat.model, seat.billing]
            for seat in self_build_brain.seats(SimpleNamespace(brain=None))
        ]
    return out


# ---------------------------------------------------------------- command registry


def observe_command_registry() -> dict[str, Any]:
    from dodaios.commands import registry

    tiers = [*get_args(record.catalogue().Tier), "", "nope", "Brain"]
    out: dict[str, Any] = {
        "provider_ids": {
            f"{tier}|switchable_only={only}": registry._provider_ids(
                tier, brain_switchable_only=only
            )
            for tier in tiers
            for only in (False, True)
        },
        "all_provider_ids": registry._all_provider_ids(),
    }
    with pytest.MonkeyPatch.context() as mp, catalogue_import_fails(mp):
        out["catalogue_cannot_be_imported"] = {
            "provider_ids": registry._provider_ids("brain"),
            "all_provider_ids": registry._all_provider_ids(),
        }
    return out


# ---------------------------------------------------------------- app control


def observe_app_control() -> dict[str, Any]:
    from dodaios.brain import app_control

    configured = {"gemini", "ollama", "groq-api", "openai-live", "elevenlabs"}
    out: dict[str, Any] = {
        "local_providers": sorted(app_control.LOCAL_PROVIDERS),
        "spec_local_providers": sorted(app_control._spec_local_providers()),
        "get_spec": {
            pid: (spec.id if (spec := app_control.get_spec(pid)) is not None else None)
            for pid in [*_all_ids(), *ODD]
        },
        "switchable_tiers": sorted(app_control.SWITCHABLE_TIERS),
    }
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(app_control, "is_credential_present", lambda spec: spec.id in configured)
        mp.setattr(app_control.cfg_mod, "get_provider_secret", lambda provider: provider == "kept")
        out["providers_for_tier"] = {
            f"{tier}|active={active}": app_control._providers_for_tier(tier, active)
            for tier in get_args(record.catalogue().Tier)
            for active in (None, "gemini", "ollama")
        }
        out["provider_configured"] = {
            pid: app_control._provider_configured(pid) for pid in [*_all_ids(), *ODD, "kept"]
        }
    return out


# ---------------------------------------------------------------- local models


def observe_assistant_session() -> dict[str, Any]:
    from dodaios.local_models import assistant_session

    seen: list[str] = []
    out: dict[str, Any] = {}
    ids = [*_all_ids(), *ODD]
    with pytest.MonkeyPatch.context() as mp:
        for secret_state in ("agent secret present", "agent secret missing", "agent secret raises"):
            for credential in ("credential present", "credential missing", "credential raises"):

                def secret(provider: str, state: str = secret_state) -> str | None:
                    if state == "agent secret raises":
                        raise RuntimeError("keyring locked")
                    return "made-up" if state == "agent secret present" else None

                def present(spec: Any, state: str = credential) -> bool:
                    seen.append(spec.id)
                    if state == "credential raises":
                        raise RuntimeError("probe failed")
                    return state == "credential present"

                mp.setattr("dodaios.core.config.get_jarvis_agent_secret", secret)
                mp.setattr("dodaios.brain.app_control.is_credential_present", present)
                seen.clear()
                out[f"{secret_state}, {credential}"] = {
                    "usable": {pid: assistant_session._default_usable(pid) for pid in ids},
                    "spec_ids_checked": list(seen),
                }
    return out


def _scripted_tester(outcome: str, calls: list[tuple[str, str, float]]) -> Any:
    async def tester(spec: Any, _cfg: Any, *, model: Any, timeout_s: float) -> Any:
        calls.append((spec.id, model, timeout_s))
        if outcome == "boom":
            raise RuntimeError("probe crashed")
        return SimpleNamespace(status=outcome, detail="")

    return tester


def observe_probe_live() -> dict[str, Any]:
    from dodaios.local_models import assistant_session

    outcomes = ["ok", "no_credits", "bad_key", "not_configured", "error", "boom"]
    out: dict[str, Any] = {}
    for outcome in outcomes:
        assistant_session._reset_for_tests()
        calls: list[tuple[str, str, float]] = []
        tester = _scripted_tester(outcome, calls)
        pairs = [(pid, "m1") for pid in [*_all_ids(), "not-a-provider", ""]]
        result = asyncio.run(assistant_session.probe_live(SimpleNamespace(), pairs, tester=tester))
        out[outcome] = {
            "results": [[p, m, list(result[(p, m)])] for p, m in pairs],
            "specs_tested": calls,
        }
    assistant_session._reset_for_tests()
    return out


# ---------------------------------------------------------------- dictation probe


def observe_polish_probe() -> dict[str, Any]:
    from dodaios.dictation import polish_client, polish_probe

    cfg = SimpleNamespace(
        dictation=SimpleNamespace(
            polish=True, polish_provider="auto", polish_model="", polish_timeout_ms=1200
        )
    )

    class Answers:
        async def complete(self, _system: str, _user: str, **_kw: Any) -> str:
            return "A made-up answer."

    def run(family: Any) -> list[str]:
        result = asyncio.run(
            polish_probe.probe_polish_family(
                family, cfg, make_client=lambda _f, _m: Answers(), read_ollama_state=_no_state
            )
        )
        return [result.provider, result.status]

    out: dict[str, Any] = {
        "families": {f.id: run(f) for f in polish_client.POLISH_FAMILIES if f.id != "ollama"},
        "no_family": run(None),
    }
    with pytest.MonkeyPatch.context() as mp, catalogue_import_fails(mp):
        out["catalogue_cannot_be_imported"] = {
            f.id: run(f) for f in polish_client.POLISH_FAMILIES if f.id != "ollama"
        }
    return out


async def _no_state(_family: Any) -> dict[str, Any]:
    return {"loaded": None}


OBSERVERS: dict[str, Callable[[], dict[str, Any]]] = {
    "billing_rule": observe_billing_rule,
    "background_policy": observe_background_policy,
    "resolver": observe_resolver,
    "voice_key": observe_voice_key,
    "brain_seats": observe_brain_seats,
    "command_registry": observe_command_registry,
    "app_control": observe_app_control,
    "assistant_session": observe_assistant_session,
    "probe_live": observe_probe_live,
    "polish_probe": observe_polish_probe,
}


def observe_all() -> dict[str, Any]:
    return json.loads(json.dumps({k: f() for k, f in OBSERVERS.items()}, ensure_ascii=False))
