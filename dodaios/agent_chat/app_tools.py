"""App actions in a coding thread: which turn has them, by which route, and what it is told.

A coding thread can change the app the way the person can by clicking: its agent
searches the app's actions (``find-app-action``) and runs one (``run-app-action``).
Every call runs through the tool gateway, so the person's choice per action, the
action's class (``app_actions.route_classes``), the approval card of that thread and the
audit log decide, on every route.

A turn has them only while it is *bound*: its approval card is armed and its tool
calls name its chat, both set by ``runner_cli.turn.app_actions_bound``. The name is
signed by the app (``dodaios_harness.THREAD_HEADER_NAME``). The route
differs per runner only where its CLI leaves no choice (:data:`ROUTES`).
"""

from __future__ import annotations

from contextvars import ContextVar, Token
from typing import Any, Final

from dodaios.app_actions.catalog import FIND_TOOL, RUN_TOOL

__all__ = [
    "APP_ACTIONS_GUIDE",
    "APP_ACTION_TOOLS",
    "ROUTES",
    "TOOLS_URL_ENV",
    "TOOL_SET",
    "TOOL_SET_HEADER",
    "TURN_KEY_ENV",
    "bind",
    "narrowed",
    "offered",
    "session_for",
    "tell_child",
    "thread_of",
    "unbind",
    "with_guide",
]

APP_ACTION_TOOLS: Final[frozenset[str]] = frozenset({FIND_TOOL, RUN_TOOL})

#: Narrows what the tool server lists to :data:`APP_ACTION_TOOLS`. The whole shared
#: set is over a hundred tools; a CLI without a tool search would pay for each of
#: them on every turn. The header can only take tools away.
TOOL_SET_HEADER: Final[str] = "X-Jarvis-Tool-Set"
TOOL_SET: Final[str] = "app-actions"

#: How each runner of a coding thread reaches the two tools.
#: ``mcp``: a config for this turn only, nothing written into the project.
#: ``acp``: handed over when the session opens, if the agent takes HTTP tool servers.
#: ``cli``: ``dodaios actions`` in the agent's own shell. Two of these CLIs read tool
#: servers only from one file in the project folder, where two threads would
#: overwrite each other's chat and leave this app's settings in the person's repository;
#: the others have no tool servers at all.
#: ``process``: the API runner's own tool loop.
ROUTES: Final[dict[str, str]] = {
    "claude-cli": "mcp",
    "glm-cli": "mcp",
    "codex-cli": "mcp",
    "opencode-cli": "mcp",
    "kimi-cli": "mcp",
    "agy-cli": "acp",
    "devin-cli": "acp",
    "grok-cli": "cli",
    "cursor-cli": "cli",
    "dsh-cli": "cli",
    "custom-cli": "cli",
    "api": "process",
}

#: What ``dodaios actions`` reads in the child of a ``cli`` runner: the key of the turn it
#: speaks for, which names the thread and opens these two tools alone, and this app's tool
#: server.
TURN_KEY_ENV: Final[str] = "JARVIS_TURN_KEY"
TOOLS_URL_ENV: Final[str] = "JARVIS_APP_TOOLS_URL"

_WHEN: Final[str] = (
    "You run inside the Dodaios app and can do in it what the person can do by clicking. "
    "When they ask you to change the app itself (pin, rename or archive chats, group chats "
    "in the sidebar, change the theme or a setting), "
)
_RULES: Final[str] = (
    " Write this_chat where the id of the chat you are in is needed. Do this only when they "
    "ask, never as a side effect of coding work. Report what the tool returned. If it says "
    "blocked or declined, say so and stop; do not look for another way."
)

#: One paragraph without ``%`` or double quotes: on a Claude Code seat it travels on
#: the command line, where a Windows shim reads both (``thread_visuals``).
APP_ACTIONS_GUIDE: Final[str] = (
    _WHEN + f"call {FIND_TOOL} with English keywords, then {RUN_TOOL} with the action_id "
    "it returns." + _RULES
)
_GUIDES: Final[dict[str, str]] = {
    "mcp": APP_ACTIONS_GUIDE,
    "process": APP_ACTIONS_GUIDE,
    # Whether the agent took the tool server is only known once its session is open.
    "acp": f"If you have the {FIND_TOOL} tool: " + APP_ACTIONS_GUIDE,
    "cli": (
        "If you can run shell commands: " + _WHEN + "run `dodaios actions find KEYWORDS` with "
        "English keywords, then `dodaios actions run ACTION_ID --params -` with the parameters "
        "as JSON on stdin." + _RULES
    ),
}

