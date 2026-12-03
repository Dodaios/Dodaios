"""The saved billing choice for Gemini Live, including older configurations."""
from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any, Literal

import tomlkit

Access = Literal["api_key", "subscription"]
PROVIDER = "gemini-live"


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
        cw._write_doc(target, doc, bom)
    cw.clear_config_cache()
