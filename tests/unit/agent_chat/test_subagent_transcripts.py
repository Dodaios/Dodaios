"""Codex sub-agents read from their own rollout files."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from dodaios.agent_chat.subagent_transcripts import codex_subagents

PARENT = "01a0debc-8389-7101-baa5-462e6e90a3c4"
CHILD = "01a0debd-5013-7810-9557-0fe75ec805fc"
GRANDCHILD = "01a0debf-1111-7810-9557-0fe75ec805fc"
OTHER = "01a0dec0-2222-7810-9557-0fe75ec805fc"


def _meta(thread: str, parent: str, *, start: int, path: str) -> dict[str, Any]:
    return {
        "timestamp": "2026-09-26T17:22:24.088Z",
        "ordinal": 0,
        "type": "session_meta",
        "payload": {
            "id": thread,
            "parent_thread_id": parent,
            "timestamp": "2026-09-26T17:22:24.088Z",
            "thread_source": "subagent",
            "agent_nickname": "Heisenberg",
            "agent_role": "default",
            "agent_path": path,
            "subagent_history_start_ordinal": str(start),
        },
    }


def _item(ordinal: int, payload: dict[str, Any], kind: str = "response_item") -> dict[str, Any]:
    return {
        "timestamp": "2026-09-26T17:22:30.000Z",
        "ordinal": ordinal,
        "type": kind,
        "payload": payload,
    }


def _today() -> str:
    """Today's day folder (UTC), the way the CLI files a rollout."""
    return datetime.now(UTC).strftime("%Y/%m/%d")


def _an_hour_ago_ms() -> int:
    """A thread start an hour back. The reader walks day folders only from the
    day before ``since_ms`` and at most 60 days, so a fixed date in the past
    would fall out of its window as time goes on."""
    return int(datetime.now(UTC).timestamp() * 1000) - 3_600_000


def _write(home: Path, thread: str, lines: list[dict[str, Any]], day: str | None = None) -> None:
    folder = home / "sessions" / Path(day or _today())
    folder.mkdir(parents=True, exist_ok=True)
    body = "\n".join(json.dumps(line) for line in lines) + "\n"
    (folder / f"rollout-2026-09-26T19-22-24-{thread}.jsonl").write_text(body, encoding="utf-8")


def _child_lines() -> list[dict[str, Any]]:
    return [
        _meta(CHILD, PARENT, start=3, path="/root/research"),
        # Before the start ordinal: the parent's context, copied in — never shown.
        _item(
            1,
            {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": "PARENT WORDS"}],
            },
        ),
        _item(3, {"type": "task_started"}, kind="event_msg"),
        _item(
            4,
            {
                "type": "reasoning",
                "id": "rs1",
                "summary": [{"type": "summary_text", "text": "**Reading the docs**"}],
            },
        ),
        _item(
            5,
            {
                "type": "function_call",
                "name": "exec_command",
                "call_id": "c1",
                "arguments": json.dumps({"cmd": "ls -la"}),
            },
        ),
        _item(6, {"type": "function_call_output", "call_id": "c1", "output": "total 0"}),
        _item(
            7,
            {
                "type": "message",
                "id": "m1",
                "role": "assistant",
                "content": [{"type": "output_text", "text": "Found nothing."}],
            },
        ),
        _item(
            8, {"type": "task_complete", "last_agent_message": "Found nothing."}, kind="event_msg"
        ),
    ]


def test_reads_a_subagents_own_steps_from_its_rollout(tmp_path: Path) -> None:
    _write(tmp_path, CHILD, _child_lines())
    agents = codex_subagents(PARENT, since_ms=_an_hour_ago_ms(), homes=[tmp_path])
    assert len(agents) == 1
    agent = agents[0]
    assert (agent.thread_id, agent.parent_thread_id, agent.nickname, agent.path) == (
        CHILD,
        PARENT,
        "Heisenberg",
        "/root/research",
    )
    assert agent.status == "done"
    assert agent.summary == "Found nothing."
    kinds = [
        (ev["kind"], ev["payload"].get("name") or ev["payload"].get("text")) for ev in agent.events
    ]
    assert kinds == [
        ("reasoning", "**Reading the docs**"),
        ("tool_call", "RunCommand"),
        ("tool_result", None),
        ("assistant_text", "Found nothing."),
    ]
    assert agent.events[1]["payload"]["input"] == {"command": "ls -la"}
    assert "PARENT WORDS" not in json.dumps(agent.events)


