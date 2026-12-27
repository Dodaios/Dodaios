"""Assistant name, autostart, background, overlay, prompts, briefs, restart and open routes."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, model_validator

from dodaios.ui.overlay_styles import OVERLAY_STYLES
from dodaios.ui.web import settings_routes as _r
from dodaios.ui.web.control_auth import require_local_admin

router = APIRouter()


# ---------------------------------------------------------------------------
# Assistant name (read-only). The name derives from the wake phrase; GET
# exposes the resolved name for the frontend bylines. There is no write endpoint.
# ---------------------------------------------------------------------------


@router.get("/assistant-name")
def get_assistant_name(request: Request) -> dict[str, object]:
    """The assistant's resolved name. Read-only: the name derives from the wake
    phrase (set via PUT /api/settings/wake-word), there is no separate control."""
    from dodaios.brain.assistant_name import DEFAULT_ASSISTANT_NAME, resolve_assistant_name

    cfg = _r._config(request)
    if cfg is None:
        # No config on app.state means the server is still warming up (or a
        # degraded boot). Answering the neutral fallback here would be a lie
        # the frontend persists into its localStorage name cache — every
        # surface would then show "Assistant" until a successful re-fetch.
        # 503 tells the seed hook to retry instead (mirrors the sessions/runs
        # routes' warmup behavior).
        raise HTTPException(status_code=503, detail="Configuration not loaded yet")
    return {
        "resolved": resolve_assistant_name(cfg),
        "default": DEFAULT_ASSISTANT_NAME,
    }


# ---------------------------------------------------------------------------
# Login autostart (the 7th cross-platform port). GET current state + support;
# PUT to toggle. Persisted to jarvis.toml [autostart].enabled AND applied live
# (install/remove the OS entry immediately — no restart). On a headless host the
# toggle persists honestly with supported=false. See
# docs/superpowers/specs/2026-05-30-cross-platform-autostart-design.md.
# ---------------------------------------------------------------------------


class AutostartBody(BaseModel):
    enabled: bool = Field(...)
    persist: bool = Field(default=True, description="Persist to jarvis.toml")


def _autostart_components(request: Request):
    """Resolve (enabled, caps, manager, spec) — cheap, non-blocking.

    The blocking part (reading/writing the OS entry — a PowerShell call on
    Windows) lives in ``manager.status/install/uninstall`` and MUST be run off
    the event loop via ``asyncio.to_thread`` (AP-18: never block the loop on a
    subprocess — it freezes the WS fan-out + voice bus).
    """
    from dodaios.autostart import make_autostart_manager, resolve_launch_spec
    from dodaios.platform.capabilities import detect_capabilities

    cfg = _r._config(request)
    autostart_cfg = getattr(cfg, "autostart", None) if cfg is not None else None
    enabled = bool(getattr(autostart_cfg, "enabled", True))
    caps = detect_capabilities()
    manager = make_autostart_manager(caps)
    spec = resolve_launch_spec(cfg)
    return enabled, caps, manager, spec


def _autostart_payload(enabled, caps, spec, status) -> dict[str, object]:
    # Which OS mechanism is currently active — lets the Windows UI offer the
    # "enable instant start" upgrade when only the throttled .lnk fallback is in
    # place (scheduled-task registration needs a one-time UAC prompt).
    mechanism = "none"
    if status.installed:
        if str(status.entry_path or "").startswith("Task Scheduler"):
            mechanism = "scheduled_task"
        elif caps.platform == "win32":
            mechanism = "shortcut"
        else:
            mechanism = "native"
    return {
        "enabled": enabled,
        "supported": status.supported,
        "installed": status.installed,
        "matches_spec": status.matches_spec,
        "platform": caps.platform,
        "mechanism": mechanism,
        "resolved_command": spec.command_line(),
        "entry_path": status.entry_path,
        "detail": status.detail,
    }


@router.get("/autostart")
async def get_autostart(request: Request) -> dict[str, object]:
    enabled, caps, manager, spec = _r._autostart_components(request)
    # status() shells out to PowerShell on Windows — keep it off the event loop.
    status = await asyncio.to_thread(manager.status, spec)
    return _r._autostart_payload(enabled, caps, spec, status)


@router.put("/autostart")
async def put_autostart(body: AutostartBody, request: Request) -> dict[str, object]:
    enabled = bool(body.enabled)

    # Best-effort in-memory cfg update so a later cfg read agrees pre-restart.
    cfg = _r._config(request)
    if cfg is not None and getattr(cfg, "autostart", None) is not None:
        try:
            cfg.autostart.enabled = enabled  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001 — frozen model is not an error
            _r.log.debug("in-memory autostart.enabled update skipped: %s", exc)

    # Persist the intent. Best-effort: a read-only / locked jarvis.toml must not
    # break the live apply below.
    persisted = False
    if body.persist:
        try:
            from dodaios.core import config_writer

            config_writer.set_autostart(enabled)
            persisted = True
        except Exception as exc:  # noqa: BLE001
            _r.log.warning("autostart persist failed (live apply still attempted): %s", exc)

    # Live-apply off the event loop: install/remove the OS entry now (PowerShell
    # on Windows is blocking). A failure is reported honestly, never raised.
    _, caps, manager, spec = _r._autostart_components(request)
    applied_live = False
    try:
        if enabled:
            # User-initiated → interactive: Windows may show a one-time UAC prompt
            # to register the instant-start logon task (declined → .lnk fallback).
            status = await asyncio.to_thread(manager.install, spec, interactive=True)
        else:
            status = await asyncio.to_thread(manager.uninstall, interactive=True)
        applied_live = status.supported
    except Exception as exc:  # noqa: BLE001 — never fail the toggle on an apply hiccup
        _r.log.warning("autostart live-apply failed (persisted; applies on restart): %s", exc)
        status = await asyncio.to_thread(manager.status, spec)

    # Reuse the GET payload shape (so the response carries `mechanism` — the
    # frontend reads it to pick the right toast after "enable instant start" and
    # to decide whether to keep showing the upgrade affordance).
    return {
        **_r._autostart_payload(enabled, caps, spec, status),
        "ok": True,
        "applied_live": applied_live,
        "persisted": persisted,
        "restart_required": False,
    }


# ---------------------------------------------------------------------------
# Background agents: what keeps running after the window closes
# (dodaios/core/background_service.py). GET reports the setting, the login mode
# and the work a quit would hand over right now; PUT changes either setting.
# ---------------------------------------------------------------------------


class BackgroundBody(BaseModel):
    keep_agents_running: bool | None = Field(default=None)
    background_only_at_login: bool | None = Field(default=None)
    persistent_server: bool | None = None
    server_url: str | None = Field(default=None, max_length=2048)

    @model_validator(mode="after")
    def check_server(self) -> BackgroundBody:
        if self.server_url and self.server_url.strip():
            from dodaios.core.server_endpoint import server_endpoint

            self.server_url = server_endpoint(self.server_url)
        return self


def _background_payload(request: Request) -> dict[str, object]:
    import sys as _sys

    from dodaios.core.background_service import SERVICE_FLAG, keep_running_enabled, work_from_state
    from dodaios.core.instance import current_instance

    cfg = _r._config(request)
    autostart_cfg = getattr(cfg, "autostart", None)
    background_cfg = getattr(cfg, "background", None)
    work = work_from_state(request.app.state)
    return {
        "keep_agents_running": keep_running_enabled(cfg),
        "persistent_server": bool(getattr(background_cfg, "persistent_server", False)),
        "server_url": str(getattr(background_cfg, "server_url", "") or ""),
        "running_as_server": bool(getattr(request.app.state, "agent_server_mode", False)),
        "background_only_at_login": bool(getattr(autostart_cfg, "background_only", False)),
        "autostart_enabled": bool(getattr(autostart_cfg, "enabled", True)),
        # This process IS the windowless service (a browser on its port).
        "running_as_service": SERVICE_FLAG in _sys.argv
        or bool(getattr(request.app.state, "agent_server_mode", False)),
        # Only the default app hands off; a dev instance stops with its window.
        "supported": current_instance().owns_ambient_duties
        or bool(getattr(request.app.state, "agent_server_mode", False)),
        "work": work.payload(),
    }


@router.get("/background")
def get_background(request: Request) -> dict[str, object]:
    return _r._background_payload(request)


@router.put("/background")
async def put_background(body: BackgroundBody, request: Request) -> dict[str, object]:
    from dodaios.core import config_writer

    cfg = _r._config(request)
    if body.persistent_server is not None or body.server_url is not None:
        section = getattr(cfg, "background", None)
        persistent = (
            body.persistent_server
            if body.persistent_server is not None
            else bool(getattr(section, "persistent_server", False))
        )
        origin = (
            body.server_url
            if body.server_url is not None
            else str(getattr(section, "server_url", "") or "")
        )
        await asyncio.to_thread(
            config_writer.set_agent_server,
            persistent=persistent,
            server_url=origin,
        )
        if section is not None:
            section.persistent_server = persistent
            section.server_url = origin
    if body.keep_agents_running is not None:
        value = bool(body.keep_agents_running)
        config_writer.set_background_keep_running(value)
        section = getattr(cfg, "background", None)
        if section is not None:
            try:
                section.keep_agents_running = value  # type: ignore[attr-defined]
            except Exception as exc:  # noqa: BLE001 — frozen model: the toml write still counts
                _r.log.debug("in-memory background.keep_agents_running update skipped: %s", exc)
    if body.background_only_at_login is not None:
        value = bool(body.background_only_at_login)
        config_writer.set_autostart_background_only(value)
        autostart_cfg = getattr(cfg, "autostart", None)
        if autostart_cfg is not None:
            try:
                autostart_cfg.background_only = value  # type: ignore[attr-defined]
            except Exception as exc:  # noqa: BLE001 — same as above
                _r.log.debug("in-memory autostart.background_only update skipped: %s", exc)
    if (
        body.background_only_at_login is not None
        or body.persistent_server is not None
        or body.server_url is not None
    ):
        enabled, _caps, manager, spec = _r._autostart_components(request)
        if enabled:
            # The login entry carries the mode in its command line; refresh it
            # now (user-initiated, so Windows may ask once to update its task).
            try:
                await asyncio.to_thread(manager.install, spec, interactive=True)
            except Exception as exc:  # noqa: BLE001 — persisted; the boot reconcile retries
                _r.log.warning("autostart refresh after a login-mode change failed: %s", exc)
    return _r._background_payload(request)


_OVERLAY_STYLES = OVERLAY_STYLES


class OverlayStyleBody(BaseModel):
    style: str = Field(..., min_length=1)
    persist: bool = Field(default=True, description="Persist as boot default in jarvis.toml")


@router.get("/overlay-style")
def get_overlay_style(request: Request) -> dict[str, object]:
    """Current on-screen overlay style + the selectable options."""
    cfg = _r._config(request)
    ui = getattr(cfg, "ui", None)
    current = getattr(ui, "orb_style", None) or "jarvis_bar"
    return {"style": current, "options": list(_r._OVERLAY_STYLES)}


@router.put("/overlay-style")
async def put_overlay_style(body: OverlayStyleBody, request: Request) -> dict[str, object]:
    """Switch the on-screen overlay (see ``dodaios.ui.overlay_styles``).

    Persists [ui].orb_style and live-swaps the running surface via the
    DesktopApp (app.state.desktop_app.swap_overlay). When no live app is
    reachable (headless), the choice is persisted and applies on restart.

    Legacy values from a not-yet-rebuilt client (``whisper_bar`` before the
    rename, ``orb`` before the procedural renderer was removed) are normalized
    rather than rejected.

    Only the default instance of the app answers this (``dodaios.core.instance``):
    a dev instance beside it draws no overlay, and both read ONE ``jarvis.toml``
    — a pick made there would silently change what the default app shows on its
    next restart (the 2026-08-23 "my bar is gone" case). It answers 409 and says
    where the switch lives instead.
    """
    style = _r.normalize_overlay_style(body.style)
    if style is None:
        raise HTTPException(status_code=400, detail=f"Unknown overlay style '{body.style.strip()}'")

    from dodaios.core.instance import current_instance

    instance = current_instance()
    if not instance.owns_ambient_duties:
        raise HTTPException(
            status_code=409,
            detail=(
                f"The on-screen overlay belongs to the default app; the {instance.label} "
                "instance draws none and does not change the shared setting. Switch the "
                "style in the regular Dodaios app."
            ),
        )

    # Best-effort in-memory cfg update so a later read agrees pre-restart.
    cfg = _r._config(request)
    ui = getattr(cfg, "ui", None)
    if ui is not None:
        try:
            ui.orb_style = style  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001 — frozen model is not an error
            _r.log.debug("in-memory orb_style update skipped: %s", exc)

    persisted = False
    if body.persist:
        try:
            from dodaios.core import config_writer

            config_writer.set_overlay_style(style)
            persisted = True
        except Exception as exc:  # noqa: BLE001
            _r.log.warning("overlay-style persist failed (live apply still attempted): %s", exc)

    applied_live = False
    detail = ""
    desktop = getattr(request.app.state, "desktop_app", None)
    swap = getattr(desktop, "swap_overlay", None)
    if callable(swap):
        try:
            # swap_overlay touches Tk (spawns a daemon thread) — keep it off the loop.
            result = await asyncio.to_thread(swap, style)
            applied_live = (
                bool(result.get("applied_live")) if isinstance(result, dict) else bool(result)
            )
        except Exception as exc:  # noqa: BLE001 — never fail the toggle on an apply hiccup
            _r.log.warning(
                "overlay-style live-apply failed (persisted; applies on restart): %s",
                exc,
                exc_info=True,
            )
            detail = f"The live switch failed; the style applies on restart. {_r.LOG_HINT}"

    return {
        "ok": True,
        "style": style,
        "persisted": persisted,
        "applied_live": applied_live,
        "restart_required": not applied_live,
        "detail": detail,
    }


# ---------------------------------------------------------------------------
# Custom system prompt (personalize-your-assistant feature). The user can
# replace the packaged JARVIS persona with their own Markdown and reset back to
# the default with one click. Stored as a sidecar file (data/custom_system_prompt.md);
# reset is a delete. No restart needed: _build_system_prompt reads the override
# fresh each turn, so a save/reset applies on the next message.
# ---------------------------------------------------------------------------


class SystemPromptBody(BaseModel):
    # The full Markdown system prompt. Whitespace-only is rejected (a blank
    # persona would strip Jarvis of its instructions) — to clear, DELETE instead.
    content: str = Field(..., min_length=1)


def _system_prompt_payload() -> dict[str, object]:
    from dodaios.brain import persona_loader

    content = persona_loader.load_effective_persona_prompt()
    return {
        "content": content,
        "is_custom": persona_loader.has_custom_prompt(),
        "default": persona_loader.default_persona_prompt(),
        "char_count": len(content),
    }


@router.get("/system-prompt")
def get_system_prompt() -> dict[str, object]:
    """Current effective system prompt + the packaged default (for reset)."""
    return _r._system_prompt_payload()


@router.put("/system-prompt")
def put_system_prompt(body: SystemPromptBody) -> dict[str, object]:
    """Save a custom system prompt. Applies on the next turn (no restart)."""
    from dodaios.brain import persona_loader

    if not body.content.strip():
        raise HTTPException(
            status_code=400,
            detail="System prompt must not be empty. Use reset to restore the default.",
        )
    try:
        persona_loader.save_custom_prompt(body.content)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Could not save: {exc}") from exc

    return {"ok": True, "restart_required": False, **_r._system_prompt_payload()}


@router.delete("/system-prompt")
def delete_system_prompt() -> dict[str, object]:
    """Reset to the packaged default by removing the custom override."""
    from dodaios.brain import persona_loader

    removed = persona_loader.reset_custom_prompt()
    return {
        "ok": True,
        "removed": removed,
        "restart_required": False,
        **_r._system_prompt_payload(),
    }


# ---------------------------------------------------------------------------
# Agent instructions (personal standing-instructions file — an AGENTS.md /
# CLAUDE.md equivalent). The user writes personal preferences here; the file is
# named after the assistant (e.g. Ruben.md) and injected into the brain system
# prompt as a block distinct from the persona. No restart needed: the brain reads
# it fresh each turn, so a save/reset applies on the next message.
# ---------------------------------------------------------------------------


class AgentInstructionsBody(BaseModel):
    # The full Markdown. Whitespace-only is rejected (to clear, DELETE instead).
    content: str = Field(..., min_length=1)


def _agent_instructions_payload(request: Request) -> dict[str, object]:
    from dodaios.brain import agent_instructions

    cfg = _r._config(request)
    content = agent_instructions.read_agent_instructions(cfg)
    exists = content is not None
    content = content or ""
    return {
        "content": content,
        "exists": exists,
        "filename": agent_instructions.instructions_filename(cfg),
        "template": agent_instructions.seed_template(cfg),
        "char_count": len(content),
    }


@router.get("/agent-instructions")
def get_agent_instructions(request: Request) -> dict[str, object]:
    """Current agent instructions + the dynamic filename + a starter template."""
    return _r._agent_instructions_payload(request)


@router.put("/agent-instructions")
def put_agent_instructions(body: AgentInstructionsBody, request: Request) -> dict[str, object]:
    """Save the user's standing instructions. Applies on the next turn (no restart)."""
    from dodaios.brain import agent_instructions

    if not body.content.strip():
        raise HTTPException(
            status_code=400,
            detail="Instructions must not be empty. Use reset to clear them.",
        )
    try:
        agent_instructions.save_agent_instructions(_r._config(request), body.content)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Could not save: {exc}") from exc

    return {"ok": True, "restart_required": False, **_r._agent_instructions_payload(request)}


