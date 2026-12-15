"""Pydantic models as the single source of truth for WebSocket messages.

Outgoing events are shaped onto the wire via `event_to_ws_envelope()`.
Incoming frames are validated against `WSMessageIn` or `WSCommand`
(discriminator: `type` field).

These models are exported to JSON schema in Phase 1a (via
`scripts/export_ws_schema.py`) and generated into Zod validators on the
frontend, so front- and backend stay structurally in sync.
"""

from __future__ import annotations

import json
from dataclasses import fields as dataclass_fields
from dataclasses import is_dataclass
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from dodaios.core.events import (
    ActionDenied,
    ActionExecuted,
    ActionProposed,
    Event,
    TerminalCommandExecuted,
    ToolCallCompleted,
    ToolCallStarted,
    VoiceBootStatus,
)
from dodaios.core.redact import redact_secrets, redact_value
from dodaios.safety.command_impact import classify_command

try:
    import orjson as _orjson_module
except ImportError:  # The base install uses the standard fallback.
    _orjson = None
else:
    _orjson = _orjson_module


def dumps_ws_json(data: Any) -> str:
    """Serialize a WebSocket frame to JSON text using ``orjson`` when available."""
    if _orjson is not None:
        return _orjson.dumps(
            data,
            option=_orjson.OPT_NON_STR_KEYS,
            default=str,
        ).decode("utf-8")
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str)

# ----------------------------------------------------------------------
# Outgoing (Server → Client)
# ----------------------------------------------------------------------


class WSEventEnvelope(BaseModel):
    """Wraps an arbitrary bus event for transport to the UI.

    The payload deliberately stays `dict[str, Any]` — the UI renders
    generically based on `event_name`, and type-specific views cast
    against known payload shapes.
    """

    type: Literal["event"] = "event"
    event_name: str
    trace_id: str
    timestamp_ns: int
    source_layer: str
    payload: dict[str, Any] = Field(default_factory=dict)


class WSWelcome(BaseModel):
    """First frame sent after `accept()`."""

    type: Literal["welcome"] = "welcome"
    session_id: str
    version: str


class WSAudioLevel(BaseModel):
    """Ephemeral normalized voice levels for lightweight UI animation.

    Both directions of the conversation, because a bar that draws one of them
    and mimes the other is telling half a truth: ``input`` is the microphone
    (``dodaios.audio.mic_level``), ``output`` is what the speakers are emitting
    (``dodaios.audio.level_tap``, which already schedules each level for the
    moment its audio block becomes AUDIBLE rather than the moment PortAudio
    accepted it — so the number a client draws is in step with what the person
    hears).

    ``output`` carries a default so a client parsing an older server, or a
    server with no player at all, still validates.
    """

    type: Literal["audio.level"] = "audio.level"
    input: float = Field(ge=0.0, le=1.0)
    output: float = Field(default=0.0, ge=0.0, le=1.0)


# ----------------------------------------------------------------------
# Incoming (Client → Server)
# ----------------------------------------------------------------------


class WSMessageIn(BaseModel):
    """User message from the UI — text chat, voice transcript, or action."""

    type: Literal["message"] = "message"
    kind: Literal["text", "voice", "system", "action"] = "text"
    content: str
    metadata: dict[str, Any] | None = None


class WSCommand(BaseModel):
    """Control command from the UI — ping + terminal control.

    Provider switching and secret updates now run over REST
    (POST /api/brain/switch, POST /api/secrets/{key}) — the WS channel
    is a pure event-read lane for UI state.
    """

    type: Literal["command"] = "command"
    action: Literal[
        "ping",
        "test_event",
        "terminal.spawn",
        "terminal.input",
        "terminal.resize",
        "terminal.close",
        # Mic-dictation: payload {"mode": "start" | "stop", "target": "chat" |
        # "insert"}. Transcribe-only — never reaches the brain. "chat" (the
        # default) fills the composer; "insert" pastes into the focused field
        # of whatever application is in front.
        "stt_dictate",
        # A window's answer to a dictation routed into the app: payload
        # {"id": <DictationTranscript.delivery_id>, "result": "field" |
        # "terminal" | "composer" | "inactive" | "none"}.
        "dictation_delivery",
        # Drag-drop a mission/output card onto the Jarvis dock: payload
        # {slug, utterance, status, summary?, error?, mission_id?, thread_id?}.
        # Pulls the sub-agent task into the live conversation context.
        "mission.inject",
    ]
    payload: dict[str, Any] = Field(default_factory=dict)


# ----------------------------------------------------------------------
# Event sanitizer
# ----------------------------------------------------------------------

_ENVELOPE_FIELDS = frozenset({"trace_id", "timestamp_ns", "source_layer"})
_EVENT_PAYLOAD_FIELDS_CACHE: dict[type, tuple[str, ...]] = {}


