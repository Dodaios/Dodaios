"""The REST routes registered inline on the app."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any

from fastapi import FastAPI, Query, Request
from fastapi.responses import Response
from loguru import logger
from pydantic import BaseModel

try:
    import orjson as _orjson_module
except ImportError:  # The base install uses the standard fallback.
    _orjson = None
else:
    _orjson = _orjson_module

from dodaios import __version__
from dodaios.core import module_health
from dodaios.core.events import (
    SystemStarted,
)
from dodaios.core.registry import list_all_plugins
from dodaios.core.swr_cache import SwrCache
from dodaios.terminal import discover_shells

if TYPE_CHECKING:
    pass

_REST_CACHE_LOCK = threading.Lock()
_CONFIG_DUMP_CACHE: tuple[tuple[Any, ...], dict[str, Any]] | None = None
_CONFIG_JSON_CACHE: tuple[tuple[Any, ...], bytes, str] | None = None
_PLUGINS_SWR: SwrCache[int, dict[str, list[str]]] = SwrCache(maxsize=8, name="plugins")
_PLUGINS_STALE_S = 60.0
_PLUGINS_EXPIRE_S = 3600.0
_BOOTSTRAP_DISK_SWR: SwrCache[tuple[Any, ...], dict[str, Any]] = SwrCache(
    maxsize=16, name="bootstrap"
)
_BOOTSTRAP_STALE_S = 10.0
_BOOTSTRAP_EXPIRE_S = 120.0
_BINARY_DETECT_CACHE: dict[tuple[str, str], tuple[float, str | None]] = {}
_BINARY_DETECT_TTL_S = 30.0
_MEMORY_FACTS_CACHE: tuple[Path, tuple[int, int] | None, dict[str, Any]] | None = None


def _config_cache_key(cfg: Any) -> tuple[Any, ...]:
    return (
        id(cfg),
        getattr(getattr(cfg, "brain", None), "primary", None),
        getattr(getattr(cfg, "brain", None), "reply_language", None),
        getattr(getattr(cfg, "ui", None), "theme", None),
        getattr(getattr(cfg, "ui", None), "language", None),
        getattr(getattr(cfg, "speech", None), "subtitle_language", None),
    )


def _config_dump_cached(cfg: Any) -> dict[str, Any]:
    """Return ``cfg.model_dump()`` cached by config identity + hot UI/brain fields."""
    global _CONFIG_DUMP_CACHE
    key = _config_cache_key(cfg)
    with _REST_CACHE_LOCK:
        if _CONFIG_DUMP_CACHE is not None and _CONFIG_DUMP_CACHE[0] == key:
            return _CONFIG_DUMP_CACHE[1]
    dumped = cfg.model_dump(exclude={"security"})  # the admin password's hash stays here
    with _REST_CACHE_LOCK:
        _CONFIG_DUMP_CACHE = (key, dumped)
    return dumped


def _serialize_config_cached(cfg: Any) -> tuple[bytes, str]:
    """Return ``(json_bytes, weak_etag)`` for *cfg*, cached by config identity."""
    global _CONFIG_JSON_CACHE
    key = _config_cache_key(cfg)
    with _REST_CACHE_LOCK:
        if _CONFIG_JSON_CACHE is not None and _CONFIG_JSON_CACHE[0] == key:
            return _CONFIG_JSON_CACHE[1], _CONFIG_JSON_CACHE[2]
    if _orjson is not None:
        raw = _orjson.dumps(_config_dump_cached(cfg), option=_orjson.OPT_NON_STR_KEYS, default=str)
    else:
        dumped = cfg.model_dump(mode="json", exclude={"security"})
        raw = json.dumps(dumped, separators=(",", ":")).encode("utf-8")
    etag = f'W/"{hashlib.blake2b(raw, digest_size=8).hexdigest()}"'
    with _REST_CACHE_LOCK:
        _CONFIG_JSON_CACHE = (key, raw, etag)
    return raw, etag


def prewarm_plugins_cache() -> dict[str, list[str]]:
    """Populate the ``/api/plugins`` SWR cache on a background worker thread."""
    return _PLUGINS_SWR.get_or_compute(
        id(list_all_plugins),
        list_all_plugins,
        stale_after_s=_PLUGINS_STALE_S,
        hard_expire_s=_PLUGINS_EXPIRE_S,
    )


def _detect_bridge_binary_cached(binary_path: str) -> str | None:
    """Resolve the bridge binary on PATH with a 30s PATH-keyed cache."""
    path_env = os.environ.get("PATH", "")
    cache_key = (binary_path, path_env)
    now = time.monotonic()
    with _REST_CACHE_LOCK:
        hit = _BINARY_DETECT_CACHE.get(cache_key)
        if hit is not None and now - hit[0] < _BINARY_DETECT_TTL_S:
            return hit[1]
    found = shutil.which(binary_path)
    if not found:
        for ext in (".cmd", ".ps1", ".exe"):
            cand = shutil.which(binary_path + ext)
            if cand:
                found = cand
                break
    with _REST_CACHE_LOCK:
        if len(_BINARY_DETECT_CACHE) >= 32:
            _BINARY_DETECT_CACHE.clear()
        _BINARY_DETECT_CACHE[cache_key] = (now, found)
    return found


def _read_memory_facts_cached() -> dict[str, Any]:
    """Read ``core_memory.json`` off-loop with stat-based caching."""
    global _MEMORY_FACTS_CACHE
    from dodaios.core.config import DATA_DIR
    from dodaios.memory import CORE_MEMORY_FILENAME, CoreMemory

    path = DATA_DIR / CORE_MEMORY_FILENAME
    try:
        st = path.stat()
        stat_id: tuple[int, int] | None = (st.st_mtime_ns, st.st_size)
    except OSError:  # missing memory file is loaded as empty core memory
        stat_id = None
    with _REST_CACHE_LOCK:
        if (
            _MEMORY_FACTS_CACHE is not None
            and _MEMORY_FACTS_CACHE[0] == path
            and _MEMORY_FACTS_CACHE[1] == stat_id
        ):
            return _MEMORY_FACTS_CACHE[2]
    mem = CoreMemory.load(path)
    data = mem.all()
    with _REST_CACHE_LOCK:
        _MEMORY_FACTS_CACHE = (path, stat_id, data)
    return data


def _invalidate_memory_facts_cache() -> None:
    global _MEMORY_FACTS_CACHE
    with _REST_CACHE_LOCK:
        _MEMORY_FACTS_CACHE = None


def _collect_agent_status_io(
    binary_path: str, mappings: tuple[Any, ...]
) -> tuple[str | None, dict[str, tuple[bool, bool]], str, bool, bool]:
    """Batch all sync disk/keyring/PATH lookups for ``/api/jarvis-agent/status`` in one thread."""
    from dodaios.core.config import (
        get_jarvis_agent_secret,
        get_provider_secret,
        get_secret,
        jarvis_agent_secret_slot,
    )

    binary_detected = _detect_bridge_binary_cached(binary_path)
    flags: dict[str, tuple[bool, bool]] = {}
    for mapping in mappings:
        slot = jarvis_agent_secret_slot(mapping.jarvis)
        try:
            dedicated = bool(slot and get_secret(slot[0], env_fallback=slot[1]))
            shared = bool(get_provider_secret(mapping.jarvis))
        except Exception:  # broad-except: one unreadable store hides no other row  # noqa: BLE001
            dedicated, shared = False, False
        flags[mapping.jarvis] = (dedicated, shared)

    claude_oauth_status = ""
    try:
        from dodaios.claude_credentials import freshest_claude_oauth

        claude_oauth_status = str(freshest_claude_oauth().status or "")
    except (ImportError, OSError, ValueError, RuntimeError):  # missing/corrupt OAuth file -> absent
        claude_oauth_status = ""

    try:
        codex_key = bool(get_secret("codex_openai_api_key", env_fallback="CODEX_OPENAI_API_KEY"))
    except (OSError, RuntimeError, ValueError):  # unreadable secret slot counts as absent
        codex_key = False
    try:
        antigravity_key = bool(get_jarvis_agent_secret("gemini"))
    except (OSError, RuntimeError, ValueError):  # unreadable secret slot counts as absent
        antigravity_key = False
    return binary_detected, flags, claude_oauth_status, codex_key, antigravity_key


def _bootstrap_static_sections(cfg: Any) -> dict[str, Any]:
    """Read disk-backed bootstrap sections, cached via SWR keyed on config file stat."""
    from dodaios.core.config import (
        SUBTITLE_LANGUAGE_CHOICES,
        load_config,
        resolve_config_path,
    )

    cfg_path = resolve_config_path()
    try:
        st = cfg_path.stat()
        cfg_stat: tuple[int, int] | None = (st.st_mtime_ns, st.st_size)
    except OSError:  # missing config file is read via defaults
        cfg_stat = None

    try:
        from dodaios.setup.onboarding_fastpath import state_payload as onboarding_payload
    except ImportError:  # onboarding helper optional in minimal builds
        onboarding_payload = None

    cache_key = (
        str(cfg_path),
        cfg_stat,
        _config_cache_key(cfg),
        id(load_config),
        id(onboarding_payload),
    )

    def _compute() -> dict[str, Any]:
        try:
            live_cfg = load_config()
        except (OSError, ValueError, RuntimeError) as exc:  # fall back to boot cfg
            logger.debug("bootstrap fresh config read failed: %s", exc)
            live_cfg = cfg

        ui_theme = str(getattr(getattr(live_cfg, "ui", None), "theme", "dark"))
        ui_lang = str(getattr(getattr(live_cfg, "ui", None), "language", "en"))
        cfg_reply_lang = str(getattr(getattr(live_cfg, "brain", None), "reply_language", "auto"))
        subtitle_lang = str(
            getattr(getattr(live_cfg, "speech", None), "subtitle_language", "same") or "same"
        ).strip().lower().replace("_", "-").split("-", 1)[0]
        if subtitle_lang not in SUBTITLE_LANGUAGE_CHOICES:
            subtitle_lang = "same"

        try:
            from dodaios.core.locales import supported_ui_locales

            ui_options = list(supported_ui_locales())
        except (ImportError, OSError, RuntimeError):  # locale catalog optional in minimal builds
            ui_options = ["en", "de"]

        try:
            from dodaios.i18n.locales import REPLY_LANGUAGE_CHOICES

            reply_options = list(REPLY_LANGUAGE_CHOICES)
        except (ImportError, AttributeError):  # locales module optional during minimal boot
            reply_options = ["auto", "en", "de"]

        if onboarding_payload is not None:
            try:
                onboarding_state = onboarding_payload(cfg_path)
            except (OSError, ValueError, RuntimeError) as exc:
                logger.debug("bootstrap onboarding_state fallback: %s", exc)
                onboarding_state = {"completed": False, "skipped": False, "terms_accepted": False}
        else:
            onboarding_state = {"completed": False, "skipped": False, "terms_accepted": False}

        return {
            "config": _config_dump_cached(cfg),
            "appearance": {"theme": ui_theme, "options": ["dark", "light", "system"]},
            "ui_language": {"language": ui_lang, "options": ui_options},
            "cfg_reply_lang": cfg_reply_lang,
            "reply_options": reply_options,
            "subtitle_language": {
                "language": subtitle_lang,
                "options": list(SUBTITLE_LANGUAGE_CHOICES),
            },
            "onboarding_state": onboarding_state,
        }

    return _BOOTSTRAP_DISK_SWR.get_or_compute(
        cache_key,
        _compute,
        stale_after_s=_BOOTSTRAP_STALE_S,
        hard_expire_s=_BOOTSTRAP_EXPIRE_S,
    )


def _bootstrap_config_and_settings(request: Request, cfg: Any) -> dict[str, Any]:
    """Assemble bootstrap config/settings with live brain reply_language overlay."""
    cached = _bootstrap_static_sections(cfg)
    brain = getattr(request.app.state, "brain", None)
    reply_lang = str(getattr(brain, "reply_language", None) or cached["cfg_reply_lang"])
    return {
        "config": cached["config"],
        "appearance": cached["appearance"],
        "ui_language": cached["ui_language"],
        "reply_language": {"language": reply_lang, "options": cached["reply_options"]},
        "subtitle_language": cached["subtitle_language"],
        "onboarding_state": cached["onboarding_state"],
    }


async def _build_ui_bootstrap(
    request: Request, server: Any, cfg: Any, instance_name: str
) -> dict[str, Any]:
    """Consolidated first-paint bootstrap payload served from cached primitives."""
    sync_part = await asyncio.to_thread(_bootstrap_config_and_settings, request, cfg)
    try:
        from ..status_light_routes import status_light as get_status_light

        light = await get_status_light(request)
    except Exception as exc:  # broad-except: partial fallback during early boot  # noqa: BLE001
        logger.debug("bootstrap status_light fallback: %s", exc)
        light = {"state": "idle", "items": []}

    return {
        **sync_part,
        "health": {
            "ok": True,
            "version": __version__,
            "instance": instance_name,
            "degraded": module_health.degraded_names(),
        },
        "status_light": light,
        "voice_status": {"ready": bool(getattr(server, "_voice_ready", False))},
    }



class MemoryFactBody(BaseModel):
    """Body of ``POST``/``DELETE /api/memory/facts``.

    Typed so a non-string ``fact`` is a 422 at the boundary instead of an
    ``AttributeError`` (500) inside the handler.
    """

    fact: str
    category: str = "general"


if TYPE_CHECKING:
    from dodaios.ui.web.server_parts._host_state import WebServerHostState as _HostBase
else:
    _HostBase = object


class RestRoutesMixin(_HostBase):
    """The REST routes registered inline on the app."""

    def _register_rest_routes(self, app: FastAPI) -> None:
        from dodaios.core.instance import current_instance as _ci

        def _instance_name() -> str:
            return _ci().name

        cfg = self.cfg
        bus = self.bus

        @app.get("/api/health")
        async def health() -> dict[str, Any]:
            # ``instance`` lets the frontend badge a dev window as such
            # (``dodaios.core.instance``): "default" or "dev".
            # ``degraded`` names the optional modules that failed to start or
            # load; the app answers without them (reasons: /api/diagnostics/modules).
            from ..dist_freshness import cached_dist_freshness

            freshness = await asyncio.to_thread(cached_dist_freshness)
            return {
                "ok": True,
                "version": __version__,
                "instance": _instance_name(),
                "degraded": module_health.degraded_names(),
                "dist_freshness": freshness.status,
            }

        @app.post("/api/ui/shell-painted", status_code=204, response_model=None)
        async def shell_painted() -> Response:
            # FastBootstrap consumes this acknowledgement during warm-up. A
            # browser can paint after the full FastAPI app has already taken
            # over, so the live app must accept the same POST as an idempotent
            # no-op instead of returning FastAPI's 405 Method Not Allowed.
            return Response(status_code=204)

        @app.get("/api/ui/bootstrap", response_model=None)
        async def ui_bootstrap(request: Request, response: Response) -> dict[str, Any]:
            """Consolidated first-paint payload for the desktop shell."""
            response.headers["Cache-Control"] = "no-store, max-age=0"
            return await _build_ui_bootstrap(request, self, cfg, _instance_name())

        @app.get("/api/ui/first-screen", response_model=None)
        async def ui_first_screen(
            request: Request,
            response: Response,
            read: Annotated[list[str] | None, Query()] = None,
        ) -> dict[str, Any]:
            """The named first-screen reads in one answer (ADR-0049, item 8).

            Sent beside ``/api/ui/bootstrap``, never instead of it, so the
            shell's first paint does not wait for the slowest part. See
            ``dodaios/ui/web/first_screen_snapshot.py``.
            """
            from dodaios.ui.web.first_screen_snapshot import build_snapshot

            response.headers["Cache-Control"] = "no-store, max-age=0"
            return await build_snapshot(request, read or [])

        @app.get("/api/ui/first-screen/part", response_model=None)
        async def ui_first_screen_part(request: Request, read: str = "") -> Response:
            """A part that was still running when ``/api/ui/first-screen`` answered."""
            from dodaios.ui.web.first_screen_snapshot import join_part

            found, answer = await join_part(request, read)
            if not found:
                return Response(status_code=404, headers={"Cache-Control": "no-store"})
            return Response(
                content=json.dumps(answer),
                media_type="application/json",
                headers={"Cache-Control": "no-store"},
            )

        @app.get("/api/config", response_model=None)
        async def get_config(request: Request) -> Response:
            # Read-only snapshot — secrets are, by design, never in the config.
            raw, etag = _serialize_config_cached(cfg)
            if_none_match = request.headers.get("if-none-match", "")
            if if_none_match and etag in if_none_match:
                return Response(
                    status_code=304,
                    headers={"ETag": etag, "Cache-Control": "no-cache"},
                )
            return Response(
                content=raw,
                media_type="application/json",
                headers={"ETag": etag, "Cache-Control": "no-cache"},
            )

        @app.get("/api/plugins")
        async def get_plugins() -> dict[str, list[str]]:
            try:
                return await _PLUGINS_SWR.get_or_compute_async(
                    id(list_all_plugins),
                    list_all_plugins,
                    stale_after_s=_PLUGINS_STALE_S,
                    hard_expire_s=_PLUGINS_EXPIRE_S,
                )
            except Exception as exc:  # noqa: BLE001
                logger.opt(exception=exc).warning("Plugin discovery failed")
                return {}

        @app.post("/api/debug/emit-test-event")
        async def emit_test_event() -> dict[str, Any]:
            evt = SystemStarted(version=__version__, source_layer="ui.web.debug")
            await bus.publish(evt)
            return {
                "ok": True,
                "event": "SystemStarted",
                "trace_id": str(evt.trace_id),
            }

        @app.post("/api/window/focus")
        async def window_focus() -> dict[str, Any]:
            # Placeholder until the desktop shell replaces this with a real
            # raise. Headless / VPS has no window: ok=False so a later
            # desktop launch does not treat this ACK as "I brought a window
            # forward" and silently exit (BUG-182).
            return {"ok": False, "focused": False, "reason": "no_window"}

        @app.get("/api/brain/status")
        async def brain_status() -> dict[str, Any]:
            """Returns the currently active brain provider + model.

            The frontend uses this on mount to initialize the sidebar footer
            correctly (instead of assuming the hardcoded "claude-api"
            default). Live switches still arrive via the WS event
            ``BrainProviderChanged``.
            """
            brain = getattr(app.state, "brain", None)
            # BrainManager exposes `active_provider`. MockBrain only has `name`.
            # Fast-boot deferral: the heavy BrainManager build runs in a
            # background thread, so `app.state.brain` is None for the first
            # ~850 ms while uvicorn already serves. In that window fall back to
            # the configured primary provider — it already names the brain that
            # WILL become active — instead of "unknown", which would freeze the
            # sidebar footer on a bare "—" until a manual provider switch (the
            # mount-fetch is one-shot and nothing re-fetches once the build
            # finishes).
            provider = (
                getattr(brain, "active_provider", None)
                or getattr(brain, "name", None)
                or cfg.brain.primary
                or "unknown"
            )
            prov_cfg = cfg.brain.providers.get(provider)
            model = getattr(prov_cfg, "model", None) if prov_cfg else None
            return {"provider": provider, "model": model or "unknown"}

        @app.get("/api/voice/status")
        async def voice_status() -> dict[str, Any]:
            """Return the current voice boot-readiness flag.

            The frontend reads this on mount to initialize the "voice starting"
            badge correctly — the ``VoiceBootStatus`` WS event is one-shot, so a
            late-connecting UI would miss it. The value is maintained by the bus
            subscriber in ``_build_app`` on the server instance.
            """
            return {"ready": bool(getattr(self, "_voice_ready", False))}

        async def _jarvis_agent_status_snapshot() -> dict[str, Any]:
            """Jarvis-Agent bridge status for the settings view (Wave 3).

            Read-only snapshot:

            * ``configured``       — is the ``[harness.jarvis_agent]`` block
              (legacy alias: ``[harness.openclaw]``) present in jarvis.toml?
            * ``enabled``          — bridge toggle from the block
            * ``binary_path``      — configured path
            * ``binary_detected``  — resolver result (PATH + .cmd/.ps1/.exe)
            * ``version_pin``      — AD-21 pin (None when the block is missing)
            * ``brain_primary``    — active SUBAGENT provider
              (``[brain.sub_jarvis].provider``); falls back to ``brain.primary``
              only when no subagent provider is set. NOT the router
              brain — the subagent runs the heavy tasks.
            * ``provider_slug``    — worker slug of the active subagent
              provider per AD-6 (claude-api->claude-cli)
            * ``model_resolved``   — override from config OR the frontier-deep
              model of the active subagent provider
            * ``mapping``          — the full slug-mapping table

            Contract: docs/jarvis-agents-bridge.md §4.3 wizard/setup extension.
            The endpoint returns NO secrets — only a boolean for whether a key is set.
            """
            from ..agent_status import subscription_statuses

            codex_bin = getattr(getattr(cfg, "codex", None), "binary_path", "") or None
            auth_statuses = await subscription_statuses(codex_bin)

            oc_cfg = cfg.harness.jarvis_agent
            router_primary = (cfg.brain.primary or "").lower()

            try:
                from dodaios.missions.worker_runtime.provider_map import (
                    MAPPINGS,
                    canonical_worker_provider,
                    to_worker_slug,
                )
            except Exception:  # noqa: BLE001
                MAPPINGS = ()  # type: ignore[assignment]
                to_worker_slug = None  # type: ignore[assignment]
                canonical_worker_provider = None  # type: ignore[assignment]

            # The HEAVY-TASK subagent runs on ``[brain.worker].provider`` —
            # NOT on ``brain.primary`` (that is only the lightweight router
            # brain). Mark the brain that ACTUALLY executes heavy tasks as
            # active; fall back to the router brain only when no subagent
            # provider is configured (worker then uses its default chain).
            # Mirrors dodaios/missions/init.py::_worker_factory so the displayed
            # brain never drifts from the worker that runs. (Bug 2026-05-28:
            # the UI showed Gemini active while heavy work ran on Claude.)
            sub_cfg = getattr(cfg.brain, "worker", None)
            sub_raw = getattr(sub_cfg, "provider", None) if sub_cfg is not None else None
            sub_provider = (
                canonical_worker_provider(sub_raw)
                if canonical_worker_provider is not None
                else None
            )
            primary = sub_provider or router_primary

            # Model: an explicit ``[brain.sub_jarvis].model`` wins; else the
            # active provider's deep_model (frontier) from
            # ``[brain.providers.<provider>]``.
            sub_model_override = getattr(sub_cfg, "model", None) if sub_cfg is not None else None
            prov_cfg = cfg.brain.providers.get(primary)
            primary_deep_model = (sub_model_override or "").strip() or (
                getattr(prov_cfg, "deep_model", None) or getattr(prov_cfg, "model", None)
                if prov_cfg
                else None
            )

            provider_slug: str | None = None
            if to_worker_slug is not None:
                try:
                    provider_slug = to_worker_slug(primary)
                except Exception:  # noqa: BLE001
                    provider_slug = None

            model_resolved: str | None = None
            if oc_cfg is not None and oc_cfg.model:
                model_resolved = oc_cfg.model
            elif provider_slug and primary_deep_model:
                model_resolved = f"{provider_slug}/{primary_deep_model}"

            binary_path = oc_cfg.binary_path if oc_cfg is not None else "openclaw"
            (
                binary_detected,
                key_flags_map,
                claude_oauth_status,
                codex_key,
                antigravity_key,
            ) = await asyncio.to_thread(_collect_agent_status_io, binary_path, MAPPINGS)

            from dodaios.brain.assistant_name import agent_brand
            from dodaios.core.config import jarvis_agent_secret_slot
            from dodaios.ui.web.provider_spec import get_spec

            # Display brand follows the wake-word-derived assistant name.
            brand = agent_brand(cfg)

            mapping_rows = []
            for mapping in MAPPINGS:
                slot = jarvis_agent_secret_slot(mapping.jarvis)
                secret_key = slot[0] if slot else None
                dedicated_key_set, shared_key_set = key_flags_map.get(
                    mapping.jarvis, (False, False)
                )
                api_key_set = dedicated_key_set or shared_key_set
                oauth_connected = False
                oauth_stale = False
                if mapping.jarvis == "claude-api":
                    try:
                        auth_status = auth_statuses["claude"]
                        oauth_connected = bool(
                            auth_status.connected and auth_status.mode == "subscription"
                        )
                        oauth_stale = not oauth_connected and claude_oauth_status == "expired"
                    except Exception:  # noqa: BLE001
                        oauth_connected = False
                        oauth_stale = False
                spec = get_spec(mapping.jarvis)
                # A keyless local provider has nothing to save, so every
                # credential question below has to answer differently for it.
                # Without this the card demanded "save a dedicated ollama key
                # on this card", offered a field for a key that does not exist,
                # and refused activation — a local-only install could pick no
                # worker at all. Read off the card's own auth mode, never a
                # provider name (AP-21).
                keyless = bool(spec and spec.auth_mode == "none")
                # claude-api is dual-billed like Codex/Antigravity: the Claude Max
                # subscription (claude CLI OAuth login) OR an Anthropic API key.
                # Every other MAPPINGS provider bills per token on an API account.
                row_billing = (
                    "local"
                    if keyless
                    else "subscription_or_api"
                    if mapping.jarvis == "claude-api"
                    else "api"
                )
                credential_source = (
                    "dedicated"
                    if dedicated_key_set
                    else "legacy_shared"
                    if shared_key_set
                    else "oauth"
                    if oauth_connected or oauth_stale
                    else "none"
                )
                mapping_rows.append(
                    {
                        "jarvis": mapping.jarvis,
                        "worker_slug": mapping.worker_slug,
                        "env_var": mapping.env_var,
                        "env_fallback": mapping.env_fallback,
                        # Readiness, not credential presence: a keyless card is
                        # ready the moment it exists, and gating it on a key it
                        # never has locked it out of the picker entirely.
                        "key_set": (
                            True if keyless else api_key_set or oauth_connected or oauth_stale
                        ),
                        "api_key_set": api_key_set,
                        "dedicated_key_set": dedicated_key_set,
                        "shared_key_set": shared_key_set,
                        "oauth_connected": oauth_connected,
                        "oauth_stale": oauth_stale,
                        "credential_source": "none" if keyless else credential_source,
                        # No key field on a card with no key slot.
                        "secret_key": None if keyless else secret_key,
                        "keyless": keyless,
                        # The card's own name, so the picker stops showing raw
                        # ids like "local-openai" next to "xAI Grok".
                        "label": spec.label if spec else mapping.jarvis,
                        "dashboard_url": spec.dashboard_url if spec else None,
                        "credential_help": (
                            f"Runs on your own hardware — no key, nothing leaves "
                            f"this machine. Configure its server on the "
                            f"{spec.label} card under Brain."
                            if keyless and spec
                            else f"Dedicated {brand} key for {spec.label}. "
                            "It is not used by Brain or Realtime."
                            if spec
                            else f"Dedicated {brand} API key."
                        ),
                        "is_active_brain": mapping.jarvis == primary,
                        "billing": row_billing,
                    }
                )

            # Codex is a DIRECT worker (CodexDirectWorker) with no worker slug,
            # so it is not in MAPPINGS. Surface it as an explicit selectable
            # subagent row. Backed by the ChatGPT subscription (OAuth) OR an
            # OpenAI API key — "key_set" is true when either is present.
            try:
                codex_status = auth_statuses["codex"]
                codex_connected = codex_status.connected
                codex_installed = codex_status.installed
            except Exception:  # noqa: BLE001
                codex_connected = False
                codex_installed = False
            mapping_rows.append(
                {
                    "jarvis": "openai-codex",
                    "openclaw": "codex-cli (direct)",
                    "env_var": "ChatGPT-OAuth",
                    "env_fallback": "OPENAI_API_KEY",
                    "key_set": codex_connected or (codex_installed and codex_key),
                    "api_key_set": codex_key,
                    "dedicated_key_set": codex_key,
                    "shared_key_set": False,
                    "oauth_connected": codex_connected,
                    "credential_source": (
                        "oauth" if codex_connected else "dedicated" if codex_key else "none"
                    ),
                    "secret_key": "codex_openai_api_key",
                    "dashboard_url": "https://platform.openai.com/api-keys",
                    # Framed as the ALTERNATIVE to the ChatGPT login — the old
                    # wording made the subscription card look like it required
                    # an OpenAI API key (user report 2026-07-17).
                    "credential_help": (
                        "No ChatGPT login? Paste an OpenAI API key instead — "
                        "Codex then bills per token. Not used by Brain or "
                        "Realtime."
                    ),
                    "is_active_brain": primary == "openai-codex",
                    # ChatGPT subscription OAuth OR an OpenAI API key.
                    "billing": "subscription_or_api",
                }
            )

            # Antigravity is a DIRECT worker (GoogleCliWorker over the official
            # agy/Gemini CLI) with no worker slug, so it is not in MAPPINGS —
            # the Google sibling of Codex. Dual billing, mirror of Codex: the
            # installed Google CLI plus either its subscription OAuth login or
            # a Gemini API key (per token). A key cannot replace the executable.
            antigravity_status = None
            try:
                from dodaios.google_cli.auth_service import (
                    antigravity_provider_ready,
                )

                antigravity_status = auth_statuses["google"]
                antigravity_connected = (
                    antigravity_status.connected and antigravity_status.mode == "oauth-personal"
                )
            except Exception:  # noqa: BLE001
                antigravity_connected = False
            antigravity_ready = (
                antigravity_provider_ready(
                    antigravity_status,
                    api_key_present=antigravity_key,
                )
                if antigravity_status is not None
                else False
            )
            mapping_rows.append(
                {
                    "jarvis": "antigravity",
                    "openclaw": "agy-cli (direct)",
                    "env_var": "Google-OAuth",
                    "env_fallback": "GEMINI_API_KEY",
                    # The worker DRIVES the agy/Gemini CLI — a Gemini API key
                    # alone, with no CLI on the machine, must never render the
                    # card "Ready" (Windows test-machine report 2026-07-18:
                    # Antigravity showed Ready although never installed, then
                    # every run died at spawn). Mirrors the Codex row's
                    # installed-gate below.
                    "key_set": antigravity_ready,
                    "api_key_set": antigravity_key,
                    "dedicated_key_set": False,
                    "shared_key_set": False,
                    "oauth_connected": antigravity_connected,
                    "credential_source": (
                        "oauth"
                        if antigravity_connected
                        else "gemini_agent_key"
                        if antigravity_key
                        else "none"
                    ),
                    "secret_key": None,
                    "dashboard_url": None,
                    "credential_help": None,
                    "is_active_brain": primary == "antigravity",
                    # Google subscription OAuth OR a Gemini API key.
                    "billing": "subscription_or_api",
                }
            )

            # Grok Build is a DIRECT worker (GrokBuildDirectWorker over the
            # official grok CLI) with no worker slug, so it is not in MAPPINGS.
            # SuperGrok / X Premium+ subscription only — the xAI API-key path
            # stays on the separate ``grok`` card.
            grok_build_status = None
            try:
                from dodaios.grok_build_auth import (
                    grok_build_provider_ready,
                )

                grok_build_status = auth_statuses["grok"]
                grok_build_connected = (
                    grok_build_status.connected and grok_build_status.mode == "subscription"
                )
            except Exception:  # noqa: BLE001
                # A probe that cannot answer means "not connected" on this
                # overview row, which is the safe reading and one the user can
                # see. The Agents tab runs the same check and reports the real
                # cause there; this row must never take the whole page down.
                grok_build_connected = False
            grok_build_ready = (
                grok_build_provider_ready(grok_build_status)
                if grok_build_status is not None
                else False
            )
            mapping_rows.append(
                {
                    "jarvis": "grok-build",
                    "openclaw": "grok-cli (direct)",
                    "env_var": "SuperGrok-OAuth",
                    "env_fallback": None,
                    "key_set": grok_build_ready,
                    "api_key_set": False,
                    "dedicated_key_set": False,
                    "shared_key_set": False,
                    "oauth_connected": grok_build_connected,
                    "credential_source": "oauth" if grok_build_connected else "none",
                    "secret_key": None,
                    "dashboard_url": None,
                    "credential_help": None,
                    "is_active_brain": primary == "grok-build",
                    "billing": "subscription",
                    "label": "Grok Build",
                }
            )

            return {
                "configured": oc_cfg is not None,
                "enabled": bool(oc_cfg.enabled) if oc_cfg else False,
                "binary_path": binary_path,
                "binary_detected": binary_detected,
                "version_pin": oc_cfg.version if oc_cfg else None,
                "time_cap_min": oc_cfg.time_cap_min if oc_cfg else None,
                "concurrency": oc_cfg.concurrency if oc_cfg else None,
                "state_dir_root": oc_cfg.state_dir_root if oc_cfg else None,
                "brain_primary": primary,
                "provider_slug": provider_slug,
                "model_override": oc_cfg.model if oc_cfg else None,
                # The dedicated subagent LLM pin ([brain.sub_jarvis].model);
                # empty/None means "provider's deep model" (model_resolved).
                "sub_model_override": sub_model_override,
                "model_resolved": model_resolved,
                "mapping": mapping_rows,
            }

        pending_agent_status: asyncio.Task[dict[str, Any]] | None = None

        @app.get("/api/jarvis-agent/status")
        async def jarvis_agent_status() -> dict[str, Any]:
            """Read bridge configuration and provider credential readiness without secrets."""
            nonlocal pending_agent_status
            from ..agent_status import observe_status_result

            # Share unfinished probes across concurrent callers without caching
            # across completed requests so newly saved keys or CLI logins take
            # effect on the very next read.
            if pending_agent_status is None or pending_agent_status.done():
                pending_agent_status = asyncio.create_task(_jarvis_agent_status_snapshot())
                pending_agent_status.add_done_callback(observe_status_result)
            return await asyncio.shield(pending_agent_status)

        @app.get("/api/memory/facts")
        async def get_memory_facts() -> dict[str, Any]:
            """Returns the core memory (persona, user facts, preferences)."""
            from ..error_text import LOG_HINT

            try:
                data = await asyncio.to_thread(_read_memory_facts_cached)
                return {"ok": True, "data": data}
            except Exception as exc:  # noqa: BLE001
                logger.opt(exception=exc).warning("Memory read error")
                return {"ok": False, "error": "memory read failed. " + LOG_HINT, "data": {}}

        @app.post("/api/memory/facts")
        async def add_memory_fact(payload: MemoryFactBody) -> dict[str, Any]:
            """User-driven add from the UI."""
            from dodaios.core.config import DATA_DIR
            from dodaios.memory import CORE_MEMORY_FILENAME, CoreMemory

            from ..error_text import LOG_HINT

            fact = payload.fact.strip()
            category = payload.category.strip() or "general"
            if not fact:
                return {"ok": False, "error": "fact is missing"}
            try:
                def _add() -> dict[str, Any]:
                    mem = CoreMemory.load(DATA_DIR / CORE_MEMORY_FILENAME)
                    mem.add_fact(fact, category=category)
                    _invalidate_memory_facts_cache()
                    return mem.all()

                return {"ok": True, "data": await asyncio.to_thread(_add)}
            except Exception as exc:  # noqa: BLE001
                logger.opt(exception=exc).warning("Memory write error")
                return {"ok": False, "error": "memory write failed. " + LOG_HINT}

        @app.delete("/api/memory/facts")
        async def delete_memory_fact(payload: MemoryFactBody) -> dict[str, Any]:
            """User-driven remove from the UI."""
            from dodaios.core.config import DATA_DIR
            from dodaios.memory import CORE_MEMORY_FILENAME, CoreMemory

            from ..error_text import LOG_HINT

            fact = payload.fact.strip()
            category = payload.category.strip() or "general"
            if not fact:
                return {"ok": False, "error": "fact is missing"}
            try:
                def _remove() -> tuple[bool, dict[str, Any]]:
                    mem = CoreMemory.load(DATA_DIR / CORE_MEMORY_FILENAME)
                    ok = mem.remove_fact(fact, category=category)
                    _invalidate_memory_facts_cache()
                    return ok, mem.all()

                ok, data = await asyncio.to_thread(_remove)
                return {"ok": ok, "data": data}
            except Exception as exc:  # noqa: BLE001
                logger.opt(exception=exc).warning("Memory delete error")
                return {"ok": False, "error": "memory delete failed. " + LOG_HINT}

        @app.get("/api/terminal/shells")
        async def terminal_shells() -> dict[str, Any]:
            """Returns all shells installed on this system."""
            shells = await asyncio.to_thread(discover_shells)
            return {"shells": [{"id": s.id, "label": s.label} for s in shells]}
