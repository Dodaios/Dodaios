"""The wake word, its local speech models, and the keyboard shortcuts."""

from __future__ import annotations

import asyncio
import threading

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from dodaios.speech.local_models import FASTER_WHISPER_PACKAGE
from dodaios.ui.web import settings_routes as _r

router = APIRouter()


# ---------------------------------------------------------------------------
# Wake word (custom-wake-word feature). GET current + options; PUT to switch.
# Persisted to jarvis.toml [trigger.wake_word] and live-applied when the desktop
# voice pipeline is running. See docs/local-wakeword/CUSTOM-WAKE-WORD-DESIGN.md.
# ---------------------------------------------------------------------------


class WakeWordBody(BaseModel):
    # Optional tuning fields default to None (NOT a concrete value): the UI does
    # not always send them, and a concrete default here would make set_wake_word
    # write that value on every save, silently clobbering a hand-edited
    # jarvis.toml (e.g. resetting fuzzy_match_ratio 0.8 -> 0.5). With None, the
    # PUT handler omits the field and set_wake_word's None-guard preserves the
    # existing toml value (idempotent round-trip).
    phrase: str = Field(..., min_length=1, max_length=64)
    engine: str = Field(default="auto")
    custom_model_path: str | None = Field(default=None)
    # READ-COMPAT ONLY, runtime-ignored since 2026-07-10: the user-facing
    # Sensitivity slider was removed (every wake path now always runs at its
    # calibrated-reliable maximum-speed value, identically on every OS). The
    # field stays accepted so an old client / CLI body with a stray
    # ``sensitivity`` value does not 422 — it is simply dropped, never
    # persisted, never floored.
    sensitivity: float | None = Field(default=None, ge=0.0, le=1.0)
    fuzzy_match_ratio: float | None = Field(default=None, ge=0.5, le=1.0)
    persist: bool = Field(default=True, description="Persist to jarvis.toml")


def _config(request: Request):
    return getattr(request.app.state, "config", None) or getattr(request.app.state, "cfg", None)


def _microphone_service(request: Request):  # noqa: ANN202 - the PermissionGate surface
    """The permission service: ``app.state.permission_service`` when a test injected one."""
    injected = getattr(request.app.state, "permission_service", None)
    if injected is not None:
        return injected
    from dodaios.platform.permission_service import get_permission_service

    return get_permission_service()


def _microphone_state_value(request: Request) -> str:
    """The silent microphone state (``PermissionState`` value); never asks, never raises.

    Off macOS there is nothing to ask and the answer is ``"not_required"`` without
    the service being touched.
    """
    if not _r._is_macos():
        return "not_required"
    try:
        state = _r._microphone_service(request).check("microphone")
    except Exception:  # noqa: BLE001 - an unreadable state is "not usable", never a 500
        _r.log.debug("Reading the microphone permission failed.", exc_info=True)
        return "unavailable"
    return str(getattr(state, "value", state))


def _local_microphone_capture_ready(request: Request) -> bool:
    """Silent gate for local microphone diagnostics: True only for a live grant.

    It reads the permission service with ``check`` (never asks, never opens the
    device); the routes that are a user gesture ask through ``ensure_async`` first.
    """
    return _r._microphone_state_value(request) in ("granted", "not_required")


# state -> the reason vocabulary of the permission layer (PERMISSION_NEEDED_REASONS)
#: Stable codes the wake-word routes return next to their English sentences.
#: The desktop UI translates each one (``settings_view.wake_word.msg.<code>`` /
#: ``settings_view.wake_word.hint.<code>``); the parity test
#: ``tests/unit/ui/test_backend_message_codes.py`` keeps both sides in step.
WAKE_MESSAGE_CODES: tuple[str, ...] = (
    "no_phrase",
    "not_in_vocab",
    "no_microphone",
    "mic_quiet",
    "ready",
    "activation_not_persisted",
    "model_ready",
    "model_download_failed",
)
WAKE_HINT_CODES: tuple[str, ...] = (
    "type_phrase",
    "download_or_hotkey",
    "pick_real_word",
    "connect_mic",
    "speak_louder",
    "allow_mic_dialog",
    "allow_mic_settings",
)

_MIC_STATE_REASON = {
    "denied": "denied",
    "restricted": "restricted",
    "unavailable": "unavailable",
}


def _microphone_block_fields(request: Request, result: object | None = None) -> dict[str, object]:
    """The permission part of a "microphone is not ready" answer.

    ``permission_required`` / ``permission`` / ``can_open_settings`` are the stable
    keys; ``message`` is the permission layer's finished sentence and ``hint`` points
    at the one System Settings pane. ``result`` is the ``EnsureResult`` of a gesture
    route; a silent GET passes none and the sentence is built from the state alone.
    """
    from dodaios.platform.permission_service import user_detail_for
    from dodaios.platform.permissions import SETTINGS_PATH_TEXT, PermissionId

    path = SETTINGS_PATH_TEXT[PermissionId.MICROPHONE]
    if result is not None:
        reason = str(getattr(result, "reason", "") or "not_determined")
        message = str(getattr(result, "user_detail", "") or "")
        can_open = bool(getattr(result, "can_open_settings", False))
    else:
        reason = _r._MIC_STATE_REASON.get(_r._microphone_state_value(request), "not_determined")
        message = ""
        can_open = reason not in ("restricted", "unavailable")
    if not message:
        message = user_detail_for(PermissionId.MICROPHONE, reason)
    if reason in ("restricted", "unavailable"):
        hint, hint_code = "", ""
    elif reason == "not_determined":
        # An app that has never asked is not listed in that pane yet: the test
        # button is what makes macOS show its dialog, so point there first.
        hint = "Press the test button and choose Allow in the macOS dialog."
        hint_code = "allow_mic_dialog"
    else:
        hint = f"Allow Microphone access in {path}, then retry."
        hint_code = "allow_mic_settings"
    return {
        "permission_required": True,
        "permission": "microphone",
        "can_open_settings": can_open,
        "message": message,
        "hint": hint,
        # Translatable hint (``WAKE_HINT_CODES``); ``path`` fills the settings
        # pane name. ``message`` is the permission layer's own sentence.
        "hint_code": hint_code,
        "message_params": {"path": str(path)},
    }