@router.delete("/agent-instructions")
def delete_agent_instructions(request: Request) -> dict[str, object]:
    """Clear the user's standing instructions by deleting the file."""
    from dodaios.brain import agent_instructions

    removed = agent_instructions.reset_agent_instructions(_r._config(request))
    return {
        "ok": True,
        "removed": removed,
        "restart_required": False,
        **_r._agent_instructions_payload(request),
    }


# ---------------------------------------------------------------------------
# Agent brief wishes: how the person wants Dodaios to brief its agents ("I
# approve every PR myself", "always with tests"). Without any, a brief lets the
# agent finish: it checks its own work and, with tests and CI green, pushes and
# merges. Set here from Settings or by the assistant (agent-briefs-set) when the
# person says it in the chat. No restart: every brief reads them fresh.
# ---------------------------------------------------------------------------


class AgentBriefsBody(BaseModel):
    # The whole list, one wish per line, in the person's words. Empty clears it.
    wishes: str = Field(default="", max_length=8_000)


def _agent_briefs_payload() -> dict[str, object]:
    from dodaios.core.agent_brief import REAL_LIMITS, SHIP_DEFAULT
    from dodaios.core.brief_wishes import MAX_WISHES_CHARS, read_wishes

    wishes = read_wishes()
    return {
        "wishes": wishes,
        "is_custom": bool(wishes),
        "default": SHIP_DEFAULT,
        "limits": REAL_LIMITS,
        "char_count": len(wishes),
        "max_chars": MAX_WISHES_CHARS,
        # What the person's own words stand for, per project, as the assistant
        # learned it while briefing (``dodaios.briefs.glossary``).
        "glossary": _r._brief_glossary(),
    }