def _payload_field_names(cls: type) -> tuple[str, ...]:
    names = _EVENT_PAYLOAD_FIELDS_CACHE.get(cls)
    if names is None:
        names = tuple(
            f.name for f in dataclass_fields(cls) if f.name not in _ENVELOPE_FIELDS
        )
        _EVENT_PAYLOAD_FIELDS_CACHE[cls] = names
    return names


def _jsonable(value: Any) -> Any:
    """Recursively project non-JSON-serializable values onto primitive types."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if is_dataclass(value) and not isinstance(value, type):
        return {
            f.name: _jsonable(getattr(value, f.name))
            for f in dataclass_fields(value)
        }
    if isinstance(value, bytes):
        try:
            return value.decode("utf-8")
        except UnicodeDecodeError:
            return value.hex()
    # A Pydantic BaseModel has model_dump; fallback: str()
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        return _jsonable(dump())
    return str(value)


def _enrich_shell_impact(event: Event, payload: dict[str, Any]) -> None:
    """Attach the command-impact classification to run_shell ActionProposed.

    Display metadata for the live command activity UI: the frontend shows a
    plain-language badge (reads / modifies / deletes) next to the running
    command. Classified HERE, at the UI boundary, with the same
    ``dodaios.safety.command_impact`` module the risk-tier hook and the voice
    confirmation use — one source of truth, no TypeScript twin to drift
    (the five-layer-enum lesson). Best-effort: display metadata must never
    break the WS feed, and the event itself stays untouched (frozen).
    """
    if not isinstance(event, ActionProposed) or payload.get("tool_name") != "run_shell":
        return
    try:
        args = payload.get("args")
        command = args.get("command") if isinstance(args, dict) else None
        if not isinstance(command, str) or not command.strip():
            return
        impact = classify_command(command)
        payload["impact"] = {
            "level": impact.level,
            "commands": ", ".join(dict.fromkeys(impact.commands)),
        }
    except Exception:  # noqa: BLE001 — cosmetic enrichment only
        return


def _redact_ws_payload(event: Event, payload: dict[str, Any]) -> None:
    """Mask secrets in tool/command telemetry before it leaves the server."""
    if isinstance(event, ActionProposed):
        if "args" in payload:
            payload["args"] = redact_value(payload["args"], max_str_chars=1024)
        if isinstance(payload.get("rationale"), str):
            payload["rationale"] = redact_secrets(payload["rationale"])
    elif isinstance(event, ActionExecuted):
        if isinstance(payload.get("error"), str):
            payload["error"] = redact_secrets(payload["error"])
        if isinstance(payload.get("output_preview"), str):
            payload["output_preview"] = redact_secrets(payload["output_preview"])
    elif isinstance(event, ActionDenied):
        if isinstance(payload.get("reason"), str):
            payload["reason"] = redact_secrets(payload["reason"])
    elif isinstance(event, ToolCallStarted):
        if isinstance(payload.get("args_preview"), str):
            payload["args_preview"] = redact_secrets(payload["args_preview"])
    elif isinstance(event, ToolCallCompleted):
        if isinstance(payload.get("error"), str):
            payload["error"] = redact_secrets(payload["error"])
        if isinstance(payload.get("output_preview"), str):
            payload["output_preview"] = redact_secrets(payload["output_preview"])
    elif isinstance(event, TerminalCommandExecuted):
        if isinstance(payload.get("command"), str):
            payload["command"] = redact_secrets(payload["command"])


def event_to_ws_envelope(event: Event) -> dict[str, Any]:
    """Serializes a bus event into a JSON-able `WSEventEnvelope` dict.

    - `trace_id`, `timestamp_ns`, `source_layer` are lifted onto the envelope
      level.
    - All other fields end up in `payload`.
    - UUIDs → str, nested dataclasses → dict, bytes → utf8/hex.
    """
    if not is_dataclass(event) or isinstance(event, type):
        # Should never happen — events are always dataclasses.
        raise TypeError(f"Event {type(event).__name__} is not a dataclass")

    payload: dict[str, Any] = {
        name: _jsonable(getattr(event, name))
        for name in _payload_field_names(type(event))
    }

    _enrich_shell_impact(event, payload)
    _redact_ws_payload(event, payload)

    # The bus also uses ready=True to release boot waiters in degraded mode.
    # A browser's ready flag promises speech is usable, so transport the same
    # stricter capability that the desktop overlay and boot harness consume.
    if isinstance(event, VoiceBootStatus):
        payload["ready"] = event.voice_usable

    return {
        "type": "event",
        "event_name": type(event).__name__,
        "trace_id": str(event.trace_id),
        "timestamp_ns": int(event.timestamp_ns),
        "source_layer": str(event.source_layer),
        "payload": payload,
    }
