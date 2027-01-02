"""Realtime voice, reply and interface language, appearance, music and speech languages."""

from __future__ import annotations

import asyncio
import sys

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from dodaios.core.config import RECOGNITION_LANGUAGE_CHOICES, SUBTITLE_LANGUAGE_CHOICES
from dodaios.ui.web import settings_routes as _r

router = APIRouter()


def _is_macos() -> bool:
    """True on macOS. A seam so tests do not patch ``sys.platform`` for the whole process:
    a global patch makes a first-time import of a third-party package take the wrong
    platform branch (numpy calls ``os.uname`` when it sees ``linux``, which Windows lacks)."""
    return sys.platform == "darwin"


def _realtime_available_provider(cfg: object) -> str | None:
    """Reachable realtime provider name for ``cfg``, or ``None``.

    Realtime ships as a public optional capability. Import it lazily so a
    minimal or headless install without the module still boots and reports the
    feature as unavailable instead of taking the settings API down. When the
    module is installed, delegate provider resolution unchanged.
    """
    try:
        from dodaios.realtime.factory import realtime_available_provider
    except ImportError:  # Optional realtime support degrades to no available provider.
        return None
    return realtime_available_provider(cfg)


def _realtime_requires_webrtc_offer(cfg: object) -> bool:
    """Whether the resolved adapter needs browser SDP, or false when absent."""
    try:
        from dodaios.realtime.factory import realtime_requires_webrtc_offer
    except ImportError:  # Optional subscription transport degrades to no WebRTC requirement.
        return False
    return realtime_requires_webrtc_offer(cfg)


def _webrtc_start_event_required(cfg: object) -> bool:
    from dodaios.realtime.factory import realtime_webrtc_start_event_required

    return realtime_webrtc_start_event_required(cfg)


#: Surface floor for the realtime start budget. Only ever RAISED by a
#: provider's declared need — never lowered — so a browser that cannot reach
#: the capability probe still behaves exactly as it always did.
_REALTIME_SURFACE_HANDSHAKE_FLOOR_S = 20.0


def _realtime_handshake_budget_s(cfg: object) -> float:
    """Longest declared realtime handshake, or the historical surface floor.

    The browser gave every start attempt a fixed 20 s. That is shorter than the
    subscription transport's declared 45 s budget and its documented 15-25 s
    cold start, so a cold subscription call could be reported as a timed-out
    connection while the backend was still legitimately negotiating.
    """
    try:
        from dodaios.realtime.factory import realtime_handshake_budget_s
    except ImportError:  # Optional realtime support keeps the historical floor.
        return _r._REALTIME_SURFACE_HANDSHAKE_FLOOR_S
    try:
        declared = float(realtime_handshake_budget_s(cfg))
    except Exception:  # noqa: BLE001 — a probe failure must not break the screen
        _r.log.debug("Realtime handshake-budget probe failed", exc_info=True)
        return _r._REALTIME_SURFACE_HANDSHAKE_FLOOR_S
    return max(_r._REALTIME_SURFACE_HANDSHAKE_FLOOR_S, declared)


async def _realtime_transport_offer_ready(required: bool) -> bool | None:
    """Return desktop offer readiness, or ``None`` when no offer is required."""
    if not required:
        return None
    try:
        from dodaios.realtime.offer_broker import (
            get_realtime_transport_offer_broker,
        )
    except ImportError:  # Optional realtime support is absent on a minimal install.
        return False
    broker = get_realtime_transport_offer_broker()
    return await broker.pending_count() > 0


class ReplyLanguageBody(BaseModel):
    language: str = Field(..., min_length=1)
    persist: bool = Field(default=True, description="Persist as boot default in jarvis.toml")


def _require_brain(request: Request):
    brain = getattr(request.app.state, "brain", None)
    if brain is None or not hasattr(brain, "set_reply_language"):
        raise HTTPException(
            status_code=503,
            detail="Brain manager not available (likely headless mode)",
        )
    return brain


@router.get("/reply-language")
def get_reply_language(request: Request) -> dict[str, object]:
    brain = _r._require_brain(request)
    return {
        "language": getattr(brain, "reply_language", "auto"),
        "options": list(_r.SUPPORTED_REPLY_LANGUAGES),
    }