def _brief_glossary() -> list[dict[str, object]]:
    from dodaios.briefs import glossary

    try:
        return glossary.all_projects()
    except Exception:  # noqa: BLE001 - the wishes are shown without the glossary
        _r.log.warning("agent briefs: glossary not readable", exc_info=True)
        return []


class BriefGlossaryWord(BaseModel):
    # The project as the glossary names it, and the word to forget.
    project: str = Field(default="", max_length=400)
    said: str = Field(min_length=1, max_length=200)


@router.get("/agent-briefs")
def get_agent_briefs() -> dict[str, object]:
    """The person's standing wishes for agent briefs, the default and the limits that stay."""
    return _r._agent_briefs_payload()


@router.put("/agent-briefs")
def put_agent_briefs(body: AgentBriefsBody) -> dict[str, object]:
    """Replace the whole list of wishes; an empty list goes back to the default."""
    from dodaios.core.brief_wishes import save_wishes

    try:
        save_wishes(body.wishes)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Could not save: {exc}") from exc
    return {"ok": True, "restart_required": False, **_r._agent_briefs_payload()}


@router.delete("/agent-briefs")
def delete_agent_briefs() -> dict[str, object]:
    """Back to the default: remove every wish."""
    from dodaios.core.brief_wishes import reset_wishes

    removed = reset_wishes()
    return {"ok": True, "removed": removed, "restart_required": False, **_r._agent_briefs_payload()}


