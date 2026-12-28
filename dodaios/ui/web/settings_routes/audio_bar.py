"""The bar, muting, approvals, sounds, browser login, silence window and audio devices."""

from __future__ import annotations

import asyncio
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field, model_validator

from dodaios.ui.web import settings_routes as _r

router = APIRouter()


# ---------------------------------------------------------------------------
# Taskbar section toggles: "Show bar at all times" (bar_persistent, live) and
# "Mute music while dictating" (ducking.enabled, live). Both persist to
# jarvis.toml and live-apply via app.state.desktop_app.
# ---------------------------------------------------------------------------


class BoolToggleBody(BaseModel):
    enabled: bool = Field(...)


@router.get("/bar-persistent")
def get_bar_persistent(request: Request) -> dict[str, object]:
    cfg = _r._config(request)
    ui = getattr(cfg, "ui", None)
    return {"enabled": bool(getattr(ui, "bar_persistent", True))}


@router.put("/bar-persistent")
async def put_bar_persistent(body: BoolToggleBody, request: Request) -> dict[str, object]:
    enabled = bool(body.enabled)
    cfg = _r._config(request)
    ui = getattr(cfg, "ui", None)
    if ui is not None:
        try:
            ui.bar_persistent = enabled  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001
            _r.log.debug("in-memory bar_persistent update skipped: %s", exc)
    persisted = False
    try:
        from dodaios.core import config_writer

        config_writer.set_bar_persistent(enabled)
        persisted = True
    except Exception as exc:  # noqa: BLE001
        _r.log.warning("bar_persistent persist failed (live apply still attempted): %s", exc)
    applied_live = False
    desktop = getattr(request.app.state, "desktop_app", None)
    fn = getattr(desktop, "set_bar_persistent", None)
    if callable(fn):
        try:
            res = await asyncio.to_thread(fn, enabled)
            applied_live = bool(res.get("applied_live")) if isinstance(res, dict) else bool(res)
        except Exception as exc:  # noqa: BLE001
            _r.log.warning("bar_persistent live-apply failed: %s", exc)
    return {
        "ok": True,
        "enabled": enabled,
        "persisted": persisted,
        "applied_live": applied_live,
        "restart_required": not applied_live,
    }


# ---------------------------------------------------------------------------
# "Follow the mouse to the active monitor" toggle (bar_follow_cursor_monitor):
# the on-screen bar hops to whichever monitor the mouse is on, keeping its
# relative spot. Persists to jarvis.toml and live-applies to the running bar.
# ---------------------------------------------------------------------------


@router.get("/bar-follow-cursor")
def get_bar_follow_cursor(request: Request) -> dict[str, object]:
    cfg = _r._config(request)
    ui = getattr(cfg, "ui", None)
    return {"enabled": bool(getattr(ui, "bar_follow_cursor_monitor", True))}


@router.put("/bar-follow-cursor")
async def put_bar_follow_cursor(body: BoolToggleBody, request: Request) -> dict[str, object]:
    enabled = bool(body.enabled)
    cfg = _r._config(request)
    ui = getattr(cfg, "ui", None)
    if ui is not None:
        try:
            ui.bar_follow_cursor_monitor = enabled  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001
            _r.log.debug("in-memory bar_follow_cursor_monitor update skipped: %s", exc)
    persisted = False
    try:
        from dodaios.core import config_writer

        config_writer.set_bar_follow_cursor_monitor(enabled)
        persisted = True
    except Exception as exc:  # noqa: BLE001
        _r.log.warning(
            "bar_follow_cursor_monitor persist failed (live apply still attempted): %s",
            exc,
        )
    applied_live = False
    desktop = getattr(request.app.state, "desktop_app", None)
    fn = getattr(desktop, "set_bar_follow_cursor", None)
    if callable(fn):
        try:
            res = await asyncio.to_thread(fn, enabled)
            applied_live = bool(res.get("applied_live")) if isinstance(res, dict) else bool(res)
        except Exception as exc:  # noqa: BLE001
            _r.log.warning("bar_follow_cursor_monitor live-apply failed: %s", exc)
    return {
        "ok": True,
        "enabled": enabled,
        "persisted": persisted,
        "applied_live": applied_live,
        "restart_required": not applied_live,
    }


