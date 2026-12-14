"""A coding agent's predicted next message reaches the thread as one event."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

from dodaios.agent_chat import runner_cli
from dodaios.agent_chat.events import PROMPT_SUGGESTION_MAX, prompt_suggestion_event
from dodaios.agent_chat.runner_cli.claude import claude_control_init
from dodaios.agent_chat.runner_cli.claude_stream import _ClaudeState, translate_claude_line
from dodaios.agent_chat.runner_cli.reap import _late_suggestion
from dodaios.agent_runtimes.acp import AcpTurn

_LINE = {"type": "prompt_suggestion", "suggestion": "run the  tests\n", "session_id": "s"}


def _pairs(events: list[dict[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
    return [(e["kind"], e["payload"]) for e in events]


def test_the_event_holds_one_clean_line_or_nothing():
    event = prompt_suggestion_event(" run the\n tests ", "t1")
    assert event is not None
    assert _pairs([event]) == [("prompt_suggestion", {"text": "run the tests", "turn_id": "t1"})]
    assert prompt_suggestion_event("next", None)["payload"] == {"text": "next"}
    assert prompt_suggestion_event("   ") is None
    assert prompt_suggestion_event(None) is None
    assert prompt_suggestion_event("x" * (PROMPT_SUGGESTION_MAX + 1)) is None


def test_a_claude_suggestion_line_becomes_the_event_and_leaves_the_answer_alone():
    st = _ClaudeState(turn_id="t1")
    translate_claude_line({"type": "result", "subtype": "success", "result": "Done."}, st)
    answered = st.answered
    out = translate_claude_line(_LINE, st)
    assert _pairs(out) == [("prompt_suggestion", {"text": "run the tests", "turn_id": "t1"})]
    assert st.answered == answered and st.saw_result
    assert translate_claude_line({"type": "prompt_suggestion", "suggestion": ""}, st) == []


def test_only_a_handshake_that_asks_gets_suggestions():
    plain = json.loads(claude_control_init())["request"]
    asking = json.loads(claude_control_init(prompt_suggestions=True))["request"]
    assert "promptSuggestions" not in plain
    assert asking == {**plain, "promptSuggestions": True}


async def test_a_suggestion_printed_after_the_turn_ended_reaches_the_thread():
    sent: list[tuple[str, dict[str, Any]]] = []

    async def emit(session_id: str, event: dict[str, Any]) -> None:
        sent.append((session_id, event))

    handle = SimpleNamespace(
        control_service=SimpleNamespace(_emit=emit),
        session=SimpleNamespace(session_id="sess"),
        turn_id="t9",
    )
    plan = runner_cli.CliPlan(argv=[], env={}, stdin_text=None, shape="claude", vendor_session=None)
    late = _late_suggestion(handle, plan)
    assert late is not None

    stdout = asyncio.StreamReader()
    stdout.feed_data(b"hook output\n")
    stdout.feed_data(b'{"type":"system","subtype":"note","text":"prompt_suggestion"}\n')
    stdout.feed_data(json.dumps(_LINE).encode() + b"\n")
    stdout.feed_eof()
    proc = SimpleNamespace(returncode=None, stdout=stdout, stderr=None)

    async def _exit_soon() -> None:
        await asyncio.sleep(0.1)
        proc.returncode = 0

    exiting = asyncio.ensure_future(_exit_soon())
    cleaned: list[bool] = []
    await asyncio.wait_for(
        runner_cli._reap_after_answer(
            asyncio.Event(), proc, "t9", "claude-cli", False, lambda: cleaned.append(True), late
        ),
        5,
    )
    await exiting
    assert cleaned == [True]
    assert [(sid, e["kind"], e["payload"]) for sid, e in sent] == [
        ("sess", "prompt_suggestion", {"text": "run the tests", "turn_id": "t9"})
    ]


async def test_a_suggestion_for_a_turn_the_next_one_already_follows_is_dropped():
    seen: list[bytes] = []

    async def late(raw: bytes) -> None:
        seen.append(raw)

    stdout = asyncio.StreamReader()
    stdout.feed_data(json.dumps(_LINE).encode() + b"\n")
    stdout.feed_eof()
    proc = SimpleNamespace(returncode=0, stdout=stdout, stderr=None)
    hurry = asyncio.Event()
    hurry.set()
    await asyncio.wait_for(
        runner_cli._reap_after_answer(hurry, proc, "t", "claude-cli", False, lambda: None, late), 5
    )
    assert seen == []


def test_other_stream_shapes_have_no_late_suggestion_reader():
    handle = SimpleNamespace(
        control_service=SimpleNamespace(_emit=lambda *_: None),
        session=SimpleNamespace(session_id="s"),
        turn_id="t",
    )
    plan = runner_cli.CliPlan(argv=[], env={}, stdin_text=None, shape="codex", vendor_session=None)
    assert _late_suggestion(handle, plan) is None


async def test_an_acp_runtime_that_sends_a_suggestion_is_shown_too():
    emitted: list[dict[str, Any]] = []

    class _IO:
        async def write(self, frame: dict[str, Any]) -> None:
            return None

        async def emit(self, event: dict[str, Any]) -> None:
            emitted.append(event)

        async def ask(self, *_args: Any) -> str:
            return "deny"

    turn = AcpTurn(turn_id="t-acp", cwd=".", prompt_text="hi")
    update = {"sessionUpdate": "prompt_suggestion", "suggestion": "commit this"}
    await turn._on_update({"update": update}, _IO())
    await turn._on_update({"update": {"sessionUpdate": "prompt_suggestion"}}, _IO())
    assert _pairs(emitted) == [("prompt_suggestion", {"text": "commit this", "turn_id": "t-acp"})]


def test_a_coding_thread_asks_claude_code_and_an_assistant_chat_does_not(monkeypatch, tmp_path):
    from dodaios.agent_chat import dodaios_harness

    monkeypatch.setattr(runner_cli, "claude_argv_prefix", lambda: ["claude"])
    monkeypatch.setattr(runner_cli, "_account_env", lambda _platform: {})
    monkeypatch.setattr(runner_cli.dodaios_harness, "control_key", lambda: "k")

    def _asks(identity: Any) -> bool:
        plan = runner_cli.plan_claude(
            prompt="hi",
            cwd=tmp_path,
            model="",
            effort="",
            permission_mode="ask",
            resume=None,
            identity=identity,
        )
        request = json.loads(plan.control_init or "{}")["request"]
        return request.get("promptSuggestions") is True

    assert _asks(None)
    assistant = dodaios_harness.Identity(session_id="sess-1", text="ID", compact="ID", path=None)
    assert not _asks(assistant)