_BOUND: ContextVar[str] = ContextVar("agent_chat.app_tools_thread", default="")


def thread_of(handle: Any) -> str:
    """The coding thread whose turn may have app actions, ``""`` for any other turn.

    Not a turn without tools, and not one on another computer or in a vendor's
    cloud: this app's tool server is not reachable from there. A team agent's thread is
    left out by :func:`offered`.
    """
    from dodaios.agent_chat.surface_kits import kit_for

    session = handle.session
    surface = str(getattr(session, "surface", "") or "")
    kit = kit_for(surface)
    if (
        not kit.app_actions
        or kit.surface != surface
        or bool(getattr(session, "computer_id", ""))
        or getattr(handle, "tools_disabled", False)
        or getattr(handle, "gateway_only", False)
    ):
        return ""
    return str(session.session_id)


def offered(handle: Any) -> bool:
    """Whether a turn that could have app actions gets them: a team agent has none of its own
    (``society.capabilities.NEVER_GRANTED``), so a thread it opened has none either. Reads the
    chat store."""
    from dodaios.agent_chat.dodaios_harness import agents_chat
    from dodaios.society.inherit import session_agent_id
    from dodaios.society.roster import LEAD_AGENT_ID

    return bool(thread_of(handle)) and session_agent_id(agents_chat(handle)) in (
        None, LEAD_AGENT_ID
    )


def bind(session_id: str) -> Token[str]:
    return _BOUND.set(session_id)


def unbind(token: Token[str]) -> None:
    _BOUND.reset(token)


def session_for(identity: Any | None) -> str:
    """The chat a planned CLI's tool calls belong to: an assistant's own, else the bound thread."""
    return str(identity.session_id) if identity is not None else _BOUND.get()


def narrowed(session_id: str | None) -> bool:
    """Whether ``session_id`` is the bound thread, whose CLI gets the two tools only."""
    return bool(session_id) and _BOUND.get() == session_id


def _route(runner: str) -> str:
    """The route of the bound thread's runner, ``""`` when it has none right now."""
    route = ROUTES.get(runner, "") if _BOUND.get() else ""
    if route == "cli":
        from dodaios.agent_chat import runner_cli
        from dodaios.core.branding import CLI_COMMAND_NAME

        if runner_cli._which(CLI_COMMAND_NAME) is None:
            return ""  # Never name a command the agent's shell cannot find.
    return route


def with_guide(handle: Any, prompt: str, runner: str, resume: str | None) -> str:
    """``prompt`` with the guide in front, once per vendor conversation.

    Not for a turn without tools that a bound turn starts of its own (a check).

    Claude Code reads it in its system prompt (``dodaios_harness.coding_preamble``).
    A slash command runs only as the message's first word and goes out alone.
    """
    from dodaios.agent_chat.runner_cli.base import _CLAUDE_CODE_RUNNERS

    if resume or runner in _CLAUDE_CODE_RUNNERS or prompt.lstrip().startswith("/"):
        return prompt
    if thread_of(handle) != _BOUND.get():
        return prompt
    guide = _GUIDES.get(_route(runner), "")
    return f"{guide}\n\n{prompt}" if guide else prompt


def tell_child(env: dict[str, str], runner: str) -> None:
    """Point ``dodaios actions`` in this child at this app and at the bound thread."""
    from dodaios.agent_chat import dodaios_harness

    url, key = dodaios_harness.endpoint(), dodaios_harness.control_key()
    if url and key and _route(runner) == "cli":
        env[TURN_KEY_ENV] = dodaios_harness.key_of_the_turn(key, _BOUND.get())
        env[TOOLS_URL_ENV] = url
