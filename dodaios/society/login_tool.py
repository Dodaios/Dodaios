"""``society_request_login``: an agent asks the person for a website login.

The chat shows a small card ("Sign in to Reddit · Opens a secure form"); the
person opens it, enters the username or email and the password, and saves.
Both values go from that form into the agent's credential vault
(credentials.py). The password never reaches the chat, a prompt or this tool's
result, nor does a username that is private (``credentials.username_is_private``).

The agent uses the login only through its browser (``society_browser``): the
browser model sees and writes the placeholders ``<secret>reddit_username</secret>``
and ``<secret>reddit_password</secret>``, and browser-use types the real value
only on a page of that site. What it typed is masked in everything the model
reads back. The values are never set in ``society_shell``.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Final

from dodaios.agent_chat.credential_requests import (
    CANCELLED,
    DECLINED,
    LOGIN,
    MAX_REQUESTS_PER_TURN,
    SAVED,
    CredentialSpec,
    TooManyCredentialRequests,
)
from dodaios.core.protocols import ToolResult

from . import credentials
from .credentials import LoginInfo, login_key, login_patterns, sign_in_page
from .routine_runner import is_routine_session

log = logging.getLogger(__name__)

__all__ = [
    "LOGIN_TOOL_NAME",
    "LeadRequestLoginTool",
    "RequestLoginTool",
    "lead_login_tools",
    "login_usage_note",
]

LOGIN_TOOL_NAME: Final[str] = "society_request_login"


def username_hint(info: LoginInfo, username: str | None) -> str:
    """What the agent types as the username: the name itself or its placeholder."""
    return username if username else f"<secret>{info.placeholders[0]}</secret>"


def login_usage_note(info: LoginInfo, username: str | None = None) -> str:
    """How the agent uses a stored login without ever seeing the password."""
    password = info.placeholders[1]
    places = ", ".join(
        f"{place[2:]} and its subdomains" if place.startswith("*.") else place
        for place in login_patterns(info.domain)
    )
    return (
        f"Sign in with society_browser on {info.domain}. In the browser task give the "  # noqa: S608
        f"username {username_hint(info, username)} and the password "
        f"<secret>{password}</secret>, written literally. The browser types the secret "
        f"values only on {places}; you never see them. Use the "
        "page's sign-in form, not a create-account form. The browser result lists the "
        "secret fields it really filled under logins_typed. If the site rejects the login, "
        "ask again with replace only when the sign-in form was used and the password is in "
        "logins_typed; otherwise retry the sign-in once. Never ask the user to type the "
        "login in the chat and never try to read the typed values back."
    )


class RequestLoginTool:
    """Ask the person for a website login through a secure form in the chat."""

    name: str = LOGIN_TOOL_NAME
    risk_tier: str = "safe"
    is_action_tool: bool = False
    description: str = (
        "REQUIRED whenever a task needs you to sign in to a website in your browser with the "
        "user's account (for example Reddit, Hacker News, X, LinkedIn, a shop or a forum). "
        "It shows a small card in the user's chat that opens a secure form for the username "
        "or email and the password; the values go to the system credential store. You NEVER "
        "see them: in society_browser you write the placeholders "
        "<secret><site>_username</secret> and <secret><site>_password</secret>, and the "
        "browser types the real values only on that website. This is the ONLY way to get a "
        "website login: never ask for a username or password in your reply or a question "
        "card. For an API key or token use society_request_credential instead. Give site "
        "(the service's name, e.g. 'Reddit'), url (its sign-in page) and in description why "
        "you need to sign in, in the user's language. A login you already have is not asked "
        "for again: the call returns 'available' with the placeholders. Set replace only when "
        "the site rejected the stored login. While the user has not answered yet, the call "
        "returns immediately with status 'waiting' and a request_id; do not poll. The card "
        "stays open until the user saves or cancels. On a later turn, wait_for checks it."
    )
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "site": {
                "type": "string",
                "description": "The service's name, 1-3 words, e.g. 'Reddit', 'Hacker News'.",
            },
            "url": {
                "type": "string",
                "description": "The sign-in page, e.g. https://www.reddit.com/login.",
            },
            "description": {
                "type": "string",
                "description": "One sentence: why you need to sign in there.",
            },
            "replace": {
                "type": "boolean",
                "description": "Ask again although a login is stored (the site rejected it).",
            },
            "wait_for": {
                "type": "string",
                "description": (
                    "Check a previously opened card on a later turn: the request_id from a "
                    "'waiting' result. Returns immediately. Send it alone."
                ),
            },
        },
    }

    def __init__(
        self, runtime: Any, agent_id: str, *, session_id: str, asker: str = ""
    ) -> None:
        self._runtime = runtime
        self._agent_id = agent_id
        self._session_id = session_id
        self._asker_name = asker

    async def execute(self, args: dict[str, Any], ctx: Any) -> ToolResult:
        wait_for = str(args.get("wait_for") or "").strip()
        if wait_for:
            return await self._check_existing(wait_for)
        try:
            site = str(args.get("site") or "").strip()
            key = login_key(site)
            url, _domain = sign_in_page(args.get("url"))
            spec = CredentialSpec.build(
                key, site, args.get("description"), "",
                replace=bool(args.get("replace")), kind=LOGIN, url=url, agent=self._agent_id,
            )
            if not spec.description:
                raise ValueError("description is required: say why you need to sign in")
        except ValueError as exc:  # A malformed request goes back to the agent to fix.
            return ToolResult(success=False, output=None, error=f"invalid request: {exc}")
        vault = credentials.current_vault()
        if vault is None:
            return ToolResult(
                success=False, output=None, error="The credential store is not available yet."
            )
        if not spec.replace and await asyncio.to_thread(vault.has_login, self._agent_id, key):
            return self._ready("available", vault, key)
        if is_routine_session(self._session_id):
            return ToolResult(
                success=False,
                output={"status": "unattended", "site": site},
                error=(
                    f"Routines run unattended and cannot ask for the {site} login. Report "
                    "that the user has to provide it in your chat."
                ),
            )
        service = self._runtime.chat_service()
        if service is None or not callable(getattr(service, "open_credential_request", None)):
            return _nobody(site)
        agent_id = self._agent_id

        async def save(value: str) -> None:
            await credentials.save_requested_login(
                agent_id, key, value, url=url, label=spec.label
            )

        try:
            request_id = await service.open_credential_request(
                self._session_id, spec, save, asker=self._asker()
            )
        except TooManyCredentialRequests as exc:  # The limit is the visible tool error.
            return ToolResult(
                success=False,
                output={"status": "limit", "site": site},
                error=(
                    f"Field limit reached: {exc}. At most {MAX_REQUESTS_PER_TURN} new fields "
                    "can be opened per turn. Reuse existing pending fields."
                ),
            )
        except RuntimeError as exc:  # No running turn: reported as unattended.
            log.info("society login: %s cannot ask here (%s)", agent_id, exc)
            return _nobody(site)
        return await self._status(service, request_id, key, site)

    async def _check_existing(self, request_id: str) -> ToolResult:
        service = self._runtime.chat_service()
        try:
            await service.restore_credential_requests(self._session_id)
            spec = service.credential_request_spec(self._session_id, request_id)
        except (AttributeError, KeyError):  # An unknown id is the visible tool error.
            return ToolResult(
                success=False,
                output=None,
                error="No login card with that id in this chat.",
            )
        return await self._status(service, request_id, spec.env, spec.label)

    async def _status(self, service: Any, request_id: str, key: str, site: str) -> ToolResult:
        status = await service.wait_credential_request(self._session_id, request_id, 0)
        if status is None:
            return ToolResult(
                success=True,
                output={
                    "status": "waiting",
                    "request_id": request_id,
                    "site": site,
                    "note": (
                        "The user has not saved the login yet. The card stays open until they "
                        "save or cancel, also after this turn ends. Continue unrelated work or "
                        "finish your reply now. Do not poll in this turn. On a later turn, check "
                        f'it with {{"wait_for": "{request_id}"}}.'
                    ),
                },
            )
        if status == SAVED:
            vault = credentials.current_vault()
            if vault is not None:
                return self._ready(SAVED, vault, key)
        if status == CANCELLED:
            return ToolResult(
                success=False,
                output={"status": CANCELLED, "site": site},
                error="The user stopped this turn. Do not continue the task.",
            )
        reason = (
            "The user declined to provide it."
            if status == DECLINED
            else "The card closed without a login."
        )
        return ToolResult(
            success=False,
            output={"status": status, "site": site},
            error=(
                f"{reason} No {site} login is stored. Continue without signing in where you "
                "can, and tell the user what needs it. Do not ask again in this turn."
            ),
        )

    def _ready(self, status: str, vault: Any, key: str) -> ToolResult:
        info = next((row for row in vault.list_logins(self._agent_id) if row.key == key), None)
        if info is None:
            return ToolResult(success=False, output=None, error="The login was not stored.")
        username = vault.public_username(self._agent_id, key)
        return ToolResult(
            success=True,
            output={
                "status": status,
                "site": info.label,
                "domain": info.domain,
                "username": username_hint(info, username),
                "password_placeholder": f"<secret>{info.placeholders[1]}</secret>",
                "note": login_usage_note(info, username),
            },
        )

    def _asker(self) -> str:
        if self._asker_name:
            return self._asker_name
        cached = getattr(self._runtime, "cached_agent", None)
        agent = cached(self._agent_id) if callable(cached) else None
        return str(getattr(agent, "name", "") or "")


class LeadRequestLoginTool(RequestLoginTool):
    """The login card in the lead's own chat, for its browser or a team agent's.

    A team agent asks for a login in its own chat. The lead sets agents and
    routines up from its chat, and a job that has to sign in somewhere is not
    ready before that login exists: with ``agent`` the card is shown here, in
    the turn that set the job up, and the login lands in that agent's vault.
    """

    description: str = (
        f"{RequestLoginTool.description} Pass agent (a team agent's id or name) when that "
        "agent's browser has to sign in, for example for a routine you just set up for it: "
        "the card is shown in this chat and the login is stored for that agent. Without "
        "agent the login is for your own browser. Repeat agent together with wait_for."
    )
    schema: dict[str, Any] = {
        **RequestLoginTool.schema,
        "properties": {
            **RequestLoginTool.schema["properties"],
            "agent": {
                "type": "string",
                "description": "The team agent whose browser signs in; omit for your own.",
            },
        },
    }

    async def execute(self, args: dict[str, Any], ctx: Any) -> ToolResult:
        rest = {key: value for key, value in args.items() if key != "agent"}
        raw = str(args.get("agent") or "").strip()
        if not raw:
            return await super().execute(rest, ctx)
        agent = await self._runtime.roster.resolve(raw)
        if agent is None or str(getattr(agent, "state", "")) == "archived":
            return ToolResult(
                success=False,
                output=None,
                error=f"invalid request: no team agent named {raw!r}. See society_status.",
            )
        tool = RequestLoginTool(
            self._runtime, agent.agent_id, session_id=self._session_id, asker=self._asker()
        )
        return await tool.execute(rest, ctx)


def lead_login_tools(session: Any) -> dict[str, Any]:
    """The login card for the lead's own chat (surface ``jarvis``)."""
    from .display_name import lead_display_name
    from .runtime import current_runtime

    rt = current_runtime()
    session_id = str(getattr(session, "session_id", "") or "")
    if rt is None or not session_id or is_routine_session(session_id):
        return {}
    return {
        LOGIN_TOOL_NAME: LeadRequestLoginTool(
            rt, rt.lead_id, session_id=session_id, asker=lead_display_name()
        )
    }


def _nobody(site: str) -> ToolResult:
    return ToolResult(
        success=False,
        output={"status": "unattended", "site": site},
        error=(
            f"Nobody can enter the {site} login in this run. Report that the user has to "
            "provide it in your chat."
        ),
    )