@router.put("/reply-language")
def put_reply_language(body: ReplyLanguageBody, request: Request) -> dict[str, object]:
    brain = _r._require_brain(request)

    # The BrainManager owns validation (single source of truth). An unknown
    # code raises ValueError → surface as 400, live state untouched.
    try:
        brain.set_reply_language(body.language)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    lang = brain.reply_language

    # Best-effort in-memory cfg update so a later cfg read agrees.
    cfg = getattr(request.app.state, "config", None) or getattr(request.app.state, "cfg", None)
    if cfg is not None and getattr(cfg, "brain", None) is not None:
        try:
            cfg.brain.reply_language = lang  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001 — frozen model is not an error
            _r.log.debug("in-memory cfg.brain.reply_language update skipped: %s", exc)

    # Persist as boot default. Best-effort: a read-only / locked jarvis.toml
    # must not break the live switch that already succeeded above.
    persisted = False
    if body.persist:
        try:
            from dodaios.core import config_writer
            from dodaios.core.config import resolve_config_path

            config_writer.set_reply_language(lang, path=resolve_config_path())
            persisted = True
        except Exception as exc:  # noqa: BLE001
            _r.log.warning("reply-language persist failed (live switch still applied): %s", exc)

    # Gemini fixes its system instruction at connect time, while other
    # providers may already be generating the current turn. A controlled
    # reconnect is the only provider-neutral way to make the new reply policy
    # authoritative immediately for an active desktop Realtime call.
    from dodaios.ui.web.voice_runtime import reconnect_realtime

    session_restarted = reconnect_realtime(request, reason=f"reply_language:{lang}")
    return {
        "ok": True,
        "language": lang,
        "persisted": persisted,
        "session_restarted": session_restarted,
    }


# ---------------------------------------------------------------------------
# Voice call status. Calls run only on realtime speech-to-speech providers;
# GET reports which provider a call would use, its readiness and the state of
# a running call. The path keeps its historical name for existing clients.
# ---------------------------------------------------------------------------


def _realtime_provider_display(
    cfg: object, provider_id: str | None
) -> tuple[str | None, str | None, str | None]:
    """Provider label plus model id/label for the resolved realtime provider.

    The label comes from the provider registry; the model is the pin in
    ``[brain.providers.<id>].model``, resolved to the curated catalog's default
    (always FIRST in its list) when unset — the same value an idle realtime
    session would actually connect with. Both are best-effort cosmetics: any
    failure degrades to ``None`` rather than breaking the status endpoint.
    """
    if not provider_id:
        return None, None, None
    label: str | None = None
    try:
        from dodaios.ui.web.provider_spec import get_spec

        spec = get_spec(provider_id)
        label = getattr(spec, "label", None) or None
    except Exception:  # noqa: BLE001 — label is cosmetic, never fatal
        label = None
    model: str | None = None
    try:
        providers = getattr(getattr(cfg, "brain", None), "providers", None)
        pc = providers.get(provider_id) if isinstance(providers, dict) else None
        model = (getattr(pc, "model", None) or "") if pc is not None else ""
        if not model:
            from dodaios.brain.model_catalog import REALTIME_MODELS

            entries = REALTIME_MODELS.get(provider_id) or ()
            model = entries[0].id if entries else ""
        model = model or None
    except Exception:  # noqa: BLE001 — model is cosmetic, never fatal
        model = None
    return label, model, _r._realtime_model_label(provider_id, model)


def _realtime_model_label(provider_id: str | None, model: str | None) -> str | None:
    """Return a curated display label while preserving unknown future ids."""
    if not provider_id or not model:
        return None
    try:
        from dodaios.brain.model_catalog import REALTIME_MODELS

        for entry in REALTIME_MODELS.get(provider_id) or ():
            if entry.id == model:
                return entry.label
    except Exception:  # noqa: BLE001 — display cosmetics must never break status
        _r.log.debug("Realtime model label lookup failed", exc_info=True)
    return model


