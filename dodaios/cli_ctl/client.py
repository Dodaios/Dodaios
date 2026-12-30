# dodaios/cli_ctl/client.py
"""Thin httpx wrapper that speaks to a Jarvis server with the control key.

The same program serves the person in their terminal and the assistant. Every
shell, worker and coding CLI the app starts for the assistant or another agent
hands :data:`ASSISTANT_CALLER_ENV` on (:func:`as_assistant`), as its CLI tool does.
Under that mark the client refuses
every route the app keeps from the assistant (``app_actions.catalog``):
credentials, the control plane, the kill switches, the brain switch and the
person's locks stay the person's. Without the mark nothing changes. A shell line
that takes it off is ``safety.app_calls``' to judge, and a program that calls the
app without this client ``ui.web.society_caller``'s.
"""
from __future__ import annotations

import os
import re
from collections.abc import Mapping, Sequence
from functools import lru_cache
from typing import Any, Final

import httpx

from dodaios.core.calling_program import (
    APP_ENV,
    ASSISTANT_CALLER_ENV,
    CHAT_SESSION_ENV,
    FROM_OUTSIDE_ENV,
    environments,
)
from dodaios.core.route_safety import (
    ASSISTANT_CALL_HEADER,
    ASSISTANT_CLI,
    ASSISTANT_CLI_IN_BYPASS,
    ASSISTANT_CLI_WITH_A_YES,
    WORK_FROM_OUTSIDE_HEADER,
    has_dot_segment,
    route_path,
)

#: The value that names the assistant as the caller, the one for a line the person said yes
#: to, and the one for a run in Bypass. Each asks less than the one before it.
ASSISTANT: Final = "assistant"
ASSISTANT_WITH_A_YES: Final = "assistant-allowed"
ASSISTANT_IN_BYPASS: Final = "assistant-bypass"
#: What the client tells the app for each, the strictest first.
SENT_AS: Final[dict[str, str]] = {
    ASSISTANT: ASSISTANT_CLI,
    ASSISTANT_WITH_A_YES: ASSISTANT_CLI_WITH_A_YES,
    ASSISTANT_IN_BYPASS: ASSISTANT_CLI_IN_BYPASS,
}
#: What the assistant is told when it reaches for such a route.
KEPT_FROM_ASSISTANT: Final = (
    "Only the person can do this, in the app or in their own terminal. "
    "The assistant cannot reach this route. If one of your own tools does this "
    "job (skill-enable, marketplace-install, manage-mcp-server ...), use that "
    "tool: it asks the person where your chat asks."
)
#: What it is told when the person is asked first: only a tool of the app can ask.
NEEDS_A_YES: Final = (
    "The person is asked before this runs, and a command cannot ask them. Use "
    "find-app-action and run-app-action for it: they ask. If you do not have these "
    "tools, leave it to the assistant or the person. In a terminal the assistant opened, "
    "commands count as the assistant's: the person runs them in a terminal of their own."
)
#: Said about a server address that is none, without repeating it.
NOT_AN_ADDRESS: Final = (
    "The server address is not valid. It looks like http://127.0.0.1:47821 or "
    "https://example.com; a special character in a user name or password is written "
    "percent-encoded ('/' as %2F, '@' as %40)."
)
#: The app's tool server. A program of an agent gets no answer there with the control key
#: either (``ui.web.mcp_server_routes``), only with the key of a coding thread's turn.
TOOL_SERVER: Final = "/api/control/mcp/"
#: What the CLI itself reads before any command: is the server there, and what
#: can it do. Both paths match the catalog's words, neither holds anything kept.
OWN_READS: Final = frozenset({"/api/openapi.json", "/api/control/auth/probe"})
#: Reading one page of the docs or one skill: its name may hold one of the catalog's
#: words ("providers-and-api-keys"). The app judges these by their route.
_READS_BY_NAME: Final = re.compile(r"/api/(?:docs|skills)/[^/]+")


