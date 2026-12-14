"""The saved billing choice for Gemini Live, including older configurations."""
from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import tomlkit

from dodaios.core.realtime_drift_pin import follow_realtime_choice

Access = Literal["api_key", "subscription"]
PROVIDER = "gemini-live"
#: The voices the official client offers for a subscription call. It has no
#: command that lists them; an unknown name leaves the client on its own voice.
VOICES: tuple[str, ...] = (
    "Fola", "Arlo", "Cleo", "Finn", "Gero", "Lora", "Neno", "Olin", "Tari",
)
SPEED_RANGE: tuple[float, float] = (0.5, 3.0)
#: The thinking model a call uses when the person chose none. A call needs the
#: quickest one: measured in December 2026, it answered a tool request in about
#: 5 s, the client's own default in about 27 s. The client falls back to its
#: default when an account does not list this id.
FAST_THINKING_MODEL = "gemini-4-hydrogen-low"
#: A preference outside the client's model-id grammar, never a command-line id.
ACCOUNT_DEFAULT = "@account-default"
INSTRUCTIONS_MAX_CHARS = 4000
#: The id goes on the client's command line: it must not read as an option.
_MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,119}")
#: Control characters would act as keys in the client's terminal.
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


@dataclass(frozen=True, slots=True)
class CallOptions:
    """What the person chose for calls on their Google subscription."""

    voice: str = ""
    interruptions: bool = False
    speed: float = 1.0
    thinking_model: str = ""
    instructions: str = ""

    @property
    def model(self) -> str:
        """The client's model argument, or empty to follow its account default."""
        if self.thinking_model == ACCOUNT_DEFAULT:
            return ""
        return self.thinking_model or FAST_THINKING_MODEL


def model_id_ok(value: str) -> bool:
    """Whether a thinking model id may go on the client's command line."""
    return _MODEL_ID.fullmatch(value) is not None


def clean_call_options(
    voice: object = "", interruptions: object = False, speed: object = 1.0,
    thinking_model: object = "", instructions: object = "",
) -> CallOptions:
    """Bring saved or submitted values into the range the client accepts."""
    name = str(voice or "").strip()
    try:
        pace = float(speed)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        # Not a number (a settings file edited by hand): the normal speed.
        pace = 1.0
    if not SPEED_RANGE[0] <= pace <= SPEED_RANGE[1]:
        pace = 1.0
    model = str(thinking_model or "").strip()
    rules = _CONTROL.sub("", str(instructions or "")).strip()
    return CallOptions(
        voice=name if name in VOICES else "",
        interruptions=interruptions is True,
        speed=round(pace, 2),
        thinking_model=model if model == ACCOUNT_DEFAULT or model_id_ok(model) else "",
        instructions=rules[:INSTRUCTIONS_MAX_CHARS],
    )


def call_options(cfg: Any) -> CallOptions:
    google = getattr(cfg, "google", None)
    return clean_call_options(
        getattr(google, "live_voice", ""),
        getattr(google, "live_interruptions", False),
        getattr(google, "live_speed", 1.0),
        getattr(google, "live_thinking_model", ""),
        getattr(google, "live_instructions", ""),
    )


def access_mode(cfg: Any) -> Access:
    raw = getattr(getattr(cfg, "google", None), "live_access", "")
    return "subscription" if raw == "subscription" else "api_key"


def subscription_selected(cfg: Any) -> bool:
    realtime = getattr(getattr(cfg, "brain", None), "realtime", None)
    return getattr(realtime, "provider", "") == PROVIDER and access_mode(cfg) == "subscription"


def client_path() -> str | None:
    windows = os.name == "nt"
    name = "agy.exe" if windows else "agy"
    directory = (
        Path(os.environ.get("LOCALAPPDATA", "")) / "agy" / "bin"
        if windows
        else Path.home() / ".local" / "bin"
    )
    return shutil.which(name) or shutil.which(name, path=str(directory))


def set_call_options(options: CallOptions, *, path: Path | None = None) -> None:
    """Save the subscription call choices in one locked, BOM-safe commit."""
    from dodaios.core import config_writer as cw

    target = cw._ensure_writable_config_path(cw.DEFAULT_CONFIG_FILE if path is None else path)
    with cw._WRITE_LOCK:
        doc, bom = cw._read_doc(target)
        if "google" not in doc:
            doc["google"] = tomlkit.table()
        doc["google"]["live_voice"] = options.voice
        doc["google"]["live_interruptions"] = options.interruptions
        doc["google"]["live_speed"] = options.speed
        doc["google"]["live_thinking_model"] = options.thinking_model
        doc["google"]["live_instructions"] = options.instructions
        cw._write_doc(target, doc, bom)
    cw.clear_config_cache()


def set_google_live_access(access: str, *, path: Path | None = None) -> None:
    """Activate Gemini and its billing mode in one locked, BOM-safe commit."""
    from dodaios.core import config_writer as cw

    if access not in {"api_key", "subscription"}:
        raise ValueError("Unknown Gemini Live access mode")
    target = cw._ensure_writable_config_path(cw.DEFAULT_CONFIG_FILE if path is None else path)
    with cw._WRITE_LOCK:
        doc, bom = cw._read_doc(target)
        if "google" not in doc:
            doc["google"] = tomlkit.table()
        if "brain" not in doc:
            doc["brain"] = tomlkit.table()
        if "realtime" not in doc["brain"]:
            doc["brain"]["realtime"] = tomlkit.table()
        doc["google"]["live_access"] = access
        doc["brain"]["realtime"]["provider"] = PROVIDER
        if "model" in doc["brain"]["realtime"] and doc["brain"]["realtime"]["model"]:
            doc["brain"]["realtime"]["model"] = ""
        cw._write_doc(target, doc, bom)
    cw.clear_config_cache()
    # A saved GPT-Live profile pins brain.realtime in the drift-guard
    # reference; move the pin too, or the guard reverts this choice.
    follow_realtime_choice({"provider": PROVIDER, "model": ""})