@router.get("/voice-mode")
async def get_voice_mode(request: Request) -> dict[str, object]:
    from dodaios.realtime.factory import realtime_browser_audio

    cfg = getattr(request.app.state, "config", None) or getattr(request.app.state, "cfg", None)
    # Cross-family (AP-22): resolved via the SAME ordering the realtime
    # session factory uses, so this never disagrees with what a call would
    # actually build. External-login adapters may need a bounded CLI status
    # probe; keep that subprocess off the event loop so a settings poll cannot
    # punch a hole in live audio playback.
    prov = await asyncio.to_thread(_r._realtime_available_provider, cfg)
    realtime_available = prov is not None
    realtime_availability_pending = False
    requires_webrtc_offer = await asyncio.to_thread(_r._realtime_requires_webrtc_offer, cfg)
    # Capability, not a provider id (AP-21): the surface must not call a start
    # attempt dead while the backend is still inside a budget it declared.
    handshake_budget_s = await asyncio.to_thread(_r._realtime_handshake_budget_s, cfg)
    # Without a pin the answer follows the first credential-ready provider,
    # which reads credentials — off the loop like the lookups above.
    desktop_renderer = None
    if request.query_params.get("surface") == "desktop":
        desktop_app = getattr(request.app.state, "desktop_app", None)
        renderer_getter = getattr(desktop_app, "realtime_audio_renderer", None)
        if callable(renderer_getter):
            try:
                desktop_renderer = renderer_getter()
            except Exception as exc:  # noqa: BLE001 - capability probe must not break settings
                _r.log.warning(
                    "Embedded audio renderer probe failed (%s); using provider default.",
                    type(exc).__name__,
                )
    browser_audio = await asyncio.to_thread(
        realtime_browser_audio, cfg, desktop_renderer=desktop_renderer
    )
    transport_offer_ready = (
        None if browser_audio else await _r._realtime_transport_offer_ready(requires_webrtc_offer)
    )
    transport_offer_detail: str | None = None
    if requires_webrtc_offer and not browser_audio:
        transport_offer_detail = str(
            getattr(request.app.state, "realtime_transport_broker_error", "")
            or (
                "Embedded desktop WebRTC offer is ready."
                if transport_offer_ready
                else "Waiting for the embedded desktop WebRTC offer."
            )
        )
    prov_label, prov_model, prov_model_label = _r._realtime_provider_display(cfg, prov)
    from dodaios.ui.web.voice_runtime import voice_engine_status

    runtime = voice_engine_status(request)
    session_provider = str(runtime.get("active_session_provider", "") or "")
    session_model = str(runtime.get("active_session_model", "") or "")
    return {
        "realtime_available": realtime_available,
        "realtime_availability_pending": realtime_availability_pending,
        "requires_webrtc_offer": requires_webrtc_offer,
        "webrtc_start_event_required": _r._webrtc_start_event_required(cfg),
        "browser_audio": browser_audio,
        "handshake_budget_s": handshake_budget_s,
        "transport_offer_ready": transport_offer_ready,
        "transport_offer_detail": transport_offer_detail,
        "active_provider": prov,
        # Sidebar-footer display fields: the pretty provider name + the model
        # an idle realtime session would use (configured pin or catalog
        # default). A RUNNING session's live values are the separate
        # active_session_* fields below.
        "active_provider_label": prov_label,
        "active_model": prov_model,
        "active_model_label": prov_model_label,
        "session_active": bool(runtime.get("session_active", False)),
        "active_session_provider": session_provider,
        "active_session_model": session_model,
        "active_session_model_label": _r._realtime_model_label(session_provider, session_model),
        "transitioning": bool(runtime.get("transitioning", False)),
        # Why the last realtime start attempt failed ({provider, message, at}
        # or null): rendered by the surfaces when a connecting window closes
        # without a session instead of a silent fall-back to "idle".
        "last_start_error": runtime.get("last_start_error"),
    }


# ----------------------------------------------------------------------
# Team / hosted-proxy mode ([team_proxy]) — 2026-06-20 team-proxy spec §4.
# One global switch: when enabled with a url, every provider not in
# local_providers is routed through {url}/p/<id> with the per-user team token
# instead of a real vendor key. The token is a secret (slot team_proxy_token),
# stored via the normal /secrets route — never written to jarvis.toml here.
# ----------------------------------------------------------------------
class TeamProxyBody(BaseModel):
    enabled: bool = False
    url: str = ""
    local_providers: list[str] = Field(default_factory=list)


def _resolve_cfg(request: Request):
    return getattr(request.app.state, "config", None) or getattr(request.app.state, "cfg", None)


@router.get("/team-proxy")
def get_team_proxy(request: Request) -> dict[str, object]:
    from dodaios.core import config as cfg_mod

    conf = _r._resolve_cfg(request) or cfg_mod.load_config()
    tp = conf.team_proxy
    token_set = bool(cfg_mod.get_secret("team_proxy_token", "TEAM_PROXY_TOKEN"))
    return {
        "enabled": bool(tp.enabled),
        "url": tp.url or "",
        "local_providers": list(tp.local_providers),
        "token_configured": token_set,
    }


@router.put("/team-proxy")
def put_team_proxy(body: TeamProxyBody, request: Request) -> dict[str, object]:
    url = (body.url or "").strip()
    if body.enabled and not url:
        raise HTTPException(status_code=400, detail="Team mode requires a proxy url.")

    # Best-effort in-memory update so a later cfg read this session agrees. A
    # provider already holding a cached client keeps its endpoint until rebuilt
    # (provider switch / restart) — only new provider instances pick this up.
    conf = _r._resolve_cfg(request)
    if conf is not None and getattr(conf, "team_proxy", None) is not None:
        try:
            conf.team_proxy.enabled = bool(body.enabled)
            conf.team_proxy.url = url or None
            conf.team_proxy.local_providers = list(body.local_providers)
        except Exception as exc:  # noqa: BLE001 — frozen model is not an error
            _r.log.debug("in-memory team_proxy update skipped: %s", exc)

    persisted = False
    try:
        from dodaios.core import config_writer

        config_writer.set_team_proxy(bool(body.enabled), url, list(body.local_providers))
        persisted = True
    except Exception as exc:  # noqa: BLE001 — a locked/read-only toml must not 500
        _r.log.warning("team-proxy persist failed: %s", exc)

    return {
        "ok": True,
        "enabled": bool(body.enabled),
        "url": url,
        "local_providers": list(body.local_providers),
        "persisted": persisted,
    }


