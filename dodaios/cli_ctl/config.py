"""Resolve which Jarvis to talk to and how to authenticate.

A 'profile' is a (base_url, control_key) pair. Resolution is per-field:
  base_url:     JARVISCTL_BASE_URL -> config.json -> live session file -> default
  control_key:  JARVISCTL_CONTROL_KEY -> the saved login -> dodaios.core.control_key
A key goes only to the server it belongs to (:func:`key_for`): the saved login's
key to the address it was saved with, this machine's key to this machine.
The live session file (written by the running desktop app, see
``dodaios.cli_ctl.discovery``) gives zero-config discovery of a locally running
instance even on a non-default port. The local control_key fallback only helps
when the CLI runs on the same machine/venv as the server (desktop). For a remote
VPS, `auth login` saves the address in config.json and the key in the credential
store. A config.json of an earlier version still holds its key; it is read until
the next login.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from urllib.parse import urlsplit

from dodaios.cli_ctl import discovery, paths
from dodaios.cli_ctl.client import for_assistant

DEFAULT_BASE_URL = "http://127.0.0.1:47821"
_LOGIN_KEY_SLOT = "cli_login_control_key"


@dataclass(frozen=True)
class Profile:
    base_url: str
    control_key: str | None


def _load_file() -> dict[str, str]:
    p = paths.config_file()
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {}


def _local_control_key() -> str | None:
    # Imported lazily so the CLI still works in an environment where the
    # server package internals are unavailable.
    try:
        from dodaios.core import control_key

        return control_key.get_control_key()
    except Exception:  # pragma: no cover - defensive
        return None


def _server(url: str) -> tuple[str, str, int | None]:
    """Scheme, host and port: what makes two addresses the same server."""
    try:
        parts = urlsplit(url)
        port = parts.port or {"http": 80, "https": 443}.get(parts.scheme)
    except ValueError:
        # Not an address: equal to nothing but itself.
        return url, "", None
    return parts.scheme, parts.hostname or "", port


def _login_slot(url: str) -> str:
    """The credential name of this config folder's login for one server.

    Two profiles never share a key, also not for the same server.
    """
    folder = hashlib.sha256(os.fsencode(paths.config_dir().resolve())).hexdigest()[:12]
    return ".".join((_LOGIN_KEY_SLOT, folder, *map(str, _server(url))))


def key_for(base_url: str) -> str | None:
    """The key that belongs to ``base_url``, or ``None``.

    ``--url`` names where a request goes, never which key goes with it: the key
    of one server is not sent to another. The person's own environment key goes
    where they point it; the assistant cannot point any key anywhere new.
    """
    data = _load_file()
    if for_assistant() and _server(_default_base_url(data)) != _server(base_url):
        return None
    env_key = os.environ.get("JARVISCTL_CONTROL_KEY")
    if env_key:
        return env_key
    saved_for = data.get("base_url")
    if saved_for and _server(saved_for) == _server(base_url):
        from dodaios.core.config import get_secret

        saved = data.get("control_key") or get_secret(_login_slot(saved_for), "")
        if saved:
            return saved
    if _server(base_url)[1] in {"127.0.0.1", "::1", "localhost"}:
        from dodaios.core.peer_owner import anothers_program

        # The key found on this machine is not for another account's program that holds
        # the port. One the person named goes where they said.
        return None if anothers_program(base_url) else _local_control_key()
    return None


def default_base_url() -> str:
    """The server the CLI talks to without ``--url``."""
    return _default_base_url(_load_file())


def _default_base_url(data: dict[str, str]) -> str:
    session = discovery.discover()  # None when no live instance is found
    return (
        os.environ.get("JARVISCTL_BASE_URL")
        or data.get("base_url")
        or (session.base_url if session else None)
        or DEFAULT_BASE_URL
    )


def resolve_profile() -> Profile:
    base_url = default_base_url()
    return Profile(base_url=base_url, control_key=key_for(base_url))


def save_login(base_url: str, control_key: str) -> bool:
    """Keep the key in the credential store and its address in config.json.

    ``False`` when the store refused the key: then nothing is saved.
    """
    from dodaios.core.config import set_secret

    if not set_secret(_login_slot(base_url), control_key):
        return False
    previous = _load_file().get("base_url")
    if previous and _login_slot(previous) != _login_slot(base_url):
        clear_login()
    p = paths.config_file()
    # Private from the first byte, also over an earlier version's file.
    p.unlink(missing_ok=True)
    handle = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(handle, "w", encoding="utf-8") as stream:
        json.dump({"base_url": base_url}, stream)
    return True


def clear_login() -> None:
    from dodaios.core.config import delete_secret

    saved_for = _load_file().get("base_url")
    paths.config_file().unlink(missing_ok=True)
    if saved_for:
        delete_secret(_login_slot(saved_for))