@router.post("/agent-briefs/glossary/unlearn")
def unlearn_brief_glossary_word(body: BriefGlossaryWord) -> dict[str, object]:
    """Forget what one of the person's words stands for in one project.

    A word learned wrong is learned again with the next brief, so this is no
    destructive step and takes no confirmation.
    """
    from dodaios.briefs import glossary

    try:
        removed = glossary.forget_in_project(body.project, body.said)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Could not save: {exc}") from exc
    return {"ok": True, "removed": removed, **_r._agent_briefs_payload()}


async def _running_mission_summaries(manager: object, ids: list[str]) -> list[dict[str, str]]:
    """``[{id, title}]`` for the given in-flight mission ids (title = prompt[:80]).

    Best-effort: a missing manager or a per-mission lookup failure degrades to an
    empty title rather than blocking the guard from reporting the id at all.
    """
    summaries: list[dict[str, str]] = []
    get = getattr(manager, "mission", None)
    for mid in ids:
        title = ""
        if callable(get):
            try:
                view = await get(mid)
                title = (getattr(view, "prompt", "") or "").strip()[:80]
            except Exception as exc:  # noqa: BLE001 — never block a restart on this
                _r.log.debug("restart guard: prompt lookup failed for %s: %s", mid, exc)
        summaries.append({"id": mid, "title": title})
    return summaries