# ---------------------------------------------------------------------------
# "Bar size" slider (ui.bar_size_scale): a proportional multiplier for the
# on-screen bar (width AND height scale together, shape preserved). Persists to
# jarvis.toml and live-applies to the running bar via app.state.desktop_app —
# no restart. The slider streams live PUTs with persist=false while dragging
# (so the bar resizes on screen in real time) and one persist=true PUT on
# release. Range mirrors renderer.USER_SIZE_MIN/MAX (0.5–2.0).
# ---------------------------------------------------------------------------

_BAR_SIZE_DEFAULT = 1.0


class BarSizeBody(BaseModel):
    scale: float = Field(..., ge=0.5, le=2.0)
    persist: bool = Field(default=True, description="Persist as boot default in jarvis.toml")


@router.get("/bar-size")
def get_bar_size(request: Request) -> dict[str, object]:
    cfg = _r._config(request)
    ui = getattr(cfg, "ui", None)
    return {
        "scale": float(getattr(ui, "bar_size_scale", _r._BAR_SIZE_DEFAULT)),
        "default": _r._BAR_SIZE_DEFAULT,
        "min": 0.5,
        "max": 2.0,
    }


@router.put("/bar-size")
async def put_bar_size(body: BarSizeBody, request: Request) -> dict[str, object]:
    scale = float(body.scale)  # already range-validated by the Pydantic Field
    cfg = _r._config(request)
    ui = getattr(cfg, "ui", None)
    if ui is not None:
        try:
            ui.bar_size_scale = scale  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001
            _r.log.debug("in-memory bar_size_scale update skipped: %s", exc)

    persisted = False
    if body.persist:
        try:
            from dodaios.core import config_writer

            config_writer.set_bar_size_scale(scale)
            persisted = True
        except Exception as exc:  # noqa: BLE001 — persist is best-effort
            _r.log.warning("bar-size persist failed (live apply still attempted): %s", exc)

    # Live-apply to the running bar so the resize is visible immediately. A
    # headless / down desktop app falls back to "applies on next start".
    applied_live = False
    desktop = getattr(request.app.state, "desktop_app", None)
    fn = getattr(desktop, "set_bar_size", None)
    if callable(fn):
        try:
            res = await asyncio.to_thread(fn, scale)
            applied_live = bool(res.get("applied_live")) if isinstance(res, dict) else bool(res)
        except Exception as exc:  # noqa: BLE001 — never fail the save on a live hiccup
            _r.log.warning("bar-size live-apply failed (persisted; applies on restart): %s", exc)

    return {
        "ok": True,
        "scale": scale,
        "default": _r._BAR_SIZE_DEFAULT,
        "persisted": persisted,
        "applied_live": applied_live,
        "restart_required": not applied_live,
    }


@router.get("/mute-music")
def get_mute_music(request: Request) -> dict[str, object]:
    cfg = _r._config(request)
    duck = getattr(cfg, "ducking", None)
    return {"enabled": bool(getattr(duck, "enabled", False))}


def _mute_music_permission(report: object) -> dict[str, object] | None:
    """The per-player permission answer of a switch-on, or ``None`` when there is none.

    The macOS ducker returns a ``DuckPermissionReport``; Windows and a host without a
    ducking backend return nothing, and then the response has no ``permission`` key.
    """
    as_dict = getattr(report, "as_dict", None)
    if not callable(as_dict):
        return None
    try:
        return dict(as_dict())
    except Exception as exc:  # noqa: BLE001 - a malformed report never fails the toggle
        _r.log.debug("mute_music permission report skipped: %s", exc)
        return None