def test_follows_nested_subagents_and_skips_strangers(tmp_path: Path) -> None:
    _write(tmp_path, CHILD, _child_lines())
    _write(
        tmp_path,
        GRANDCHILD,
        [
            _meta(GRANDCHILD, CHILD, start=1, path="/root/research/tests"),
            _item(1, {"type": "task_started"}, kind="event_msg"),
        ],
    )
    _write(
        tmp_path,
        OTHER,
        [_meta(OTHER, "01a0ffff-0000-7810-9557-0fe75ec805fc", start=1, path="/root/x")],
    )
    agents = codex_subagents(PARENT, since_ms=_an_hour_ago_ms(), homes=[tmp_path])
    assert [(a.thread_id, a.status) for a in agents] == [(CHILD, "done"), (GRANDCHILD, "running")]


def test_refuses_a_thread_id_that_is_no_id(tmp_path: Path) -> None:
    assert codex_subagents("../../etc", since_ms=0, homes=[tmp_path]) == []


def test_route_lists_a_codex_threads_subagents(tmp_path: Path, monkeypatch) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from dodaios.agent_chat import subagent_transcripts
    from dodaios.agent_chat.service import AgentChatService
    from dodaios.agent_chat.store import AgentChatStore
    from dodaios.ui.web.agent_chat_routes import router

    # The thread was created just now; its sub-agent's rollout is filed under today.
    _write(tmp_path, CHILD, _child_lines(), day=_today())
    monkeypatch.setattr(subagent_transcripts, "codex_homes", lambda account_id=None: [tmp_path])
    svc = AgentChatService(AgentChatStore(":memory:"))
    codex = svc.create_session(provider="openai-codex", cwd=str(tmp_path), surface="agent")
    svc.store.update_session(codex.session_id, vendor_session=PARENT)
    claude = svc.create_session(provider="claude-api", cwd=str(tmp_path), surface="agent")
    app = FastAPI()
    app.include_router(router)
    app.state.agent_chat = svc
    with TestClient(app) as client:
        body = client.get(f"/api/agent-chat/sessions/{codex.session_id}/subagents").json()
        assert [agent["thread_id"] for agent in body["agents"]] == [CHILD]
        assert body["agents"][0]["status"] == "done"
        # Claude Code streams its sub-agents; nothing to read from files.
        other = client.get(f"/api/agent-chat/sessions/{claude.session_id}/subagents").json()
        assert other == {"agents": []}
        assert client.get("/api/agent-chat/sessions/nope/subagents").status_code == 404


def test_incremental_rollout_cache_and_model_extraction(tmp_path: Path) -> None:
    from dodaios.agent_chat.subagent_transcripts import clear_rollout_cache

    clear_rollout_cache()
    folder = tmp_path / "sessions" / Path(_today())
    folder.mkdir(parents=True, exist_ok=True)
    rollout = folder / f"rollout-2026-09-26T19-22-24-{CHILD}.jsonl"
    initial = [
        _meta(CHILD, PARENT, start=1, path="/root/campus"),
        _item(1, {"type": "task_started"}, kind="event_msg"),
        _item(2, {"model": "gpt-6.3-astra"}, kind="turn_context"),
        _item(
            3,
            {
                "type": "function_call",
                "name": "exec_command",
                "call_id": "c1",
                "arguments": json.dumps({"cmd": "git status"}),
            },
        ),
    ]
    rollout.write_text("\n".join(json.dumps(row) for row in initial) + "\n", encoding="utf-8")

    first = codex_subagents(PARENT, since_ms=_an_hour_ago_ms(), homes=[tmp_path])
    assert len(first) == 1
    assert first[0].model == "gpt-6.3-astra"
    assert first[0].status == "running"
    assert len(first[0].events) == 1

    # Cache hit on unchanged file returns identical snapshot.
    cached = codex_subagents(PARENT, since_ms=_an_hour_ago_ms(), homes=[tmp_path])
    assert len(cached[0].events) == 1
    assert cached[0].model == "gpt-6.3-astra"

    # Appending a partial line without newline does not corrupt or drop future reads.
    tail_done = _item(
        4, {"type": "task_complete", "last_agent_message": "Campus ready."}, kind="event_msg"
    )
    raw_done = json.dumps(tail_done)
    with rollout.open("a", encoding="utf-8") as handle:
        handle.write(raw_done[:15])
    partial = codex_subagents(PARENT, since_ms=_an_hour_ago_ms(), homes=[tmp_path])
    assert partial[0].status == "running"

    # Finishing the appended line incrementally updates status and summary.
    with rollout.open("a", encoding="utf-8") as handle:
        handle.write(raw_done[15:] + "\n")
    finished = codex_subagents(PARENT, since_ms=_an_hour_ago_ms(), homes=[tmp_path])
    assert finished[0].status == "done"
    assert finished[0].summary == "Campus ready."
    assert len(finished[0].events) == 1