async def _run_off_pool(fn: Callable[[], object]) -> object:
    """Run a quick blocking callable on a fresh, dedicated thread.

    Deliberately does NOT use ``asyncio.to_thread`` / the shared default
    ``ThreadPoolExecutor``. A restart is the app's recovery path and must keep
    working precisely *when the app is unhealthy* — including when that shared
    pool is exhausted by un-cancellable hung threads.

    Forensic 2026-06-29: the custom-wake ctranslate2 transcription hung inside
    C code; its 8 s ``asyncio.timeout`` cancelled only the *await*, abandoning
    the pool thread mid-call (a running thread can't be killed in Python). The
    8 s re-poll storm leaked one default-pool worker every cycle until every
    worker was wedged, so ``await asyncio.to_thread(request_restart)`` queued
    behind the dead pool forever — the restart POST never returned and the
    button spun "Restarting…" with the window still up. A dedicated thread is
    immune to that starvation. Cross-platform: pool exhaustion hits any host
    (a slow CPU-only Whisper on a VPS reaches the same wall as a stuck GPU one).
    """
    loop = asyncio.get_running_loop()
    fut: asyncio.Future[object] = loop.create_future()

    def _runner() -> None:
        try:
            result = fn()
        except BaseException as exc:  # noqa: BLE001 — relay verbatim to the awaiter
            loop.call_soon_threadsafe(_resolve, fut.set_exception, exc)
        else:
            loop.call_soon_threadsafe(_resolve, fut.set_result, result)

    def _resolve(setter: Callable[[object], None], value: object) -> None:
        if not fut.done():  # awaiter may have been cancelled meanwhile
            setter(value)

    _r.threading.Thread(target=_runner, name="jarvis-restart-trigger", daemon=True).start()
    return await fut