@router.put("/mute-music")
async def put_mute_music(body: BoolToggleBody, request: Request) -> dict[str, object]:
    """Switch "Mute music while dictating" on or off: persisted and applied live.

    Switching ON is the user's gesture, so on macOS it may make the OS ask for
    Automation access to a RUNNING player (Music, Spotify); the call returns once the
    dialog is answered (at most ~2 minutes per player). The response keeps ``ok``,
    ``enabled``, ``persisted`` and ``applied_live`` and, on macOS when switching on,
    adds ``permission``: ``{feature, checked, asked, note, not_running, players}`` with
    one ``{player, target, outcome, reason, can_open_settings, asked,
    outside_installed_app, detail}`` per player that was running. Automation is only
    checked while a player runs: with none open ``checked`` is false, ``players`` is
    empty and ``note`` says so. Nothing is asked when switching off.
    """
    enabled = bool(body.enabled)
    cfg = _r._config(request)
    duck = getattr(cfg, "ducking", None)
    if duck is not None:
        try:
            duck.enabled = enabled  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001
            _r.log.debug("in-memory ducking.enabled update skipped: %s", exc)
    persisted = False
    try:
        from dodaios.core import config_writer

        config_writer.set_mute_music(enabled)
        persisted = True
    except Exception as exc:  # noqa: BLE001
        _r.log.warning("mute_music persist failed (live apply still attempted): %s", exc)
    applied_live = False
    permission: dict[str, object] | None = None
    desktop = getattr(request.app.state, "desktop_app", None)
    ducker = getattr(desktop, "_ducker", None)
    setter = getattr(ducker, "set_enabled", None)
    if callable(setter):
        try:
            report = await setter(enabled)
            applied_live = True
            permission = _r._mute_music_permission(report)
        except Exception as exc:  # noqa: BLE001
            _r.log.warning("mute_music live-apply failed: %s", exc)
    response: dict[str, object] = {
        "ok": True,
        "enabled": enabled,
        "persisted": persisted,
        "applied_live": applied_live,
    }
    if permission is not None:
        response["permission"] = permission
    return response


# ---------------------------------------------------------------------------
# Permission modes: who answers an approval when nobody is asked per chat. The app
# mode covers voice, tasks, missions and other app-owned work; the agent mode
# is what a NEW Society agent starts with (each agent keeps its own setting,
# changed on its card or for all agents at once via the Society route).
# ---------------------------------------------------------------------------


class ApprovalModesBody(BaseModel):
    app_mode: Literal["bypass", "ask"] | None = None
    agent_mode: Literal["bypass", "ask", "always_ask"] | None = None


def _permission_modes(cfg: object) -> dict[str, str]:
    safety = getattr(cfg, "safety", None)
    return {
        "app_mode": str(getattr(safety, "approval_mode", "bypass") or "bypass"),
        "agent_mode": str(getattr(safety, "agent_approval_mode", "bypass") or "bypass"),
    }


@router.get("/approval-modes")
def get_approval_modes(request: Request) -> dict[str, object]:
    return _r._permission_modes(_r._config(request))


@router.put("/approval-modes")
def put_approval_modes(body: ApprovalModesBody, request: Request) -> dict[str, object]:
    """Persist and apply live: the risk evaluator and the Society runtime read
    the same in-memory ``safety`` object, so the next call uses the new mode."""
    cfg = _r._config(request)
    safety = getattr(cfg, "safety", None)
    if safety is None:
        raise HTTPException(503, "configuration unavailable")
    from dodaios.core import config_writer

    try:
        config_writer.set_approval_modes(app_mode=body.app_mode, agent_mode=body.agent_mode)
    except Exception as exc:  # noqa: BLE001 — an unsaved safety choice must not look saved
        _r.log.warning("permissions persist failed: %s", exc)
        raise HTTPException(500, "could not save the permission settings") from exc
    if body.app_mode is not None:
        safety.approval_mode = body.app_mode
    if body.agent_mode is not None:
        safety.agent_approval_mode = body.agent_mode
    return {"ok": True, **_r._permission_modes(cfg)}


@router.get("/sound-effects")
def get_sound_effects(request: Request) -> dict[str, object]:
    cfg = _r._config(request)
    ui = getattr(cfg, "ui", None)
    return {"enabled": bool(getattr(ui, "sound_effects", True))}