def _blocked_mic_level_result(request: Request, result: object | None = None) -> dict[str, object]:
    return {
        "max_dbfs": -120.0,
        "no_device": False,
        "too_quiet": False,
        **_r._microphone_block_fields(request, result),
    }


def _local_whisper_available() -> bool:
    import importlib.util

    return importlib.util.find_spec("faster_whisper") is not None


def _local_wake_model_name() -> str:
    """Configured faster-whisper wake checkpoint, with the packaged default."""
    try:
        from dodaios.core.config import load_config

        cfg = load_config()
        name = str(getattr(getattr(cfg, "stt", None), "wake_model", "base") or "base")
        return name.strip() or "base"
    except Exception:  # noqa: BLE001 — recovery install must keep a safe default
        return "base"


def _local_wake_model_cached(name: str) -> bool:
    """Read-only cache probe; never downloads while a status route is polling."""
    try:
        from dodaios.setup.model_report import _whisper_cached

        return bool(_whisper_cached(name))
    except Exception:  # noqa: BLE001 — an uncertain cache is not ready
        return False


def _download_local_wake_model(name: str) -> None:
    """Download the same checkpoint and cache layout the main installer uses."""
    from dodaios.setup.prefetch import _download_whisper_model

    _download_whisper_model(name)


def _local_speech_ready() -> bool:
    """True only when both the engine package and its wake model are usable."""
    return _r._local_whisper_available() and _r._local_wake_model_cached(
        _r._local_wake_model_name()
    )


# --- Local-speech (any-phrase wake) opt-in install --------------------------
# ``faster-whisper`` powers the ``stt_match`` wake path — the ONLY local way to
# detect an arbitrary, user-invented wake phrase. It is a torch-FREE opt-in
# package (ctranslate2 CPU wheels, cross-platform) that the cloud-first base
# install deliberately omits. Historically it was dropped from
# every extra (2026-05-18, "Groq Whisper API is the new default"), so a fresh
# install could not use a custom wake word at all and silently degraded to the
# bundled "Hey Rhasspy" model. This endpoint pulls the package from INSIDE the
# app and downloads its configured wake checkpoint so any wake word works
# everywhere without dropping to a shell — the §3 "recoverable in-app"
# contract. The spec is pinned to the [local-voice] extra in pyproject.toml so
# the two never drift.
# Aliased, not re-typed: the local-provider catalog owns this string next to the
# models it powers, so the wake-word install and the voice-input install can
# never end up asking pip for two different engines.
_LOCAL_SPEECH_PACKAGE = FASTER_WHISPER_PACKAGE

_local_speech_install_lock = threading.Lock()
# state ∈ {"idle", "running", "done", "error"}; message is the last pip detail.
_local_speech_install: dict[str, str] = {"state": "idle", "message": ""}


def _run_local_speech_install() -> None:
    """Install the engine and wake checkpoint on a daemon worker thread."""
    import importlib

    from dodaios.setup.dependencies import install_pip_package

    # only_binary: this runs on an END USER's machine — pip must never fall
    # back to a source build (av needs FFmpeg dev libs, ctranslate2 a
    # toolchain). No wheel for this Python/OS → fail fast with the honest
    # classify_pip_failure diagnosis instead (BUG-059).
    if _r._local_whisper_available():
        ok, message = True, "Local speech engine already installed."
    else:
        ok, message = install_pip_package(_r._LOCAL_SPEECH_PACKAGE, only_binary=True)
    # Let this same process's find_spec see the freshly-installed package. Once
    # its model is cached, the status endpoint reapplies the wake plan live when
    # a desktop speech pipeline is present.
    importlib.invalidate_caches()
    if ok:
        model_name = _r._local_wake_model_name()
        try:
            _r._download_local_wake_model(model_name)
            message = f"Local speech engine and wake model '{model_name}' are ready."
        except Exception as exc:  # noqa: BLE001 — surface an honest retry state
            ok = False
            message = f"Could not download wake model '{model_name}': {exc}"
    with _r._local_speech_install_lock:
        _r._local_speech_install["state"] = "done" if ok else "error"
        _r._local_speech_install["message"] = message
    _r.log.info("local-speech install finished: ok=%s msg=%s", ok, message[:200])


@router.post("/wake-word/enable-local-speech")
def enable_local_speech(request: Request) -> dict[str, object]:
    """Install faster-whisper plus its wake model so any wake word works.

    Idempotent and non-blocking: returns immediately with a ``state`` the UI
    polls via the status endpoint. A second call while a run is in flight does
    not start a duplicate install.
    """
    if _r._local_speech_ready():
        return {
            "state": "done",
            "already": True,
            "available": True,
            "message": "Local speech pack already installed.",
        }
    with _r._local_speech_install_lock:
        if _r._local_speech_install["state"] == "running":
            return {
                "state": "running",
                "available": False,
                "message": _r._local_speech_install["message"],
            }
        _r._local_speech_install["state"] = "running"
        _r._local_speech_install["message"] = f"Installing {_r._LOCAL_SPEECH_PACKAGE}"
    _r.threading.Thread(
        target=_r._run_local_speech_install,
        name="local-speech-install",
        daemon=True,
    ).start()
    return {"state": "running", "available": False, "message": "Install started."}


