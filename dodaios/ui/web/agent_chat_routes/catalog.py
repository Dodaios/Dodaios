"""The provider catalog, composer tools, typeahead and provider health."""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path
from typing import Any

from fastapi import (
    APIRouter,
    HTTPException,
    Query,
    Request,
)

from dodaios.agent_chat import typeahead
from dodaios.agent_chat.catalog import ACCESS_ACCOUNTS, claude_code_models, rows_for
from dodaios.agent_chat.permissions import (
    catalog_modes,
    ladder_key,
    safest_mode,
)
from dodaios.agent_chat.subagent_transcripts import supports_subagent_discovery
from dodaios.agent_chat.surface_kits import kit_for
from dodaios.agent_chat.tools import shell_label
from dodaios.agentic_ide.default_selection import LOGIN_READY, LOGIN_UNVERIFIED, login_state
from dodaios.core.swr_cache import SwrCache
from dodaios.ui.web import agent_chat_routes as _r
from dodaios.ui.web.agent_chat_routes import health_seed
from dodaios.ui.web.agent_chat_routes.models import (
    ProviderHealthResponse,
    ProviderHealthRow,
    SurfaceName,
)
from dodaios.workspace.launch_picks import reads_running

router = APIRouter()


# ------------------------------------------------------------------ catalog


_SHELL_LABEL_SWR: SwrCache[tuple[str, str, object], str] = SwrCache(maxsize=8, name="shell-label")
_SHELL_LABEL_STALE_S = 60.0
_SHELL_LABEL_EXPIRE_S = 3600.0


def _cached_shell_label() -> str:
    key = (os.environ.get("PATH", ""), os.environ.get("SHELL", ""), shell_label)
    return _SHELL_LABEL_SWR.get_or_compute(
        key,
        shell_label,
        stale_after_s=_SHELL_LABEL_STALE_S,
        hard_expire_s=_SHELL_LABEL_EXPIRE_S,
    )


_CATALOG_ROWS_SWR: SwrCache[tuple[Any, ...], list[dict[str, Any]]] = SwrCache(
    maxsize=32, name="chat-catalog-rows"
)
_CATALOG_ROWS_STALE_S = 15.0
_CATALOG_ROWS_EXPIRE_S = 600.0


def _catalog_rows_cached(
    surface: str, live_models: dict[str, list[dict[str, Any]]]
) -> list[dict[str, Any]]:
    from dodaios.agent_chat import agent_provider_prefs
    from dodaios.core.config import secret_generation

    prefs = agent_provider_prefs.load()
    live_sig = tuple((k, tuple(m.get("id", "") for m in v)) for k, v in sorted(live_models.items()))
    cache_key = (
        surface,
        secret_generation(),
        os.environ.get("PATH", ""),
        repr(prefs),
        live_sig,
        # Keep the actual callbacks in the bounded cache. A released function's
        # numeric ID can be reused by an unrelated probe while its row is fresh.
        _r.resolve_runner,
        _r._cli_installed,
        _r._catalog_rows,
    )
    return _CATALOG_ROWS_SWR.get_or_compute(
        cache_key,
        lambda: _r._catalog_rows(surface, live_models),
        stale_after_s=_CATALOG_ROWS_STALE_S,
        hard_expire_s=_CATALOG_ROWS_EXPIRE_S,
    )


def _catalog_sync_bundle(
    svc: Any, surface: str, live_models: dict[str, list[dict[str, Any]]]
) -> tuple[list[dict[str, Any]], str, dict[str, Any] | None]:
    rows = _catalog_rows_cached(surface, live_models)
    shell = _cached_shell_label()
    saved = svc.store.chat_selection()
    if surface == "agent" and saved is not None and saved.model:
        # A local server names no default model. The one the person chose for
        # the front page starts a coding thread too, instead of "no model".
        rows = [
            {**row, "default_model": saved.model}
            if row["id"] == saved.provider and row["keyless"] and not row["default_model"]
            else row
            for row in rows
        ]
    selection = saved.to_dict() if surface == "jarvis" and saved is not None else None
    return rows, shell, selection


