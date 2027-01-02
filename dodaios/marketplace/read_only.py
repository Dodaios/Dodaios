"""Per-plugin read-only mode: narrow OAuth scopes plus local write blocking.

Users who run Dodaios as a privacy-first local assistant may want calendar,
mail or drive context without granting write or delete authority. When a
supported plugin is listed in ``[marketplace] read_only_plugins``:

1. Browser authorization requests only the provider's read-only OAuth scope(s)
   (``build_pkce_config`` -> :func:`effective_oauth_scopes`).
2. The native tool refuses write/modify/delete actions locally
   (:func:`is_plugin_read_only`), so flipping the switch protects the account
   immediately even before the user reconnects to narrow the OAuth grant.
"""

from __future__ import annotations

import logging
import tomllib
from pathlib import Path

log = logging.getLogger(__name__)

# Read-only OAuth scopes for connectors whose native read paths and connection
# probes work with read-only grants.
READ_ONLY_SCOPES: dict[str, tuple[str, ...]] = {
    "gmail": ("https://www.googleapis.com/auth/gmail.readonly",),
    "google_calendar": ("https://www.googleapis.com/auth/calendar.readonly",),
    "google_drive": ("https://www.googleapis.com/auth/drive.readonly",),
}

# Scopes that indicate write/modify/delete authority on the provider.
_WRITE_SCOPES: dict[str, frozenset[str]] = {
    "gmail": frozenset(
        {
            "https://mail.google.com/",
            "https://www.googleapis.com/auth/gmail.modify",
            "https://www.googleapis.com/auth/gmail.send",
            "https://www.googleapis.com/auth/gmail.compose",
        }
    ),
    "google_calendar": frozenset(
        {
            "https://www.googleapis.com/auth/calendar",
            "https://www.googleapis.com/auth/calendar.events",
        }
    ),
    "google_drive": frozenset(
        {
            "https://www.googleapis.com/auth/drive",
            "https://www.googleapis.com/auth/drive.file",
        }
    ),
}


def supports_read_only(plugin_id: str) -> bool:
    """True when ``plugin_id`` has a supported read-only OAuth & tool mode."""
    return (plugin_id or "").strip().lower() in READ_ONLY_SCOPES


def read_only_scopes(plugin_id: str) -> tuple[str, ...] | None:
    """The read-only OAuth scope tuple for ``plugin_id``, or ``None``."""
    return READ_ONLY_SCOPES.get((plugin_id or "").strip().lower())


def _normalize_ids(raw: object) -> set[str]:
    if not isinstance(raw, (list, tuple, set, frozenset)):
        return set()
    out: set[str] = set()
    for item in raw:
        key = str(item or "").strip().lower()
        if key in READ_ONLY_SCOPES:
            out.add(key)
    return out


def _read_from_toml(path: Path) -> set[str]:
    if not path.is_file():
        return set()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        log.warning("Could not read marketplace.read_only_plugins from %s: %s", path, exc)
        return set()
    marketplace = data.get("marketplace")
    if not isinstance(marketplace, dict):
        return set()
    return _normalize_ids(marketplace.get("read_only_plugins"))


def read_only_plugin_ids(
    cfg: object | None = None,
    *,
    config_path: Path | None = None,
) -> set[str]:
    """Return supported plugin ids currently configured for read-only access."""
    if cfg is not None:
        marketplace = getattr(cfg, "marketplace", None)
        if marketplace is not None and hasattr(marketplace, "read_only_plugins"):
            return _normalize_ids(marketplace.read_only_plugins)
    from dodaios.core.config import resolve_config_path

    return _read_from_toml(config_path or resolve_config_path())


def is_plugin_read_only(
    plugin_id: str,
    cfg: object | None = None,
    *,
    config_path: Path | None = None,
) -> bool:
    """True when ``plugin_id`` is configured to run in read-only mode."""
    key = (plugin_id or "").strip().lower()
    if key not in READ_ONLY_SCOPES:
        return False
    return key in read_only_plugin_ids(cfg, config_path=config_path)


def effective_oauth_scopes(
    plugin_id: str,
    default_scopes: list[str],
    *,
    cfg: object | None = None,
    config_path: Path | None = None,
) -> list[str]:
    """Return read-only OAuth scopes when enabled for ``plugin_id``, else defaults."""
    key = (plugin_id or "").strip().lower()
    ro = READ_ONLY_SCOPES.get(key)
    if ro is not None and is_plugin_read_only(key, cfg, config_path=config_path):
        return list(ro)
    return list(default_scopes)


def grant_is_read_only(plugin_id: str, granted_scope: str | None) -> bool | None:
    """Classify a stored OAuth token's granted scope string.

    Returns ``True`` for a read-only grant, ``False`` when write scopes are
    present, or ``None`` when the provider did not report scopes or the plugin
    does not support read-only mode.
    """
    key = (plugin_id or "").strip().lower()
    ro = READ_ONLY_SCOPES.get(key)
    if ro is None or not granted_scope:
        return None
    granted = {part.strip() for part in str(granted_scope).split() if part.strip()}
    if not granted:
        return None
    if granted & _WRITE_SCOPES.get(key, frozenset()):
        return False
    if set(ro).issubset(granted):
        return True
    return None


def set_plugin_read_only(
    plugin_id: str,
    enabled: bool,
    *,
    path: Path | None = None,
) -> list[str]:
    """Persist a plugin's read-only preference under ``[marketplace] read_only_plugins``."""
    from dodaios.core import config_writer
    from dodaios.core.config import resolve_config_path

    key = (plugin_id or "").strip().lower()
    if not supports_read_only(key):
        raise ValueError(f"plugin {plugin_id!r} does not support read-only mode")
    target = path or resolve_config_path()
    current = read_only_plugin_ids(config_path=target)
    if enabled:
        current.add(key)
    else:
        current.discard(key)
    return config_writer.set_read_only_plugins(sorted(current), path=target)


def read_only_error(display_name: str) -> str:
    """Actionable tool error returned when a write is blocked by read-only mode."""
    return (
        f"{display_name} is set to read-only mode. "
        f"Turn off Read-only access in Plugins -> {display_name} to allow changes."
    )


__all__ = [
    "READ_ONLY_SCOPES",
    "effective_oauth_scopes",
    "grant_is_read_only",
    "is_plugin_read_only",
    "read_only_error",
    "read_only_plugin_ids",
    "read_only_scopes",
    "set_plugin_read_only",
    "supports_read_only",
]