@router.get("/wake-word/enable-local-speech/status")
def enable_local_speech_status(request: Request) -> dict[str, object]:
    """Report the local-speech install progress + whether the pack is present."""
    available = _r._local_speech_ready()
    with _r._local_speech_install_lock:
        state = _r._local_speech_install["state"]
        message = _r._local_speech_install["message"]
    # Ready but this process never ran the installer (e.g. installed manually,
    # or by a prior app run) → report done so the UI is truthful.
    if available and state in ("idle", "running"):
        state = "done"
    elif state == "done" and not available:
        # A successful downloader exit is not enough if the cache cannot be
        # opened afterwards. Keep the UI in a retryable, honest state.
        state = "error"
        message = "The local speech install finished, but its wake model is not readable."
    applied_live = False
    if available:
        try:
            from dodaios.speech.wake_model_fetch import resolve_wake_language
            from dodaios.speech.wake_phrase import resolve_wake_plan

            cfg = _r._config(request)
            pipeline = getattr(request.app.state, "speech_pipeline", None)
            if (
                cfg is not None
                and getattr(getattr(cfg, "trigger", None), "wake_word", None) is not None
                and pipeline is not None
                and hasattr(pipeline, "set_wake_plan")
            ):
                plan = resolve_wake_plan(
                    cfg.trigger.wake_word,
                    local_whisper_available=True,
                    language=resolve_wake_language(cfg),
                )
                pipeline.set_wake_plan(plan)
                applied_live = True
        except Exception as exc:  # noqa: BLE001 — install status must never 500
            _r.log.warning("local-speech wake live-apply skipped: %s", exc)
    return {
        "state": state,
        "message": message,
        "available": available,
        "applied_live": applied_live,
        "restart_required": available and not applied_live,
    }


@router.get("/wake-word")
def get_wake_word(request: Request) -> dict[str, object]:
    from dodaios.core.config import WakeWordConfig
    from dodaios.core.wake_constants import INSTANT_WAKE_PHRASES, WAKE_ENGINES

    cfg = _r._config(request)
    ww = None
    enabled = False
    if cfg is not None and getattr(cfg, "trigger", None) is not None:
        ww = getattr(cfg.trigger, "wake_word", None)
        enabled = bool(getattr(cfg.trigger, "wake_word_enabled", False))
    if ww is None:
        ww = WakeWordConfig()
    return {
        "phrase": ww.phrase,
        "engine": ww.engine,
        "custom_model_path": ww.custom_model_path,
        "fuzzy_match_ratio": ww.fuzzy_match_ratio,
        # The independent wake-word language pin ("auto" = legacy cascade).
        "language": str(getattr(ww, "language", "auto") or "auto"),
        "engines": list(WAKE_ENGINES),
        "instant_phrases": list(INSTANT_WAKE_PHRASES),
        "local_whisper_available": _r._local_whisper_available(),
        # The activation master switch: True = always-on wake word (needs a local
        # model), False = Call shortcut only.
        "enabled": enabled,
    }


@router.put("/wake-word")
async def put_wake_word(body: WakeWordBody, request: Request) -> dict[str, object]:
    from types import SimpleNamespace

    from dodaios.core.wake_constants import WAKE_ENGINES
    from dodaios.speech.wake_phrase import resolve_wake_plan

    engine = body.engine.strip().lower()
    if engine not in WAKE_ENGINES:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown wake engine '{body.engine}'. Allowed: {', '.join(WAKE_ENGINES)}.",
        )

    # Sensitivity is read-compat only (2026-07-10): accept it so an old
    # client/CLI body does not 422, but never persist or floor it — every
    # wake path always runs at its calibrated-reliable maximum-speed value.
    if body.sensitivity is not None:
        _r.log.debug(
            "wake-word PUT carried a legacy 'sensitivity' value (%s) — ignored.",
            body.sensitivity,
        )

    # Preview the resolved plan so the UI can tell the user immediately whether
    # the chosen phrase will work as-is or degrade (e.g. no local Whisper).
    # Use the SAME concrete language resolver the runtime wake plan and the model
    # download use (wake_word.language pin → stt.language → ui.language →
    # default), never raw "auto" — a Vosk model is acoustically
    # language-specific, so selection and provisioning must agree on the language.
    from dodaios.speech.wake_model_fetch import resolve_wake_language

    #
    # The preview never decides whether the phrase is saved: the setup wizard's
    # first step saves the name through here, and a failure in this preview
    # must not end that save with an HTTP 500 (issue #1734).
    _wake_lang = ""
    plan = None
    try:
        _wake_lang = resolve_wake_language(_r._config(request))
        plan = resolve_wake_plan(
            SimpleNamespace(
                phrase=body.phrase,
                engine=engine,
                custom_model_path=body.custom_model_path,
                fuzzy_match_ratio=body.fuzzy_match_ratio,
            ),
            local_whisper_available=_r._local_whisper_available(),
            language=_wake_lang,
        )
    except Exception:  # noqa: BLE001 - the save goes on; the log keeps the cause
        _r.log.exception(
            "Resolving the wake plan for the new phrase failed; the phrase is saved "
            "and the voice picks it up on the next start."
        )

    # Best-effort in-memory cfg update so a later cfg read agrees pre-restart.
    # Only the fields the client actually sent (non-None) are applied, mirroring
    # the persistence path — an omitted optional field keeps its existing value.
    cfg = _r._config(request)
    if cfg is not None and getattr(cfg, "trigger", None) is not None:
        ww = getattr(cfg.trigger, "wake_word", None)
        updates: dict[str, object] = {"phrase": body.phrase, "engine": engine}
        if body.custom_model_path is not None:
            updates["custom_model_path"] = body.custom_model_path
        if body.fuzzy_match_ratio is not None:
            updates["fuzzy_match_ratio"] = body.fuzzy_match_ratio
        for key, value in updates.items():
            try:
                setattr(ww, key, value)
            except Exception as exc:  # noqa: BLE001 — frozen model is not an error
                _r.log.debug("in-memory wake_word.%s update skipped: %s", key, exc)

    persisted = False
    if body.persist:
        try:
            from dodaios.core import config_writer

            config_writer.set_wake_word(
                body.phrase,
                engine=engine,
                custom_model_path=body.custom_model_path,
                fuzzy_match_ratio=body.fuzzy_match_ratio,
            )
            persisted = True
        except Exception as exc:  # noqa: BLE001
            _r.log.warning("wake-word persist failed: %s", exc)

    # Live-apply to the running voice pipeline so the new wake word works
    # immediately — no app restart. This is the fix for "only Hey Jarvis works":
    # the wake model/matcher were previously wired once at startup, so a UI save
    # only took effect on the next boot. Best-effort: a headless/down pipeline
    # just means it applies on next start.
    applied_live = False
    pipeline = getattr(request.app.state, "speech_pipeline", None)
    if plan is not None and pipeline is not None and hasattr(pipeline, "set_wake_plan"):
        try:
            pipeline.set_wake_plan(plan)
            applied_live = True
        except Exception as exc:  # noqa: BLE001 — never fail the save on a live-apply hiccup
            _r.log.warning("wake-word live-apply failed (persisted; applies on restart): %s", exc)

    # Out-of-vocabulary check AT SAVE TIME. The probe already existed but its
    # only caller was the self-test button, so a user whose phrase is missing
    # from the model's lexicon had a wake that can NEVER fire and found out by
    # chance. Reported, never enforced: the probe fails open, the union of
    # installed models may still hear the phrase, and blocking a save on a
    # lexicon guess is exactly the AP-27 trap (a spelling rule deciding whether
    # a wake word is allowed to exist).
    phrase_in_vocab: bool | None = None
    if plan is not None and plan.engine == "vosk_kws":
        try:
            from dodaios.core.wake_constants import resolve_vosk_model_path

            model_path = resolve_vosk_model_path(_wake_lang)
            if model_path:
                from dodaios.plugins.wake.vosk_kws_provider import (
                    vosk_model_supports_phrase,
                )

                phrase_in_vocab = await asyncio.to_thread(
                    vosk_model_supports_phrase, model_path, body.phrase
                )
                if phrase_in_vocab is False:
                    _r.log.info(
                        "wake-word saved but %r is not in the %s model's "
                        "vocabulary — that phrase cannot fire on this engine.",
                        body.phrase,
                        _wake_lang,
                    )
        except Exception:  # noqa: BLE001 — a probe hiccup must never fail a save
            phrase_in_vocab = None

    return {
        "ok": True,
        "phrase": body.phrase,
        "engine": engine,
        "resolved_engine": plan.engine if plan is not None else "none",
        "degraded": plan.degraded if plan is not None else True,
        # False when no local model matches the user's word: the wake word is off
        # and the Call shortcut is the activation.
        "wake_available": plan.wake_available if plan is not None else False,
        # None = not applicable / not probed. False is a WARNING, not a
        # rejection: the phrase saved, but this engine's lexicon has no entry
        # for it, so the UI should say so instead of leaving the user guessing.
        "phrase_in_vocab": phrase_in_vocab,
        "message": plan.message if plan is not None else "",
        # Stable code + fill-in values for ``message`` so the UI can show it in
        # the user's language (``WAKE_PLAN_MESSAGE_CODES``); ``message`` stays.
        "message_code": plan.message_code if plan is not None else "",
        "message_params": dict(plan.message_params) if plan is not None else {},
        "persisted": persisted,
        # When live-applied, the running pipeline already swapped the detector;
        # no restart needed. Otherwise it takes effect on the next voice start.
        "applied_live": applied_live,
        "restart_required": not applied_live,
    }