_LIVE_MODELS_SWR: SwrCache[tuple[Any, ...], dict[str, list[dict[str, Any]]]] = SwrCache(
    maxsize=32, name="chat-live-models"
)
_LIVE_MODELS_STALE_S = 15.0
_LIVE_MODELS_EXPIRE_S = 600.0


async def _live_cli_models_cached(
    surface: str, account_id: str, folder: str
) -> tuple[dict[str, list[dict[str, Any]]], bool]:
    key = (surface, account_id, folder, os.environ.get("PATH", ""), _r._live_cli_models)
    if _LIVE_MODELS_SWR.peek(key) is not None:
        live_models = await _LIVE_MODELS_SWR.get_or_compute_async(
            key,
            _r._live_cli_models,
            stale_after_s=_LIVE_MODELS_STALE_S,
            hard_expire_s=_LIVE_MODELS_EXPIRE_S,
        )
        return live_models, False
    live_models = await _r._live_cli_models()
    loading = reads_running()
    if not loading:
        _LIVE_MODELS_SWR.put(key, live_models)
    return live_models, loading


@router.get("/catalog")
async def get_catalog(
    request: Request,
    surface: SurfaceName = "agent",
    account_id: str = "",
    session_id: str = "",
    cwd: str | None = None,
) -> dict[str, Any]:
    """Provider rows for the composer's picker.

    Static shape from ``dodaios.agent_chat.catalog`` plus two live facts per
    row: which runner answers on this machine (for ``surface``) and whether
    that runner's binary is installed. The picker reads credential state from
    ``/api/jarvis-agent/status`` for worker providers. Chat-only API seats
    report shared key presence here. On the Jarvis surface every row shows
    the one Jarvis ladder (``permissions.JARVIS_LADDER``).

    Which rows a surface gets is ``catalog.rows_for``: the front page's chat
    has no CLI seats, so it is offered only the providers whose own API a
    brain plugin drives — and no CLI is probed for its model list either.
    """
    svc = await _r._async_service(request)
    cli_seats = kit_for(surface).cli_seats
    from dodaios.agent_chat.runner_cli import cli_catalog_scope

    if session_id:
        session = await _r._session_or_bound_agent_chat(svc, session_id)
        if session is None or session.surface != surface:
            raise HTTPException(status_code=404, detail="Chat session not found")
        account_id = session.account_id
        cwd = session.cwd
    if account_id and account_id not in ACCESS_ACCOUNTS:
        # "subscription" / "api-key" pin a way of paying, not a login: the
        # seat's active login answers for them (``runner_cli._login_id``).
        from dodaios import agent_accounts

        if agent_accounts.resolve(account_id) is None:
            raise HTTPException(status_code=400, detail="Unknown subscription account")
    folder = await asyncio.to_thread(_r._folder_for, surface, cwd)
    if cli_seats:
        with cli_catalog_scope(
            account_id=account_id,
            cwd=Path(folder) if folder else None,
            ignore_user_config=kit_for(surface).brain_runner and cli_seats,
        ):
            live_models, models_loading = await _live_cli_models_cached(
                surface, account_id, folder or ""
            )
    else:
        live_models, models_loading = {}, False
    rows, shell, selection = await asyncio.to_thread(
        _catalog_sync_bundle, svc, surface, live_models
    )
    return {
        "providers": rows,
        # A CLI is still listing its models (``agy models`` can take half a
        # minute): the composer reads the catalog again shortly.
        "models_loading": models_loading,
        "default_cwd": await asyncio.to_thread(_r.chat_default_folder, svc, surface),
        "shell": shell,
        # This backend takes a plan's review with its answer (plan_review.py).
        # A window newer than its backend reads the missing flag and keeps the
        # plan read-only, instead of sending edits that would be dropped.
        "plan_review": True,
        # Portable context handover across coding-agent runners and models.
        "context_handover": True,
        "selection": selection,
    }


