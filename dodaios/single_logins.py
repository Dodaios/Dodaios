"""Subscriptions of coding CLIs that hold one login, not several.

:mod:`dodaios.agent_accounts` covers the CLIs whose whole identity moves with a
config directory. The subscriptions here cannot be held twice, but they can be
signed in to, and the Subscriptions tab offers them next to the others. How
that happens differs per CLI: in the app, in the CLI's own terminal window, or
with a saved key. Nothing here reads or returns a credential.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

from dodaios.agent_accounts import AccountSnapshot, AgentAccount

#: ``guided``: the CLI's own sign-in, run in the app (:mod:`dodaios.agent_login_flow`).
#: ``terminal``: the CLI's own sign-in in a terminal window. ``key``: a saved key.
SignIn = Literal["guided", "terminal", "key"]


@dataclass(frozen=True, slots=True)
class SingleLogin:
    platform: str
    sign_in: SignIn
    connected: Callable[[], bool]
    #: Where the CLI keeps its login.
    home: Callable[[], Path]
    #: ``guided`` only: arguments after the binary that start the sign-in. The
    #: command shows its own code and ends by itself once the login is stored.
    login_argv: tuple[str, ...] = ()
    #: ``key`` only: the credential slot the CLI is launched with.
    key_slot: str = ""

    @property
    def display_name(self) -> str:
        from dodaios.workspace.agents import get_agent

        entry = get_agent(self.platform)
        return entry.display_name if entry is not None else self.platform

    def account(self) -> AgentAccount:
        return AgentAccount(
            id=f"{self.platform}:default",
            platform=self.platform,
            label=f"Default {self.display_name} login",
            config_dir=self.home(),
            builtin=True,
        )

    def snapshot(self) -> AccountSnapshot:
        connected = self.connected()
        name = self.display_name
        return AccountSnapshot(
            account=self.account(),
            connected=connected,
            mode="subscription" if connected else "unknown",
            message=f"Signed in to {name}." if connected else f"Not signed in to {name}.",
        )

    def to_dict(self) -> dict[str, Any]:
        from dodaios.setup.wizard import SECRETS

        key_url = next((spec.help_url for spec in SECRETS if spec.key == self.key_slot), "")
        return {
            "platform": self.platform,
            "display_name": self.display_name,
            "sign_in": self.sign_in,
            "key_slot": self.key_slot,
            "key_url": key_url,
            "account": self.snapshot().to_dict(),
        }


def _antigravity_connected() -> bool:
    from dodaios.google_cli import usage

    return usage.seat() is not None


def _devin_connected() -> bool:
    from dodaios.devin_auth import login_present

    return login_present()


def _devin_home() -> Path:
    from dodaios.devin_auth import credentials_path

    return credentials_path().parent


def _kimi_home() -> Path:
    from dodaios.workspace.agents import KIMI_LEGACY, kimi_generation

    if kimi_generation() == KIMI_LEGACY:
        return Path.home() / ".kimi"
    override = os.environ.get("KIMI_CODE_HOME", "").strip()
    return Path(override).expanduser() if override else Path.home() / ".kimi-code"


def _kimi_connected() -> bool:
    """A login file directly in ``credentials/``; its ``mcp/`` folder holds other logins."""
    try:
        return any(
            path.is_file() and path.stat().st_size > 0
            for path in (_kimi_home() / "credentials").glob("*.json")
        )
    except OSError:  # an unreadable folder is no proof of a login
        return False


def _glm_connected() -> bool:
    from dodaios.workspace.agents import glm_spawn_env

    return glm_spawn_env() is not None


SINGLE_LOGINS: Final = (
    SingleLogin("antigravity", "terminal", _antigravity_connected, lambda: Path.home() / ".gemini"),
    SingleLogin("devin", "terminal", _devin_connected, _devin_home),
    SingleLogin("kimi", "guided", _kimi_connected, _kimi_home, login_argv=("login",)),
    SingleLogin(
        "glm", "key", _glm_connected, lambda: Path.home() / ".claude", key_slot="zai_api_key"
    ),
)


def get(platform: str) -> SingleLogin | None:
    return next((login for login in SINGLE_LOGINS if login.platform == platform), None)


def resolve(account_id: str) -> AgentAccount | None:
    """The account behind ``<platform>:default`` of a CLI listed here."""
    login = get(account_id.removesuffix(":default")) if account_id.endswith(":default") else None
    return login.account() if login is not None else None


__all__ = ["SINGLE_LOGINS", "SingleLogin", "get", "resolve"]
