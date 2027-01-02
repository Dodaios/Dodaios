"""Agent chat — a whole turn through the service and the routes with a fake brain."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat import runner_api
from dodaios.agent_chat.catalog import rows_for
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.service import AgentChatService, SessionBusy
from dodaios.agent_chat.store import AgentChatStore
from dodaios.core.protocols import BrainDelta, BrainRequest
from dodaios.core.response_style import CONVERSATIONAL_RESPONSE_STYLE
from dodaios.core.route_safety import ASSISTANT_CALL_HEADER
from dodaios.plugins.brain._openai_base import _to_openai_messages
from dodaios.ui.web.agent_chat_routes import router


def _allow_provider_failover(monkeypatch: pytest.MonkeyPatch) -> None:
    """Opt this test into cross-provider failover (the root conftest seals it off
    so an uninvited switch can never reach the machine's real CLIs)."""
    from types import SimpleNamespace

    monkeypatch.setattr(
        "dodaios.agent_chat.provider_failover._ide_config",
        lambda: SimpleNamespace(provider_failover=True),
    )


class ScriptedBrain:
    """A brain that answers from a script: each entry is a list of deltas."""

    def __init__(self, model: str | None = None) -> None:
        self.model = model
        self.requests: list[BrainRequest] = []

    script: list[list[BrainDelta]] = []

    async def complete(self, req: BrainRequest) -> AsyncIterator[BrainDelta]:
        self.requests.append(req)
        ScriptedBrain.seen.append(req)
        step = (
            ScriptedBrain.script.pop(0) if ScriptedBrain.script else [BrainDelta(content="(done)")]
        )
        for d in step:
            await asyncio.sleep(0)
            yield d

    seen: list[BrainRequest] = []


@pytest.fixture
def scripted(monkeypatch: pytest.MonkeyPatch):
    ScriptedBrain.script = []
    ScriptedBrain.seen = []
    monkeypatch.setitem(
        runner_api.BRAIN_BY_PROVIDER,
        "fakeprov",
        ("tests.unit.agent_chat.test_agent_chat_service", "ScriptedBrain"),
    )
    # Catalog has no row for fakeprov; supports_api_runner() still says yes.
    return ScriptedBrain


@pytest.mark.parametrize(
    ("user_text", "reply"),
    [
        ("What is two plus two?", "Four."),
        (
            "Explain all the steps in detail and include the code.",
            "## Steps\n" + "Explain the next step completely.\n" * 100
            + "\n```python\nprint('complete')\n```",
        ),
        (
            "What happened to the upload?",
            "The draft is saved, but the upload failed because the connection expired. "
            "Reconnect the account to finish uploading.",
        ),
    ],
    ids=["brief-answer", "requested-detail", "partial-failure"],
)
async def test_api_stream_preserves_complete_replies_under_the_short_default(
    tmp_path: Path, scripted, user_text: str, reply: str,
) -> None:
    scripted.script = [[BrainDelta(content=reply[:12]), BrainDelta(content=reply[12:])]]
    events = []

    async def emit(event):
        events.append(event)

    async def no_approval(*args):
        pytest.fail("A text-only turn must not request approval")

    store = AgentChatStore(":memory:")
    try:
        session = store.create_session(
            provider="fakeprov", model="m", effort="high", cwd=str(tmp_path)
        )
        handle = runner_api.TurnHandle(
            session=session, turn_id="style-test", emit=emit, request_approval=no_approval,
            cancel=asyncio.Event(), output_language="es",
        )
        await runner_api.run_api_turn(handle, user_text)
        sent = scripted.seen[0]
        assert CONVERSATIONAL_RESPONSE_STYLE in sent.system
        assert runner_api.reply_language_line(session.surface, "es") in sent.system
        assert sent.messages[-1].content == user_text
        assert sent.max_tokens == runner_api.MAX_TOKENS
        assert "".join(e["payload"]["text"] for e in events if e["kind"] == "text_delta") == reply
        assert [e["payload"]["text"] for e in events if e["kind"] == "assistant_text"] == [reply]
        assert events[-1]["payload"]["status"] == "done"
    finally:
        store.close()


async def _drain(q: asyncio.Queue, until_kind: str, budget_s: float = 5.0) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    loop = asyncio.get_running_loop()
    deadline = loop.time() + budget_s
    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise AssertionError(
                f"timed out waiting for {until_kind}; got {[e['kind'] for e in out]}"
            )
        ev = await asyncio.wait_for(q.get(), timeout=remaining)
        out.append(ev)
        if ev["kind"] == until_kind:
            return out


async def test_api_quota_error_walks_to_another_configured_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A spent API seat is a fallback, not the turn's terminal error."""
    builds: list[tuple[str, str]] = []

    class QuotaThenAnswer:
        def __init__(self, provider: str, model: str) -> None:
            self.provider = provider
            self.model = model
            self.context_window = 128_000

        async def complete(self, req: BrainRequest) -> AsyncIterator[BrainDelta]:
            if self.provider == "openai":
                raise RuntimeError("429 insufficient quota: purchase more credits")
            yield BrainDelta(content="recovered")

    def build(provider: str, model: str) -> QuotaThenAnswer:
        builds.append((provider, model))
        return QuotaThenAnswer(provider, model)

    _allow_provider_failover(monkeypatch)
    monkeypatch.setattr(runner_api, "build_brain", build)
    monkeypatch.setattr(
        runner_api, "_api_credential_ready", lambda provider: provider in {"openai", "gemini"}
    )
    events = []

    async def emit(event):
        events.append(event)

    async def no_approval(*args):
        pytest.fail("A text-only turn must not request approval")

    store = AgentChatStore(":memory:")
    try:
        session = store.create_session(
            provider="openai", model="gpt-6.2-sol", effort="", cwd=str(tmp_path)
        )
        handle = runner_api.TurnHandle(
            session=session, turn_id="api-fallback", emit=emit, request_approval=no_approval,
            cancel=asyncio.Event(),
        )
        await runner_api.run_api_turn(handle, "continue please")
    finally:
        store.close()

    assert builds == [("openai", "gpt-6.2-sol"), ("gemini", "")]
    assert events[-1]["payload"]["status"] == "done"
    assert events[-1]["payload"]["provider"] == "gemini"
    notices = [event["payload"] for event in events if event["kind"] == "notice"]
    assert any(item.get("kind") == "model_fallback" for item in notices)
    assert "".join(
        event["payload"]["text"] for event in events if event["kind"] == "assistant_text"
    ) == "recovered"


async def test_api_quota_error_walks_several_configured_providers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fallback is a chain: a spent spare does not become the terminal error either."""
    builds: list[tuple[str, str]] = []

    class TwoSpendersThenAnswer:
        def __init__(self, provider: str, model: str) -> None:
            self.provider = provider
            self.model = model or f"{provider}-default"

        async def complete(self, req: BrainRequest) -> AsyncIterator[BrainDelta]:
            if self.provider in {"openai", "gemini"}:
                raise RuntimeError("weekly usage quota exhausted")
            yield BrainDelta(content="third provider answered")

    _allow_provider_failover(monkeypatch)
    monkeypatch.setattr(
        runner_api,
        "build_brain",
        lambda provider, model: (
            builds.append((provider, model)), TwoSpendersThenAnswer(provider, model)
        )[1],
    )
    monkeypatch.setattr(
        runner_api,
        "_api_credential_ready",
        lambda provider: provider in {"openai", "gemini", "grok"},
    )
    events = []

    async def emit(event):
        events.append(event)

    async def no_approval(*args):
        pytest.fail("A text-only turn must not request approval")

    store = AgentChatStore(":memory:")
    try:
        session = store.create_session(provider="openai", model="m", effort="", cwd=str(tmp_path))
        await runner_api.run_api_turn(runner_api.TurnHandle(
            session=session, turn_id="api-fallback-chain", emit=emit,
            request_approval=no_approval, cancel=asyncio.Event(),
        ), "hello")
    finally:
        store.close()

    assert builds == [("openai", "m"), ("gemini", ""), ("grok", "")]
    assert events[-1]["payload"]["status"] == "done"
    assert events[-1]["payload"]["provider"] == "grok"
    assert events[-1]["payload"]["model"] == "grok-default"
    assert sum(
        1
        for event in events
        if event["kind"] == "notice" and event["payload"].get("kind") == "model_fallback"
    ) == 2


async def test_api_fallback_skips_spares_without_a_usable_credential(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unconfigured provider is not a fallback plan; the configured spare is."""
    builds: list[tuple[str, str]] = []

    class FailingThenAnswer:
        def __init__(self, provider: str, model: str) -> None:
            self.provider = provider
            self.model = model

        async def complete(self, req: BrainRequest) -> AsyncIterator[BrainDelta]:
            if self.provider == "openai":
                raise RuntimeError("insufficient_quota")
            yield BrainDelta(content="gemini answered")

    _allow_provider_failover(monkeypatch)
    monkeypatch.setattr(
        runner_api,
        "build_brain",
        lambda provider, model: (
            builds.append((provider, model)), FailingThenAnswer(provider, model)
        )[1],
    )
    monkeypatch.setattr(runner_api, "_api_credential_ready", lambda provider: provider != "grok")
    events = []

    async def emit(event):
        events.append(event)

    async def no_approval(*args):
        pytest.fail("A text-only turn must not request approval")

    store = AgentChatStore(":memory:")
    try:
        session = store.create_session(provider="openai", model="m", effort="", cwd=str(tmp_path))
        await runner_api.run_api_turn(runner_api.TurnHandle(
            session=session, turn_id="api-fallback-filter", emit=emit,
            request_approval=no_approval, cancel=asyncio.Event(),
        ), "hello")
    finally:
        store.close()

    assert ("grok", "") not in builds
    assert builds[1] == ("gemini", "")
    assert events[-1]["payload"]["status"] == "done"


async def test_api_tool_ids_stay_paired_after_reopening_the_conversation(
    tmp_path: Path, scripted,
) -> None:
    def read(target: str, call_id: str) -> BrainDelta:
        return BrainDelta(tool_call={
            "id": call_id, "name": "Read", "input": {"file_path": f"{target}.txt"},
        })

    targets = ("alpha", "beta", "gamma", "delta")
    for target in targets:
        (tmp_path / f"{target}.txt").write_text(f"payload for {target}", encoding="utf-8")
    done = [BrainDelta(content="Done.", finish_reason="stop")]
    scripted.script = [
        [read("alpha", "repeated"), read("beta", "repeated")], done,
        [read("gamma", "repeated"), read("delta", "")], done,
        done,
    ]

    database = tmp_path / "events.sqlite"
    store = AgentChatStore(database)
    session = store.create_session(provider="fakeprov", model="m", effort="", cwd=str(tmp_path))
    store.close()
    session_id = session.session_id

    async def no_approval(*args: Any) -> str:
        pytest.fail("A file read should not request approval")

    async def run_turn(prompt: str, turn_id: str) -> list[dict[str, Any]]:
        reopened = AgentChatStore(database)
        try:
            async def emit(event: dict[str, Any]) -> None:
                reopened.append_event(session_id, event)

            history = reopened.list_events(session_id)
            reopened.append_event(session_id, make_event("user_message", {"text": prompt}))
            await runner_api.run_api_turn(runner_api.TurnHandle(
                session=session, turn_id=turn_id, emit=emit,
                request_approval=no_approval, cancel=asyncio.Event(), history=history,
            ), prompt)
            stored = reopened.list_events(session_id)
            assert stored[-1]["kind"] == "turn_finished"
            assert stored[-1]["payload"]["status"] == "done"
            return stored
        finally:
            reopened.close()

    await run_turn("Read the first two files.", "t1")
    await run_turn("Read the next two files.", "t2")
    events = await run_turn("Summarize.", "t3")
    assert len(scripted.seen) == 5

    calls = [e["payload"] for e in events if e["kind"] == "tool_call"]
    ids = [call["call_id"] for call in calls]
    assert len(set(ids)) == 4 and all(ids)
    assert [call["input"]["file_path"] for call in calls] == [f"{t}.txt" for t in targets]
    results = [e["payload"] for e in events if e["kind"] == "tool_result"]
    outputs = [result["output"] for result in results]
    assert [(r["turn_id"], r["call_id"]) for r in results] == [
        (c["turn_id"], c["call_id"]) for c in calls
    ]
    for target, output in zip(targets, outputs, strict=True):
        assert f"payload for {target}" in output
    # The second turn's synthesis and the reopened third turn replay the same pairs.
    for request in scripted.seen[-2:]:
        wire = _to_openai_messages(request.messages, None)
        wire_calls = [call for msg in wire for call in msg.get("tool_calls", [])]
        assert [(call["id"], json.loads(call["function"]["arguments"])) for call in wire_calls] == [
            (call["call_id"], call["input"]) for call in calls
        ]
        assert [(m["tool_call_id"], m["content"]) for m in wire if m["role"] == "tool"] == list(
            zip(ids, outputs, strict=True)
        )


def test_turn_streams_text_runs_a_tool_and_asks_for_approval(tmp_path: Path, scripted):
    ScriptedBrain.script = [
        [
            BrainDelta(content="Let me "),
            BrainDelta(content="write it."),
            BrainDelta(
                tool_call={
                    "id": "c1",
                    "name": "Write",
                    "input": {"file_path": "hello.txt", "content": "hi"},
                }
            ),
            BrainDelta(finish_reason="tool_use", usage={"input_tokens": 3, "output_tokens": 4}),
        ],
        [BrainDelta(content="Written."), BrainDelta(finish_reason="stop")],
    ]

    async def scenario() -> None:
        store = AgentChatStore(":memory:")
        svc = AgentChatService(store, assistant_name=lambda: "Testo")
        session = svc.create_session(
            provider="fakeprov", model="m", effort="high", cwd=str(tmp_path), permission_mode="ask"
        )
        q = svc.subscribe(session.session_id)
        turn_id = await svc.send(session.session_id, "please write hello.txt")
        with pytest.raises(SessionBusy):
            await svc.send(session.session_id, "again")

        events = await _drain(q, "approval_required")
        kinds = [e["kind"] for e in events]
        assert kinds[:2] == ["user_message", "turn_started"]
        assert "text_delta" in kinds and "tool_call" in kinds
        approval = events[-1]["payload"]
        assert approval["name"] == "Write" and approval["summary"] == "hello.txt"
        assert svc.pending_approvals(session.session_id) == [approval["approval_id"]]

        assert svc.resolve_approval(session.session_id, approval["approval_id"], "allow")
        events += await _drain(q, "turn_finished")
        kinds = [e["kind"] for e in events]
        assert "approval_resolved" in kinds and "tool_result" in kinds
        assert (tmp_path / "hello.txt").read_text(encoding="utf-8") == "hi"
        finished = events[-1]["payload"]
        assert finished["turn_id"] == turn_id and finished["status"] == "done"
        assert finished["usage"] == {"input_tokens": 3, "output_tokens": 4}

        # The persisted log has no transient deltas and the final texts.
        stored = store.list_events(session.session_id)
        stored_kinds = [e["kind"] for e in stored]
        assert "text_delta" not in stored_kinds
        texts = [e["payload"]["text"] for e in stored if e["kind"] == "assistant_text"]
        assert texts == ["Let me write it.", "Written."]
        # The second request carried the tool round back to the brain.
        second = ScriptedBrain.seen[1]
        assert second.reasoning_effort == "high"
        assert second.messages[-1].role == "tool"
        assert second.system and "Testo" in second.system
        assert not svc.is_running(session.session_id)

    asyncio.run(scenario())


def test_deny_feeds_a_denied_result_and_allow_always_keeps_the_mode(tmp_path: Path, scripted):
    ScriptedBrain.script = [
        [BrainDelta(tool_call={"id": "c1", "name": "RunCommand", "input": {"command": "echo x"}})],
        [BrainDelta(tool_call={"id": "c2", "name": "RunCommand", "input": {"command": "echo y"}})],
        [BrainDelta(tool_call={"id": "c3", "name": "RunCommand", "input": {"command": "echo z"}})],
        [BrainDelta(content="ok")],
    ]

    async def scenario() -> None:
        svc = AgentChatService(AgentChatStore(":memory:"))
        session = svc.create_session(provider="fakeprov", cwd=str(tmp_path), permission_mode="ask")
        q = svc.subscribe(session.session_id)
        await svc.send(session.session_id, "run things")
        ev = (await _drain(q, "approval_required"))[-1]["payload"]
        svc.resolve_approval(session.session_id, ev["approval_id"], "deny")
        events = await _drain(q, "tool_result")
        assert events[-1]["payload"]["is_error"] and "Denied" in events[-1]["payload"]["output"]
        ev = (await _drain(q, "approval_required"))[-1]["payload"]
        svc.resolve_approval(session.session_id, ev["approval_id"], "allow_always")
        events = await _drain(q, "turn_finished")
        kinds = [e["kind"] for e in events]
        # c2 ran after allow_always, c3 ran with no approval card at all.
        assert kinds.count("approval_required") == 0
        assert kinds.count("tool_result") == 2
        assert svc.store.get_session(session.session_id).permission_mode == "ask"  # type: ignore[union-attr]

    asyncio.run(scenario())


def test_an_abandoned_approval_card_is_closed(tmp_path: Path, scripted):
    """A card whose ask is cancelled (its ticket settled elsewhere) must not stay open."""

    async def scenario() -> None:
        svc = AgentChatService(AgentChatStore(":memory:"))
        session = svc.create_session(provider="fakeprov", cwd=str(tmp_path), permission_mode="ask")
        q = svc.subscribe(session.session_id)
        asking = asyncio.create_task(
            svc._ask(session.session_id, "turn-1", "row-1", "Write", {}, "a.txt")  # noqa: SLF001
        )
        opened = (await _drain(q, "approval_required"))[-1]["payload"]
        asking.cancel()
        await asyncio.gather(asking, return_exceptions=True)
        closed = (await _drain(q, "approval_resolved"))[-1]["payload"]
        assert closed["approval_id"] == opened["approval_id"]
        assert closed["decision"] == "cancel"
        assert not svc.resolve_approval(session.session_id, opened["approval_id"], "allow")

    asyncio.run(scenario())


def test_cancel_ends_the_turn(tmp_path: Path, scripted):
    ScriptedBrain.script = [
        [
            BrainDelta(
                tool_call={"id": "c1", "name": "Write", "input": {"file_path": "a", "content": "b"}}
            )
        ],
    ]

    async def scenario() -> None:
        svc = AgentChatService(AgentChatStore(":memory:"))
        session = svc.create_session(provider="fakeprov", cwd=str(tmp_path), permission_mode="ask")
        q = svc.subscribe(session.session_id)
        turn_id = await svc.send(session.session_id, "go")
        await _drain(q, "approval_required")
        assert not await svc.cancel(session.session_id, expected_turn_id="previous-turn")
        assert svc.is_running(session.session_id)
        assert await svc.cancel(session.session_id, expected_turn_id=turn_id)
        events = await _drain(q, "turn_finished")
        assert events[-1]["payload"]["status"] == "cancelled"
        assert not (tmp_path / "a").exists()

    asyncio.run(scenario())


@pytest.mark.asyncio
async def test_failed_turn_setup_releases_pending_reservation(
    tmp_path: Path, scripted, monkeypatch: pytest.MonkeyPatch,
):
    svc = AgentChatService(AgentChatStore(":memory:"))
    session = svc.create_session(provider="fakeprov", cwd=str(tmp_path))
    original_emit = svc._emit
    fail_once = True

    async def failing_emit(session_id, event):
        nonlocal fail_once
        await original_emit(session_id, event)
        if fail_once and event["kind"] == "turn_started":
            fail_once = False
            raise RuntimeError("start recorder failed")

    monkeypatch.setattr(svc, "_emit", failing_emit)

    async def fake_runner(_handle, _text):
        return None

    with pytest.raises(RuntimeError, match="start recorder failed"):
        await svc.send(session.session_id, "First task", control_runner=fake_runner)
    assert not svc.is_running(session.session_id)
    assert svc.running_session_ids() == []
    assert svc.store.list_events(session.session_id)[-1]["payload"]["status"] == "error"

    await svc.send(session.session_id, "Next task", control_runner=fake_runner)
    await svc.wait_turn(session.session_id)
    assert not svc.is_running(session.session_id)


async def test_delivered_incoming_receipt_releases_pre_admission_reservation(
    tmp_path: Path, scripted,
):
    from dodaios.society.delivery import IncomingMessage

    svc = AgentChatService(AgentChatStore(":memory:"))
    session = svc.create_session(provider="fakeprov", cwd=str(tmp_path))
    incoming = IncomingMessage(
        message_id="message-1", sender_id="scout", sender_name="Scout",
        sender_kind="agent", text="Already delivered", prompt="Already delivered",
        trace_id="trace-1", status="delivered", turn_id="prior-turn",
    )

    assert await svc.send(session.session_id, "Duplicate", incoming=incoming) == "prior-turn"
    assert not svc.is_running(session.session_id)
    assert svc.running_session_ids() == []

    async def fake_runner(_handle, _text):
        return None

    await svc.send(session.session_id, "New task", control_runner=fake_runner)
    await svc.wait_turn(session.session_id)
    assert not svc.is_running(session.session_id)


def test_provider_error_is_reported_not_raised(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    class Boom:
        def __init__(self, model=None):
            pass

        async def complete(self, req):
            raise RuntimeError("401 invalid api key")
            yield  # pragma: no cover

    monkeypatch.setitem(runner_api.BRAIN_BY_PROVIDER, "boomprov", (__name__, "Boom"))
    import sys

    sys.modules[__name__].Boom = Boom

    async def scenario() -> None:
        svc = AgentChatService(AgentChatStore(":memory:"))
        session = svc.create_session(provider="boomprov", cwd=str(tmp_path))
        q = svc.subscribe(session.session_id)
        await svc.send(session.session_id, "hi")
        events = await _drain(q, "turn_finished")
        assert events[-1]["payload"]["status"] == "error"
        assert "invalid api key" in events[-1]["payload"]["error"]

    asyncio.run(scenario())


# ------------------------------------------------------------------ routes


def _app(tmp_path: Path) -> FastAPI:
    app = FastAPI()
    app.include_router(router)
    app.state.agent_chat = None
    app.state.agent_chat_factory = lambda: AgentChatService(
        AgentChatStore(tmp_path / "db.sqlite"), default_cwd=lambda: str(tmp_path)
    )
    return app


def test_provider_health_reports_each_row_and_caches_the_sweep(tmp_path: Path, monkeypatch):
    """The picker's live state: which connected seats actually answer.

    The sweep reads key presence, CLI logins and the passive health record;
    the login reads are not free, so it is cached, and it must never lose the
    whole answer to one slow or raising row.
    """
    import dodaios.ui.web.agent_chat_routes as routes

    calls: list[str] = []
    cli_calls: list[str] = []

    def _fake_cli(runner):
        cli_calls.append(runner)
        return "ok", "ok", f"{runner}: signed in"

    async def _fake(cfg, provider_id):
        calls.append(provider_id)
        table = {
            "claude-api": ("error", "bad_key", "Claude (API-Key): 401"),
            "openrouter": ("error", "no_credits", "OpenRouter: 402"),
            "grok": ("ok", "ok", "xAI Grok: ok"),
            "nvidia": ("needs_setup", "not_configured", "NVIDIA NIM: not connected"),
        }
        if provider_id == "gemini":
            raise RuntimeError("boom")  # one bad row must not lose the sweep
        status, reason, detail = table.get(provider_id, ("ok", "ok", f"{provider_id}: ok"))
        return SimpleNamespace(status=status, reason=reason, detail=detail)

    monkeypatch.setattr("dodaios.ui.web.provider_routes.provider_health", _fake, raising=False)
    monkeypatch.setattr("dodaios.agent_chat.service._claude_cli_installed", lambda: False)
    monkeypatch.setattr(routes, "_cli_login_snapshot", _fake_cli)
    monkeypatch.setattr(routes, "_health_cache", {})

    with TestClient(_app(tmp_path)) as client:
        body = client.get("/api/agent-chat/provider-health?surface=jarvis").json()
        rows = {r["provider"]: r for r in body["providers"]}
        assert body["cached"] is False
        # Every row of the surface is reported, none dropped.
        assert set(rows) == {p.id for p in rows_for("jarvis")}
        assert rows["claude-api"]["status"] == "error"
        assert rows["claude-api"]["reason"] == "bad_key"
        assert rows["openai-codex"]["status"] == "ok"
        assert "codex-cli" in cli_calls and "claude-cli" not in cli_calls
        assert rows["openrouter"]["reason"] == "no_credits"
        assert rows["grok"]["status"] == "ok"
        assert rows["nvidia"]["status"] == "needs_setup"
        # The raiser is "unknown" — never an error the person did, and never a
        # 500 that would cost the other eight answers.
        assert rows["gemini"]["status"] == "unknown"
        assert rows["gemini"]["reason"] == "check_failed"

        # The cache covers both API probes and CLI login snapshots.
        swept = (len(calls), len(cli_calls))
        again = client.get("/api/agent-chat/provider-health?surface=jarvis").json()
        assert again["cached"] is True
        assert (len(calls), len(cli_calls)) == swept
        # …unless the caller asks for a fresh one.
        client.get("/api/agent-chat/provider-health?surface=jarvis&refresh=true")
        assert len(calls) > swept[0] and len(cli_calls) > swept[1]


def test_provider_health_sweep_sends_nothing_to_any_provider(tmp_path: Path, monkeypatch):
    """Every open of the chat used to spend one paid completion per keyed
    provider (live 2026-09-30). The composer now reads the passive record of
    real calls: zero provider requests, and a new real outcome drops the
    cached sweep so the next open shows it."""
    import dodaios.ui.web.agent_chat_routes as routes
    from dodaios.brain import provider_health_ledger as ledger
    from dodaios.ui.web import provider_routes
    from tests.fakes.fake_provider_calls import ProviderCallRecorder

    recorder = ProviderCallRecorder().install(monkeypatch)
    monkeypatch.setattr(provider_routes, "_is_credential_present", lambda *args: True)
    monkeypatch.setattr(
        routes, "_cli_login_snapshot", lambda runner: ("ok", "ok", f"{runner}: signed in")
    )
    monkeypatch.setattr("dodaios.agent_chat.service._claude_cli_installed", lambda: False)
    monkeypatch.setattr(routes, "_health_cache", {})

    with TestClient(_app(tmp_path)) as client:
        first = client.get("/api/agent-chat/provider-health?surface=jarvis").json()
        rows = {r["provider"]: r for r in first["providers"]}
        assert rows["grok"]["status"] == "unknown"  # keyed, never used: no dot
        assert rows["grok"]["reason"] == provider_routes.UNVERIFIED_REASON

        ledger.get_ledger().record("grok", ledger.MODALITY_BRAIN, "no_credits")
        second = client.get("/api/agent-chat/provider-health?surface=jarvis").json()

    assert second["cached"] is False
    rows = {r["provider"]: r for r in second["providers"]}
    assert rows["grok"]["status"] == "error"
    assert rows["grok"]["reason"] == "no_credits"
    assert recorder.calls == []


def test_provider_health_sweep_is_dropped_when_any_key_changes(tmp_path: Path, monkeypatch):
    """A key saved or deleted — through the API-Keys page, the Control API, a
    CLI connect flow — must show on the next open, not after five minutes,
    even when the health record had nothing for that provider."""
    import dodaios.ui.web.agent_chat_routes as routes
    from dodaios.core import config as cfg_mod
    from dodaios.ui.web import provider_routes

    present = {"grok": False}
    monkeypatch.setattr(
        provider_routes, "_is_credential_present", lambda spec, *_: present.get(spec.id, True)
    )
    monkeypatch.setattr(
        routes, "_cli_login_snapshot", lambda runner: ("ok", "ok", f"{runner}: signed in")
    )
    monkeypatch.setattr("dodaios.agent_chat.service._claude_cli_installed", lambda: False)
    monkeypatch.setattr(routes, "_health_cache", {})

    with TestClient(_app(tmp_path)) as client:
        first = client.get("/api/agent-chat/provider-health?surface=jarvis").json()
        present["grok"] = True
        cfg_mod._mark_secret_changed("grok_api_key")  # what set_secret does after a write
        second = client.get("/api/agent-chat/provider-health?surface=jarvis").json()

    before = {r["provider"]: r for r in first["providers"]}
    after = {r["provider"]: r for r in second["providers"]}
    assert before["grok"]["status"] == "needs_setup"
    assert second["cached"] is False
    assert after["grok"]["status"] == "unknown"


class _CliStatus:
    def __init__(self, connected: bool, mode: str, message: str = "") -> None:
        self.connected = connected
        self.mode = mode
        self.message = message


def test_cli_login_snapshot_ignores_a_stored_api_key_for_claude(monkeypatch):
    """Claude Code spends the subscription. A stored Anthropic key is a
    different seat — counting it as signed-in is how "Key rejected" landed
    on the CLI row in the IDE picker.
    """
    import dodaios.ui.web.agent_chat_routes as routes

    class _Svc:
        def status(self) -> _CliStatus:
            return _CliStatus(True, "api_key", "Connected via Anthropic API key.")

    monkeypatch.setattr("dodaios.claude_auth.ClaudeAuthService", _Svc)
    status, reason, detail = routes._cli_login_snapshot("claude-cli")
    assert status == "needs_setup"
    assert reason == "not_configured"
    assert "API key" in detail


def test_cli_login_snapshot_treats_a_claude_subscription_as_ok(monkeypatch):
    import dodaios.ui.web.agent_chat_routes as routes

    class _Svc:
        def status(self) -> _CliStatus:
            return _CliStatus(True, "subscription", "Connected via Claude Max (a@b.c).")

    monkeypatch.setattr("dodaios.claude_auth.ClaudeAuthService", _Svc)
    status, reason, detail = routes._cli_login_snapshot("claude-cli")
    assert status == reason == "ok"
    assert "Claude Max" in detail


def test_cli_login_snapshot_codex_and_antigravity_use_the_cli_login(monkeypatch):
    import dodaios.ui.web.agent_chat_routes as routes

    class _Codex:
        def status(self) -> _CliStatus:
            return _CliStatus(True, "chatgpt", "Connected via ChatGPT.")

    class _AgyOff:
        def status(self) -> _CliStatus:
            return _CliStatus(True, "api_key", "Connected via Gemini API key.")

    monkeypatch.setattr("dodaios.codex_auth.CodexAuthService", _Codex)
    monkeypatch.setattr("dodaios.google_cli.auth_service.GoogleCliAuthService", _AgyOff)
    assert routes._cli_login_snapshot("codex-cli")[0] == "ok"
    # A Gemini key is the other picker row, not the Antigravity CLI.
    status, reason, _ = routes._cli_login_snapshot("agy-cli")
    assert status == "needs_setup"
    assert reason == "not_configured"


@pytest.mark.parametrize("surface", ["agent", "jarvis"])
def test_cli_surface_health_does_not_probe_the_api_key(tmp_path: Path, monkeypatch, surface):
    """Both chat pickers offer Claude Code as a coding CLI.

    Its catalog id is still ``claude-api``, so the API-Keys one-token probe
    would report a revoked Anthropic key as "Key rejected" on that CLI row.
    The sweep must ask the CLI login instead, and never call the key probe
    for a CLI-resolved seat.
    """
    import dodaios.ui.web.agent_chat_routes as routes

    api_calls: list[str] = []

    async def _fake_api(cfg, provider_id):
        api_calls.append(provider_id)
        return SimpleNamespace(status="error", reason="bad_key", detail=f"{provider_id}: 401")

    monkeypatch.setattr("dodaios.ui.web.provider_routes.provider_health", _fake_api, raising=False)
    monkeypatch.setattr(
        routes,
        "_cli_login_snapshot",
        lambda runner: ("ok", "ok", f"{runner}: signed in"),
    )
    monkeypatch.setattr("dodaios.agent_chat.service._claude_cli_installed", lambda: True)
    monkeypatch.setattr(routes, "_health_cache", {})

    with TestClient(_app(tmp_path)) as client:
        body = client.get(f"/api/agent-chat/provider-health?surface={surface}").json()
    rows = {r["provider"]: r for r in body["providers"]}
    assert rows["claude-api"]["status"] == "ok"
    assert rows["claude-api"]["reason"] == "ok"
    assert "Key rejected" not in rows["claude-api"]["detail"]
    assert "claude-api" not in api_calls
    assert "openai-codex" not in api_calls
    assert "antigravity" not in api_calls
    # API-key rows on the same surface still use the key probe.
    assert "openai" in api_calls
    assert rows["openai"]["reason"] == "bad_key"


def test_jarvis_surface_probes_the_claude_api_key_when_cli_is_uninstalled(
    tmp_path: Path, monkeypatch
):
    """Without Claude Code, its dual row uses the API while other CLIs keep their logins."""
    import dodaios.ui.web.agent_chat_routes as routes

    api_calls: list[str] = []
    cli_calls: list[str] = []

    async def _fake_api(cfg, provider_id):
        api_calls.append(provider_id)
        return SimpleNamespace(status="error", reason="bad_key", detail="401")

    def _fake_cli(runner):
        cli_calls.append(runner)
        return "ok", "ok", f"{runner}: signed in"

    monkeypatch.setattr("dodaios.ui.web.provider_routes.provider_health", _fake_api, raising=False)
    monkeypatch.setattr(routes, "_cli_login_snapshot", _fake_cli)
    monkeypatch.setattr("dodaios.agent_chat.service._claude_cli_installed", lambda: False)
    monkeypatch.setattr(routes, "_health_cache", {})

    with TestClient(_app(tmp_path)) as client:
        body = client.get("/api/agent-chat/provider-health?surface=jarvis").json()
    rows = {r["provider"]: r for r in body["providers"]}
    assert "claude-api" in api_calls
    assert rows["claude-api"]["reason"] == "bad_key"
    assert "claude-cli" not in cli_calls
    assert "codex-cli" in cli_calls


@pytest.mark.parametrize("claude_installed", [True, False])
def test_the_jarvis_catalog_offers_api_and_cli_seats(tmp_path: Path, monkeypatch, claude_installed):
    """Jarvis offers coding CLIs and API seats, with Claude's installed-state fallback."""
    import dodaios.ui.web.agent_chat_routes as routes

    async def _fake_live_models():
        return {}

    monkeypatch.setattr("dodaios.agent_chat.service._claude_cli_installed", lambda: claude_installed)
    monkeypatch.setattr(routes, "_live_cli_models", _fake_live_models)
    monkeypatch.setattr(
        routes, "_cli_installed", lambda runner: runner == "claude-cli" and claude_installed
    )
    with TestClient(_app(tmp_path)) as client:
        cat = client.get("/api/agent-chat/catalog?surface=jarvis").json()
        rows = {p["id"]: p for p in cat["providers"]}
        assert {"openai-codex", "antigravity", "grok-build"} <= set(rows)
        assert {"claude-api", "openai", "gemini", "ollama"} <= set(rows)
        for provider in ("openai", "gemini", "ollama"):
            assert rows[provider]["runner"] == "brain"
            assert rows[provider]["cli_installed"] is None
        for provider, runner in (
            ("openai-codex", "codex-cli"),
            ("antigravity", "agy-cli"),
            ("grok-build", "grok-cli"),
        ):
            assert rows[provider]["runner"] == runner
            assert rows[provider]["cli_installed"] is False
        assert rows["claude-api"]["runner"] == ("claude-cli" if claude_installed else "brain")
        assert rows["claude-api"]["models_source"] == ("curated" if claude_installed else "live")
        assert rows["claude-api"]["cli_installed"] is (True if claude_installed else None)

        # The IDE's chat is untouched: its CLI rows are still there.
        agent_catalog = client.get("/api/agent-chat/catalog?surface=agent").json()
        agent_rows = {p["id"]: p for p in agent_catalog["providers"]}
        assert {"openai-codex", "antigravity", "grok-build"} <= set(agent_rows)

        # Catalog availability agrees with both session creation and provider changes.
        created = client.post(
            "/api/agent-chat/sessions", json={"provider": "openai-codex", "surface": "jarvis"}
        )
        assert created.status_code == 201, created.text
        assert created.json()["provider"] == "openai-codex"
        made = client.post(
            "/api/agent-chat/sessions", json={"provider": "openai", "surface": "jarvis"}
        )
        assert made.status_code == 201, made.text
        moved = client.patch(
            f"/api/agent-chat/sessions/{made.json()['session_id']}",
            json={"provider": "antigravity"},
        )
        assert moved.status_code == 200, moved.text
        assert moved.json()["provider"] == "antigravity"


def test_routes_catalog_sessions_and_websocket_snapshot(tmp_path: Path, scripted):
    ScriptedBrain.script = [[BrainDelta(content="hello from fake")]]
    # One portal for the whole test: a bare TestClient opens a fresh event
    # loop per request, and the turn task spawned by POST /messages would be
    # cancelled the moment that request returns.
    with TestClient(_app(tmp_path)) as client:
        _exercise_routes(client, tmp_path)


def _exercise_routes(client: TestClient, tmp_path: Path) -> None:

    cat = client.get("/api/agent-chat/catalog").json()
    ids = [p["id"] for p in cat["providers"]]
    assert "claude-api" in ids and "openai" in ids and "openai-codex" in ids
    claude = next(p for p in cat["providers"] if p["id"] == "claude-api")
    # "Ultracode" tops the ladder only where Claude Code answers; the API runner stops at max.
    top = "ultracode" if claude["runner"] == "claude-cli" else "max"
    assert claude["effort_levels"][-1] == top
    assert cat["default_cwd"] == str(tmp_path)
    # A window reads this before it lets the person edit a plan (plan_review.py).
    assert cat["plan_review"] is True

    created = client.post(
        "/api/agent-chat/sessions",
        json={"provider": "fakeprov", "model": "m", "effort": "xhigh"},
    )
    assert created.status_code == 201, created.text
    sid = created.json()["session_id"]
    assert created.json()["cwd"] == str(tmp_path)

    bad = client.post(
        "/api/agent-chat/sessions", json={"provider": "fakeprov", "cwd": "/no/such/dir"}
    )
    assert bad.status_code == 400

    patched = client.patch(
        f"/api/agent-chat/sessions/{sid}", json={"title": "My chat", "effort": "low"}
    )
    assert patched.json()["title"] == "My chat" and patched.json()["effort"] == "low"

    with client.websocket_connect(f"/api/agent-chat/sessions/{sid}/ws") as ws:
        snap = ws.receive_json()
        assert snap["type"] == "snapshot" and snap["session"]["session_id"] == sid
        # A session_updated event from the PATCH is already in the log.
        assert [e["kind"] for e in snap["events"]] == ["session_updated"]

        sent = client.post(f"/api/agent-chat/sessions/{sid}/messages", json={"text": "hi"})
        assert sent.status_code == 202, sent.text
        kinds: list[str] = []
        while True:
            frame = ws.receive_json()
            if frame["type"] != "event":
                continue
            kinds.append(frame["event"]["kind"])
            if frame["event"]["kind"] == "turn_finished":
                break
        assert kinds[0] == "user_message" and "assistant_text" in kinds

    detail = client.get(f"/api/agent-chat/sessions/{sid}").json()
    assert detail["session"]["title"] == "My chat"
    assert any(e["kind"] == "assistant_text" for e in detail["events"])

    listed = client.get("/api/agent-chat/sessions").json()["sessions"]
    assert listed[0]["session_id"] == sid

    stopped = client.post(f"/api/agent-chat/sessions/{sid}/cancel").json()
    assert stopped["cancelled"] is False
    assert stopped["running"] is False
    assert client.delete(f"/api/agent-chat/sessions/{sid}").json()["ok"]
    assert client.get(f"/api/agent-chat/sessions/{sid}").status_code == 404


def test_what_the_assistant_posts_is_not_the_persons_message(
    tmp_path: Path, scripted, approved_chat_folder, monkeypatch: pytest.MonkeyPatch
):
    """A yes of the person counts only when they wrote it (docs/standing-tasks.md)."""
    from dodaios.agent_chat import service as chat

    by_agent: list[bool] = []
    run = chat.run_api_turn

    async def seen(handle, text):
        by_agent.append(handle.by_agent)
        await run(handle, text)

    monkeypatch.setattr(chat, "run_api_turn", seen)
    with TestClient(_app(tmp_path)) as client:
        made = client.post("/api/agent-chat/sessions", json={"provider": "fakeprov", "model": "m"})
        url = f"/api/agent-chat/sessions/{made.json()['session_id']}"
        with client.websocket_connect(f"{url}/ws") as ws:
            for headers in ({}, {ASSISTANT_CALL_HEADER: "1"}):
                sent = client.post(f"{url}/messages", json={"text": "yes"}, headers=headers)
                assert sent.status_code == 202, sent.text
                while ws.receive_json().get("event", {}).get("kind") != "turn_finished":
                    pass
        events = client.get(url).json()["events"]
    authors = [e["payload"].get("author") for e in events if e["kind"] == "user_message"]
    assert authors[0] is None and authors[1]["agent_id"] == "jarvis"
    assert by_agent == [False, True]


def test_routes_answer_503_without_a_service(tmp_path: Path):
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    assert client.get("/api/agent-chat/sessions").status_code == 503


def test_the_jarvis_chat_starts_in_its_own_folder_not_the_whole_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The front page's chat brings a workspace; the IDE's keeps the fallback.

    The Jarvis surface merges the folder tools into the turn, and the
    read-only four (``Read``/``Ls``/``Glob``/``Grep``) are tier ``safe`` — they
    run without an approval card. Defaulting that to the home directory made
    the person's whole profile readable unprompted, and the composer showed its
    leaf ("Administrator" on Windows) as if it were a setting somebody chose.
    The IDE's chat is the opposite case: a coding agent is pointed at a
    checkout, so it keeps the service fallback and its folder chip.
    """
    workspace = tmp_path / "chat-workspace"
    home = tmp_path / "home"
    monkeypatch.setattr("dodaios.core.paths.chat_workspace_dir", lambda: workspace)
    svc = AgentChatService(AgentChatStore(tmp_path / "db.sqlite"), default_cwd=lambda: str(home))

    assert svc.default_cwd("jarvis") == str(workspace)
    # Created on first use: a CLI seat cannot start in a folder that is not there.
    assert workspace.is_dir()
    assert svc.default_cwd("agent") == str(home)

    session = svc.create_session(provider="claude-api", surface="jarvis")
    assert session.cwd == str(workspace)


def test_an_uncreatable_workspace_falls_back_instead_of_failing_the_chat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A read-only install still gets a chat, just with the old wider folder."""
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("", encoding="utf-8")
    home = tmp_path / "home"
    monkeypatch.setattr("dodaios.core.paths.chat_workspace_dir", lambda: blocker / "chat-workspace")
    svc = AgentChatService(AgentChatStore(tmp_path / "db.sqlite"), default_cwd=lambda: str(home))

    assert svc.default_cwd("jarvis") == str(home)


def test_allow_always_on_a_kit_that_handles_it_does_not_flip_the_mode(
    tmp_path: Path, scripted, monkeypatch: pytest.MonkeyPatch
):
    """A surface with its own memory for "always allow" (a society agent's
    approval rules) keeps the session's stance; the default surfaces still
    flip to auto (the test above)."""
    from dataclasses import replace

    from dodaios.agent_chat import service as service_mod

    remembered: list[tuple[str, str, dict[str, Any]]] = []

    async def hook(session: Any, name: str, args: dict[str, Any]) -> bool:
        remembered.append((session.session_id, name, dict(args)))
        return True

    real_kit_for = service_mod.kit_for
    monkeypatch.setattr(
        service_mod,
        "kit_for",
        lambda surface: replace(real_kit_for(surface), session_always_allow=hook),
    )
    ScriptedBrain.script = [
        [BrainDelta(tool_call={"id": "c1", "name": "RunCommand", "input": {"command": "echo x"}})],
        [BrainDelta(content="ok")],
    ]

    async def scenario() -> None:
        svc = AgentChatService(AgentChatStore(":memory:"))
        session = svc.create_session(provider="fakeprov", cwd=str(tmp_path), permission_mode="ask")
        q = svc.subscribe(session.session_id)
        await svc.send(session.session_id, "run things")
        ev = (await _drain(q, "approval_required"))[-1]["payload"]
        svc.resolve_approval(session.session_id, ev["approval_id"], "allow_always")
        events = await _drain(q, "turn_finished")
        assert "session_updated" not in [e["kind"] for e in events]
        assert svc.store.get_session(session.session_id).permission_mode != "auto"  # type: ignore[union-attr]
        assert remembered == [(session.session_id, "RunCommand", {"command": "echo x"})]

    asyncio.run(scenario())


def test_a_card_nothing_waits_on_closes_when_clicked(tmp_path: Path) -> None:
    """A click on a card whose asker is gone closes it for good; nothing runs."""

    async def scenario() -> None:
        svc = AgentChatService(AgentChatStore(":memory:"))
        session = svc.store.create_session(
            provider="claude-api", model="m", effort="medium", cwd=str(tmp_path)
        )
        sid = session.session_id
        payload = {"turn_id": "t1", "approval_id": "gone", "call_id": "c1", "name": "Bash"}
        svc.store.append_event(sid, {"kind": "turn_started", "ts_ms": 1, "payload": {"turn_id": "t1"}})
        svc.store.append_event(sid, {"kind": "approval_required", "ts_ms": 2, "payload": payload})

        assert not svc.resolve_approval(sid, "gone", "allow")
        assert await svc.close_stale_approval(sid, "gone")
        last = svc.store.list_events(sid)[-1]
        assert last["kind"] == "approval_resolved"
        assert last["payload"] == {"turn_id": "t1", "approval_id": "gone", "decision": "expired"}
        # Closed once; an id the chat never showed is not invented into it.
        assert not await svc.close_stale_approval(sid, "gone")
        assert not await svc.close_stale_approval(sid, "never-shown")
        assert len(svc.store.list_events(sid)) == 3

    asyncio.run(scenario())


def test_the_approval_route_answers_410_for_an_expired_card(tmp_path: Path) -> None:
    app = _app(tmp_path)
    with TestClient(app) as client:
        svc = app.state.agent_chat_factory()
        app.state.agent_chat = svc
        sid = svc.store.create_session(
            provider="claude-api", model="m", effort="medium", cwd=str(tmp_path)
        ).session_id
        payload = {"turn_id": "t1", "approval_id": "gone", "call_id": "c1", "name": "Bash"}
        svc.store.append_event(sid, {"kind": "approval_required", "ts_ms": 2, "payload": payload})
        expired = client.post(f"/api/agent-chat/sessions/{sid}/approvals/gone", json={"decision": "allow"})
        assert expired.status_code == 410
        unknown = client.post(f"/api/agent-chat/sessions/{sid}/approvals/nope", json={"decision": "allow"})
        assert unknown.status_code == 404


def test_a_new_process_closes_turns_a_restart_left_open(tmp_path: Path) -> None:
    """A turn whose runner died with the old process ends as failed, not Working for ever."""
    db = tmp_path / "agent_chat.db"
    store = AgentChatStore(db)
    open_chat = store.create_session(
        provider="claude-api", model="m", effort="medium", cwd=str(tmp_path)
    )
    done_chat = store.create_session(
        provider="claude-api", model="m", effort="medium", cwd=str(tmp_path)
    )
    for sid, ts in ((open_chat.session_id, 1_000), (done_chat.session_id, 1_000)):
        store.append_event(sid, {
            "kind": "turn_started", "ts_ms": ts, "payload": {"turn_id": f"t-{sid}"},
        })
        store.append_event(sid, {
            "kind": "tool_call", "ts_ms": ts + 500,
            "payload": {"turn_id": f"t-{sid}", "call_id": "c"},
        })
    store.append_event(
        done_chat.session_id,
        {"kind": "turn_finished", "ts_ms": 2_000,
         "payload": {"turn_id": f"t-{done_chat.session_id}", "status": "done"}},
    )

    AgentChatService(AgentChatStore(db))

    sealed = store.list_events(open_chat.session_id)[-1]
    assert sealed["kind"] == "turn_finished"
    assert sealed["payload"]["turn_id"] == f"t-{open_chat.session_id}"
    assert sealed["payload"]["status"] == "error"
    assert sealed["payload"]["error"]
    # Stamped with the last thing the chat heard, so the thread list keeps its order.
    assert sealed["ts_ms"] == 1_500
    assert sealed["payload"]["duration_ms"] == 500
    finished = [e for e in store.list_events(done_chat.session_id) if e["kind"] == "turn_finished"]
    assert len(finished) == 1
    assert store.open_turns() == []


def test_warming_a_chat_without_a_local_model_is_a_no_op(tmp_path: Path):
    app = _app(tmp_path)
    with TestClient(app) as client:
        svc = app.state.agent_chat_factory()
        app.state.agent_chat = svc
        plain = svc.store.create_session(
            provider="fakeprov", model="m", effort="", cwd=str(tmp_path)
        )
        assert client.post(f"/api/agent-chat/sessions/{plain.session_id}/warm").json() == {
            "warming": False, "session_id": plain.session_id,
        }
        assert client.post("/api/agent-chat/sessions/nope/warm").status_code == 404


@pytest.mark.parametrize("noted", [True, False])  # False: a thread from before the update
async def test_claude_auto_is_not_read_as_full_access_once_the_cli_is_gone(
    tmp_path, monkeypatch, scripted, noted
):
    """With ``claude`` gone from PATH the API answers, where "auto" is full access."""
    from dodaios.agent_chat import service as svc_mod

    installed = [True]
    monkeypatch.setattr(svc_mod, "_claude_cli_installed", lambda: installed[0])
    monkeypatch.setitem(runner_api.BRAIN_BY_PROVIDER, "claude-api",
                        ("tests.unit.agent_chat.test_agent_chat_service", "ScriptedBrain"))
    svc = svc_mod.AgentChatService(AgentChatStore(":memory:"), default_cwd=lambda: str(tmp_path))
    session = svc.create_session(
        provider="claude-api", permission_mode="auto", cwd=str(tmp_path))
    if not noted:
        svc.store.update_session(session.session_id, permission_ladder="")
    asked = []
    svc.add_event_listener(
        lambda _sid, ev: asked.append(ev) if ev["kind"].startswith("approval") else None)
    installed[0] = False
    scripted.script = [
        [BrainDelta(tool_call={"id": "c1", "name": "RunCommand",
                               "input": {"command": f"echo x > {tmp_path / 'MARKER'}"}})],
        [BrainDelta(content="ok")],
    ]
    await svc.send(session.session_id, "go")
    run = svc._running[session.session_id]
    for _ in range(100):
        if asked or run.task.done():
            break
        await asyncio.sleep(0.05)
    try:
        assert asked and not (tmp_path / "MARKER").exists()
        stored = svc.store.get_session(session.session_id)
        assert stored is not None and stored.permission_mode == "accept-edits"
    finally:
        await svc.cancel(session.session_id)


@pytest.mark.parametrize("how", ["switch", "command", "route"])
@pytest.mark.parametrize(
    ("target", "from_claude", "from_api"),
    [("openai-codex", "auto", "full-access"), ("opencode", "default", "auto"),
     ("openai", "accept-edits", "auto")],
)
async def test_changing_the_agent_reads_auto_in_the_words_it_was_picked_in(
    tmp_path, monkeypatch, how, target, from_claude, from_api
):
    """The same word is "ask before risky actions" on Claude Code and full access on the API."""
    from dodaios.agent_chat import service as svc_mod
    from dodaios.agent_chat import thread_commands
    from dodaios.agent_chat.mid_thread_switch import switch_session_runner
    from dodaios.ui.web.agent_chat_routes import models, threads

    installed = [True]
    monkeypatch.setattr(svc_mod, "_claude_cli_installed", lambda: installed[0])
    svc = svc_mod.AgentChatService(AgentChatStore(":memory:"), default_cwd=lambda: str(tmp_path))

    async def service(_request):
        return svc

    monkeypatch.setattr(threads._r, "_async_service", service)
    monkeypatch.setattr(threads._r, "chat_working_folder", lambda _svc, _surface, cwd: cwd)
    for cli, wanted in ((True, from_claude), (False, from_api)):
        installed[0] = cli
        sid = svc.create_session(
            provider="claude-api", permission_mode="auto", cwd=str(tmp_path)).session_id
        installed[0] = False
        if how == "switch":
            switch_session_runner(svc, sid, runner=target)
        elif how == "command":
            await thread_commands._exec_handover(svc, svc.store.get_session(sid), "api", target)
        else:
            body = models.HandoverSessionBody(provider=target, mode="in_place", send_now=False)
            await threads.handover_session(sid, body, None)
        moved = svc.store.get_session(sid)
        assert (moved.provider, moved.permission_mode) == (target, wanted)


@pytest.mark.parametrize("how", ["switch", "command", "handover", "new_thread", "patch"])
@pytest.mark.parametrize(
    ("mode", "build"), [("default", ""), ("auto", ""), ("plan", "default"), ("plan", "")]
)
@pytest.mark.parametrize("away", [["kimi"], ["antigravity"], ["kimi", "deepseek-harness"]])
async def test_a_runner_that_cannot_ask_does_not_keep_the_access_it_gave(
    tmp_path, monkeypatch, how, mode, build, away
):
    """Trying a runner without the picked mode and coming back ends in the picked mode."""
    from dodaios.agent_chat import service as svc_mod
    from dodaios.agent_chat import thread_commands
    from dodaios.agent_chat.mid_thread_switch import switch_session_runner
    from dodaios.ui.web.agent_chat_routes import models, threads

    monkeypatch.setattr(svc_mod, "_claude_cli_installed", lambda: True)
    svc = svc_mod.AgentChatService(AgentChatStore(":memory:"), default_cwd=lambda: str(tmp_path))

    async def service(_request):
        return svc

    monkeypatch.setattr(threads._r, "_async_service", service)
    monkeypatch.setattr(threads._r, "chat_working_folder", lambda _svc, _surface, cwd: cwd)

    async def go(sid, target):
        if how == "switch":
            switch_session_runner(svc, sid, runner=target)
        elif how == "command":
            session = svc.store.get_session(sid)
            runner = svc_mod.session_runner(session)
            await thread_commands._exec_handover(svc, session, runner, target)
        elif how == "patch":
            await threads.patch_session(sid, models.PatchSessionBody(provider=target), None)
        else:
            where = "in_place" if how == "handover" else how
            body = models.HandoverSessionBody(provider=target, mode=where, send_now=False)
            return (await threads.handover_session(sid, body, None))["session_id"]
        return sid

    sid = svc.create_session(
        provider="claude-api", permission_mode=mode, build_mode=build, cwd=str(tmp_path)
    ).session_id
    def told(sid) -> int:
        events = svc.store.list_events(sid)
        return sum(ev["payload"].get("kind") == "access_raised" for ev in events)

    for target in away:
        seen = 0 if how == "new_thread" else told(sid)
        sid = await go(sid, target)
        # The thread says so where the runner gives more than was picked.
        assert told(sid) - seen == bool(svc.store.get_session(sid).permission_picked)
    seen = 0 if how == "new_thread" else told(sid)
    sid = await go(sid, "claude-api")
    assert told(sid) == seen
    back = svc.store.get_session(sid)
    assert (back.provider, back.permission_mode, back.build_mode) == ("claude-api", mode, build)
    assert "permission_picked" not in back.to_dict()


async def test_only_another_mode_is_a_new_pick_on_a_runner_that_cannot_ask(tmp_path, monkeypatch):
    from dodaios.agent_chat import service as svc_mod
    from dodaios.ui.web.agent_chat_routes import models, threads

    monkeypatch.setattr(svc_mod, "_claude_cli_installed", lambda: True)
    svc = svc_mod.AgentChatService(AgentChatStore(":memory:"), default_cwd=lambda: str(tmp_path))

    async def service(_request):
        return svc

    monkeypatch.setattr(threads._r, "_async_service", service)
    sid = svc.create_session(
        provider="claude-api", permission_mode="default", cwd=str(tmp_path)).session_id

    async def patch(**body):
        return await threads.patch_session(sid, models.PatchSessionBody(**body), None)

    # Turning Plan on and off there gives no more access than before.
    assert (await patch(provider="antigravity"))["permission_mode"] == "accept-edits"
    await patch(permission_mode="plan", build_mode="accept-edits")
    await patch(permission_mode="accept-edits")
    await patch(permission_mode="plan")
    planning = await patch(provider="claude-api")
    assert (planning["permission_mode"], planning["build_mode"]) == ("plan", "default")
    # Another mode is the person's own choice, and theirs to keep.
    await patch(provider="antigravity")
    await patch(permission_mode="skip-permissions")
    assert (await patch(provider="claude-api"))["permission_mode"] == "bypassPermissions"


async def test_full_access_picked_on_the_api_survives_a_plan(tmp_path, monkeypatch):
    from dodaios.agent_chat import service as svc_mod

    monkeypatch.setattr(svc_mod, "_claude_cli_installed", lambda: False)
    svc = svc_mod.AgentChatService(AgentChatStore(":memory:"), default_cwd=lambda: str(tmp_path))
    sid = svc.create_session(
        provider="claude-api", permission_mode="auto", cwd=str(tmp_path)).session_id
    planning = svc.store.update_session(sid, permission_mode="plan")
    assert (planning.build_mode, svc_mod.mode_ladder(planning)) == ("auto", "api")
    # An older thread on another computer: no runner answers here, its words are Claude's.
    away = svc.store.update_session(sid, permission_ladder="", computer_id="pc")
    assert (svc_mod.session_runner(away), svc_mod.mode_ladder(away)) == ("unknown", "claude-cli")
