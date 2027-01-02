"""A permission request's ``cognition.ai/*`` meta names the tool it guards.

Devin's ``session/request_permission`` can arrive with a bare ``toolCall`` —
an id and nothing else — while the tool's name, arguments, command and reason
travel in ``_meta`` blocks on the params or the call. The approval card must
still say what is being asked, not fall back to a generic "tool".
"""

from __future__ import annotations

import asyncio
from typing import Any

from dodaios.agent_runtimes.acp import AcpTurn

_OPTIONS = [
    {"kind": "allow_once", "optionId": "o1"},
    {"kind": "allow_always", "optionId": "o2"},
    {"kind": "reject_once", "optionId": "o3"},
]


class _IO:
    def __init__(self) -> None:
        self.asked: list[tuple[str, dict[str, Any], str]] = []
        self.events: list[dict[str, Any]] = []

    async def write(self, frame: dict[str, Any]) -> None:
        pass

    async def emit(self, event: dict[str, Any]) -> None:
        self.events.append(event)

    async def ask(self, call_id: str, name: str, args: dict[str, Any], summary: str) -> str:
        self.asked.append((call_id, name, args, summary))
        return "allow"


def _permission(params: dict[str, Any]) -> tuple[_IO, dict[str, Any]]:
    turn = AcpTurn(turn_id="t1", cwd=".", prompt_text="hi")
    io = _IO()
    outcome = asyncio.run(turn._permission(params | {"options": _OPTIONS}, io))  # noqa: SLF001
    assert outcome == {"outcome": "selected", "optionId": "o1"}
    return io, outcome


def test_a_bare_tool_call_reads_the_params_meta() -> None:
    io, _ = _permission(
        {
            "toolCall": {"toolCallId": "call_1"},
            "_meta": {
                "cognition.ai/toolName": "exec",
                "cognition.ai/userShellCommand": "git status",
                "cognition.ai/permissionReason": "check the tree",
                "cognition.ai/toolTitle": "Run git status",
            },
        }
    )
    [(call_id, name, args, summary)] = io.asked
    assert call_id == "call_1"
    assert name == "exec"
    assert args["command"] == "git status"
    assert args["reason"] == "check the tree"
    assert summary == "Run git status"


def test_the_meta_can_live_on_the_call_itself() -> None:
    io, _ = _permission(
        {
            "toolCall": {
                "toolCallId": "call_2",
                "_meta": {
                    "cognition.ai/toolName": "write_file",
                    "cognition.ai/toolArgs": {"file_path": "src/app.py", "content": "x"},
                },
            },
        }
    )
    [(_, name, args, _summary)] = io.asked
    assert name == "write_file"
    assert args == {"file_path": "src/app.py", "content": "x"}


def test_tool_args_as_a_json_string_and_raw_input_wins() -> None:
    io, _ = _permission(
        {
            "toolCall": {
                "toolCallId": "call_3",
                "rawInput": '{"command": "ls"}',
            },
            "_meta": {"cognition.ai/toolArgs": '{"command": "pwd", "timeout": 30}'},
        }
    )
    [(_, _name, args, _summary)] = io.asked
    # The ACP-standard rawInput wins over the meta copy of the arguments.
    assert args == {"command": "ls", "timeout": 30}


def test_a_call_seen_before_keeps_its_arguments_for_the_card() -> None:
    turn = AcpTurn(turn_id="t1", cwd=".", prompt_text="hi")
    io = _IO()

    async def scenario() -> None:
        await turn._tool_start(  # noqa: SLF001
            {
                "toolCallId": "call_4",
                "title": "Ran rm",
                "kind": "execute",
                "rawInput": {"command": "rm -rf build"},
            },
            io,
        )
        await turn._permission(  # noqa: SLF001
            {
                "toolCall": {"toolCallId": "call_4"},
                "options": _OPTIONS,
            },
            io,
        )

    asyncio.run(scenario())
    [(_, name, args, summary)] = io.asked
    assert name == "execute"
    assert args == {"command": "rm -rf build"}
    assert summary == "Ran rm"


def test_nothing_known_still_asks_as_a_plain_tool() -> None:
    io, _ = _permission({"toolCall": {"toolCallId": "call_5"}, "options": _OPTIONS})
    [(_, name, args, summary)] = io.asked
    assert name == "tool"
    assert args == {}
    assert summary == "tool"


def test_allow_once_never_falls_back_to_allow_always() -> None:
    from dodaios.agent_runtimes.acp import current_permission_option_kinds

    class _DecisionIO(_IO):
        def __init__(self, decision: str) -> None:
            super().__init__()
            self._decision = decision
            self.seen_kinds: frozenset[str] | None = None

        async def ask(self, call_id: str, name: str, args: dict[str, Any], summary: str) -> str:
            self.seen_kinds = current_permission_option_kinds()
            self.asked.append((call_id, name, args, summary))
            return self._decision

    perm_only = [
        {"kind": "allow_always", "optionId": "o_always"},
        {"kind": "reject_always", "optionId": "o_reject_always"},
    ]
    call = {"toolCall": {"toolCallId": "call_perm"}, "options": perm_only}

    io_once = _DecisionIO("allow_once")
    outcome_once = asyncio.run(
        AcpTurn(turn_id="t1", cwd=".", prompt_text="hi")._permission(call, io_once)  # noqa: SLF001
    )
    assert outcome_once == {"outcome": "cancelled"}
    assert io_once.seen_kinds == frozenset({"allow_always", "reject_always"})
    assert current_permission_option_kinds() is None

    io_deny_once = _DecisionIO("deny_once")
    outcome_deny = asyncio.run(
        AcpTurn(turn_id="t1", cwd=".", prompt_text="hi")._permission(call, io_deny_once)  # noqa: SLF001
    )
    assert outcome_deny == {"outcome": "cancelled"}

    # Desktop "allow" keeps its existing fallback to allow_always.
    io_desktop = _DecisionIO("allow")
    outcome_desktop = asyncio.run(
        AcpTurn(turn_id="t1", cwd=".", prompt_text="hi")._permission(call, io_desktop)  # noqa: SLF001
    )
    assert outcome_desktop == {"outcome": "selected", "optionId": "o_always"}

    # Mobile allow_once selects allow_once when offered alongside allow_always.
    io_has_once = _DecisionIO("allow_once")
    outcome_has_once = asyncio.run(
        AcpTurn(turn_id="t1", cwd=".", prompt_text="hi")._permission(  # noqa: SLF001
            {"toolCall": {"toolCallId": "call_once"}, "options": _OPTIONS},
            io_has_once,
        )
    )
    assert outcome_has_once == {"outcome": "selected", "optionId": "o1"}
