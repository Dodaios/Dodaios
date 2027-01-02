"""Google agent CLI auth service — status / login / logout.

Reports an honest snapshot of the official Google CLI login (Antigravity ``agy``
or the Gemini CLI) used to bill the Brain/Subagents against the user's Google
subscription. Mirrors :mod:`dodaios.codex_auth` for the Google side.

Cross-platform (CLOUD.md Rule #1): pure stdlib, ``pathlib``-only, honors
``$GEMINI_HOME``, degrades to a clean "not installed" snapshot when no binary
resolves. **No token value is ever read into business logic or logged** — only
the *presence* of ``oauth_creds.json`` and the public ``selectedType`` decide
the connection state (Google ToS: never scrape the token into our own client).
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any

from dodaios.core.interactive_terminal import (
    InteractiveTerminalLaunch,
    InteractiveTerminalUnavailable,
    launch_interactive_terminal,
)
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.google_cli.resolver import (
    AGY_TURN_FLAGS,
    GoogleCli,
    cli_missing_flags,
    cli_version,
    resolve_google_cli,
)

log = logging.getLogger(__name__)

def antigravity_install_command(platform: str | None = None) -> str:
    """Official Antigravity installer for the current OS."""
    target = platform or sys.platform
    if target == "win32":
        return "irm https://antigravity.google/cli/install.ps1 | iex"
    return "curl -fsSL https://antigravity.google/cli/install.sh | bash"


def antigravity_install_hint(platform: str | None = None) -> str:
    """Display-safe Antigravity command plus the cross-platform Gemini fallback."""
    return (
        f"Install Antigravity with: {antigravity_install_command(platform)} "
        "(Gemini CLI alternative: npm i -g @google/gemini-cli)."
    )


def _gemini_home() -> Path:
    override = os.environ.get("GEMINI_HOME")
    return Path(override) if override else (Path.home() / ".gemini")


# Known on-disk OAuth login files, relative to ``~/.gemini``. The Gemini CLI
# writes ``oauth_creds.json``; the Antigravity ``agy`` CLI (the official
# successor) writes its token under a dedicated subdir instead — verified live
# 2026-06-26 with agy 1.0.12: ``~/.gemini/antigravity-cli/antigravity-oauth-token``
# (JSON ``{auth_method, token}``). Reading only ``oauth_creds.json`` made a
# fully-logged-in agy report "Installed but not logged in". Presence + non-empty
# only — the token VALUE is never read into business logic (Google ToS).
_OAUTH_LOGIN_FILES: tuple[tuple[str, ...], ...] = (
    ("oauth_creds.json",),
    ("antigravity-cli", "antigravity-oauth-token"),
)


def _oauth_login_paths(home: Path) -> tuple[Path, ...]:
    """Absolute paths of every known Google CLI OAuth login file under ``home``."""
    return tuple(home.joinpath(*rel) for rel in _OAUTH_LOGIN_FILES)


def _oauth_login_present(home: Path) -> bool:
    """True when ANY known OAuth login file exists and is non-empty.

    Covers both the Gemini CLI and the Antigravity ``agy`` CLI token locations.
    A zero-byte file (interrupted login) does not count as connected.
    """
    for path in _oauth_login_paths(home):
        try:
            if path.is_file() and path.stat().st_size > 0:
                return True
        except OSError:
            continue
    return _agy_keyring_login_present()


# agy 1.4 keeps its login in the OS keyring instead of the token file above
# (verified live 2026-10-27 with agy 1.4.7 on Windows; cli.log: "ChainedAuth:
# authenticated via keyring"). On Windows that is a generic Credential Manager
# entry with this target. On macOS it is a generic Keychain item with the same
# service and account (verified live 2026-11-12 with agy 1.5.7: service
# ``gemini``, account ``antigravity``, no token file). Presence only — the blob
# is freed unread on Windows and never requested on macOS (Google ToS, same rule
# as the files). Linux keeps the file-only check.
_AGY_KEYRING_TARGET = "gemini:antigravity"
_AGY_KEYCHAIN_SERVICE, _AGY_KEYCHAIN_ACCOUNT = _AGY_KEYRING_TARGET.split(":", 1)
_SECURITY_TOOL = "/usr/bin/security"
#: ``security`` exit status when the Keychain item does not exist.
_KEYCHAIN_ITEM_NOT_FOUND = 44
_CRED_TYPE_GENERIC = 1
_ERROR_NOT_FOUND = 1168


def _keyring_is_the_persons() -> bool:
    """True in a preview slot: the OS credential store belongs to the person's account,
    not to the preview, whatever its HOME says (docs/dev-preview.md)."""
    return bool(os.environ.get("JARVIS_PREVIEW_SLOT"))


def _advapi32() -> Any:
    import ctypes

    return ctypes.WinDLL("advapi32", use_last_error=True)


def _mac_keychain(action: str) -> int:
    """Run ``security`` for agy's Keychain item; never asks for the secret (no -w/-g)."""
    try:
        return subprocess.run(
            [
                _SECURITY_TOOL,
                action,
                "-s",
                _AGY_KEYCHAIN_SERVICE,
                "-a",
                _AGY_KEYCHAIN_ACCOUNT,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            creationflags=NO_WINDOW_CREATIONFLAGS,
            check=False,
        ).returncode
    except subprocess.TimeoutExpired as exc:
        raise OSError(f"{action} on the {_AGY_KEYRING_TARGET} Keychain item timed out") from exc


def _agy_keychain_login_present() -> bool:
    """True when agy's macOS Keychain login item exists."""
    try:
        return _mac_keychain("find-generic-password") == 0
    except (OSError, subprocess.SubprocessError):  # a probe failure means "not detected"
        return False


def _agy_keyring_login_present() -> bool:
    """Check for the native login entry without requesting its value."""
    if _keyring_is_the_persons():
        return False
    if sys.platform == "darwin":
        return _agy_keychain_login_present()
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        advapi32 = _advapi32()
        cred = ctypes.c_void_p()
        found = advapi32.CredReadW(
            ctypes.c_wchar_p(_AGY_KEYRING_TARGET), _CRED_TYPE_GENERIC, 0, ctypes.byref(cred)
        )
        if found:
            advapi32.CredFree(cred)
        return bool(found)
    except Exception:  # noqa: BLE001 — a probe failure means "not detected"
        return False


def agy_login_present(home: Path | None = None) -> bool:
    """True when ``agy`` itself is signed in; a Gemini CLI login does not count.

    Reads presence only: agy's own token file, or its entry in the Windows
    credential store. A login that lives only in another OS keyring answers
    False here (docs/os-parity.md).
    """
    path = (home or _gemini_home()).joinpath("antigravity-cli", "antigravity-oauth-token")
    try:
        if path.is_file() and path.stat().st_size > 0:
            return True
    except OSError as exc:
        log.debug("agy token file could not be checked: %s", exc)
    return sys.platform == "win32" and _agy_keyring_login_present()


def _delete_agy_keyring_login() -> None:
    """Remove agy's Credential Manager login entry; absent is not an error."""
    if _keyring_is_the_persons():
        return
    if sys.platform == "darwin":
        code = _mac_keychain("delete-generic-password")
        if code not in (0, _KEYCHAIN_ITEM_NOT_FOUND):  # item absent is already disconnected
            raise OSError(code, f"could not remove the {_AGY_KEYRING_TARGET} Keychain item")
        return
    if sys.platform != "win32":
        return
    import ctypes

    advapi32 = _advapi32()
    if advapi32.CredDeleteW(ctypes.c_wchar_p(_AGY_KEYRING_TARGET), _CRED_TYPE_GENERIC, 0):
        return
    err = ctypes.get_last_error()
    if err != _ERROR_NOT_FOUND:
        raise OSError(err, f"could not remove the {_AGY_KEYRING_TARGET} credential")


def _derive_google_auth(
    *, creds_present: bool, settings: dict[str, Any]
) -> tuple[bool, str]:
    """Return ``(connected, mode)`` from the on-disk Gemini login state.

    * OAuth creds on disk -> ``(True, "oauth-personal")`` — the Google
      subscription path (the explicit ``selectedType`` only confirms it).
    * No creds but ``selectedType`` names an API-key/Vertex auth
      -> ``(True, "api_key")``.
    * Neither -> ``(False, "unknown")``.
    """
    sel = None
    if isinstance(settings, dict):
        sel = settings.get("security", {}).get("auth", {}).get("selectedType")
    if creds_present:
        return True, "oauth-personal"
    if sel in ("gemini-api-key", "vertex-ai"):
        return True, "api_key"
    return False, "unknown"


def _email_from_accounts(home: Path) -> str | None:
    """Active Google account email from ``google_accounts.json`` (display only)."""
    try:
        data = json.loads((home / "google_accounts.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    active = data.get("active") if isinstance(data, dict) else None
    return active if isinstance(active, str) and active else None


#: Every ``GoogleCliAuthStatus.message_code``. The desktop UI translates each
#: one (``apikeys_antigravity.status_msg.<code>``);
#: ``tests/unit/ui/test_backend_message_codes.py`` keeps both sides in step.
GOOGLE_CLI_STATUS_MESSAGE_CODES: tuple[str, ...] = (
    "not_installed",
    "not_logged_in",
    "connected_subscription",
    "connected_subscription_email",
    "connected_api_key",
)


@dataclass(frozen=True)
class GoogleCliAuthStatus:
    """Snapshot of the Google CLI login state for the UI + provider routes."""

    installed: bool = False
    connected: bool = False
    mode: str = "unknown"  # "oauth-personal" | "api_key" | "unknown"
    cli_kind: str | None = None  # "agy" | "gemini"
    message: str = ""
    version: str | None = None
    user_email: str | None = None
    binary_path: str = ""
    error: str | None = None
    # ``None`` = unknown (gemini kind or the help probe could not run);
    # ``False`` = the installed agy lacks flags the adapters send, so a turn
    # would die at flag parsing — the card can say "update agy" instead of
    # showing a connected login that cannot execute.
    compatible: bool | None = None
    # Stable code + fill-ins for ``message`` (``GOOGLE_CLI_STATUS_MESSAGE_CODES``)
    # so the desktop UI shows it in the user's language; ``message`` stays English.
    message_code: str = ""
    message_params: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "installed": self.installed,
            "connected": self.connected,
            "mode": self.mode,
            "cli_kind": self.cli_kind,
            "message": self.message,
            "message_code": self.message_code,
            "message_params": dict(self.message_params),
            "version": self.version,
            "user_email": self.user_email,
            "binary_path": self.binary_path,
            "error": self.error,
            "compatible": self.compatible,
        }


def antigravity_provider_ready(
    status: GoogleCliAuthStatus,
    *,
    api_key_present: bool,
) -> bool:
    """Whether the Antigravity CLI provider can be selected honestly.

    The separate Google Gemini provider owns key-only execution. Antigravity is
    a CLI provider, so even its optional API-key billing path must not paint the
    card ready or permit selection when no executable is installed.
    """
    oauth_connected = status.connected and status.mode == "oauth-personal"
    return status.installed and (oauth_connected or api_key_present)


class GoogleCliAuthService:
    """Status / login / logout for the official Google agent CLI.

    ``_resolve`` is split out as a seam so unit tests can stub binary discovery
    while exercising the real ``~/.gemini`` parsing against a temp ``$GEMINI_HOME``.
    """

    def _resolve(self) -> GoogleCli | None:
        # A CLI installed AFTER app start (or into a dir the GUI PATH never
        # had) must still be found — idempotent stat probes, no subprocess.
        try:
            from dodaios.core.path_augment import ensure_cli_paths

            ensure_cli_paths()
        except Exception as exc:  # noqa: BLE001 — probe failure must not break status
            log.debug("CLI PATH augmentation failed during Google discovery: %s", exc)
        return resolve_google_cli()

    def _read_json(self, name: str) -> dict[str, Any]:
        try:
            data = json.loads((_gemini_home() / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def status(self) -> GoogleCliAuthStatus:
        cli = self._resolve()
        if cli is None:
            return GoogleCliAuthStatus(
                message=f"No Google CLI found. {antigravity_install_hint()}",
                message_code="not_installed",
                message_params={"command": antigravity_install_command(None)},
                error="no google cli binary",
            )

        creds_present = _oauth_login_present(_gemini_home())
        connected, mode = _derive_google_auth(
            creds_present=creds_present, settings=self._read_json("settings.json")
        )
        email = _email_from_accounts(_gemini_home()) if connected else None
        # ``connected`` proves login material exists, not that a turn can run:
        # an agy too old for the adapter flags still reports connected while
        # every turn dies at flag parsing (agy 1.0.8, live 2026-11-30). The
        # probes are cached per binary stamp, so repeat status calls are cheap.
        version = cli.version or cli_version(cli)
        compatible: bool | None = None
        if cli.kind == "agy":
            missing = cli_missing_flags(cli, AGY_TURN_FLAGS)
            compatible = None if missing is None else not missing

        # Name WHAT was detected: the card is titled "Antigravity", but the
        # resolver also accepts a Gemini-CLI install (incl. a PATH-less npm
        # bundle). Without the kind in the message, a machine that never
        # installed agy shows a bare "Installed" and the user rightly asks
        # "installed WHAT?" (test-machine report 2026-07-18).
        kind_label = "Antigravity (agy)" if cli.kind == "agy" else "Gemini CLI"
        message_params: dict[str, str] = {"cli": kind_label}
        if not connected:
            message = f"{kind_label} installed but not logged in — run the Google login."
            message_code = "not_logged_in"
        elif mode == "oauth-personal":
            message = (
                f"Connected via Google subscription ({email})."
                if email
                else "Connected via Google subscription."
            )
            message_code = "connected_subscription_email" if email else "connected_subscription"
            if email:
                message_params["email"] = email
        else:
            message = "Connected via a Google API key."
            message_code = "connected_api_key"

        log.info(
            "google cli status: installed=True connected=%s mode=%s kind=%s",
            connected,
            mode,
            cli.kind,
        )
        return GoogleCliAuthStatus(
            installed=True,
            connected=connected,
            mode=mode,
            cli_kind=cli.kind,
            message=message,
            message_code=message_code,
            message_params=message_params,
            version=version,
            user_email=email,
            binary_path=(cli.argv_prefix[0] if cli.argv_prefix else ""),
            compatible=compatible,
        )

    def start_login(self) -> InteractiveTerminalLaunch:
        """Spawn the official CLI login in a visible console. Raises if absent.

        Neither CLI has a dedicated ``login`` subcommand — verified 2026-06-21,
        ``agy login`` simply HANGS (it is not a real subcommand; ``agy help``
        lists only changelog/help/install/models/plugin/update). Both ``agy`` and
        the Gemini CLI drop into the interactive "Sign in with Google" flow on a
        bare run, so we launch the bare binary in a real external terminal. A
        headless host fails honestly instead of starting an invisible process.
        """
        cli = self._resolve()
        if cli is None:
            raise FileNotFoundError(
                f"No Google CLI found. {antigravity_install_hint()}"
            )
        argv = list(cli.argv_prefix)  # bare interactive run — no `login` subcommand
        log.info("Starting Google CLI login (interactive bare run, kind=%s)", cli.kind)
        try:
            return launch_interactive_terminal(argv, title="Google sign-in")
        except InteractiveTerminalUnavailable as exc:
            manual = "agy" if cli.kind == "agy" else "gemini"
            raise InteractiveTerminalUnavailable(
                f"{exc} Open a terminal and run: {manual}"
            ) from exc

    def logout_blocking(self) -> tuple[bool, str | None]:
        """Disconnect by removing every on-disk OAuth login file.

        Neither CLI has a ``logout`` subcommand (verified 2026-06-21) — ``agy
        logout`` would hang like ``agy login``. Removing the OAuth login files IS
        the disconnect; this clears BOTH the Gemini CLI's ``oauth_creds.json`` and
        the agy token under ``antigravity-cli/`` (else Disconnect is a no-op for an
        agy login), and the copies in the assistant's and the usage reading's
        isolated homes, which would stay usable until a later turn. agy 1.4 logs
        in through the OS keyring instead, so its Credential Manager entry is
        removed as well.

        Returns ``(ok, error)``; ``ok`` is True when the login files are gone. A copy
        that cannot be deleted does not keep the others.
        """
        from . import usage
        from .isolated_home import iso_home_root, isolated_login_paths

        paths = [*_oauth_login_paths(_gemini_home())]
        for root in (iso_home_root(), usage._usage_home_root()):
            paths += isolated_login_paths(root)
        steps: list[Callable[[], None]] = [partial(p.unlink, missing_ok=True) for p in paths]
        errors: list[str] = []
        for step in (*steps, _delete_agy_keyring_login):
            try:
                step()
            except OSError as exc:
                errors.append(str(exc))
        return not errors, "; ".join(errors) or None