class WakeActivationBody(BaseModel):
    enabled: bool


def _ask_microphone_for_wake_switch(request: Request, *, enabled: bool) -> dict[str, object]:
    """The wake switch's permission answer: ``{outcome, reason, can_open_settings}``.

    Only switching ON asks (and only on macOS); switching off, and every other OS,
    answers ``not_required`` without touching the permission layer. Never raises.
    """
    answer: dict[str, object] = {
        "outcome": "not_required",
        "reason": "",
        "can_open_settings": False,
    }
    if not enabled or not _r._is_macos():
        return answer
    try:
        result = _r._microphone_service(request).ensure(
            "microphone", feature="wake_word", interactive=True, wait_s=0.0
        )
    except Exception:  # noqa: BLE001 - the switch itself must still be saved
        _r.log.debug("Asking for the microphone from the wake switch failed.", exc_info=True)
        return {"outcome": "unavailable", "reason": "unavailable", "can_open_settings": False}
    return {
        "outcome": str(getattr(result.outcome, "value", result.outcome)),
        "reason": str(result.reason or ""),
        "can_open_settings": bool(result.can_open_settings),
    }


@router.post("/wake-word/activation")
def set_wake_activation(body: WakeActivationBody, request: Request) -> dict[str, object]:
    """Turn the always-on wake word ON/OFF — the "how do you activate the assistant"
    master switch (product rule 2026-07-04).

    ``True`` = always-on wake word, which REQUIRES a local model matching the
    user's own word (see ``resolve_wake_plan``); ``False`` = Call shortcut only.
    This was previously settable only by hand-editing jarvis.toml (default
    False), so a fresh downloader could never enable their wake word in-app.

    Persisted to ``[trigger] wake_word_enabled`` and applied to the running voice
    pipeline when available. Headless/voice-disabled processes keep the setting
    for their next voice start.

    Switching ON is the user's gesture, so on macOS it is the just-in-time moment
    for the microphone: the response gains ``permission`` (``{outcome, reason,
    can_open_settings}``). The switch is saved and applied either way; without a
    grant the wake loop waits (nothing is heard until it is allowed); a refused
    permission reaches the app as one toast through ``PermissionNeeded``, and the
    answer here is for callers that read it (the CLI, agents). Every existing key
    is kept.
    """
    # The ask comes FIRST so the OS dialog appears while the rest of the route
    # works. This handler is a plain ``def`` (a worker thread), so the blocking
    # ``ensure`` with ``wait_s=0`` is the right form: it never waits for the answer.
    permission = _r._ask_microphone_for_wake_switch(request, enabled=bool(body.enabled))
    # Persisting is BEST-EFFORT, exactly like every other settings writer here
    # (put_ui_language, put_wake_word, put_appearance, ...). This route used to
    # raise a 500 instead, and that one inconsistency locked first-time users
    # out of the app: this is the only write onboarding step 04/05 cannot avoid
    # — all three of its paths (save a word, continue degraded, use the Call
    # shortcut) call it — the step has no Skip, and the guide covers the whole
    # window. An unwritable jarvis.toml (not UTF-8, broken TOML, locked file)
    # therefore ended first run at "HTTP 500" with no way forward (BUG-209).
    # The failure is REPORTED, never swallowed: `persisted` and `message` carry
    # it so the UI can say the setting will not survive a restart.
    persisted = False
    try:
        from dodaios.core import config_writer

        config_writer.set_wake_word_enabled(bool(body.enabled))
        persisted = True
    except Exception:  # noqa: BLE001 — best-effort, reported not raised
        # The traceback stays in the log; the client gets a stable sentence.
        _r.log.warning("wake activation persist failed", exc_info=True)
    # Best-effort in-memory update so a later cfg read agrees pre-restart.
    cfg = _r._config(request)
    if cfg is not None and getattr(cfg, "trigger", None) is not None:
        try:
            cfg.trigger.wake_word_enabled = bool(body.enabled)
        except Exception as exc:  # noqa: BLE001 — frozen model is not an error
            _r.log.debug("in-memory wake_word_enabled update skipped: %s", exc)
    applied_live = False
    pipeline = getattr(request.app.state, "speech_pipeline", None)
    if pipeline is not None and hasattr(pipeline, "set_wake_activation"):
        try:
            pipeline.set_wake_activation(bool(body.enabled))
            applied_live = True
        except Exception as exc:  # noqa: BLE001 — persistence already succeeded
            _r.log.warning("wake activation live-apply failed: %s", exc)
    return {
        "ok": True,
        "enabled": bool(body.enabled),
        "applied_live": applied_live,
        # A live-applied switch works right now even when the file write failed;
        # it just will not survive the next start. Both facts are reported.
        "restart_required": not applied_live,
        "persisted": persisted,
        "message": (
            "" if persisted else f"The setting could not be saved to jarvis.toml. {_r.LOG_HINT}"
        ),
        "message_code": "" if persisted else "activation_not_persisted",
        "permission": permission,
    }