# ----------------------------------------------------------------------
# Interface (display) language — what the user SEES (every label/button).
# Distinct from the reply language. The frontend used to keep this only in
# localStorage; giving it a backend home lets a voice command / the Control API
# change it and the open UI switch live (a UiLanguageChanged event is forwarded
# over /ws). Key-free same-origin route, like reply-language.
# ----------------------------------------------------------------------

_UI_LANGUAGES: tuple[str, ...] = ("en", "de", "es", "pt", "zh")


class UiLanguageBody(BaseModel):
    language: str = Field(..., min_length=1)
    persist: bool = Field(default=True, description="Persist as boot default in jarvis.toml")


def _current_ui_language(request: Request) -> str:
    # Read fresh from disk so a value just written by voice/the Control API is
    # reflected; fall back to the boot config, then the "en" default.
    try:
        from dodaios.core.config import load_config

        return str(getattr(load_config().ui, "language", "en"))
    except Exception as exc:  # noqa: BLE001 — never 500 a settings read
        _r.log.debug("ui-language fresh read failed, using boot config: %s", exc)
    cfg = getattr(request.app.state, "config", None)
    return str(getattr(getattr(cfg, "ui", None), "language", "en"))


@router.get("/ui-language")
def get_ui_language(request: Request) -> dict[str, object]:
    return {"language": _r._current_ui_language(request), "options": list(_r._UI_LANGUAGES)}


@router.put("/ui-language")
async def put_ui_language(body: UiLanguageBody, request: Request) -> dict[str, object]:
    lang = (body.language or "").strip().lower()
    if lang not in _r._UI_LANGUAGES:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown UI language {body.language!r} (allowed: {list(_r._UI_LANGUAGES)})",
        )

    persisted = False
    if body.persist:
        try:
            from dodaios.core import config_writer
            from dodaios.core.config import resolve_config_path

            # Honour JARVIS_CONFIG (cloud-first) so the write lands in the same
            # file load_config reads — no desktop/VPS split-brain.
            config_writer.set_ui_language(lang, path=resolve_config_path())
            persisted = True
        except Exception as exc:  # noqa: BLE001 — persist is best-effort
            _r.log.warning("ui-language persist failed: %s", exc)

    cfg = getattr(request.app.state, "config", None)
    if cfg is not None and getattr(cfg, "ui", None) is not None:
        try:
            cfg.ui.language = lang  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001 — frozen model is not an error
            _r.log.debug("in-memory cfg.ui.language update skipped: %s", exc)

    # Broadcast so EVERY open frontend (and other clients) switch live.
    bus = getattr(request.app.state, "bus", None)
    if bus is not None:
        try:
            from dodaios.core.events import UiLanguageChanged

            await bus.publish(UiLanguageChanged(language=lang))
        except Exception as exc:  # noqa: BLE001 — a bus hiccup must not fail the write
            _r.log.warning("UiLanguageChanged publish failed: %s", exc)

    return {"ok": True, "language": lang, "persisted": persisted}


# ----------------------------------------------------------------------
# Appearance — the app's colour theme.
#
# Lives in the backend rather than only in the browser store for three reasons,
# all of which the desktop app hits in practice: the native window frame is
# painted from config BEFORE the web view loads anything (a light app inside a
# black frame is visible for the whole boot), the choice must survive a cleared
# web store, and every user-facing action in this project ships as a REST route
# so it becomes a `jarvis api settings ...` command (CLI-first).
#
# "system" is stored as intent, not as a resolved value: the frontend re-reads
# the OS preference live, so flipping the OS theme flips the app with it.
# ----------------------------------------------------------------------

_UI_THEMES: tuple[str, ...] = ("dark", "light", "system")


class AppearanceBody(BaseModel):
    theme: str = Field(..., min_length=1, description="dark | light | system")
    persist: bool = Field(default=True, description="Persist as boot default in jarvis.toml")


def _current_ui_theme(request: Request) -> str:
    # Read fresh from disk so a value just written by the Control API is
    # reflected; fall back to the boot config, then the "dark" default.
    try:
        from dodaios.core.config import load_config

        return str(getattr(load_config().ui, "theme", "dark"))
    except Exception as exc:  # noqa: BLE001 — never 500 a settings read
        _r.log.debug("appearance fresh read failed, using boot config: %s", exc)
    cfg = getattr(request.app.state, "config", None)
    return str(getattr(getattr(cfg, "ui", None), "theme", "dark"))


