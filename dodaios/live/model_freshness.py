"""Credential-scoped GPT-Live catalogs for the picker and background voice warmer.

Brain discovery merges public feeds, removes audio models and can target a
different key or proxy. None of those sources establishes Live permission.
Refresh only via free list operations. Session construction only reads memory.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from dataclasses import dataclass
from typing import Any

from dodaios.core.live_config import AUTO_PAIR, SUBSCRIPTION_LIVE, LiveConfig
from dodaios.live.catalog_identity import credential_tag
from dodaios.live.model_evidence import model_line, verified_models, version

log = logging.getLogger(__name__)
_TTL = 6 * 3600
_RETRY = 60
_LINES = ("astra", "sol", "luna")


@dataclass(frozen=True)
class Catalog:
    identity: str
    fetched: float
    models: tuple[dict[str, Any], ...]
    eligible: dict[str, tuple[str, ...]]
    subscription: bool

    def fresh(self) -> bool:
        return 0 <= time.monotonic() - self.fetched < _TTL

    def default_thinking_model(self, profile: LiveConfig) -> str:
        """Suggest one concrete Sol for an empty selection. Never rewrite a pin."""
        if not self.identity or not self.fresh() or profile.thinking_choice.strip():
            return ""
        return self.latest("sol", profile.for_session().reasoning_effort)

    def latest(self, line: str, effort: str = "") -> str:
        if line == "live" and self.subscription:
            # The signed-in thinking list does not enumerate the voice endpoint.
            return SUBSCRIPTION_LIVE
        return max(
            (
                key
                for key, levels in self.eligible.items()
                if model_line(key) == line and (not effort or effort in levels)
            ),
            key=version,
            default="",
        )


# The subscription selector may follow the active account. The login loader
# rechecks the remote identity and plan before even the first transport POST.
_catalogs: dict[str, Catalog] = {}
_attempts: dict[str, float] = {}
_used: dict[tuple[str, str, str], tuple[str, str]] = {}
_lock = threading.Lock()


def _key_scope(key: str) -> str:
    return "key:" + credential_tag("openai-live", key).hex()


def _account_scope(account: str) -> str:
    return "plan:" + account


async def _api_models(key: str) -> tuple[list[dict[str, Any]], set[str]]:
    import httpx

    from dodaios.brain.model_catalog import filter_brain_models, parse_models_response, sort_models

    # Same host and exact credential as the Live socket, including a key
    # configured exclusively for voice. No redirect, fallback key or inference.
    async with httpx.AsyncClient(timeout=6, follow_redirects=False) as client:
        response = await client.get(
            "https://api.openai.com/v1/models", headers={"Authorization": f"Bearer {key}"}
        )
        if response.status_code in {401, 403}:
            raise PermissionError
        response.raise_for_status()
        if len(response.content) > 4_000_000:
            raise ValueError("Oversized Live model catalog")
        payload = response.json()
    rows = payload.get("data") if isinstance(payload, dict) else None
    if (
        not isinstance(rows, list)
        or payload.get("has_more")
        or not all(isinstance(row, dict) for row in rows)
    ):
        raise ValueError("Invalid Live model catalog")
    raw = parse_models_response("openai", payload)
    ids = {
        row["id"]
        for row in rows
        if isinstance(row.get("id"), str)
        and not row.get("shutdown_date")
        and not row.get("deprecated")
    }
    models = sort_models("openai", filter_brain_models(raw))
    return [{"id": item.id, "label": item.label} for item in models], ids


async def _plan_models(account: str) -> tuple[list[dict[str, Any]], str]:
    from dodaios.live.subscription_auth import SubscriptionAuth
    from dodaios.live.subscription_reasoning import SubscriptionReasoning

    auth = SubscriptionAuth(account)
    client = SubscriptionReasoning(credentials=auth.credentials)
    try:
        models = await client.list_models()
        return models, getattr(auth, "catalog_identity", "")
    finally:
        await client.aclose()
        await auth.aclose()


async def _load(key: str, account: str, cached: Catalog | None) -> Catalog:
    if key:
        rows, ids = await _api_models(key)
        identity = _key_scope(key)
    else:
        rows, login = await _plan_models(account)
        identity = "login:" + login if login else ""
        ids = {row["id"] for row in rows}
    previous = cached.eligible if cached and cached.identity == identity else None
    eligible = await verified_models(ids, previous=previous)
    if not key:
        # The selected login must explicitly advertise the requested effort.
        eligible = {
            row["id"]: levels
            for row in rows
            if (supported := eligible.get(row["id"]))
            and (levels := tuple(level for level in supported if level in row.get("efforts", ())))
        }
    return Catalog(identity, time.monotonic(), tuple(rows), eligible, not key)


async def refresh(
    *,
    key: str = "",
    account: str = "",
    force: bool = False,
    follow_active: bool = False,
) -> Catalog | None:
    """One bounded refresh per scope. The picker may request a new plan listing."""
    scope = _key_scope(key) if key else _account_scope(account)
    with _lock:
        cached = _catalogs.get(scope)
        now = time.monotonic()
        if not force and cached and cached.identity and cached.fresh():
            return cached
        if not force and 0 <= now - _attempts.get(scope, -_RETRY) < _RETRY:
            return None
        _attempts[scope] = now
    alias = False
    try:
        async with asyncio.timeout(14):
            # The picker identifies the active account explicitly. Calls with
            # "follow active" use a blank selector. Publish to both only when
            # the login really is active, and never let a late response win.
            if follow_active and account and not key:
                from dodaios.agent_accounts import active_account

                alias = (await asyncio.to_thread(active_account, "codex")).id == account
            result = await _load(key, account, cached)
    except Exception as exc:  # broad-except: offline or invalid model data never starts inference
        log.info("Live model update unavailable (%s)", type(exc).__name__)
        if isinstance(exc, PermissionError) or getattr(exc, "status", 0) in (401, 403):
            _publish(scope, now, Catalog("", now, (), {}, not key), alias)
        return None
    if result.identity:
        _publish(scope, now, result, alias)
    return result


def _publish(scope: str, now: float, result: Catalog, alias: bool) -> None:
    with _lock:
        if _attempts.get(scope) == now:
            _catalogs[scope] = result
            if alias and _attempts.get(_account_scope(""), -1) <= now:
                _attempts[_account_scope("")] = now
                _catalogs[_account_scope("")] = result


def _pair(
    catalog: Catalog,
    line: str,
    effort: str,
    *,
    floor: tuple[str, str] | None = None,
) -> tuple[str, str] | None:
    voice = catalog.latest("live")
    brain = catalog.latest(line, effort)
    if not voice or not brain or not catalog.identity or line not in _LINES:
        return None
    for previous in (floor, _used.get((catalog.identity, line, effort))):
        if previous and (
            version(voice) < version(previous[0]) or version(brain) < version(previous[1])
        ):
            return None
    return voice, brain


def choices(catalog: Catalog, profile: LiveConfig, language: object) -> list[dict[str, Any]]:
    """Offer explicit pairs by price class alongside the ordinary fixed choices."""
    from dodaios.i18n.catalog import t

    selected = profile.thinking_choice
    effective = profile.for_session()
    automatic = selected.startswith(AUTO_PAIR)
    line = model_line(effective.backend_model) if automatic else ""
    rows: list[dict[str, Any]] = []
    for family in _LINES:
        current = family == line
        floor = (effective.model, effective.backend_model) if current else None
        with _lock:
            pair = _pair(
                catalog, family, effective.reasoning_effort if current else "", floor=floor
            )
        if not pair or not catalog.fresh():
            if current:
                rows.append({"id": selected, "label": t("live_model.unavailable", language)})
            continue
        voice, brain = pair
        rows.append(
            {
                "id": selected if current else f"{AUTO_PAIR}{voice}+{brain}",
                "label": f"{t('live_model.automatic', language)} · {voice} + {brain}",
                "efforts": list(catalog.eligible[brain]),
                "voice_model": voice,
            }
        )
    return [*rows, *catalog.models]


def session_profile(profile: LiveConfig, *, key: str = "", auth: Any = None) -> LiveConfig:
    """Freeze the entire pair for the call, including reconnects and tool rounds."""
    effective = profile.for_session()
    if not profile.thinking_choice.startswith(AUTO_PAIR):
        return effective
    subscription = profile.auth_mode == "chatgpt_subscription"
    scope = _account_scope(profile.subscription_account_id) if subscription else _key_scope(key)
    line = model_line(effective.backend_model)
    floor = (effective.model, effective.backend_model)
    if line not in _LINES or (not subscription and model_line(effective.model) != "live"):
        raise ValueError("Invalid automatic Live model pair")
    with _lock:
        catalog = _catalogs.get(scope)
        if not catalog:
            # A different login or rotated key must earn its own permission.
            # The warmer or settings dialog can do this without a paid call.
            log.info("No verified Live catalog for this credential yet.")
            return effective.model_copy(
                update={"backend_model": "", "subscription_backend_model": ""}
            )
        tag = (catalog.identity, line, effective.reasoning_effort)
        if catalog.fresh():
            pair = _pair(catalog, line, effective.reasoning_effort, floor=floor)
            if pair:
                _used[tag] = pair
        else:
            # Stale evidence must not authorize a new upgrade.
            pair = _used.get(tag, floor)
            voice, brain = pair
            if (
                brain not in catalog.eligible
                or (not subscription and voice not in catalog.eligible)
                or (
                    effective.reasoning_effort
                    and effective.reasoning_effort not in catalog.eligible[brain]
                )
                or version(voice) < version(floor[0])
                or version(brain) < version(floor[1])
            ):
                pair = None
    if not pair:
        # The authoritative listing removed access or the required effort.
        # The existing preflight rejects a missing choice before any billed POST.
        log.warning("Automatic Live pair unavailable. Check Live model settings.")
        return effective.model_copy(update={"backend_model": "", "subscription_backend_model": ""})
    voice, brain = pair
    update = {"model": voice, "backend_model": brain}
    if subscription:
        if auth is None:
            raise ValueError("Automatic subscription selection needs the selected account")
        auth.expected_catalog_identity = catalog.identity.removeprefix("login:")
        update["subscription_backend_model"] = brain
        update["subscription_model"] = voice
    return effective.model_copy(update=update)


async def can_select(profile: LiveConfig, *, existing: bool) -> bool:
    """Validate an explicit automatic choice against the actual billing scope."""
    from dodaios.core.config import get_secret_any
    from dodaios.plugins.realtime.openai_live import OpenAILiveProvider

    if profile.auth_mode == "chatgpt_subscription":
        catalog = await refresh(account=profile.subscription_account_id, force=True)
    else:
        key = await asyncio.to_thread(get_secret_any, OpenAILiveProvider.credential_candidates)
        catalog = await refresh(key=key) if key else None
    if not catalog or not catalog.identity or not catalog.fresh():
        return False
    effective = profile.for_session()
    line = model_line(effective.backend_model)
    floor = (effective.model, effective.backend_model)
    if not existing and (
        (not catalog.subscription and floor[0] not in catalog.eligible)
        or floor[1] not in catalog.eligible
    ):
        return False
    if not catalog.subscription and model_line(floor[0]) != "live":
        return False
    with _lock:
        return bool(_pair(catalog, line, effective.reasoning_effort, floor=floor))


async def warm_models(cfg: Any, provider: Any) -> None:
    """Called after the selected adapter's normal warmup, never on a call path."""
    from dodaios.core.config import get_secret_any

    if getattr(provider, "name", "") == "gemini-live":
        settings = getattr(getattr(cfg, "brain", None), "providers", {}).get(provider.name)
        if getattr(settings, "model", ""):
            return
        from dodaios.live.google_model_catalog import refresh_google_models

        key = await asyncio.to_thread(get_secret_any, provider.credential_candidates)
        if key:
            await refresh_google_models(key)
        return
    profile = getattr(cfg, "live", None)
    if not isinstance(profile, LiveConfig) or not profile.configured:
        return
    if getattr(provider, "client_managed_delegation", False):
        if profile.subscription_backend_model.startswith(AUTO_PAIR):
            await refresh(account=profile.subscription_account_id)
    elif getattr(provider, "name", "") == "openai-live" and profile.backend_model.startswith(
        AUTO_PAIR
    ):
        key = await asyncio.to_thread(get_secret_any, provider.credential_candidates)
        if key:
            await refresh(key=key)