@router.put("/sound-effects")
def put_sound_effects(body: BoolToggleBody, request: Request) -> dict[str, object]:
    """Global earcon master switch. Persists to [ui] sound_effects and applies
    live: the in-memory UI config is the same object the speech pipeline reads
    before every earcon, so the next tone honors the new value with no restart.
    """
    enabled = bool(body.enabled)
    cfg = _r._config(request)
    ui = getattr(cfg, "ui", None)
    applied_live = False
    if ui is not None:
        try:
            ui.sound_effects = enabled  # type: ignore[attr-defined]
            applied_live = True
        except Exception as exc:  # noqa: BLE001
            _r.log.debug("in-memory sound_effects update skipped: %s", exc)
    persisted = False
    try:
        from dodaios.core import config_writer

        config_writer.set_sound_effects(enabled)
        persisted = True
    except Exception as exc:  # noqa: BLE001
        _r.log.warning("sound_effects persist failed (live apply still attempted): %s", exc)
    return {
        "ok": True,
        "enabled": enabled,
        "persisted": persisted,
        "applied_live": applied_live,
    }


@router.get("/tts-speak-calls")
def get_tts_speak_calls(request: Request) -> dict[str, object]:
    cfg = _r._config(request)
    tts = getattr(cfg, "tts", None)
    return {"enabled": bool(getattr(tts, "speak_calls", False))}


@router.put("/tts-speak-calls")
def put_tts_speak_calls(body: BoolToggleBody, request: Request) -> dict[str, object]:
    """Toggle ``[tts] speak_calls`` so live calls use the configured app voice."""
    enabled = bool(body.enabled)
    cfg = _r._config(request)
    tts = getattr(cfg, "tts", None)
    if tts is not None:
        try:
            tts.speak_calls = enabled
        except (AttributeError, TypeError, ValueError) as exc:
            _r.log.debug("in-memory tts.speak_calls update skipped: %s", exc)
    persisted = False
    try:
        from dodaios.core import config_writer

        config_writer.set_tts_speak_calls(enabled)
        persisted = True
    except (OSError, ValueError, RuntimeError) as exc:
        _r.log.warning("tts.speak_calls persist failed: %s", exc)
    return {
        "ok": True,
        "enabled": enabled,
        "persisted": persisted,
        "applies": "next_call",
    }


# ---------------------------------------------------------------------------
# Optional browser lock ("ask for the Control Key in a browser"). Off by
# default: the local (loopback) user walks straight into the UI; non-loopback
# access always requires the key regardless. Lives next to the Control Key
# panel in Settings → API Keys. Applies live via the shared boundary flag in
# ``surface_security`` — no restart.
# ---------------------------------------------------------------------------


@router.get("/browser-login")
def get_browser_login(request: Request) -> dict[str, object]:
    cfg = _r._config(request)
    ui = getattr(cfg, "ui", None)
    return {"enabled": bool(getattr(ui, "require_browser_login", False))}


@router.put("/browser-login")
def put_browser_login(
    body: BoolToggleBody, request: Request, response: Response
) -> dict[str, object]:
    """Toggle the browser lock live and persist it to ``[ui]``.

    When the lock is turned ON by a caller that entered through open access
    (no session cookie — the normal case on loopback), a fresh HttpOnly
    session is minted onto the response so the very browser that enabled the
    lock stays signed in instead of instantly locking itself out.
    """
    from dodaios.ui.web import missions_auth, surface_security

    enabled = bool(body.enabled)
    cfg = _r._config(request)
    ui = getattr(cfg, "ui", None)
    if ui is not None:
        try:
            ui.require_browser_login = enabled  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001
            _r.log.debug("in-memory require_browser_login update skipped: %s", exc)
    surface_security.set_browser_login_required(enabled)
    persisted = False
    try:
        from dodaios.core import config_writer

        config_writer.set_require_browser_login(enabled)
        persisted = True
    except Exception as exc:  # noqa: BLE001
        _r.log.warning("require_browser_login persist failed (live apply still active): %s", exc)
    session_minted = False
    if enabled:
        current = request.cookies.get(surface_security.COOKIE_NAME, "")
        if not missions_auth.validate_token(current):
            token = missions_auth.issue_token()
            response.set_cookie(
                surface_security.COOKIE_NAME,
                token,
                path="/",
                httponly=True,
                samesite="strict",
                secure=request.url.scheme == "https",
            )
            session_minted = True
    return {
        "ok": True,
        "enabled": enabled,
        "persisted": persisted,
        "applied_live": True,
        "session_minted": session_minted,
    }