@router.get("/appearance")
def get_appearance(request: Request) -> dict[str, object]:
    """The app's colour theme, plus the values this build accepts."""
    return {"theme": _r._current_ui_theme(request), "options": list(_r._UI_THEMES)}


@router.put("/appearance")
async def put_appearance(body: AppearanceBody, request: Request) -> dict[str, object]:
    """Switch the app's colour theme and persist it as the boot default."""
    theme = (body.theme or "").strip().lower()
    if theme not in _r._UI_THEMES:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown theme {body.theme!r} (allowed: {list(_r._UI_THEMES)})",
        )

    persisted = False
    if body.persist:
        try:
            from dodaios.core import config_writer
            from dodaios.core.config import resolve_config_path

            # Honour JARVIS_CONFIG (cloud-first) so the write lands in the same
            # file load_config reads — no desktop/VPS split-brain.
            config_writer.set_ui_theme(theme, path=resolve_config_path())
            persisted = True
        except Exception as exc:  # noqa: BLE001 — persist is best-effort
            _r.log.warning("appearance persist failed: %s", exc)

    cfg = getattr(request.app.state, "config", None)
    if cfg is not None and getattr(cfg, "ui", None) is not None:
        try:
            cfg.ui.theme = theme  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001 — frozen model is not an error
            _r.log.debug("in-memory cfg.ui.theme update skipped: %s", exc)

    # Broadcast so EVERY open frontend repaints live.
    bus = getattr(request.app.state, "bus", None)
    if bus is not None:
        try:
            from dodaios.core.events import UiThemeChanged

            await bus.publish(UiThemeChanged(theme=theme))
        except Exception as exc:  # noqa: BLE001 — a bus hiccup must not fail the write
            _r.log.warning("UiThemeChanged publish failed: %s", exc)

    return {"ok": True, "theme": theme, "persisted": persisted}


# ----------------------------------------------------------------------
# Music — two connectors, one domain (2026-08-18)
# ----------------------------------------------------------------------


class MusicSettingsBody(BaseModel):
    preferred_service: str | None = Field(
        default=None, description="auto | spotify | youtube_music (omit to leave unchanged)"
    )
    playback: str | None = Field(
        default=None, description="background | browser (omit to leave unchanged)"
    )


def _current_music(request: Request) -> tuple[str, str]:
    """(preferred_service, playback) — fresh from disk, boot config as fallback."""
    try:
        from dodaios.core.config import load_config

        music = load_config().music
        return str(music.preferred_service), str(music.playback)
    except Exception as exc:  # noqa: BLE001 — never 500 a settings read
        _r.log.debug("music settings fresh read failed, using boot config: %s", exc)
    cfg = getattr(request.app.state, "config", None)
    music = getattr(cfg, "music", None)
    return (
        str(getattr(music, "preferred_service", _r.MUSIC_SERVICE_AUTO)),
        str(getattr(music, "playback", _r.MUSIC_PLAYBACK_BACKGROUND)),
    )


def _connected_music_services() -> list[str]:
    """Which music connectors currently hold a usable credential — so the
    Settings card can say which of the choices would actually do something."""
    try:
        from dodaios.marketplace.token_store import TokenStore

        store = TokenStore()
        out: list[str] = []
        for plugin_id in _r.MUSIC_PLUGIN_IDS:
            try:
                tokens = store.load(plugin_id)
            except Exception as exc:  # noqa: BLE001 — one broken credential stays isolated
                _r.log.debug("music connection probe: %s unreadable: %s", plugin_id, exc)
                continue
            if tokens is not None and tokens.access and not tokens.needs_reauth:
                out.append(plugin_id)
        return out
    except Exception as exc:  # noqa: BLE001 — a store fault must not fail a settings read
        _r.log.debug("music connection probe failed: %s", exc)
        return []


def _background_player_available() -> bool:
    try:
        from dodaios.platform.music_player import background_player_available

        return background_player_available()
    except Exception as exc:  # noqa: BLE001 — a probe fault reads as "not available"
        _r.log.debug("background player probe failed: %s", exc)
        return False


@router.get("/music")
def get_music_settings(request: Request) -> dict[str, object]:
    """Preferred music service + where YouTube Music plays, with the accepted
    values, which connectors are connected, and whether the background player
    can run on this host."""
    preferred, playback = _r._current_music(request)
    return {
        "preferred_service": preferred,
        "playback": playback,
        "service_options": list(_r.MUSIC_SERVICES),
        "playback_options": list(_r.MUSIC_PLAYBACK_MODES),
        "connected": _r._connected_music_services(),
        "background_player_available": _r._background_player_available(),
    }