def _enrich_model_defaults(
    provider_id: str,
    models: Any,
    row_efforts: Any,
) -> list[dict[str, Any]]:
    """Attach resolved per-model ``default_effort`` without mutating cached rows."""
    from dodaios.agent_chat.effort import default_effort_for_model

    efforts = list(row_efforts or [])
    enriched: list[dict[str, Any]] = []
    for model in models or []:
        if not isinstance(model, dict):
            continue
        model_id = str(model.get("id") or "")
        ladder = model["efforts"] if "efforts" in model else efforts
        resolved = default_effort_for_model(
            provider_id,
            model_id,
            ladder,
            explicit=str(model.get("default_effort") or ""),
        )
        enriched.append(
            {**model, "default_effort": resolved}
            if resolved and model.get("default_effort") != resolved
            else model
        )
    return enriched


def _apply_coding_harness(
    d: dict[str, Any], surface: str, row: Any, runner: str, ladder: str, prefs: Any
) -> None:
    from dodaios.agent_chat.catalog import OLLAMA_IDS

    if surface == "agent":
        from dodaios.orchestrator.verification.review import READ_ONLY_RUNNERS

        d["ship_review"] = bool(row.agent and runner in READ_ONLY_RUNNERS)
    if surface == "agent" and row.id in OLLAMA_IDS:
        d.update(
            harness="Dodaios" if runner == "api" else row.label,
            model_source_id="ollama",
            harness_agent=row.harness_agent,
            default_harness=row.default_harness,
            models_source="curated",
            curated_models=[],
            label="Ollama",
            default_permission_mode=safest_mode(ladder),
            speed_picker=False,
            cloud=None,
            hidden_models=list(prefs.hidden("ollama")),
            effort_levels=d["effort_levels"] if runner == "api" else [],
            default_effort="",
        )


def _login_fact(row: Any, runner: str) -> dict[str, bool]:
    """``signed_in`` for a row its CLI answers; empty when only the CLI itself can tell.

    Most CLIs have no row in the agents' status, so the picker learns it here.
    """
    if not row.agent or runner != row.runner:
        return {}
    login = login_state(row.agent)
    return {} if login == LOGIN_UNVERIFIED else {"signed_in": login == LOGIN_READY}