@router.post("/wake-word/download-model")
async def download_wake_model(request: Request) -> dict[str, object]:
    """Provision (or repair) the per-language Vosk wake model in-app.

    Recoverable-in-app contract: a user whose Vosk model is
    absent/dead gets a working reliable wake engine without editing jarvis.toml.
    Never 500s on a fetch failure — returns a clear message and the runtime lazy
    net (``BackendBoot.heavy_backend``'s one-shot provision) remains the backstop.
    """
    from dodaios.speech import wake_model_fetch as wmf

    cfg = _r._config(request)
    language = wmf.resolve_wake_language(cfg)
    out = await asyncio.to_thread(wmf.ensure_vosk_model, language)
    present = wmf.vosk_model_present(language)
    return {
        "ok": out is not None,
        "present": present,
        "message": (
            "Wake model ready."
            if present
            else "Could not download the wake model right now; it will retry "
            "automatically. The wake word uses the fallback path until then."
        ),
        "message_code": "model_ready" if present else "model_download_failed",
    }


@router.post("/wake-word/self-test")
async def wake_word_self_test(request: Request) -> dict[str, object]:
    """Readiness check for the configured wake word — the "Test wake word" button.

    Answers, honestly and without a second mic stream (which would fight the
    running pipeline), the three questions that decide whether a spoken wake will
    actually fire: (1) is the right-LANGUAGE local model armed, (2) is the word in
    that model's vocabulary (the silent out-of-vocabulary drop, live 'Hey
    Billionar'), and (3) is the mic delivering signal. Each is a reused building
    block (``resolve_wake_plan`` preview, ``vosk_model_supports_phrase``,
    ``measure_mic_dbfs``), so this route can never disagree with the runtime.
    Never 500s. A green result plus a language-matched model is a real guarantee
    the word will wake — the acoustic mismatch that a wrong-language model causes
    is exactly what (1) surfaces.
    """
    from dodaios.audio.capture import MicrophoneAccessError
    from dodaios.core.wake_constants import resolve_vosk_model_path
    from dodaios.speech.diagnose import measure_mic_dbfs
    from dodaios.speech.wake_model_fetch import resolve_wake_language
    from dodaios.speech.wake_phrase import resolve_wake_plan

    cfg = _r._config(request)
    ww = getattr(cfg.trigger, "wake_word", None)
    phrase = str(getattr(ww, "phrase", "") or "").strip()
    language = resolve_wake_language(cfg)
    plan = resolve_wake_plan(
        ww,
        local_whisper_available=_r._local_whisper_available(),
        language=language,
    )

    def _blocked(
        phrase_in_vocab: bool | None, request_result: object | None = None
    ) -> dict[str, object]:
        return {
            "ok": False,
            "phrase": phrase,
            "engine": plan.engine,
            "language": language,
            "wake_available": bool(plan.wake_available),
            "degraded": bool(plan.degraded),
            "phrase_in_vocab": phrase_in_vocab,
            "max_dbfs": -120.0,
            "mic_ok": False,
            "no_device": False,
            **_r._microphone_block_fields(request, request_result),
        }

    # The test button is the just-in-time moment for the microphone: a first press
    # on an undecided Mac raises the OS dialog and waits for the answer (up to a
    # minute) without pinning a worker thread. Only a live grant measures anything.
    if _r._is_macos():
        asked = await _r._microphone_service(request).ensure_async(
            "microphone", feature="wake_word", interactive=True, wait_s=60.0
        )
        if not asked.granted:
            return _blocked(None, asked)

    # Vocabulary check only makes sense for the grammar (vosk_kws) engine.
    phrase_in_vocab: bool | None = None
    if plan.engine == "vosk_kws":
        model_path = resolve_vosk_model_path(language)
        if model_path:
            try:
                from dodaios.plugins.wake.vosk_kws_provider import (
                    vosk_model_supports_phrase,
                )

                phrase_in_vocab = await asyncio.to_thread(
                    vosk_model_supports_phrase, model_path, phrase
                )
            except Exception:  # noqa: BLE001 — never fail the check on a probe hiccup
                phrase_in_vocab = None

    try:
        max_dbfs = await measure_mic_dbfs(duration_s=2.0)
    except MicrophoneAccessError as exc:
        # The grant was lost between the ask and the capture: a permission answer,
        # not "no microphone".
        return _blocked(phrase_in_vocab, getattr(exc, "result", None))
    except Exception:  # noqa: BLE001 — treat a failed measurement as no device
        max_dbfs = -120.0
    if not _r._local_microphone_capture_ready(request):
        return _blocked(phrase_in_vocab)
    mic_ok = max_dbfs > -40.0
    no_device = max_dbfs <= -119.9

    # Human-readable verdict + the single most useful next step.
    ok = bool(plan.wake_available) and phrase_in_vocab is not False and mic_ok
    # ``message_code`` / ``hint_code`` (+ ``message_params``) are the stable
    # keys the desktop UI translates (``WAKE_SELF_TEST_CODES``); the English
    # ``message`` / ``hint`` stay for the CLI and API callers.
    message_params: dict[str, str] = {
        "phrase": phrase,
        "engine": str(plan.engine),
        "language": str(language),
    }
    if not phrase:
        message, hint = "No wake word set.", "Type a wake phrase first."
        message_code, hint_code = "no_phrase", "type_phrase"
    elif not plan.wake_available:
        message, hint = plan.message, "Download the local model or use the hotkey."
        message_code, hint_code = plan.message_code, "download_or_hotkey"
        message_params = {**message_params, **dict(plan.message_params)}
    elif phrase_in_vocab is False:
        message = f"'{phrase}' is not in the {language} model's vocabulary."
        hint = "Pick a real word of your language, or use a different phrase."
        message_code, hint_code = "not_in_vocab", "pick_real_word"
    elif no_device:
        message, hint = "No microphone detected.", "Connect/enable a mic."
        message_code, hint_code = "no_microphone", "connect_mic"
    elif not mic_ok:
        message, hint = "Mic signal is very quiet.", "Speak louder or raise input gain."
        message_code, hint_code = "mic_quiet", "speak_louder"
    else:
        message = (
            f"Ready: '{phrase}' on engine '{plan.engine}' (language '{language}'). Say it to wake."
        )
        hint = ""
        message_code, hint_code = "ready", ""

    return {
        "ok": ok,
        "phrase": phrase,
        "engine": plan.engine,
        "language": language,
        "wake_available": bool(plan.wake_available),
        "degraded": bool(plan.degraded),
        "phrase_in_vocab": phrase_in_vocab,
        "max_dbfs": max_dbfs,
        "mic_ok": mic_ok,
        "no_device": no_device,
        "permission_required": False,
        "message": message,
        "hint": hint,
        "message_code": message_code,
        "message_params": message_params,
        "hint_code": hint_code,
    }