@router.put("/music")
def put_music_settings(body: MusicSettingsBody, request: Request) -> dict[str, object]:
    """Change the preferred music service and/or where YouTube Music plays."""
    preferred_now, playback_now = _r._current_music(request)
    preferred = preferred_now
    playback = playback_now
    if body.preferred_service is not None:
        preferred = body.preferred_service.strip().lower()
        if preferred not in _r.MUSIC_SERVICES:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Unknown music service {body.preferred_service!r} "
                    f"(allowed: {list(_r.MUSIC_SERVICES)})"
                ),
            )
    if body.playback is not None:
        playback = body.playback.strip().lower()
        if playback not in _r.MUSIC_PLAYBACK_MODES:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Unknown playback mode {body.playback!r} "
                    f"(allowed: {list(_r.MUSIC_PLAYBACK_MODES)})"
                ),
            )

    persisted = False
    try:
        from dodaios.core import config_writer
        from dodaios.core.config import resolve_config_path

        path = resolve_config_path()
        if preferred != preferred_now:
            config_writer.set_preferred_music_service(preferred, path=path)
        if playback != playback_now:
            config_writer.set_music_playback(playback, path=path)
        persisted = True
    except Exception as exc:  # noqa: BLE001 — persist is best-effort
        _r.log.warning("music settings persist failed: %s", exc)

    cfg = getattr(request.app.state, "config", None)
    music = getattr(cfg, "music", None)
    if music is not None:
        try:
            music.preferred_service = preferred  # type: ignore[attr-defined]
            music.playback = playback  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001 — frozen model is not an error
            _r.log.debug("in-memory cfg.music update skipped: %s", exc)
    try:
        # The music tools remember the preference for a few seconds; a change
        # here must show on the very next turn.
        from dodaios.core.music_service import forget_connected_music_services

        forget_connected_music_services()
    except Exception as exc:  # noqa: BLE001 — a cache miss is the worst case here
        _r.log.debug("music preference cache reset skipped: %s", exc)

    return {
        "ok": True,
        "preferred_service": preferred,
        "playback": playback,
        "persisted": persisted,
    }


# ----------------------------------------------------------------------
# STT recognition language — the language Whisper TRANSCRIBES the user's voice
# into. Distinct from BOTH the UI language (what the user sees) and the reply
# language (what Jarvis answers in). ``auto`` lets Whisper detect the spoken
# language per utterance (the default); a concrete code forces it.
# This had NO UI/REST control before — the recognition language was stranded in
# jarvis.toml, so a user whose voice was mis-recognized had no way to fix it
# (forensic 2026-06-28: German spoken, English-only model, "Can't you me" garbage).
# Applies on the next voice bootstrap (a restart); the STT provider is built once.
#
# The accepted set is EVERY language the recogniser understands, shared with
# dictation through one constant (AP-4): what Jarvis can hear is a wider question
# than the three locales it speaks back in, and capping it at those three locked
# out every other speaker on earth.
# ----------------------------------------------------------------------

_STT_LANGUAGES: tuple[str, ...] = RECOGNITION_LANGUAGE_CHOICES


class SttLanguageBody(BaseModel):
    language: str = Field(..., min_length=1)
    persist: bool = Field(default=True, description="Persist as boot default in jarvis.toml")


def _current_stt_language(request: Request) -> str:
    # Read fresh from disk so a value just written is reflected; fall back to the
    # boot config, then the "auto" bilingual default.
    try:
        from dodaios.core.config import load_config

        return str(getattr(load_config().stt, "language", "auto"))
    except Exception as exc:  # noqa: BLE001 — never 500 a settings read
        _r.log.debug("stt-language fresh read failed, using boot config: %s", exc)
    cfg = getattr(request.app.state, "config", None)
    return str(getattr(getattr(cfg, "stt", None), "language", "auto"))


@router.get("/stt-language")
def get_stt_language(request: Request) -> dict[str, object]:
    return {"language": _r._current_stt_language(request), "options": list(_r._STT_LANGUAGES)}