def _catalog_rows(
    surface: str, live_models: dict[str, list[dict[str, Any]]]
) -> list[dict[str, Any]]:
    """The provider rows for ``surface`` with this machine's runner facts."""
    from dodaios.agent_chat import agent_provider_prefs
    from dodaios.core.config import get_provider_secret
    from dodaios.missions.worker_runtime.provider_map import JARVIS_TO_WORKER_SLUG

    prefs = agent_provider_prefs.load()
    from dodaios.agent_chat.catalog import OLLAMA_SEATS

    agents = surface == agent_provider_prefs.AGENT_SURFACE
    plain = kit_for(surface).plain
    rows: list[dict[str, Any]] = []
    seats = OLLAMA_SEATS if surface == "agent" else ()
    for row in (*rows_for(surface), *seats):
        d = row.to_dict()
        runner = _r.resolve_runner(row.id, surface=surface)
        from dodaios.agent_chat.speed_access import PLATFORMS

        d["runner"] = runner
        d["speed_picker"] = runner in PLATFORMS
        d["cli_installed"] = _r._cli_installed(runner) if runner not in ("api", "brain") else None
        if runner in ("api", "brain") and not row.keyless and row.id not in JARVIS_TO_WORKER_SLUG:
            d["api_key_set"] = bool(get_provider_secret(row.id))
        d.update(_login_fact(row, runner))
        # A CLI that publishes its own model list (agy, Codex) overrides the
        # curated fallback with what THIS account can actually pick.
        if d["cli_installed"] and runner in live_models:
            d["curated_models"] = live_models[runner]
        # The dual row: Claude Code takes its own ids and aliases; with only
        # an API key — and on a surface with no CLI seats, always — the
        # Anthropic catalog route lists the models live.
        if row.id == "claude-api":
            if runner == "claude-cli":
                d["curated_models"] = [m.to_dict() for m in claude_code_models()]
                d["models_source"] = "curated"
            else:
                d["models_source"] = "live"
                # "Ultracode" is a Claude Code switch; the API has no such step.
                d["effort_levels"] = [lvl for lvl in d["effort_levels"] if lvl != "ultracode"]
        d["curated_models"] = _enrich_model_defaults(
            row.id,
            d.get("curated_models"),
            d.get("effort_levels"),
        )
        # The permission ladder is the RUNNER's (Claude Code's modes when the
        # CLI answers, the API runner's when only a key is there), so the
        # composer shows the words the thing that runs actually understands —
        # except on the Jarvis surface, where one ladder serves every seat.
        ladder = ladder_key(surface, runner)
        d |= catalog_modes(ladder)
        # Which characters open the composer's typeahead on this seat —
        # decided here, from the runner, so the box never offers a "/" list
        # to a seat that would read it as plain text.
        # A plain chat has nothing to complete against: no commands, no files.
        d["typeahead"] = [] if plain else list(typeahead.triggers_for(runner, surface))
        d["subagent_discovery"] = supports_subagent_discovery(runner)
        from dodaios.agent_chat.context_handover import capability_for_runner
        from dodaios.agent_chat.context_window import (
            capability_for_runner as context_window_capability,
        )
        from dodaios.agent_chat.runner_cli.cloud import cloud_capability_dict
        from dodaios.agent_chat.thread_sessions import fork_capability_for_runner

        d["cloud"] = cloud_capability_dict(runner) if surface == "agent" else None
        d["context_handover"] = capability_for_runner(runner)
        d["context_window"] = context_window_capability(runner)
        d["thread_fork"] = fork_capability_for_runner(runner) if surface == "agent" else None
        if agents:
            d["enabled"] = prefs.enabled(row.id)
        d["hidden_models"] = list(prefs.hidden(row.id))
        _apply_coding_harness(d, surface, row, runner, ladder, prefs)
        rows.append(d)
    return rows


# ----------------------------------------------------------- typeahead


@router.get("/coding-models/ollama", openapi_extra={"x-jarvis-readonly": True})
async def get_ollama_coding_models() -> list[dict[str, Any]]:

    from dodaios.agent_chat.ollama_coding import available, coding_root
    from dodaios.brain.ollama_inventory import OllamaServerError, coding_models

    try:
        models = await coding_models(coding_root())
    except OllamaServerError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return [
        dict(
            id=m.name,
            label=m.name,
            cloud=m.cloud,
            tools=available(m),
            vision="vision" in m.capabilities,
            thinking="thinking" in m.capabilities,
        )
        for m in models
    ]


@router.get("/tools", openapi_extra={"x-jarvis-readonly": True})
async def get_composer_tools(
    request: Request,
    provider: str = "",
    model: str = "",
    q: str = Query("", max_length=200),
    category: str = "",
    cwd: str | None = None,
    stance: str = "ask",
) -> dict[str, Any]:
    """Discover tools for the Dodaios chat without executing any capability."""
    from dodaios.agent_chat.tool_catalog import discover

    svc = await _r._async_service(request)
    if provider and not any(row.id == provider for row in rows_for("jarvis")):
        raise HTTPException(status_code=400, detail="Unknown chat provider")
    pending = asyncio.create_task(
        discover(
            provider=provider,
            model=model,
            query=q,
            category=category,
            cwd=await asyncio.to_thread(_r.chat_working_folder, svc, "jarvis", cwd),
            stance=stance,
        )
    )
    try:
        while not pending.done():
            await asyncio.wait({pending}, timeout=0.1)
            if await request.is_disconnected():
                pending.cancel()
                raise HTTPException(status_code=499, detail="Search cancelled")
        return await pending
    finally:
        if not pending.done():
            pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)


