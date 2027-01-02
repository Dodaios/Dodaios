"""Grok Build CLI auth service — status, login, logout.

Dodaios drives xAI's ``grok`` coding agent (Grok Build) as a
subscription subagent: the account signed in with ``grok login``, stored
in ``~/.grok/auth.json`` (or ``$GROK_HOME``).

Two generations of the CLI are in use. 1.x signs in at xAI. 2.x (the unified
CLI, 2026-11-30) took over the Cursor CLI's harness and its sign-in. Both write
the same ``auth.json`` under different keys, and 2.x does not accept a 1.x
login. Which key counts therefore depends on the installed version. This is the xAI sibling of
:mod:`dodaios.codex_auth` and :mod:`dodaios.google_cli.auth_service`.

The existing ``grok`` brain/subagent slug is the **xAI API-key** path. Grok
Build is a separate subscription CLI and must never be confused with it.

Cross-platform (CLOUD.md Rule #1): pure stdlib, ``pathlib``-only, degrades to a
clean "not installed" snapshot when the binary is absent — never raises on a
probe. Subprocess hygiene: version probes use ``CREATE_NO_WINDOW``; the
user-initiated login uses a visible terminal so the browser OAuth prompt is
reachable under ``pythonw.exe``.

No secret value is ever logged: only the binary name and connection booleans.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dodaios.core.interactive_terminal import (
    InteractiveTerminalLaunch,
    InteractiveTerminalUnavailable,
    launch_interactive_terminal,
)
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

log = logging.getLogger(__name__)

_BINARY_CANDIDATES: tuple[str, ...] = ("grok", "grok.exe", "grok.cmd")
# Keyed by path AND modification time: ``grok update`` replaces the binary in
# place, and the generation decides which login counts.
_VERSION_CACHE: dict[tuple[str, int], str | None] = {}
_VERSION_TIMEOUT_S = 8.0
_LOGOUT_TIMEOUT_S = 20.0
_ISO_HOME_LOCK = threading.Lock()

# What earlier versions copied into the isolated worker home. A copy of a
# rotating login signs the person out: the CLI that refreshes first spends the
# refresh token, and the other one is refused. Removed wherever it is found.
_COPIED_LOGIN_FILES: tuple[str, ...] = ("auth.json", ".jarvis_src_mtime")

# Public CLI OAuth client, from xai-grok-login/src/config.rs (not a secret).
_DEFAULT_AUTH_SCOPE = "https://auth.x.ai::b1a00492-073a-47ea-816f-4c329264a828"

# The unified CLI's keys (read from grok 2.0.6, 2026-12-01): the account login,
# and the API keys pasted on its sign-in screen.
UNIFIED_AUTH_SCOPE = "cursor::session"
_UNIFIED_KEY_SCOPES: tuple[str, ...] = ("cursor::api_key", "cursor::xai_api_key")
#: The first major version that signs in through the unified login.
UNIFIED_MAJOR = 2


def grok_major(version: str | None) -> int | None:
    """``"grok 2.0.6 (...) [unified]"`` -> ``2``; ``None`` when unreadable."""
    match = re.search(r"(\d+)\.\d+\.\d+", version or "")
    return int(match.group(1)) if match else None


def uses_unified_login(auth: dict[str, Any], major: int | None) -> bool:
    """Whether the installed CLI signs in through the unified login.

    With the version unknown, an xAI login wins when both are on disk: that is
    what this reader meant before the unified CLI existed.
    """
    if major is not None:
        return major >= UNIFIED_MAJOR
    return UNIFIED_AUTH_SCOPE in auth and _DEFAULT_AUTH_SCOPE not in auth


def _unified_record(auth: dict[str, Any]) -> dict[str, Any]:
    """The login grok 2.x uses, or ``{}``. Never a 1.x login, which it refuses."""
    record = auth.get(UNIFIED_AUTH_SCOPE)
    if isinstance(record, dict):
        return record
    for scope in _UNIFIED_KEY_SCOPES:
        record = auth.get(scope)
        if isinstance(record, dict):
            return {**record, "auth_mode": "api_key"}
    return {}


def _auth_record(auth: dict[str, Any], major: int | None = None) -> dict[str, Any]:
    """Select the entry the installed CLI uses, preserving old flat files.

    Grok Build stores an AuthStore map, not a flat token object. Never
    borrow an unrelated issuer's cached login to mark the active one ready.
    See xai-org/grok-build, xai-grok-login/src/{model,config}.rs.
    """
    scope = _DEFAULT_AUTH_SCOPE
    for prefix in ("GROK_OIDC", "GROK_OAUTH2"):
        issuer = os.environ.get(f"{prefix}_ISSUER")
        client = os.environ.get(f"{prefix}_CLIENT_ID")
        if issuer and client:
            scope = f"{issuer.rstrip('/')}::{client}"
            break
    # A company's own sign-in is configured the same way in both generations.
    if scope == _DEFAULT_AUTH_SCOPE and uses_unified_login(auth, major):
        return _unified_record(auth)
    if scope in auth:
        record = auth[scope]
        return record if isinstance(record, dict) else {}
    if "xai::api_key" in auth:
        record = auth["xai::api_key"]
        return record if isinstance(record, dict) else {}
    return auth


def grok_build_install_command(platform: str | None = None) -> str:
    """Official installer of the unified Grok Build CLI for the current OS."""
    target = platform or sys.platform
    if target == "win32":
        return "irm https://x.ai/cli/unified/install.ps1 | iex"
    return "curl -fsSL https://x.ai/cli/unified/install.sh | bash"


def grok_build_install_hint(platform: str | None = None) -> str:
    """Display-safe native installer."""
    return f"Install Grok Build with: {grok_build_install_command(platform)}"


def grok_home() -> Path:
    """User-level Grok Build home (``$GROK_HOME`` or ``~/.grok``)."""
    override = os.environ.get("GROK_HOME")
    return Path(override) if override else (Path.home() / ".grok")


def iso_home_root() -> Path:
    """Isolated worker home — no login, no user hooks/plugins/sessions."""
    from dodaios.core.config import DATA_DIR

    return Path(DATA_DIR) / "grok-build-worker-home"


def clear_version_cache() -> None:
    """Drop cached ``grok --version`` results (tests / reinstall)."""
    _VERSION_CACHE.clear()


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        # No file, no permission, undecodable bytes: all mean the same thing to
        # every caller — this login does not exist. Nothing to report.
        return None
    try:
        data = json.loads(raw)
    except (ValueError, json.JSONDecodeError):
        # A half-written auth.json reads as "not logged in"; the CLI rewrites
        # it on the next login and the status card already says so.
        return None
    return data if isinstance(data, dict) else None


def _scoped_login(record: dict[str, Any], *, unified: bool) -> tuple[bool, str]:
    """``(connected, mode)`` of one AuthStore entry.

    The CLI calls the bearer field ``key``. An API-key entry or an
    unknown/retired auth mode must never become a subscription merely because
    it also has a refresh_token or profile attached.
    """
    key = record.get("key")
    present = isinstance(key, str) and bool(key.strip())
    mode = record["auth_mode"]
    if mode == "api_key":
        return (True, "api_key") if present else (False, "unknown")
    # grok 2.0.6 loads its unified entry as ``oidc`` and as ``external``;
    # 1.x accepts only ``oidc`` as an account login.
    if mode == "oidc" or (unified and mode == "external"):
        refresh = record.get("refresh_token")
        renewable = isinstance(refresh, str) and bool(refresh.strip())
        return (True, "subscription") if present or renewable else (False, "unknown")
    return False, "unknown"


def _derive_auth(auth: dict[str, Any] | None, major: int | None = None) -> tuple[bool, str]:
    """Return ``(connected, mode)`` from a parsed ``auth.json`` dict.

    ``major`` is the installed CLI's major version (see :func:`_auth_record`).

    Tolerant by design: Grok Build's on-disk shape may evolve; a recognised
    subscription token is ``subscription``, a stored API key field is
    ``api_key``, and anything else degrades to disconnected. Account identity
    (email / user id) is display-only — leftover profile JSON after ``grok
    logout`` must not paint the card Ready.
    """
    if not isinstance(auth, dict):
        return False, "unknown"
    unified = uses_unified_login(auth, major)
    auth = _auth_record(auth, major)
    if "auth_mode" in auth:
        return _scoped_login(auth, unified=unified)
    tokens = auth.get("tokens")
    if isinstance(tokens, dict) and any(
        isinstance(tokens.get(k), str) and tokens.get(k).strip()  # type: ignore[union-attr]
        for k in ("access_token", "id_token", "refresh_token", "session_token")
    ):
        return True, "subscription"
    for key in (
        "access_token",
        "refresh_token",
        "id_token",
        "session_token",
        "token",
    ):
        value = auth.get(key)
        if isinstance(value, str) and value.strip():
            return True, "subscription"
    for key in ("XAI_API_KEY", "xai_api_key", "api_key"):
        value = auth.get(key)
        if isinstance(value, str) and value.strip():
            return True, "api_key"
    return False, "unknown"


def _email_from_id_token(token: str | None) -> str | None:
    if not isinstance(token, str) or token.count(".") < 2:
        return None
    payload_b64 = token.split(".")[1]
    payload_b64 += "=" * (-len(payload_b64) % 4)
    try:
        payload = json.loads(base64.urlsafe_b64decode(payload_b64))
    except (binascii.Error, ValueError, json.JSONDecodeError):
        # The token is opaque third-party data and the email is a nicety: an
        # unreadable payload costs the account label, never the connection.
        return None
    email = payload.get("email") if isinstance(payload, dict) else None
    return email if isinstance(email, str) and email else None


def _email_from_auth(auth: dict[str, Any] | None, major: int | None = None) -> str | None:
    if not isinstance(auth, dict):
        return None
    auth = _auth_record(auth, major)
    for key in ("email", "user_email"):
        value = auth.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    for nest_key in ("user", "account", "profile"):
        nested = auth.get(nest_key)
        if isinstance(nested, dict):
            email = nested.get("email") or nested.get("emailAddress")
            if isinstance(email, str) and email.strip():
                return email.strip()
    tokens = auth.get("tokens")
    if isinstance(tokens, dict):
        email = _email_from_id_token(tokens.get("id_token"))
        if email:
            return email
    raw_token = auth.get("id_token")
    token = raw_token if isinstance(raw_token, str) else None
    return _email_from_id_token(token)


def grok_build_login_in(home: Path) -> tuple[bool, str, str | None]:
    """``(connected, mode, email)`` for the login kept in ONE Grok home.

    Never raises; an absent or unparseable ``auth.json`` is disconnected.
    """
    return _login_in(home, installed_grok_major())


def _login_in(home: Path, major: int | None) -> tuple[bool, str, str | None]:
    auth = _read_json(home / "auth.json")
    connected, mode = _derive_auth(auth, major)
    email = _email_from_auth(auth, major) if connected else None
    return connected, mode, email


def _has_login_file(home: Path) -> bool:
    try:
        return (home / "auth.json").stat().st_size > 0
    except OSError:
        # Absent or unreadable: there is no login a worker could use.
        return False


def _remove_copied_login(dest: Path) -> None:
    """Drop the login copies earlier versions left in the worker home."""
    for name in _COPIED_LOGIN_FILES:
        try:
            (dest / name).unlink(missing_ok=True)
        except OSError as exc:
            log.warning("Could not remove the old Grok Build login copy %s: %s", name, exc)


def prepare_worker_home(
    *, src_home: Path | None = None, dest_root: Path | None = None
) -> dict[str, str] | None:
    """Environment for a worker with its own home and the person's own login.

    ``GROK_HOME`` moves settings, hooks, plugins and sessions to an isolated
    folder. ``GROK_AUTH_PATH`` keeps the login where it is, so the CLI's own
    lock and token refresh cover the worker too. ``None`` without a login.
    """
    src = src_home if src_home is not None else grok_home()
    dest = dest_root if dest_root is not None else iso_home_root()
    with _ISO_HOME_LOCK:
        _remove_copied_login(dest)
        if not _has_login_file(src):
            return None
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "config.toml").write_text("[cli]\nauto_update = false\n", encoding="utf-8")
    return {"GROK_HOME": str(dest), "GROK_AUTH_PATH": str(src / "auth.json")}


@dataclass(frozen=True)
class GrokBuildAuthStatus:
    """Snapshot of the Grok Build CLI login for the UI + provider routes."""

    installed: bool = False
    connected: bool = False
    mode: str = "unknown"  # "subscription" | "api_key" | "unknown"
    message: str = ""
    version: str | None = None
    user_email: str | None = None
    binary_path: str = "grok"
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "installed": self.installed,
            "connected": self.connected,
            "mode": self.mode,
            "message": self.message,
            "version": self.version,
            "user_email": self.user_email,
            "binary_path": self.binary_path,
            "error": self.error,
        }


def grok_build_provider_ready(status: GrokBuildAuthStatus) -> bool:
    """Whether the Grok Build CLI provider can be selected honestly.

    Subscription-only on this card: the xAI API key lives on the separate
    Grok brain/subagent card. A missing binary must never paint Ready.
    """
    return bool(status.installed and status.connected and status.mode == "subscription")


class GrokBuildAuthService:
    """Status / login / logout for the official Grok Build ``grok`` CLI (1.x and 2.x)."""

    def __init__(
        self, binary_path: str | None = None, *, grok_home_dir: Path | None = None
    ) -> None:
        self._binary_path = (binary_path or "").strip()
        self._home = Path(grok_home_dir) if grok_home_dir is not None else None

    def _home_dir(self) -> Path:
        return self._home if self._home is not None else grok_home()

    def major(self) -> int | None:
        """The installed CLI's major version; ``None`` without a readable one."""
        binary = self._resolve_binary()
        return grok_major(self._probe_version(binary)) if binary else None

    def _resolve_binary(self) -> str | None:
        try:
            from dodaios.core.path_augment import ensure_cli_paths

            ensure_cli_paths()
        except Exception as exc:  # noqa: BLE001 — probe failure must not break status
            log.debug("CLI PATH augmentation failed during Grok Build discovery: %s", exc)
        if self._binary_path:
            path = Path(self._binary_path)
            if path.is_file():
                return str(path)
            found = shutil.which(self._binary_path)
            if found:
                return found
        for name in _BINARY_CANDIDATES:
            found = shutil.which(name)
            if found:
                return found
        return None

    def _probe_version(self, binary: str) -> str | None:
        try:
            key = (binary, Path(binary).stat().st_mtime_ns)
        except OSError:
            # Removed between lookup and here; the probe below reports it.
            key = (binary, 0)
        if key in _VERSION_CACHE:
            return _VERSION_CACHE[key]
        version: str | None
        try:
            proc = subprocess.run(
                [binary, "--version"],
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                text=True,
                timeout=_VERSION_TIMEOUT_S,
                creationflags=NO_WINDOW_CREATIONFLAGS,
            )
        except (OSError, subprocess.SubprocessError):
            # The version probe is decoration on the status card. A missing or
            # broken binary is reported by the connection check itself.
            version = None
        else:
            # What a failed run prints is an error text, not a version.
            out = (proc.stdout or proc.stderr or "").strip() if proc.returncode == 0 else ""
            version = out.splitlines()[0].strip() if out else None
        _VERSION_CACHE[key] = version
        return version

    def status(self) -> GrokBuildAuthStatus:
        binary = self._resolve_binary()
        if binary is None:
            return GrokBuildAuthStatus(
                message=f"Grok Build CLI not found. {grok_build_install_hint()}",
                error="no grok build binary",
            )
        version = self._probe_version(binary)
        connected, mode, email = _login_in(self._home_dir(), grok_major(version))
        if connected and mode == "subscription":
            message = (
                f"Connected as {email}" if email else "Connected with your Grok Build account"
            )
        elif connected and mode == "api_key":
            message = "API key present in Grok Build auth (use the xAI Grok card for API billing)"
        else:
            message = "Grok Build login not connected. Sign in with your Grok or Cursor account"
        return GrokBuildAuthStatus(
            installed=True,
            connected=connected,
            mode=mode,
            message=message,
            version=version,
            user_email=email,
            binary_path=binary,
        )

    def start_login(self) -> InteractiveTerminalLaunch:
        """Spawn ``grok login`` in a visible terminal. Raises if the CLI is absent."""
        binary = self._resolve_binary()
        if binary is None:
            raise FileNotFoundError(f"Grok Build CLI not found. {grok_build_install_hint()}")
        argv = [binary, "login"]
        log.info("Starting Grok Build login (interactive grok login)")
        try:
            return launch_interactive_terminal(argv, title="Grok Build sign-in")
        except InteractiveTerminalUnavailable as exc:
            raise InteractiveTerminalUnavailable(
                f"{exc} Open a terminal and run: grok login"
            ) from exc

    def logout_blocking(self) -> tuple[bool, str | None]:
        """Disconnect via ``grok logout``, falling back to deleting ``auth.json``.

        Returns ``(ok, error)``.
        """
        binary = self._resolve_binary()
        if binary is not None:
            try:
                proc = subprocess.run(
                    [binary, "logout"],
                    capture_output=True,
                    encoding="utf-8",
                    errors="replace",
                    text=True,
                    timeout=_LOGOUT_TIMEOUT_S,
                    creationflags=NO_WINDOW_CREATIONFLAGS,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                log.debug("grok logout spawn failed, falling back to file unlink: %s", exc)
            else:
                if proc.returncode != 0:
                    log.debug(
                        "grok logout exited %s; falling back to auth.json unlink",
                        proc.returncode,
                    )
        try:
            (self._home_dir() / "auth.json").unlink(missing_ok=True)
        except OSError as exc:
            # Not silent: the reason travels back to the caller, which puts it
            # on the card the user is looking at.
            return False, str(exc)
        try:
            prepare_worker_home(src_home=self._home_dir())
        except Exception as exc:  # noqa: BLE001 — wipe is best-effort after logout
            log.debug("Grok Build isolated-home wipe after logout failed: %s", exc)
        return True, None


def installed_grok_major() -> int | None:
    """Major version of the ``grok`` on this machine (probed once per binary)."""
    return GrokBuildAuthService().major()


def resolve_grok_binary() -> str | None:
    """Path to the installed ``grok`` binary, or ``None`` if absent."""
    return GrokBuildAuthService()._resolve_binary()