def as_assistant(
    env: Mapping[str, str], *, asks: bool = True, said_yes: bool = False, outside: bool = False
) -> dict[str, str]:
    """``env`` for a program the assistant or another agent starts. ``asks`` is false in
    Bypass. ``said_yes``: the person allowed the line that calls the app, and nothing beyond
    it, so what the app starts for it goes on asking. ``outside``: an event from outside or
    somebody else's words started the work, which always asks; only for a program that ends
    with it."""
    asks = asks or outside
    mark = ASSISTANT_IN_BYPASS if not asks else ASSISTANT_WITH_A_YES if said_yes else ASSISTANT
    return {**env, ASSISTANT_CALLER_ENV: mark, **({FROM_OUTSIDE_ENV: "1"} if outside else {})}


@lru_cache(maxsize=1)
def _above() -> tuple[Mapping[str, str], ...]:
    """What this program and those above it were started with: a line that drops the mark
    still runs below the shell, or the coding CLI, that has it. Up to the app: what somebody
    told the app is nothing it said itself."""
    app = os.environ.get(APP_ENV, "")
    return tuple(environments(stop=int(app) if app.isdecimal() else -1))


def who_calls(told: Sequence[Mapping[str, str]]) -> tuple[str, str]:
    """Who a program works for, from its environment and those of the programs above it: the
    mark, the strictest word where they differ, and the agent's chat as the app named it.
    Both are ``""`` for the person."""
    said = {env.get(ASSISTANT_CALLER_ENV, "").strip().lower() for env in told}
    chats = [chat for env in told if (chat := env.get(CHAT_SESSION_ENV, "").strip())]
    mark = next((mark for mark in SENT_AS if mark in said), "")
    return mark, chats[-1] if chats else ""


def said_to_the_app(told: Sequence[Mapping[str, str]]) -> dict[str, str]:
    """The headers that tell the app who calls (:func:`who_calls`) and whether work from
    outside does."""
    mark, chat = who_calls(told)
    # An agent's shell names its chat, so the app keeps the agent's own limits.
    headers = {"X-Jarvis-Chat-Session": chat} if chat else {}
    if mark:
        headers[ASSISTANT_CALL_HEADER] = SENT_AS[mark]
        if any(env.get(FROM_OUTSIDE_ENV) for env in told):
            headers[WORK_FROM_OUTSIDE_HEADER] = "1"
    return headers


def _caller() -> str:
    """Who this program works for; ``""`` for the person."""
    return who_calls((os.environ, *_above()))[0]


def for_assistant() -> bool:
    """Whether the assistant or another agent started this program."""
    return bool(_caller())


def kept_from_assistant(path: str, method: str = "") -> bool:
    """Whether the assistant is the caller and the app keeps this operation from it.

    Without a method the answer covers every operation of the path.
    """
    if not for_assistant():
        return False
    if "://" in path or "\\" in path or "\r" in path or "\n" in path:
        return True
    route = route_path(path)
    if method.upper() == "GET" and (route in OWN_READS or _READS_BY_NAME.fullmatch(route)):
        return False
    from dodaios.app_actions.catalog import is_excluded

    return is_excluded(route, method)


def split_credentials(base_url: str) -> tuple[str, tuple[str, str] | None]:
    """The server address alone, and the ``user:password`` it carried for the request.

    Only the address may reach a message, a log line or ``--json`` output. A query
    or fragment goes too: httpx would append the command's path to it and call the
    base path instead. Raises ``httpx.InvalidURL``, never with the text itself, for
    what is no server address: which part of that is a password cannot be told.
    """
    try:
        url = httpx.URL(base_url)
    except httpx.InvalidURL:  # its text repeats a piece of the address
        raise httpx.InvalidURL(NOT_AN_ADDRESS) from None
    if url.scheme not in {"http", "https"} or not url.host:
        raise httpx.InvalidURL(NOT_AN_ADDRESS)
    if not url.userinfo and "?" not in base_url and "#" not in base_url:
        return base_url, None
    plain = url.copy_with(username=None, password=None, query=None, fragment=None)
    return str(plain), (url.username, url.password) if url.userinfo else None