@router.post(
    "/restart-app",
    dependencies=[Depends(require_local_admin)],
    openapi_extra={"x-jarvis-dangerous": True},
)
async def restart_app(request: Request, force: bool = False) -> dict[str, object]:
    """Cleanly self-restart the desktop app.

    Delivers a pending overlay-style change (bar <-> voice orb) that cannot be
    applied live (BUG-031) without the user closing + reopening by hand. The
    DesktopApp spawns a detached relauncher and quits ~0.8 s later, so this
    request returns 200 first. Returns 503 on a headless host (no window).

    Control/API callers are rejected even with ``force=true``: a coding agent
    cannot prove human presence, and restarting destroys every Agentic-IDE
    terminal in the process. Only an explicit desktop-UI click may enter the
    restart path.

    Mission guard: an app restart kills every in-flight mission (the process and
    its worker Job-Objects die). That is the dominant cause of "aborted" missions
    — a healthy-but-quiet worker looks like a hang, the app gets restarted, and
    the run is lost (forensic: 102 crash_recovery / app_shutdown deaths, all
    during active use, none correlated with system Standby). So unless the caller
    passes ``force=true``, a restart while missions run is refused with HTTP 409
    and the live mission list, letting the UI/CLI confirm before the kill. This
    protects every interactive restart source at once: TopBar and taskbar
    settings. Control clients are refused before this guard.
    """
    _r.require_interactive_desktop_action(request, action="restart")
    if not force:
        kontrollierer = getattr(request.app.state, "kontrollierer", None)
        list_running = getattr(kontrollierer, "running_mission_ids", None)
        running = list(list_running()) if callable(list_running) else []
        if running:
            manager = getattr(request.app.state, "mission_manager", None)
            try:
                # A wedged mission manager (the very state a user restarts to
                # escape) must not hang the guard — bound the title lookup and
                # fall back to id-only summaries so the 409 still reaches the UI.
                missions = await asyncio.wait_for(
                    _r._running_mission_summaries(manager, running), timeout=2.0
                )
            except TimeoutError:
                missions = [{"id": mid, "title": ""} for mid in running]
            raise HTTPException(
                status_code=409,
                detail={"error": "missions_running", "missions": missions},
            )

    desktop = getattr(request.app.state, "desktop_app", None)
    fn = getattr(desktop, "request_restart", None)
    if not callable(fn):
        raise HTTPException(status_code=503, detail="self-restart unavailable on this host")
    _r.log.info("Desktop restart requested through settings route (force=%s)", force)
    # Off the shared default pool — a restart must survive a pool exhausted by
    # hung threads (see ``_run_off_pool``). ``asyncio.to_thread`` would queue
    # behind the dead pool and hang the POST forever.
    scheduled = await _r._run_off_pool(fn)
    if not scheduled:
        raise HTTPException(status_code=503, detail="no desktop window to restart")
    return {"ok": True, "restarting": True}