@router.get("/typeahead", openapi_extra={"x-jarvis-readonly": True})
async def get_typeahead(
    request: Request,
    trigger: str = Query(..., min_length=1, max_length=1),
    surface: SurfaceName = "agent",
    provider: str = "",
    cwd: str | None = None,
    q: str = Query("", max_length=200),
    limit: int = Query(40, ge=1, le=1000),
    session_id: str = "",
    include_ignored: bool = False,
) -> dict[str, Any]:
    """What the composer lists after ``/``, ``@`` or ``$`` on one seat.

    The seat is (surface, provider) resolved to its runner exactly as a turn
    would be; the folder is the chat's. A Claude Code seat's ``/`` rows are the
    commands the CLI itself reports; the other rows are read from the disk the
    runner reads (``dodaios.agent_chat.typeahead``) — skills, plugins, the
    files under the folder — and a trigger the seat does not honour answers
    with an empty list. The composer reads a ``/`` or ``$`` list whole and
    filters it itself, hence the high ``limit``.
    """
    svc = await _r._async_service(request)
    runner = _r.resolve_runner(provider, surface=surface) if provider else "api"
    folder = await asyncio.to_thread(_r.chat_working_folder, svc, surface, cwd)
    # A society chat completes its own teammates, capabilities and learned
    # skills, so the list needs to know WHICH agent is typing.
    agent_id = ""
    if surface == "society" and session_id:
        from dodaios.society.surface import agent_id_of

        agent_id = agent_id_of(session_id) or ""
    return await asyncio.to_thread(
        typeahead.suggest,
        runner=runner,
        cwd=folder,
        trigger=trigger,
        query=q,
        limit=limit,
        surface=surface,
        agent_id=agent_id,
        include_ignored=include_ignored,
        nonblocking=True,
    )


@router.get("/speeds")
async def get_speeds(
    provider: str, model: str, surface: SurfaceName = "agent", account_id: str = ""
) -> list[dict[str, str]]:
    """Read only the chosen subscription. Never try another provider or key."""
    from dodaios.agent_chat.runner_cli.plans import subscription_speeds

    runner = _r.resolve_runner(provider, surface=surface, account_id=account_id)
    return await subscription_speeds(runner, model, account_id)


def _cli_auth_status(runner: str) -> Any | None:
    """The vendor CLI's own login snapshot. ``None`` if ``runner`` is not a CLI
    this app can read the login of (OpenCode, Kimi and the DeepSeek harness
    keep theirs where no reader has been verified — see the registry)."""
    if runner == "glm-cli":
        # GLM Coding Plan is Claude Code plus a Z.ai key: the key IS the login.
        from types import SimpleNamespace

        from dodaios.workspace.agents import glm_spawn_env

        configured = glm_spawn_env() is not None
        return SimpleNamespace(
            connected=configured,
            mode="subscription",
            message="GLM Coding Plan: Z.ai key saved"
            if configured
            else "GLM Coding Plan: no Z.ai key — add one under API Keys",
        )
    if runner == "claude-cli":
        from dodaios.claude_auth import ClaudeAuthService

        return ClaudeAuthService().status()
    if runner == "codex-cli":
        from dodaios.codex_auth import CodexAuthService

        return CodexAuthService().status()
    if runner == "agy-cli":
        from dodaios.google_cli.auth_service import GoogleCliAuthService

        return GoogleCliAuthService().status()
    if runner == "grok-cli":
        from dodaios.grok_build_auth import GrokBuildAuthService

        return GrokBuildAuthService().status()
    if runner == "devin-cli":
        from dodaios.devin_auth import DevinAuthService

        return DevinAuthService().status()
    return None


def _cli_subscription_connected(runner: str, st: Any) -> bool:
    """Whether ``st`` is a login this CLI seat can actually spend.

    Claude and Grok Build report ``connected=True`` for a stored API key as
    well; that key belongs to a different picker row. Antigravity's
    ``api_key`` mode is the Gemini key, same split. Codex's ``connected``
    is the CLI's own auth.json (ChatGPT login or a key the CLI itself
    holds), which is what ``codex exec`` uses.
    """
    connected = bool(getattr(st, "connected", False))
    mode = (getattr(st, "mode", None) or "").strip().lower()
    if runner == "claude-cli":
        return connected and mode == "subscription"
    if runner == "grok-cli":
        return connected and mode == "subscription"
    if runner == "agy-cli":
        return connected and mode == "oauth-personal"
    return connected