@router.get("/wake-word/mic-level")
async def wake_mic_level(request: Request) -> dict[str, object]:
    """Live mic dBFS for the onboarding wake step (Task 7: mic + spoken-word
    verification before ``acknowledgeWakeWord``). Never 500s — a headless/no-mic
    host reports ``no_device=True`` rather than raising. Warn threshold −40 dBFS
    matches ``dodaios.speech.diagnose`` (same measurement helper, so the CLI
    diagnostics and this route can never disagree on what "too quiet" means).
    """
    from dodaios.audio.capture import MicrophoneAccessError
    from dodaios.speech.diagnose import measure_mic_dbfs

    # A GET never asks: it reads the state silently and reports "permission
    # required" until the gesture routes (the wake switch, the self-test button)
    # have got the microphone granted.
    if not _r._local_microphone_capture_ready(request):
        return _r._blocked_mic_level_result(request)
    try:
        max_dbfs = await measure_mic_dbfs(duration_s=3.0)
    except MicrophoneAccessError as exc:  # a lost grant is a permission answer, not an error
        return _r._blocked_mic_level_result(request, getattr(exc, "result", None))
    except Exception:  # noqa: BLE001 — defensive guard: if measurement fails, treat as no device
        max_dbfs = -120.0
    if not _r._local_microphone_capture_ready(request):
        return _r._blocked_mic_level_result(request)
    return {
        "max_dbfs": max_dbfs,
        "no_device": max_dbfs <= -119.9,
        "too_quiet": -119.9 < max_dbfs < -40.0,
        "permission_required": False,
    }


# Curated safe combos for the voice-keybind UI quick-picks. Every entry passes
# ``validate_hotkey`` on win32, darwin AND linux, and avoids the OS-critical
# chords. ``f3+f4`` used to be in this list and was removed: it is the shipped
# Call combo, so it collided with an existing binding every single time and the
# quick-pick could never be saved.
_KEYBIND_SUGGESTIONS = [
    "ctrl+right_alt+j",
    "ctrl+right_alt+k",
    "ctrl+right_alt+space",
    "ctrl+shift+space",
    "ctrl+shift+d",
    "ctrl+shift+j",
    "ctrl+alt+d",
]


def _available_suggestions(bound: dict[str, str]) -> list[str]:
    """Quick-picks minus everything that would be rejected on save.

    The collision rule lives in ONE place —
    ``dodaios.trigger.hotkey.combos_collide`` — and this list must be filtered
    by exactly that function, never by a hand-rolled token comparison. A raw
    token comparison here would leave a quick-pick in the list that the save
    route then refuses (``ctrl+left_alt+…`` and ``ctrl+right_alt+…`` are the
    same registration), which is a guaranteed 400 the moment the user clicks
    it. The server owns the rule, so the server owns the list.
    """
    from dodaios.trigger.hotkey import combos_collide

    taken = [c for c in bound.values() if c and c.strip()]
    return [
        suggestion
        for suggestion in _r._KEYBIND_SUGGESTIONS
        if not any(combos_collide(suggestion, other) for other in taken)
    ]


# ---------------------------------------------------------------------------
# Voice keybinds (editable): every action in config_writer.KEYBIND_ACTIONS —
# Call, Hangup, push-to-talk dictation and hands-free dictation. GET returns all
# of them plus their defaults; PUT changes one action at a time. The action list
# is never restated here; it is read from KEYBIND_ACTIONS / KEYBIND_TOML_KEY so
# a new action reaches this route, the CLI and the UI in one edit.
# Persisted to jarvis.toml [trigger] AND live-applied
# to the running voice pipeline (set_keybinds → HotkeyTrigger.rearm), so a
# change takes effect immediately without a restart; a headless/down pipeline
# falls back to "applies on next start".
# ---------------------------------------------------------------------------


def _keybind_values(trig: object) -> dict[str, str]:
    """Current combo per action, falling back to TriggerConfig defaults."""
    from dodaios.core.config import TriggerConfig
    from dodaios.core.config_writer import KEYBIND_TOML_KEY

    d = TriggerConfig()
    out: dict[str, str] = {}
    for action, field in KEYBIND_TOML_KEY.items():
        default = getattr(d, field)
        out[action] = str(getattr(trig, field, default)) if trig is not None else default
    return out