# ---------------------------------------------------------------------------
# Voice silence window (the user-tunable "think buffer"). GET current + bounds;
# PUT to change. Persisted to jarvis.toml [speech].vad_silence_ms and updated in
# the running config, which every realtime call reads when it starts, so the
# next call uses it without a restart.
#
# 0 = AUTOMATIC and is the default: the realtime provider keeps whatever turn
# detection its API does out of the box (no override is sent at all). A
# positive value is an explicit patience override and lives in 500–5000 ms.
# ---------------------------------------------------------------------------

_SILENCE_WINDOW_AUTOMATIC = 0
_SILENCE_WINDOW_MIN = 500
_SILENCE_WINDOW_MAX = 5000
_SILENCE_WINDOW_DEFAULT = _SILENCE_WINDOW_AUTOMATIC


def _normalise_silence_window_ms(ms: int) -> int:
    """0 stays automatic; anything positive lands inside the slider's bounds."""
    raw = int(ms)
    if raw <= 0:
        return _r._SILENCE_WINDOW_AUTOMATIC
    return max(_r._SILENCE_WINDOW_MIN, min(_r._SILENCE_WINDOW_MAX, raw))


class SilenceWindowBody(BaseModel):
    # 0 is accepted alongside the 500-5000 band: it is the automatic setting,
    # not a 0 ms window. Values between the two are snapped up to the floor by
    # the normaliser rather than rejected — the slider can only produce them
    # while a drag passes through the gap.
    ms: int = Field(..., ge=_SILENCE_WINDOW_AUTOMATIC, le=_SILENCE_WINDOW_MAX)
    persist: bool = Field(default=True, description="Persist as boot default in jarvis.toml")


def _current_silence_window_ms(request: Request) -> int:
    cfg = _r._config(request)
    speech = getattr(cfg, "speech", None)
    return _r._normalise_silence_window_ms(
        int(getattr(speech, "vad_silence_ms", _r._SILENCE_WINDOW_DEFAULT))
    )


@router.get("/silence-window")
def get_silence_window(request: Request) -> dict[str, object]:
    ms = _r._current_silence_window_ms(request)
    return {
        "ms": ms,
        "default": _r._SILENCE_WINDOW_DEFAULT,
        "min": _r._SILENCE_WINDOW_AUTOMATIC,
        "max": _r._SILENCE_WINDOW_MAX,
        # The lowest value that is a real window rather than the automatic
        # setting, so the slider knows where the gap it must skip ends.
        "manual_min": _r._SILENCE_WINDOW_MIN,
        "automatic": ms == _r._SILENCE_WINDOW_AUTOMATIC,
    }


@router.put("/silence-window")
def put_silence_window(body: SilenceWindowBody, request: Request) -> dict[str, object]:
    ms = _r._normalise_silence_window_ms(body.ms)

    # In-memory cfg update: the next realtime call reads it at its start.
    applied_live = False
    cfg = _r._config(request)
    if cfg is not None and getattr(cfg, "speech", None) is not None:
        try:
            cfg.speech.vad_silence_ms = ms  # type: ignore[attr-defined]
            applied_live = True
        except Exception as exc:  # noqa: BLE001 — frozen model is not an error
            _r.log.debug("in-memory speech.vad_silence_ms update skipped: %s", exc)

    persisted = False
    if body.persist:
        try:
            from dodaios.core import config_writer
            from dodaios.core.config import resolve_config_path

            config_writer.set_silence_window_ms(ms, path=resolve_config_path())
            persisted = True
        except Exception as exc:  # noqa: BLE001 — persist is best-effort
            _r.log.warning("silence-window persist failed (in-memory value still set): %s", exc)

    return {
        "ok": True,
        "ms": ms,
        "default": _r._SILENCE_WINDOW_DEFAULT,
        "manual_min": _r._SILENCE_WINDOW_MIN,
        "automatic": ms == _r._SILENCE_WINDOW_AUTOMATIC,
        "persisted": persisted,
        "applied_live": applied_live,
        # A realtime call reads the value when it opens, so the classic
        # pipeline's live-apply is the only thing a restart could be needed
        # for; an automatic setting needs nothing beyond the next turn.
        "restart_required": not applied_live,
    }