def _cli_login_snapshot(runner: str) -> tuple[str, str, str]:
    """Login presence for a vendor CLI seat. Never a live API-key call.

    Returns ``(status, reason, detail)``. A signed-in subscription is
    ``ok``; anything else is ``needs_setup`` so the picker does not borrow
    API-key words ("Key rejected") for a seat that has no key.
    """
    try:
        st = _r._cli_auth_status(runner)
    except Exception as exc:  # noqa: BLE001 — one bad CLI must not lose the sweep
        _r.log.info("agent chat: CLI login check for %s failed: %s", runner, exc)
        return (
            "unknown",
            "check_failed",
            f"The check itself failed ({type(exc).__name__})",
        )
    if st is None:
        # The CLI keeps its own login and this app has no verified reader for
        # it: no dot rather than a guessed one (the turn itself says if the
        # CLI is signed out).
        return "unknown", "self_managed", f"{runner}: keeps its own login"
    connected = _r._cli_subscription_connected(runner, st)
    detail = (getattr(st, "message", None) or "").strip() or (
        f"{runner}: signed in" if connected else f"{runner}: not signed in"
    )
    if connected:
        return "ok", "ok", detail
    return "needs_setup", "not_configured", detail


async def _one_provider_health(cfg: Any, provider_id: str, *, surface: str) -> ProviderHealthRow:
    """One row, never raising: a broken check is ``unknown``, not a 500."""
    runner = _r.resolve_runner(provider_id, surface=surface)
    if runner in _r._CLI_RUNNERS:
        try:
            status, reason, detail = await asyncio.to_thread(_r._cli_login_snapshot, runner)
        except Exception as exc:  # noqa: BLE001 — one bad row must not lose the sweep
            _r.log.info("agent chat: CLI health check for %s failed: %s", provider_id, exc)
            return ProviderHealthRow(
                provider=provider_id,
                status="unknown",
                reason="check_failed",
                detail=f"The check itself failed ({type(exc).__name__})",
            )
        return ProviderHealthRow(provider=provider_id, status=status, reason=reason, detail=detail)

    from dodaios.ui.web.provider_routes import provider_health

    try:
        health = await provider_health(cfg, provider_id)
    except TimeoutError:
        return ProviderHealthRow(
            provider=provider_id, status="unknown", reason="timeout", detail="No answer in time"
        )
    except Exception as exc:  # noqa: BLE001 — one bad row must not lose the sweep
        _r.log.info("agent chat: health check for %s failed: %s", provider_id, exc)
        return ProviderHealthRow(
            provider=provider_id,
            status="unknown",
            reason="check_failed",
            detail=f"The check itself failed ({type(exc).__name__})",
        )
    return ProviderHealthRow(
        provider=provider_id,
        status=health.status,
        reason=health.reason,
        detail=health.detail,
    )


#: This run's own sweeps that follow a seeded answer; held so they are not collected.
_RESWEEPS: set[asyncio.Task[None]] = set()


async def _sweep_provider_health(cfg: Any, surface: str) -> list[ProviderHealthRow]:
    """One row per provider of ``surface``; a check past the ceiling is ``unknown``."""
    ids = [row.id for row in rows_for(surface)]
    tasks = {
        pid: asyncio.create_task(_r._one_provider_health(cfg, pid, surface=surface)) for pid in ids
    }
    try:
        await asyncio.wait_for(
            asyncio.gather(*tasks.values(), return_exceptions=True), timeout=_r._HEALTH_SWEEP_S
        )
    except TimeoutError:
        _r.log.info("agent chat: provider health sweep hit its %.0fs ceiling", _r._HEALTH_SWEEP_S)
    rows: list[ProviderHealthRow] = []
    for pid, task in tasks.items():
        if task.done() and not task.cancelled():
            exc = task.exception()
            if exc is None:
                rows.append(task.result())
                continue
        task.cancel()
        rows.append(
            ProviderHealthRow(
                provider=pid, status="unknown", reason="timeout", detail="No answer in time"
            )
        )
    return rows