class KeybindBody(BaseModel):
    action: str = Field(
        ...,
        description="One of config_writer.KEYBIND_ACTIONS "
        "(call | hangup | dictate | dictate_toggle)",
    )
    hotkey: str = Field(..., max_length=64)
    persist: bool = Field(default=True, description="Persist to jarvis.toml")


@router.get("/keybinds")
def get_keybinds(request: Request) -> dict[str, object]:
    from dodaios.core.config import TriggerConfig
    from dodaios.core.config_writer import KEYBIND_TOML_KEY
    from dodaios.trigger.hotkey import mouse_hotkeys_available, mouse_hotkeys_reason_code

    cfg = _r._config(request)
    trig = getattr(cfg, "trigger", None) if cfg is not None else None
    d = TriggerConfig()
    # A change only needs a restart when there is no live pipeline to re-arm
    # (headless / not yet started). With a running pipeline, saves apply live.
    pipeline = getattr(request.app.state, "speech_pipeline", None)
    restart_required = pipeline is None or not hasattr(pipeline, "set_keybinds")
    current = _r._keybind_values(trig)
    # Can THIS host fire a mouse-button shortcut at all? Asked of the one
    # capability probe, never of a platform name (AP-21/AP-23): it is false on
    # Wayland, on macOS without pyobjc Quartz and on Linux without the opt-in
    # pynput extra. Without this field the picker offered mouse buttons
    # everywhere and they silently never fired on those hosts; with it the UI
    # hides the cluster and prints the probe's own English sentence.
    mouse_ok, mouse_reason = mouse_hotkeys_available()
    return {
        "keybinds": current,
        # DERIVED, never a hand-written dict. A literal map here is the AP-4
        # trap in its purest form: a new action lands in KEYBIND_ACTIONS, the
        # UI renders its row, and the row's "reset to default" reads undefined
        # because one of the four layers was never told.
        "defaults": {
            action: str(getattr(d, field, "")) for action, field in KEYBIND_TOML_KEY.items()
        },
        "suggestions": _r._available_suggestions(current),
        "mouse_buttons": {
            "supported": mouse_ok,
            "reason": mouse_reason,
            # Stable code for ``reason`` (``MOUSE_HOTKEY_REASONS``) so the UI
            # shows it in the user's language; ``reason`` stays English.
            "reason_code": mouse_hotkeys_reason_code(mouse_reason),
        },
        "restart_required": restart_required,
    }


@router.get("/keybinds/held")
def get_keybind_held(request: Request) -> dict[str, object]:
    """Live modifier keys currently held, for the in-app recorder.

    ``available`` is the capability probe: False on hosts that cannot read
    modifier state (Wayland, headless, missing Quartz). The recorder then
    keeps using DOM events and the on-screen picker instead of hanging.
    """
    from dodaios.trigger.hotkey import modifier_snapshot

    backend_held: set[str] | None = None
    pipeline = getattr(request.app.state, "speech_pipeline", None)
    trigger = getattr(pipeline, "_hotkey_trigger", None) if pipeline is not None else None
    probe = getattr(trigger, "held_tokens", None) if trigger is not None else None
    if callable(probe):
        try:
            raw = probe()
        except Exception:  # noqa: BLE001 — a failed probe is "unknown"
            _r.log.debug("held_tokens() failed", exc_info=True)
            raw = None
        if raw is not None:
            backend_held = set(raw)

    tokens, reason = modifier_snapshot(backend_held=backend_held)
    return {
        "available": tokens is not None,
        "tokens": sorted(tokens) if tokens is not None else [],
        "reason": reason,
    }


def _ask_input_monitoring_for_saved_shortcut(
    request: Request, *, hotkey: str, changed: bool = True
) -> None:
    """Ask macOS for Input Monitoring because the user just SAVED a global shortcut.

    A global shortcut is a background listener: nothing the user does at the moment
    they press it could carry a system dialog, so the save is the one gesture that
    can. macOS only, only for a combo that is actually bound (clearing a shortcut is
    a no-op for the OS), only when the save CHANGED the combo (re-saving the value
    already in force is not a new gesture and must not re-open an episode, so a
    denied permission is not announced again by an identical save), and only while
    the key tap is not already listening. ``wait_s=0`` returns at once: the route
    never waits for the dialog, and the outcome reaches the app as
    ``PermissionNeeded`` / ``PermissionResolved`` (the hotkey trigger re-arms itself
    on the grant). Never raises and never asks at launch: the save is the only
    caller.

    Any caller that passes the route's auth counts as the user's gesture, the same
    as the wake-word activation route: the request is bounded (one ask per episode,
    never ``allow_outside_app``) and the dialog is macOS's own.
    """
    if not hotkey or not changed or not _r._is_macos():
        return
    pipeline = getattr(request.app.state, "speech_pipeline", None)
    trigger = getattr(pipeline, "_hotkey_trigger", None) if pipeline is not None else None
    probe = getattr(trigger, "listening", None)
    if callable(probe):
        try:
            if probe() is True:
                return  # the tap is up: Input Monitoring is already working
        except Exception:  # noqa: BLE001 - a failed probe reads "unknown", not "listening"
            _r.log.debug("The shortcut tap liveness probe failed.", exc_info=True)
    try:
        _r._microphone_service(request).ensure(
            "input_monitoring", feature="global_shortcuts", interactive=True, wait_s=0.0
        )
    except Exception:  # noqa: BLE001 - the shortcut itself is saved either way
        _r.log.debug("Asking for Input Monitoring after a shortcut save failed.", exc_info=True)


