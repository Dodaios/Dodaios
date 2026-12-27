"""A coding agent's predicted next message reaches the thread as one event."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat import runner_cli
from dodaios.agent_chat.events import (
    PROMPT_SUGGESTION_MAX,
    make_event,
    prompt_suggestion_event,
)
from dodaios.agent_chat.runner_cli.claude import claude_control_init
from dodaios.agent_chat.runner_cli.claude_stream import _ClaudeState, translate_claude_line
from dodaios.agent_chat.runner_cli.plans import _PLANNERS
from dodaios.agent_chat.runner_cli.reap import _late_suggestion
from dodaios.agent_chat.runner_cli.turn import _frame_coding_prompt
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agent_chat.turn_prompts import (
    ASK_FENCE,
    NEXT_FENCE,
    NEXT_PROTOCOL,
    split_next_message,
    take_next_message,
)
from dodaios.agent_runtimes import RUNNER_RUNTIMES
from dodaios.agent_runtimes.acp import AcpTurn, initialize_request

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
    # It may only send one to a client that said it shows them.
    capabilities = initialize_request(1)["params"]["clientCapabilities"]
    assert capabilities["session"] == {"promptSuggestions": {}}

    link = {"prompt": [{"type": "resource_link", "uri": "file:///a", "name": "a"}]}
    text = {"prompt": [{"type": "text", "text": "commit "}, {"type": "text", "text": "this"}]}
    for suggestions in ([link, text, {"prompt": [{"type": "text", "text": "no"}]}], [], None):
        update = {"sessionUpdate": "prompt_suggestions_update", "suggestions": suggestions}
        await turn._on_update({"update": update}, _IO())
    assert _pairs(emitted) == [("prompt_suggestion", {"text": "commit this", "turn_id": "t-acp"})]

    # An older runtime sends one suggestion under its own update name.
    emitted.clear()
    for field in ("suggestion", "text"):
        update = {"sessionUpdate": "prompt_suggestion", field: "push it"}
        await turn._on_update({"update": update}, _IO())
    assert [text for _, text in _pairs(emitted)] == [{"text": "push it", "turn_id": "t-acp"}] * 2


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


# ---------------------------------------- the agent writes it at the end of its reply


def _block(text: str) -> str:
    return f"```{NEXT_FENCE}\n{text}\n```"


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        (f"Fixed it.\n\n{_block('run the tests')}\n", ("Fixed it.\n", "run the tests")),
        # A block the model forgot to close, or wrote on one line.
        (f"Fixed it.\n\n```{NEXT_FENCE}\nrun the tests", ("Fixed it.", "run the tests")),
        (f"Fixed it. ```{NEXT_FENCE} run the tests```", ("Fixed it.", "run the tests")),
        (f"Fixed it.\n{_block('')}", ("Fixed it.", "")),
        ("Fixed it.\n\n```sh\npytest\n```", ("Fixed it.\n\n```sh\npytest\n```", "")),
    ],
)
def test_the_block_leaves_the_reply(reply: str, expected: tuple[str, str]) -> None:
    assert split_next_message(reply) == expected


def test_no_guess_beside_a_question_card_or_from_a_sub_agent() -> None:
    ask = {"questions": [{"question": "A?", "options": [{"label": "x"}, {"label": "y"}]}]}
    asking = f"Pick.\n\n```{ASK_FENCE}\n{json.dumps(ask)}\n```\n\n{_block('x')}"
    for payload in ({"text": asking}, {"text": f"Done.\n{_block('x')}", "agent_id": "sub"}):
        event, suggestion = take_next_message(make_event("assistant_text", payload))
        assert NEXT_FENCE not in event["payload"]["text"] and suggestion is None


async def test_every_reader_gets_the_clean_reply_and_the_composer_the_guess(tmp_path: Path) -> None:
    svc = AgentChatService(AgentChatStore(":memory:"))
    sid = svc.store.create_session(
        provider="openai-codex", model="", effort="", cwd=str(tmp_path), surface="agent"
    ).session_id
    text = f"Did you move it around 4:20?\n\n{_block('yeah, I moved it around 4:20')}"
    await svc._emit(sid, make_event("assistant_text", {"turn_id": "t1", "text": text}))
    await svc._emit(sid, make_event("turn_finished", {"turn_id": "t1", "status": "done"}))
    stored = {e["kind"]: e["payload"] for e in svc.store.list_events(sid)}
    assert stored["assistant_text"]["text"] == "Did you move it around 4:20?"
    assert stored["prompt_suggestion"] == {"text": "yeah, I moved it around 4:20", "turn_id": "t1"}


@pytest.mark.parametrize("runner", sorted({*_PLANNERS, *RUNNER_RUNTIMES}))
def test_every_runner_has_one_source_of_suggestions(runner: str) -> None:
    """Claude Code predicts itself (``claude-cli``) or reads the protocol in its
    system prompt (``glm-cli``, ``test_thread_visuals``); all others get it with
    the first message, and only once per conversation."""
    handle: Any = SimpleNamespace(session=SimpleNamespace(surface="agent"), opened_by="")
    first = _frame_coding_prompt("go", runner, handle, new_conversation=True)
    assert first.count(NEXT_PROTOCOL) == int(runner not in runner_cli._CLAUDE_CODE_RUNNERS)
    assert _frame_coding_prompt("go", runner, handle, new_conversation=False) == "go"


def test_the_protocol_survives_a_command_line_and_names_the_fence_the_frontend_hides() -> None:
    assert not set(NEXT_PROTOCOL) & set("\r\n\"%")
    assert NEXT_FENCE == "jarvis-next"  # ``nextFence.ts``, pinned in ``reduce.test.ts``