@router.get("/input-isolation", summary="Can other apps type into this window?")
def get_input_isolation() -> dict[str, object]:
    """Report whether outside input software can reach this app's window.

    Third-party dictation and speech-to-text tools, text expanders, clipboard
    managers, and password-manager auto-type all inject synthetic keystrokes
    into the focused window and locate the field through the OS accessibility
    tree. Windows blocks BOTH for any window owned by a higher-integrity
    process — so while this app runs elevated they appear to do nothing here
    while still working in every other app, with no error anywhere (Windows
    does not report a UIPI drop to the sender).

    Deliberately cheap, uncached, and unauthenticated-safe: it reads only this
    process's own privilege state, so the desktop UI can poll it on mount.
    """
    from dodaios.platform.input_isolation import describe_input_isolation

    return describe_input_isolation().to_dict()


@router.post(
    "/restart-unelevated",
    summary="Restart the app without administrator rights",
    openapi_extra={"x-jarvis-dangerous": True},
)
async def restart_unelevated(request: Request, force: bool = False) -> dict[str, object]:
    """Restart the desktop app stripped of its administrator rights.

    The repair for the condition ``GET /input-isolation`` reports: elevation
    survives every ordinary in-app restart, so a plain restart cannot escape it.
    This relaunches through the elevated token's filtered companion token, which
    lands the fresh window at the same privilege level as any normally-started
    app — and back within reach of the user's dictation software.

    Refuses with 409 when the app is not elevated (nothing to repair) or when
    privileges cannot be dropped on this account, and in that case the app stays
    UP: a restart that never returns is worse than the problem being fixed.
    Honours the same running-mission guard as ``/restart-app``.
    """
    _r.require_interactive_desktop_action(request, action="restart")

    from dodaios.platform.input_isolation import describe_input_isolation

    report = describe_input_isolation()
    if not report.can_restart_unelevated:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "not_elevated" if not report.blocked else "cannot_drop_privileges",
                "report": report.to_dict(),
            },
        )

    if not force:
        kontrollierer = getattr(request.app.state, "kontrollierer", None)
        list_running = getattr(kontrollierer, "running_mission_ids", None)
        running = list(list_running()) if callable(list_running) else []
        if running:
            manager = getattr(request.app.state, "mission_manager", None)
            try:
                missions = await asyncio.wait_for(
                    _r._running_mission_summaries(manager, running), timeout=2.0
                )
            except TimeoutError:
                missions = [{"id": mid, "title": ""} for mid in running]
            raise HTTPException(
                status_code=409,
                detail={"error": "missions_running", "missions": missions},
            )

    desktop = getattr(request.app.state, "desktop_app", None)
    fn = getattr(desktop, "request_unelevated_restart", None)
    if not callable(fn):
        raise HTTPException(status_code=503, detail="self-restart unavailable on this host")
    # Same off-pool dispatch as /restart-app: a restart must survive a default
    # thread pool exhausted by hung threads.
    scheduled, detail = await _r._run_off_pool(fn)
    if not scheduled:
        raise HTTPException(
            status_code=409,
            detail={"error": "deescalation_failed", "message": detail},
        )
    return {"ok": True, "restarting": True, "unelevated": True}


class OpenExternalBody(BaseModel):
    url: str = Field(min_length=1, max_length=4096)


@router.post("/open-external")
async def open_external(body: OpenExternalBody) -> dict[str, object]:
    """Open an ``http(s)`` URL in the user's real default browser.

    The desktop shell embeds WebView2, which silently drops ``window.open`` /
    ``target="_blank"`` — so OAuth-authorize and token-creation pages never
    reached the browser and plugin connect appeared to "do nothing". The
    frontend calls this only when it detects the embedded shell (``window
    .__JARVIS_TOKEN``); a real browser tab opens the URL itself. Returns
    ``{"opened": false}`` on a headless host (no display) so the caller can
    fall back to ``window.open``.

    Scheme is validated to ``http``/``https`` here AND in ``open_url`` so no
    ``file:``/``javascript:``/app-protocol URL can ever be launched.
    """
    from urllib.parse import urlparse

    parsed = urlparse(body.url)
    if parsed.scheme.lower() not in ("http", "https"):
        raise HTTPException(status_code=400, detail="only http/https URLs may be opened")
    from dodaios.platform.open_path import open_url

    opened = await asyncio.to_thread(open_url, body.url)
    # Pairing and OAuth URLs may carry one-time credentials in their fragments.
    _r.log.info("open-external: opened=%s host=%s", opened, parsed.hostname)
    return {"opened": bool(opened)}