class ApiError(Exception):
    """A request failed. `status_code` is None for transport-level failures.

    ``base_url`` is set on transport failures so callers can run the
    cause-specific unreachable diagnosis (`dodaios.cli_ctl.doctor`).
    """

    def __init__(self, message: str, status_code: int | None = None,
                 payload: Any = None, base_url: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.payload = payload
        self.base_url = base_url


class JarvisClient:
    def __init__(
        self,
        base_url: str,
        control_key: str | None,
        *,
        timeout: float = 30.0,
        connect_timeout: float = 2.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        headers = said_to_the_app((os.environ, *_above()))
        self._base_had_query = "?" in base_url
        base_url, credentials = split_credentials(base_url)
        if control_key:
            headers["Authorization"] = f"Bearer {control_key}"
        # Split timeouts: a down/absent server must fail in ~2 s (connect),
        # while a legitimately slow endpoint may still stream for `timeout`.
        self._client = httpx.Client(
            base_url=base_url, headers=headers,
            timeout=httpx.Timeout(timeout, connect=min(connect_timeout, timeout)),
            transport=transport,
            auth=credentials,
        )
        self.base_url = base_url
        self.has_auth = bool(control_key)
        self._control_key = control_key
        self._connect_timeout = min(connect_timeout, timeout)

    def _has_a_turns_key(self) -> bool:
        from dodaios.core.control_key import is_turn_key  # lazy: most commands need no store

        return is_turn_key(self._control_key)

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any | None = None,
        headers: dict[str, str] | None = None,
        timeout_s: float | None = None,
    ) -> Any:
        # The key of a turn opens that thread's own tools alone (``commands/actions``).
        its_tools = path == TOOL_SERVER and self._has_a_turns_key()
        # Refused before anything is sent: the control key would let it through.
        if kept_from_assistant(path, method) and not its_tools:
            raise ApiError(KEPT_FROM_ASSISTANT, 403, payload=KEPT_FROM_ASSISTANT)
        if has_dot_segment(path):
            # An id of ".." turns one command into another route's request.
            raise ApiError(f"{path!r} is not a path of the app: an id cannot be '.' or '..'.", 400)
        # What decides is the URL that is sent: httpx joins the two and drops a
        # scheme or host it cannot use ("x:/api/...").
        url = self._client.build_request(method.upper(), path).url
        sent = url.raw_path.decode("ascii")
        if (kept_from_assistant(sent, method) and not (its_tools and sent == path)) or (
            for_assistant() and self._base_had_query
        ):
            raise ApiError(KEPT_FROM_ASSISTANT, 403, payload=KEPT_FROM_ASSISTANT)
        try:
            request_kwargs: dict[str, Any] = {"params": params, "json": json}
            if headers:
                request_kwargs["headers"] = headers
            if timeout_s is not None:
                bounded_timeout = max(0.1, float(timeout_s))
                request_kwargs["timeout"] = httpx.Timeout(
                    bounded_timeout,
                    connect=min(self._connect_timeout, bounded_timeout),
                )
            resp = self._client.request(method.upper(), path, **request_kwargs)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            # Deliberately terse: the CLI layers replace this with the
            # cause-specific doctor.unreachable_message (running-but-booting /
            # crashed-stale-session / not-started / remote-target all get
            # DIFFERENT advice — one canned "start the app" is often wrong).
            raise ApiError(
                f"Dodaios at {self.base_url} is unreachable.",
                None, base_url=self.base_url,
            ) from exc
        except httpx.TransportError as exc:
            raise ApiError(
                f"Dodaios at {self.base_url} is unreachable: {exc}",
                None, base_url=self.base_url,
            ) from exc

        if resp.status_code >= 400:
            detail: Any
            try:
                body = resp.json()
                detail = body.get("detail", body) if isinstance(body, dict) else body
            except ValueError:
                detail = resp.text
            raise ApiError(
                f"HTTP {resp.status_code}: {detail}",
                resp.status_code,
                payload=detail,
            )

        if not resp.content:
            return None
        try:
            return resp.json()
        except ValueError:
            return resp.text

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> JarvisClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