# ---------------------------------------------------------------------------
# Master TTS output volume — how loudly Jarvis speaks.
#
# GET to read, PUT to change. A 0.0–1.0 amplitude gain (1.0 = full, the
# historical unattenuated behaviour), the same unit as [tts].volume; the UI
# renders it as a 0–100% slider. Persisted to jarvis.toml [tts].volume AND
# live-applied to the running SpeechPipeline (set_tts_volume → AudioPlayer), so
# a change is audible immediately without a restart; a headless/down pipeline
# falls back to "applies on next start". Provider-independent (applied in the
# shared player, so it covers every TTS provider and ack chimes alike).
# ---------------------------------------------------------------------------

_TTS_VOLUME_DEFAULT = 1.0


def _speaker_pipeline(request: Request):
    pipeline = getattr(request.app.state, "speech_pipeline", None)
    if pipeline is None:
        from dodaios.core.runtime_refs import get_speech_pipeline

        pipeline = get_speech_pipeline()
    if not callable(getattr(pipeline, "speaker_output_state", None)):
        raise HTTPException(status_code=503, detail="Voice output is not ready.")
    return pipeline


@router.get("/speaker-mute", summary="Read the assistant speaker mute and volume")
def get_speaker_mute(request: Request) -> dict[str, object]:
    return _r._speaker_pipeline(request).speaker_output_state()


@router.post(
    "/speaker-mute",
    summary="Toggle assistant output; keep microphone and volume unchanged",
)
def toggle_speaker_mute(request: Request) -> dict[str, object]:
    pipeline = _r._speaker_pipeline(request)
    pipeline.toggle_speaker_mute(source="web")
    return pipeline.speaker_output_state()


class TtsVolumeBody(BaseModel):
    volume: float = Field(..., ge=0.0, le=1.0)
    persist: bool = Field(default=True, description="Persist as boot default in jarvis.toml")


def _current_tts_volume(request: Request) -> float:
    cfg = _r._config(request)
    tts = getattr(cfg, "tts", None)
    try:
        return max(0.0, min(1.0, float(getattr(tts, "volume", _r._TTS_VOLUME_DEFAULT))))
    except (TypeError, ValueError):
        return _r._TTS_VOLUME_DEFAULT


@router.get("/tts-volume")
def get_tts_volume(request: Request) -> dict[str, object]:
    return {
        "volume": _r._current_tts_volume(request),
        "default": _r._TTS_VOLUME_DEFAULT,
        "min": 0.0,
        "max": 1.0,
    }