class ResolvePathBody(BaseModel):
    path: str = Field(min_length=1, max_length=4096)
    cwd: str | None = Field(default=None, max_length=4096)
    folders: list[str] | None = Field(default=None, max_length=10)


class OpenPathBody(ResolvePathBody):
    opener: str | None = Field(default=None, max_length=64)


def _project_entries_for_open(folder: Path, query: str) -> list[str]:
    """Bounded project index lookup for shortened or bare chat file links."""
    from dodaios.agent_chat import typeahead

    items = typeahead.file_suggestions(folder, query, limit=1000, include_ignored=True)
    return [item.value for item in items if item.kind in ("file", "folder")]


def _sanitized_folders(folders: list[str] | None) -> tuple[str, ...]:
    if not folders:
        return ()
    return tuple(f for f in folders if isinstance(f, str) and 0 < len(f) <= 4096)


@router.get("/file-launchers")
async def get_file_launchers(request: Request) -> dict[str, object]:
    """Desktop file-manager availability and featured code editors for file menus."""
    if not bool(getattr(request.app.state, "native_file_actions", False)):
        return {"file_manager": False, "editors": []}
    from dodaios.ui.web import outputs_routes

    editors = await asyncio.to_thread(outputs_routes.featured_editor_launchers)
    return {"file_manager": True, "editors": editors}


@router.post("/resolve-path")
async def resolve_local_path(body: ResolvePathBody, request: Request) -> dict[str, object]:
    """Resolve a chat file link to its real path.

    Desktop-only, using the same rules as ``/open-path``. Used
    by right-click file menus so Copy path copies the actual nested file path
    and Open is offered only when the OS default handler is allowed.
    """
    if not bool(getattr(request.app.state, "native_file_actions", False)):
        raise HTTPException(status_code=404, detail="native-file-actions-disabled")
    from dodaios.platform.open_path import (
        ChatOpenRejected,
        is_program_like,
        prepare_chat_open,
    )

    folders = _r._sanitized_folders(body.folders)

    def resolve_target() -> dict[str, object]:
        target = prepare_chat_open(
            body.path,
            cwd=body.cwd,
            folders=folders,
            project_lookup=_r._project_entries_for_open,
            allow_programs=True,
        )
        return {
            "path": str(target),
            "can_open_default": not is_program_like(target),
            "is_dir": target.is_dir(),
        }

    try:
        return await asyncio.to_thread(resolve_target)
    except ChatOpenRejected as exc:
        status = 404 if exc.reason == "not-found" else 400
        raise HTTPException(status_code=status, detail=exc.reason) from exc


@router.post("/open-path")
async def open_local_path(body: OpenPathBody, request: Request) -> dict[str, object]:
    """Open or reveal a local file or folder from a chat link on the desktop.

    The desktop window is a web view. Following a file or folder address there
    reloads the app, so chat asks this route to open it instead. Only an
    existing file or folder on this computer is opened. Programs and scripts
    are refused for OS-default opens. A headless host has no native file
    actions and returns 404.
    """
    if not bool(getattr(request.app.state, "native_file_actions", False)):
        raise HTTPException(status_code=404, detail="native-file-actions-disabled")
    from dodaios.platform.open_path import (
        ChatOpenRejected,
        open_file,
        open_file_with,
        prepare_chat_open,
        reveal_in_folder,
    )

    opener = (body.opener or "default").strip()
    folders = _r._sanitized_folders(body.folders)

    def checked_target() -> Path:
        return prepare_chat_open(
            body.path,
            cwd=body.cwd,
            folders=folders,
            project_lookup=_r._project_entries_for_open,
            allow_programs=opener != "default",
        )

    try:
        target = await asyncio.to_thread(checked_target)
    except ChatOpenRejected as exc:
        status = 404 if exc.reason == "not-found" else 400
        raise HTTPException(status_code=status, detail=exc.reason) from exc
    if opener == "default":
        opened = await asyncio.to_thread(open_file, target)
    elif opener == "reveal":
        opened = await asyncio.to_thread(reveal_in_folder, target)
    else:
        from dodaios.ui.web import outputs_routes

        if opener not in {oid for oid, _ in outputs_routes._OPENER_EDITORS}:
            raise HTTPException(status_code=400, detail="unknown-opener")
        resolved = await asyncio.to_thread(outputs_routes._resolve_opener, opener)
        if resolved is None:
            raise HTTPException(status_code=409, detail="editor-not-installed")
        kind, value = resolved
        opened = await asyncio.to_thread(open_file_with, target, kind, value)
    _r.log.info("open-path: opener=%s opened=%s path=%s", opener, opened, target)
    return {"opened": bool(opened)}