@router.put("/stt-language")
def put_stt_language(body: SttLanguageBody, request: Request) -> dict[str, object]:
    lang = (body.language or "").strip().lower()
    if lang not in _r._STT_LANGUAGES:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown STT language {body.language!r} (allowed: {list(_r._STT_LANGUAGES)})",
        )

    persisted = False
    if body.persist:
        try:
            from dodaios.core import config_writer
            from dodaios.core.config import resolve_config_path

            config_writer.set_stt_language(lang, path=resolve_config_path())
            persisted = True
        except Exception as exc:  # noqa: BLE001 — persist is best-effort
            _r.log.warning("stt-language persist failed: %s", exc)

    cfg = getattr(request.app.state, "config", None)
    if cfg is not None and getattr(cfg, "stt", None) is not None:
        try:
            cfg.stt.language = lang  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001 — frozen model is not an error
            _r.log.debug("in-memory cfg.stt.language update skipped: %s", exc)

    # TWO different things have to change, and only one of them used to.
    # ``_live_apply_wake_plan`` re-arms the WAKE detector; the recogniser that
    # transcribes what you actually SAY is a separate object built once at
    # startup. Reporting the wake result as "applied" meant the route answered
    # "done" while every following utterance was still transcribed in the old
    # language until the app was restarted.
    applied_wake = _r._live_apply_wake_plan(request, log_tag="stt-language")
    applied_recognizer = _r._live_apply_stt_language(request, lang)

    return {
        "ok": True,
        "language": lang,
        "persisted": persisted,
        "applied_live": applied_recognizer,
        # Only ask for a restart when the RECOGNISER could not be swapped — that
        # is the part the user is actually waiting on.
        "restart_required": not applied_recognizer,
        "wake_reloaded": applied_wake,
    }


def _live_apply_stt_language(request: Request, language: str) -> bool:
    """Swap the running recogniser to ``language``. False when there is none.

    False is the honest answer on a headless host or before the voice pipeline
    has started — the value is persisted either way and applies on the next
    start, which is what ``restart_required`` tells the caller.
    """
    pipeline = getattr(request.app.state, "speech_pipeline", None)
    setter = getattr(pipeline, "set_stt_language", None)
    if not callable(setter):
        return False
    try:
        return bool(setter(language))
    except Exception as exc:  # noqa: BLE001 — a settings click must never 500
        _r.log.warning("stt-language live switch failed: %s", exc)
        return False


def _live_apply_wake_plan(request: Request, *, log_tag: str) -> bool:
    """Re-resolve the wake plan against the CURRENT config and live-apply it.

    Makes "switch language -> it works" TRUE without a restart: re-resolve the
    wake word against the newly-effective language and live-apply it to the
    running voice pipeline (a Vosk model is acoustically language-specific, so
    the language is what decides whether the wake fires at all). If the
    matching-language model is not on disk yet, apply the best available plan
    now (multilingual stt_match) and provision the model in the background,
    then re-apply so it upgrades to the fast vosk_kws path. Best-effort
    throughout; a headless/down pipeline just applies on the next voice start.
    Shared by stt-language and wake-language PUT routes (thread-safe).
    Returns True when a live pipeline took the plan.
    """
    applied_live = False
    try:
        from dodaios.speech import wake_model_fetch as _wmf
        from dodaios.speech.wake_phrase import resolve_wake_plan

        live_cfg = _r._config(request)
        wake_lang = _wmf.resolve_wake_language(live_cfg)

        def _resolve_plan() -> object:
            return resolve_wake_plan(
                live_cfg.trigger.wake_word,
                local_whisper_available=_r._local_whisper_available(),
                language=wake_lang,
            )

        def _apply_plan(plan: object) -> bool:
            pipeline = getattr(request.app.state, "speech_pipeline", None)
            if pipeline is not None and hasattr(pipeline, "set_wake_plan"):
                pipeline.set_wake_plan(plan)
                return True
            return False

        applied_live = _apply_plan(_resolve_plan())

        if not _wmf.vosk_model_present(wake_lang):

            def _provision_then_reapply() -> None:
                try:
                    landed = _wmf.ensure_vosk_model(wake_lang)
                    if landed is not None:
                        _apply_plan(_resolve_plan())
                except Exception as exc:  # noqa: BLE001 — background best-effort
                    _r.log.debug("%s background provision skipped: %s", log_tag, exc)

            _r.threading.Thread(target=_provision_then_reapply, daemon=True).start()
    except Exception as exc:  # noqa: BLE001 — never fail the language save on a live hiccup
        _r.log.warning("%s wake live-apply skipped: %s", log_tag, exc)
    return applied_live


# ----------------------------------------------------------------------
# Wake-word language — the language the user SPEAKS their wake word in. An
# INDEPENDENT setting (maintainer mandate 2026-07-21): it must never follow the
# app display language ([ui].language) or force the general recognition
# language ([stt].language). "auto" keeps the legacy cascade (stt -> ui ->
# default) so untouched installs keep their sensible onboarding default; a
# concrete code pins the wake model's language for good. Persisted to
# [trigger.wake_word] language and resolved by resolve_wake_language.
# ----------------------------------------------------------------------

_WAKE_LANGUAGES: tuple[str, ...] = ("auto", "de", "en", "es", "pt")