@router.put("/tts-volume")
def put_tts_volume(body: TtsVolumeBody, request: Request) -> dict[str, object]:
    volume = float(body.volume)  # already range-validated by the Pydantic Field

    # Best-effort in-memory cfg update so a later cfg read agrees pre-restart.
    cfg = _r._config(request)
    if cfg is not None and getattr(cfg, "tts", None) is not None:
        try:
            cfg.tts.volume = volume  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001 — frozen model is not an error
            _r.log.debug("in-memory tts.volume update skipped: %s", exc)

    persisted = False
    if body.persist:
        try:
            from dodaios.core import config_writer
            from dodaios.core.config import resolve_config_path

            config_writer.set_tts_volume(volume, path=resolve_config_path())
            persisted = True
        except Exception as exc:  # noqa: BLE001 — persist is best-effort
            _r.log.warning("tts-volume persist failed (live apply still attempted): %s", exc)

    # Live-apply to the running voice pipeline so the new volume is audible
    # immediately — no app restart. Best-effort: a headless/down pipeline just
    # means it applies on next start.
    applied_live = False
    pipeline = getattr(request.app.state, "speech_pipeline", None)
    if pipeline is not None and hasattr(pipeline, "set_tts_volume"):
        try:
            pipeline.set_tts_volume(volume)
            applied_live = True
        except Exception as exc:  # noqa: BLE001 — never fail the save on a live-apply hiccup
            _r.log.warning("tts-volume live-apply failed (persisted; applies on restart): %s", exc)

    return {
        "ok": True,
        "volume": volume,
        "default": _r._TTS_VOLUME_DEFAULT,
        "persisted": persisted,
        "applied_live": applied_live,
        "restart_required": not applied_live,
    }


# ---------------------------------------------------------------------------
# Audio device pickers — which device Jarvis's voice plays on and which
# microphone it listens with.
#
# GET lists one entry per PHYSICAL device (host-API twins deduped, the
# localized virtual mapper and WDM-KS hidden — dodaios.audio.devices) plus the
# current selection; PUT persists a device NAME (stable across reboots, unlike
# PortAudio indices) or the "auto-headset" sentinel to jarvis.toml [audio] and
# live-applies it to the running pipeline (output: player hot-swap; input:
# wake-session re-arm). Headless / no PortAudio → available=false, the UI
# degrades to a caption; a save still persists for the next start.
# ---------------------------------------------------------------------------

AUDIO_AUTO_DEVICE = "auto-headset"


class AudioDeviceSelectBody(BaseModel):
    output_device: str | None = Field(
        default=None,
        min_length=1,
        max_length=256,
        description=(
            "Output device display name, or 'auto-headset' for automatic "
            "selection. Omit to leave unchanged."
        ),
    )
    input_device: str | None = Field(
        default=None,
        min_length=1,
        max_length=256,
        description=(
            "Microphone display name, or 'auto-headset' for automatic "
            "selection. Omit to leave unchanged."
        ),
    )
    persist: bool = Field(default=True, description="Persist as boot default in jarvis.toml")

    @model_validator(mode="after")
    def _at_least_one_side(self) -> AudioDeviceSelectBody:
        if self.output_device is None and self.input_device is None:
            raise ValueError("Provide output_device and/or input_device.")
        return self


def _selected_audio_devices(request: Request) -> tuple[str, str]:
    """The persisted (output, input) selection strings from the live config."""
    cfg = _r._config(request)
    audio = getattr(cfg, "audio", None)
    out = str(getattr(audio, "output_device", _r.AUDIO_AUTO_DEVICE) or _r.AUDIO_AUTO_DEVICE)
    inp = str(getattr(audio, "input_device", _r.AUDIO_AUTO_DEVICE) or _r.AUDIO_AUTO_DEVICE)
    return out, inp


def _audio_device_available_in_live_table(value: str, *, output: bool) -> bool:
    """Whether the running PortAudio instance can open an explicit device.

    A fresh Settings probe can see hardware connected after this process
    initialized PortAudio, while the live table remains frozen.  Such a pick is
    still persisted, but it must wait for the next app start instead of being
    falsely reported as live-applied (or resolving to a different old index).
    """
    if value == _r.AUDIO_AUTO_DEVICE:
        return True
    from dodaios.audio.devices import resolve_device_by_name

    return resolve_device_by_name(value, output=output) is not None


@router.get("/audio-devices")
async def get_audio_devices(request: Request) -> dict[str, object]:
    """Enumerate output/input devices + the current selection for the pickers."""
    from dodaios.audio.devices import list_device_options

    outputs, inputs = await asyncio.to_thread(lambda: list_device_options(fresh=True))
    selected_output, selected_input = _r._selected_audio_devices(request)
    return {
        "available": bool(outputs or inputs),
        "auto_value": _r.AUDIO_AUTO_DEVICE,
        "outputs": [{"name": d.name, "is_default": d.is_default} for d in outputs],
        "inputs": [{"name": d.name, "is_default": d.is_default} for d in inputs],
        "selected_output": selected_output,
        "selected_input": selected_input,
    }