def test_subagents_route_deduplicates_concurrent_discovery(tmp_path: Path, monkeypatch) -> None:
    import asyncio
    import threading
    from types import SimpleNamespace

    from dodaios.agent_chat import subagent_transcripts
    from dodaios.agent_chat.service import AgentChatService
    from dodaios.agent_chat.store import AgentChatStore
    from dodaios.ui.web.agent_chat_routes.threads import list_subagents

    svc = AgentChatService(AgentChatStore(":memory:"))
    codex = svc.create_session(provider="openai-codex", cwd=str(tmp_path), surface="agent")
    svc.store.update_session(codex.session_id, vendor_session=PARENT)

    calls = 0
    entered = threading.Event()
    release = threading.Event()

    def slow_discover(*_args: Any, **_kwargs: Any) -> list[Any]:
        nonlocal calls
        calls += 1
        entered.set()
        release.wait(timeout=5)
        return [
            subagent_transcripts.DiscoveredSubagent(
                thread_id=CHILD,
                parent_thread_id=PARENT,
                nickname="Bohr",
                path="/root/campus",
                runner="codex-cli",
                status="done",
            )
        ]

    monkeypatch.setattr(subagent_transcripts, "discover_subagents", slow_discover)
    req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(agent_chat=svc)))

    async def run_two() -> tuple[dict[str, Any], dict[str, Any]]:
        t1 = asyncio.create_task(list_subagents(codex.session_id, req))  # type: ignore[arg-type]
        await asyncio.to_thread(entered.wait, 5)
        t2 = asyncio.create_task(list_subagents(codex.session_id, req))  # type: ignore[arg-type]
        await asyncio.sleep(0.05)
        release.set()
        return await asyncio.gather(t1, t2)

    r1, r2 = asyncio.run(run_two())
    assert calls == 1
    assert r1 == r2
    assert r1["agents"][0]["thread_id"] == CHILD


def test_summary_mode_and_single_thread_filter_with_large_output(tmp_path: Path) -> None:
    from dodaios.agent_chat.subagent_transcripts import clear_rollout_cache

    clear_rollout_cache()
    _write(
        tmp_path,
        CHILD,
        [
            _meta(CHILD, PARENT, start=1, path="/root/campus"),
            _item(1, {"type": "task_started"}, kind="event_msg"),
            _item(2, {"model": "gpt-6.3-astra"}, kind="turn_context"),
            _item(
                3,
                {
                    "type": "custom_tool_call",
                    "name": "render_shot",
                    "call_id": "big1",
                    "input": "{}",
                },
            ),
            _item(
                4,
                {
                    "type": "custom_tool_call_output",
                    "call_id": "big1",
                    "output": "A" * 100_000,
                },
            ),
            _item(
                5,
                {"type": "task_complete", "last_agent_message": "Rendered."},
                kind="event_msg",
            ),
        ],
    )
    _write(
        tmp_path,
        GRANDCHILD,
        [
            _meta(GRANDCHILD, CHILD, start=1, path="/root/campus/sub"),
            _item(1, {"type": "task_started"}, kind="event_msg"),
        ],
    )

    summaries = codex_subagents(
        PARENT, since_ms=_an_hour_ago_ms(), homes=[tmp_path], include_events=False
    )
    assert [(a.thread_id, a.status, a.model, len(a.events)) for a in summaries] == [
        (CHILD, "done", "gpt-6.3-astra", 0),
        (GRANDCHILD, "running", "", 0),
    ]
    assert summaries[0].summary == "Rendered."

    single = codex_subagents(
        PARENT, since_ms=_an_hour_ago_ms(), homes=[tmp_path], include_events=True, thread_id=CHILD
    )
    assert [a.thread_id for a in single] == [CHILD]
    assert any(
        ev["kind"] == "tool_result" and ev["payload"]["call_id"] == "big1"
        for ev in single[0].events
    )