class WakeLanguageBody(BaseModel):
    language: str = Field(..., min_length=1)
    persist: bool = Field(default=True, description="Persist as boot default in jarvis.toml")


@router.get("/wake-language")
def get_wake_language(request: Request) -> dict[str, object]:
    from dodaios.speech.wake_model_fetch import resolve_wake_language

    cfg = _r._config(request)
    ww = getattr(getattr(cfg, "trigger", None), "wake_word", None)
    pinned = str(getattr(ww, "language", "auto") or "auto").strip().lower()
    if pinned not in _r._WAKE_LANGUAGES:
        pinned = "auto"
    return {
        "language": pinned,
        # What the runtime actually resolves right now (the cascade result) —
        # lets a client show the effective language while the pin is "auto".
        "effective_language": resolve_wake_language(cfg),
        "options": list(_r._WAKE_LANGUAGES),
    }


@router.put("/wake-language")
def put_wake_language(body: WakeLanguageBody, request: Request) -> dict[str, object]:
    lang = (body.language or "").strip().lower()
    if lang not in _r._WAKE_LANGUAGES:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown wake language {body.language!r} (allowed: {list(_r._WAKE_LANGUAGES)})",
        )

    persisted = False
    if body.persist:
        try:
            from dodaios.core import config_writer
            from dodaios.core.config import resolve_config_path

            config_writer.set_wake_language(lang, path=resolve_config_path())
            persisted = True
        except Exception as exc:  # noqa: BLE001 — persist is best-effort
            _r.log.warning("wake-language persist failed: %s", exc)

    # Best-effort in-memory update so the live-apply below (and any later cfg
    # read) already sees the new pin pre-restart.
    cfg = _r._config(request)
    ww = getattr(getattr(cfg, "trigger", None), "wake_word", None)
    if ww is not None:
        try:
            ww.language = lang
        except Exception as exc:  # noqa: BLE001 — frozen model is not an error
            _r.log.debug("in-memory wake_word.language update skipped: %s", exc)

    applied_live = _r._live_apply_wake_plan(request, log_tag="wake-language")

    return {
        "ok": True,
        "language": lang,
        "persisted": persisted,
        "applied_live": applied_live,
        "restart_required": not applied_live,
    }


# ----------------------------------------------------------------------
# Subtitle / display caption language — lets live captions show in a
# language independent of the spoken reply voice (e.g. English voice with
# Portuguese subtitles). "same" (default) keeps captions in the spoken
# language with zero translation cost.
# ----------------------------------------------------------------------

_SUBTITLE_LANGUAGES: tuple[str, ...] = SUBTITLE_LANGUAGE_CHOICES


class SubtitleLanguageBody(BaseModel):
    language: str = Field(..., min_length=1)
    persist: bool = Field(default=True, description="Persist as boot default in jarvis.toml")


def _current_subtitle_language(request: Request) -> str:
    cfg = _r._config(request)
    raw = str(getattr(getattr(cfg, "speech", None), "subtitle_language", "same") or "same")
    norm = raw.strip().lower().replace("_", "-").split("-", 1)[0]
    return norm if norm in _r._SUBTITLE_LANGUAGES else "same"


@router.get("/subtitle-language")
def get_subtitle_language(request: Request) -> dict[str, object]:
    return {
        "language": _r._current_subtitle_language(request),
        "options": list(_r._SUBTITLE_LANGUAGES),
    }


@router.put("/subtitle-language")
def put_subtitle_language(
    body: SubtitleLanguageBody, request: Request
) -> dict[str, object]:
    lang = (body.language or "").strip().lower().replace("_", "-").split("-", 1)[0]
    if lang not in _r._SUBTITLE_LANGUAGES:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Unknown subtitle language {body.language!r} "
                f"(allowed: {list(_r._SUBTITLE_LANGUAGES)})"
            ),
        )

    persisted = False
    if body.persist:
        try:
            from dodaios.core import config_writer
            from dodaios.core.config import resolve_config_path

            config_writer.set_subtitle_language(lang, path=resolve_config_path())
            persisted = True
        except Exception as exc:  # noqa: BLE001  # broad-except: persistence is best-effort
            _r.log.warning("subtitle-language persist failed: %s", exc)

    cfg = getattr(request.app.state, "config", None) or getattr(
        request.app.state, "cfg", None
    )
    if cfg is not None and getattr(cfg, "speech", None) is not None:
        try:
            cfg.speech.subtitle_language = lang
        except Exception as exc:  # noqa: BLE001  # broad-except: live config may be frozen
            _r.log.debug("in-memory cfg.speech.subtitle_language update skipped: %s", exc)

    return {
        "ok": True,
        "language": lang,
        "persisted": persisted,
        "applied_live": True,
    }