@router.put("/audio-devices")
async def put_audio_devices(body: AudioDeviceSelectBody, request: Request) -> dict[str, object]:
    """Persist an audio selection and live-apply it when the table is current."""
    output_live = (
        await asyncio.to_thread(
            _r._audio_device_available_in_live_table,
            body.output_device,
            output=True,
        )
        if body.output_device is not None
        else False
    )
    input_live = (
        await asyncio.to_thread(
            _r._audio_device_available_in_live_table,
            body.input_device,
            output=False,
        )
        if body.input_device is not None
        else False
    )

    # Best-effort in-memory cfg update so later cfg reads (voice-offline
    # alerts, the voice watchdog restart path) agree pre-restart.
    cfg = _r._config(request)
    audio_cfg = getattr(cfg, "audio", None)
    if audio_cfg is not None:
        try:
            if body.output_device is not None:
                audio_cfg.output_device = body.output_device
            if body.input_device is not None:
                audio_cfg.input_device = body.input_device
        except Exception as exc:  # noqa: BLE001 — frozen model is not an error
            _r.log.debug("in-memory audio device update skipped: %s", exc)

    persisted = False
    if body.persist:
        try:
            from dodaios.core import config_writer
            from dodaios.core.config import resolve_config_path

            cfg_path = resolve_config_path()
            if body.output_device is not None:
                config_writer.set_audio_device("output", body.output_device, path=cfg_path)
            if body.input_device is not None:
                config_writer.set_audio_device("input", body.input_device, path=cfg_path)
            persisted = True
        except Exception as exc:  # noqa: BLE001 — persist is best-effort
            _r.log.warning("audio-device persist failed (live apply still attempted): %s", exc)

    # Live-apply to the running voice pipeline — no app restart. Best-effort:
    # a headless/down pipeline just means it applies on next start.
    applied_sides = 0
    requested_sides = int(body.output_device is not None) + int(body.input_device is not None)
    pipeline = getattr(request.app.state, "speech_pipeline", None)
    if pipeline is not None and hasattr(pipeline, "set_audio_devices"):
        try:
            # The OUTPUT swap can block: AudioPlayer.set_device tears down the
            # persistent stream, and PortAudio's stream.stop() drains the
            # ~200 ms playback buffer (longer while Jarvis is mid-sentence).
            # Run it off the event loop so a device switch never freezes the
            # whole API/WS surface. The INPUT side must stay ON the loop: it
            # only sets an attribute and flips the asyncio wake-reload Event,
            # and asyncio primitives are not thread-safe.
            if body.output_device is not None and output_live:
                await asyncio.to_thread(
                    pipeline.set_audio_devices, output_device=body.output_device
                )
                applied_sides += 1
            if body.input_device is not None and input_live:
                pipeline.set_audio_devices(input_device=body.input_device)
                applied_sides += 1
        except Exception as exc:  # noqa: BLE001 — never fail the save on a live-apply hiccup
            _r.log.warning(
                "audio-device live-apply failed (persisted; applies on restart): %s",
                exc,
            )
    if body.output_device is not None and not output_live:
        _r.log.info(
            "audio output %r is not present in the live PortAudio table; "
            "saved for the next app start",
            body.output_device,
        )
    if body.input_device is not None and not input_live:
        _r.log.info(
            "audio input %r is not present in the live PortAudio table; "
            "saved for the next app start",
            body.input_device,
        )

    applied_live = applied_sides == requested_sides

    selected_output, selected_input = _r._selected_audio_devices(request)
    return {
        "ok": True,
        "selected_output": selected_output,
        "selected_input": selected_input,
        "persisted": persisted,
        "applied_live": applied_live,
        "restart_required": not applied_live,
    }