async def _sweep_after_start(cfg: Any, surface: str, seed_dir: Path) -> None:
    """Replace a seeded answer with this run's own, once the start is over."""
    await asyncio.sleep(health_seed.RESWEEP_AFTER_S)
    from dodaios.brain.provider_health_ledger import ledger_version
    from dodaios.core.config import secret_generation

    rows = await _sweep_provider_health(cfg, surface)
    _r._health_cache[surface] = (time.monotonic(), (ledger_version(), secret_generation()), rows)
    await asyncio.to_thread(health_seed.save, seed_dir, surface, [row.model_dump() for row in rows])


@router.get("/provider-health")
async def get_provider_health(
    request: Request, surface: SurfaceName = "agent", refresh: bool = False
) -> ProviderHealthResponse:
    """Which of ``surface``'s rows actually answer right now.

    The composer shows whether a provider is CONNECTED — a key is saved. That
    is not the same as usable: a key can be revoked, an account can run out of
    credits, an endpoint can be down. On the maintainer's own box on
    2026-08-26, four of nine connected rows were in one of those states, and
    the picker offered all nine as if they were equal.

    API / brain seats report what the API-Keys screen's tab dots report
    (``provider_routes.provider_health``): key presence plus the outcome of
    that provider's last REAL call. Nothing here sends a request — until
    2026-09-30 every open of the chat spent a paid one-token completion per
    keyed provider. A seat never used since its key was saved is ``unknown``
    and draws no dot. A vendor CLI seat spends a subscription login, so this
    reports that login instead. The dual Claude row is why the split exists —
    its catalog id is ``claude-api``, and the API-key verdict would otherwise
    paint "Key rejected" on a Claude Code seat that is signed in.

    Nothing waits for this: the composer paints from the catalog and folds
    these in when they land. A row that does not finish inside the sweep
    ceiling comes back ``unknown`` and is drawn exactly as it was before.
    """
    (await _r._async_service(request))  # 503 like every other route when the chat is off
    from dodaios.brain.provider_health_ledger import ledger_version
    from dodaios.core.config import secret_generation

    now = time.monotonic()
    version = (ledger_version(), secret_generation())
    cached = _r._health_cache.get(surface)
    if cached and not refresh and cached[1] == version and (now - cached[0]) < _r._HEALTH_TTL_S:
        return ProviderHealthResponse(providers=cached[2], checked_at=cached[0], cached=True)

    from dodaios.ui.web.provider_routes import _resolve_cfg

    cfg = _resolve_cfg(request)
    seed_dir = getattr(request.app.state, "provider_health_seed_dir", None)
    if seed_dir is not None and not refresh and surface not in _r._health_seeded:
        # The first read after a start: last run's rows now, this run's sweep later.
        _r._health_seeded.add(surface)
        saved = health_seed.load(Path(seed_dir), surface, [row.id for row in rows_for(surface)])
        if saved is not None:
            seeded = [ProviderHealthRow(**row) for row in saved]
            _r._health_cache[surface] = (now, version, seeded)
            task = asyncio.get_running_loop().create_task(
                _sweep_after_start(cfg, surface, Path(seed_dir)), name="provider-health-resweep"
            )
            _RESWEEPS.add(task)
            task.add_done_callback(_RESWEEPS.discard)
            return ProviderHealthResponse(providers=seeded, checked_at=now, cached=True)
    rows = await _sweep_provider_health(cfg, surface)
    _r._health_cache[surface] = (now, version, rows)
    if seed_dir is not None:
        await asyncio.to_thread(
            health_seed.save, Path(seed_dir), surface, [row.model_dump() for row in rows]
        )
    return ProviderHealthResponse(providers=rows, checked_at=now, cached=False)