@router.put("/keybinds")
def put_keybind(body: KeybindBody, request: Request) -> dict[str, object]:
    from dodaios.core.config_writer import KEYBIND_ACTIONS, KEYBIND_TOML_KEY
    from dodaios.trigger.hotkey import (
        MOUSE_BUTTON_TOKENS,
        combos_collide,
        mouse_hotkeys_available,
        normalized_combo_tokens,
        validate_hotkey,
    )

    action = body.action.strip().lower()
    if action not in KEYBIND_ACTIONS:
        raise HTTPException(status_code=400, detail=f"unknown action: {action}")
    hotkey = body.hotkey.strip().lower()

    cfg = _r._config(request)
    trig = getattr(cfg, "trigger", None) if cfg is not None else None

    # Everything the save accepts but the user should still know about. Sent
    # back with the response so the UI can show it without a second request.
    cautions: list[str] = []

    if hotkey:
        # The backend is the authority — a browser key-capture cannot be
        # trusted to filter OS-critical / unusable combos (AltGr detection is
        # unreliable there).
        verdict = validate_hotkey(hotkey)
        ok, reason = verdict.ok, verdict.reason
        if not ok:
            raise HTTPException(status_code=400, detail=reason)
        cautions.extend(getattr(verdict, "cautions", ()) or ())

        # A mouse button is only offerable where the host can actually watch
        # the buttons globally. Asked of the ONE capability probe, never of a
        # platform name (AP-21/AP-23): accepting a shortcut that can never
        # fire here — Wayland, macOS without pyobjc Quartz, Linux without the
        # pynput extra — is the silent dishonesty this project refuses. The
        # tokens are read from the NORMALIZED combo so the alias spellings
        # (``mouse_back`` → ``mouse_x1``) are caught too.
        if normalized_combo_tokens(hotkey) & MOUSE_BUTTON_TOKENS:
            mouse_ok, mouse_reason = mouse_hotkeys_available()
            if not mouse_ok:
                raise HTTPException(status_code=400, detail=mouse_reason)

        # Collision check: one chord can't both answer and hang up. Delegated
        # to ``combos_collide`` — the ONE place that knows two shortcuts are
        # the same registration. Comparing RAW tokens here (what this route
        # used to do) accepted ``ctrl+left_alt+j`` alongside
        # ``ctrl+right_alt+j``: both normalize to the same chord, so the
        # second registration lost the race and that action silently never
        # fired. The rule itself is unchanged — identical sets collide, and so
        # does any subset/superset pair, because the polling backend matches a
        # combo as soon as its keys are down (call=f1 + hangup=f1+f2 → F1+F2
        # triggers both). An unbound other action never collides.
        # Two DIFFERENT actions on the SAME registration is the one case
        # nothing downstream can resolve: the backend sees one chord and no
        # rule can say which action the user meant. That stays refused.
        #
        # An overlap where one combo merely CONTAINS the other is a different
        # thing, and refusing it broke the maintainer's stated requirement that
        # any combination be usable: a modifier-only chord like ctrl+alt is a
        # subset of nearly every other shortcut, so the rule rejected almost
        # every one of them. The consequence is real but it is the user's to
        # accept, so it is now reported as a caution and the save goes through.
        mine = normalized_combo_tokens(hotkey)
        for other_action, other_combo in _r._keybind_values(trig).items():
            if other_action == action or not other_combo.strip():
                continue
            theirs = normalized_combo_tokens(other_combo)
            if not combos_collide(hotkey, other_combo):
                continue
            if mine == theirs:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"'{hotkey}' is already the shortcut for "
                        f"'{other_action}' ('{other_combo.strip().lower()}') — "
                        "the two are the same key press, so nothing could tell "
                        "them apart. Clear that one first, or pick other keys."
                    ),
                )
            wider, narrow = (
                (other_combo.strip().lower(), hotkey)
                if mine < theirs
                else (hotkey, other_combo.strip().lower())
            )
            cautions.append(
                f"'{narrow}' is contained in '{wider}' ('{other_action}'), so "
                f"pressing '{wider}' triggers both. Clear one of them if that "
                "is not what you want."
            )
    # else: hotkey == "" is an explicit "unbind this action" request (Settings
    # Clear button) — skip validate_hotkey (that rule exists for "still
    # recording", not "cleared on purpose") and skip the collision check
    # (an unbound action cannot collide with anything).

    field = KEYBIND_TOML_KEY[action]
    # Read BEFORE the overwrite below: the Input Monitoring ask only follows a save
    # that changes the combo.
    previous = _r._keybind_values(trig).get(action, "").strip().lower()
    if trig is not None:
        try:
            setattr(trig, field, hotkey)
        except Exception as exc:  # noqa: BLE001 — frozen model is not an error
            _r.log.debug("in-memory trigger.%s update skipped: %s", field, exc)

    persisted = False
    if body.persist:
        try:
            from dodaios.core import config_writer

            config_writer.set_keybind(action, hotkey)
            persisted = True
        except Exception as exc:  # noqa: BLE001
            _r.log.warning("keybind persist failed: %s", exc)

    # Live-apply to the running voice pipeline so the new combo (or the
    # cleared state) takes effect immediately — no app restart. Best-effort —
    # a headless/down pipeline just means it applies on next start.
    applied_live = False
    pipeline = getattr(request.app.state, "speech_pipeline", None)
    if pipeline is not None and hasattr(pipeline, "set_keybinds"):
        try:
            # An empty hotkey re-arms with an empty list, not a list containing
            # "", so clearing a shortcut reliably disables that action.
            pipeline.set_keybinds(**{action: [hotkey] if hotkey else []})
            applied_live = True
        except Exception as exc:  # noqa: BLE001 — never fail the save on a live-apply hiccup
            _r.log.warning("keybind live-apply failed (persisted; applies on restart): %s", exc)

    # Last, after the save and the live re-arm: saving a global shortcut is the
    # just-in-time moment for Input Monitoring (macOS only; see the helper).
    _r._ask_input_monitoring_for_saved_shortcut(request, hotkey=hotkey, changed=previous != hotkey)

    return {
        "ok": True,
        "action": action,
        "hotkey": hotkey,
        "persisted": persisted,
        # When live-applied the running trigger already re-armed; no restart
        # needed. Otherwise it takes effect on the next voice start.
        "applied_live": applied_live,
        "restart_required": not applied_live,
        # Accepted, but worth knowing: a modifier-only chord that also fires
        # inside longer ones, an OS shortcut the system may take first, or an
        # overlap with another action. Sentences, ready to show.
        "cautions": cautions,
    }
