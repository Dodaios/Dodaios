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
        route = f"/api/agent-chat/sessions/{codex.session_id}/subagents"
        briefs = client.get(route, params={"summary": True}).json()
        assert briefs == {"agents": [{**body["agents"][0], "events": []}]}
        _write(tmp_path, OTHER, [_meta(OTHER, GRANDCHILD, start=1, path="/root/other")])
        known = {"summary": True, "known": f"{CHILD},{OTHER},{CHILD}"}
        assert client.get(route, params=known).json() == briefs
        assert client.get(route, params={"known": CHILD}).status_code == 400
        assert client.get(route, params={**known, "thread_id": CHILD}).status_code == 400
        many = ",".join(str(i) for i in range(33))
        assert client.get(route, params={"summary": True, "known": many}).status_code == 400
        assert client.get(route, params={"thread_id": CHILD}).json() == body
        assert client.get(route, params={"thread_id": OTHER}).json() == {"agents": []}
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


def _user(ordinal: int, text: str) -> dict[str, Any]:
    return _item(
        ordinal,
        {
            "type": "message",
            "role": "user",
            "content": [{"type": "input_text", "text": text}],
        },
    )


def test_briefs_do_not_materialize_steps_or_expose_copied_context(tmp_path, monkeypatch):
    from dodaios.agent_chat import subagent_transcripts as reader

    big = "result" * 100_000
    rows = [
        _meta(CHILD, PARENT, start=4, path="/root/test"),
        _user(1, "private history"),
        _item(2, {"type": "task_complete", "last_agent_message": "private"}, "event_msg"),
        _item(4, {"type": "task_started"}, "event_msg"),
        _item(5, {"type": "user_message", "message": "Read the spec."}, "event_msg"),
        _user(6, "Duplicate representation"),
        _item(7, {"model": "m"}, "turn_context"),
        _item(8, {"type": "function_call_output", "call_id": "c", "output": big}),
        _item(9, {"type": "task_complete", "last_agent_message": "Ready"}, "event_msg"),
    ]
    _write(tmp_path, CHILD, rows)
    _write(tmp_path, OTHER, [_meta(OTHER, PARENT, start=1, path="/root/b"), _user(1, "Build")])
    args = {"homes": [tmp_path], "since_ms": _an_hour_ago_ms()}
    seen = []
    original = reader._step_events

    def capture(record, calls):
        seen.append(record["ordinal"])
        return original(record, calls)

    monkeypatch.setattr(reader, "_step_events", capture)
    agents = codex_subagents(PARENT, include_events=False, **args)
    assert not seen
    assert {a.thread_id: a.prompt for a in agents} == {CHILD: "Read the spec.", OTHER: "Build"}
    selected = next(a for a in agents if a.thread_id == CHILD)
    assert (selected.model, selected.status, selected.summary) == ("m", "done", "Ready")
    assert all(not a.events for a in agents)
    assert "private" not in json.dumps([a.to_dict() for a in agents])
    (detail,) = codex_subagents(PARENT, thread_id=CHILD, **args)
    assert detail.prompt == selected.prompt
    assert detail.events[0]["payload"]["output"] == big[:8000]
    assert 1 not in seen
    assert not codex_subagents(OTHER, thread_id=CHILD, **args)
    assert not codex_subagents(PARENT, thread_id=PARENT, **args)


def test_target_read_verifies_parent_chain_and_does_not_read_sibling_steps(tmp_path, monkeypatch):
    from dodaios.agent_chat import subagent_transcripts as reader

    _write(tmp_path, CHILD, _child_lines())
    _write(tmp_path, OTHER, [_meta(OTHER, PARENT, start=1, path="/root/b")])
    _write(
        tmp_path,
        GRANDCHILD,
        [
            _meta(GRANDCHILD, CHILD, start=2, path="/root/tests/d"),
            _user(1, "copied"),
            _user(2, "Nested task"),
        ],
    )
    original = reader.read_codex_subagent
    reads = []

    def spy(path, *args, **kwargs):
        reads.append(path.name)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(reader, "read_codex_subagent", spy)
    result = codex_subagents(
        PARENT,
        thread_id=GRANDCHILD,
        since_ms=_an_hour_ago_ms(),
        homes=[tmp_path],
    )
    assert [(a.thread_id, a.prompt) for a in result] == [(GRANDCHILD, "Nested task")]
    assert len(reads) == 1 and GRANDCHILD in reads[0]


def test_both_projections_track_appends_rewrites_and_changes_of_parent(tmp_path):
    args = {"homes": [tmp_path], "since_ms": _an_hour_ago_ms()}
    _write(
        tmp_path,
        CHILD,
        [
            _meta(CHILD, PARENT, start=1, path="/root/test"),
            _user(1, "First"),
            _item(2, {"type": "task_complete", "last_agent_message": "Done"}, "event_msg"),
        ],
    )
    rollout = next(tmp_path.rglob("*.jsonl"))

    def check(prompt, status, summary):
        for include in (False, True):
            (agent,) = codex_subagents(PARENT, include_events=include, **args)
            assert (agent.prompt, agent.status, agent.summary) == (prompt, status, summary)

    check("First", "done", "Done")
    new_work = json.dumps(_item(3, {"type": "task_started"}, "event_msg"))
    with rollout.open("a", encoding="utf-8") as f:
        f.write(new_work)
    check("First", "done", "Done")
    with rollout.open("a", encoding="utf-8") as f:
        f.write("\n")
    check("First", "running", "")
    _write(
        tmp_path,
        CHILD,
        [
            _meta(CHILD, PARENT, start=1, path="/root/test"),
            _user(1, "New task " * 150),
            _item(2, {"type": "error", "message": "failed"}, "event_msg"),
        ],
    )
    check(("New task " * 150).strip(), "failed", "failed")
    _write(
        tmp_path,
        CHILD,
        [
            _meta(CHILD, OTHER, start=1, path="/root/test"),
            _user(1, "Other " * 300),
        ],
    )
    assert not codex_subagents(PARENT, **args)
    assert not codex_subagents(PARENT, thread_id=CHILD, **args)
    assert codex_subagents(OTHER, thread_id=CHILD, **args)[0].prompt == ("Other " * 300).strip()


def test_no_trustworthy_prompt_boundary_requires_explicit_spawn_metadata(tmp_path):
    meta = _meta(CHILD, PARENT, start=0, path="/root/test")
    del meta["payload"]["subagent_history_start_ordinal"]
    _write(tmp_path, CHILD, [meta, _user(1, "potentially inherited text")])
    args = {"homes": [tmp_path], "since_ms": _an_hour_ago_ms()}
    assert codex_subagents(PARENT, **args)[0].prompt == ""
    meta["payload"]["source"] = {
        "subagent": {"thread_spawn": {"message": "Delegated task", "instructions": "private"}}
    }
    _write(tmp_path, CHILD, [meta, _user(1, "potentially inherited text")])
    assert codex_subagents(PARENT, include_events=False, **args)[0].prompt == "Delegated task"


def test_reparented_file_cannot_resume_old_assignment_with_an_identical_tail(tmp_path):
    kwargs = {"include_events": False, "since_ms": _an_hour_ago_ms(), "homes": [tmp_path]}
    tail = _item(2, {"type": "task_complete", "last_agent_message": "common " * 40}, "event_msg")
    first = [_meta(CHILD, PARENT, start=1, path="/root/test"), _user(1, "First"), tail]
    _write(tmp_path, CHILD, first)
    assert codex_subagents(PARENT, **kwargs)[0].prompt == "First"
    _write(
        tmp_path,
        CHILD,
        [
            _meta(CHILD, OTHER, start=1, path="/root/test"),
            _user(1, "Other"),
            tail,
            _item(3, {"type": "task_started"}, "event_msg"),
        ],
    )
    assert not codex_subagents(PARENT, **kwargs)
    assert codex_subagents(OTHER, **kwargs)[0].prompt == "Other"


def test_preferred_home_wins_for_both_projections_after_a_secondary_cache_hit(tmp_path):
    primary = tmp_path / "primary"
    secondary = tmp_path / "secondary"
    kwargs = {"include_events": False, "since_ms": _an_hour_ago_ms(), "homes": [primary, secondary]}
    meta = _meta(CHILD, PARENT, start=1, path="/root/test")
    _write(secondary, CHILD, [meta, _user(1, "Secondary")])
    assert codex_subagents(PARENT, **kwargs)[0].prompt == "Secondary"
    _write(primary, CHILD, [meta, _user(1, "Primary")])
    assert codex_subagents(PARENT, **kwargs)[0].prompt == "Primary"
    kwargs["include_events"] = True
    assert codex_subagents(PARENT, thread_id=CHILD, **kwargs)[0].prompt == "Primary"


def test_windows_handle_change_time_is_not_the_creation_time(monkeypatch):
    from types import SimpleNamespace

    from dodaios.agent_chat import subagent_transcripts as reader

    monkeypatch.setattr(reader, "os", SimpleNamespace(name="nt"))
    fields = dict(st_dev=1, st_ino=2, st_mtime_ns=300, st_size=400)
    path = SimpleNamespace(**fields, st_ctime_ns=100, st_birthtime_ns=100)
    handle = SimpleNamespace(**fields, st_ctime_ns=250, st_birthtime_ns=100)
    assert reader._stamp(path) == reader._stamp(handle)
    assert reader._stamp(path) == reader._stamp(SimpleNamespace(**fields, st_ctime_ns=100))
    for key in ("st_birthtime_ns", "st_mtime_ns", "st_size", "st_ino"):
        changed = SimpleNamespace(**{**vars(handle), key: 999})
        assert reader._stamp(path) != reader._stamp(changed)


def test_large_fork_seeks_to_child_and_keeps_incremental_lifecycle(tmp_path, monkeypatch):
    from dodaios.agent_chat import subagent_transcripts as reader

    _write(tmp_path, CHILD, [])
    path = next(tmp_path.rglob("*.jsonl"))
    rows = _child_lines()
    rows[1] = _user(1, "private" * 150_000)
    rows.insert(2, _item(2, {"type": "task_complete", "last_agent_message": "old"}, "event_msg"))
    rows.insert(4, _user(4, "Review this"))
    for ordinal, row in enumerate(rows):
        row["ordinal"] = ordinal

    # Put the launch record across a search window boundary.
    def encode(row):
        return json.dumps(row, separators=(",", ":")).encode() + b"\n"

    suffix = b"".join(map(encode, rows[3:]))
    rows[7]["payload"]["output"] += "x" * (128 * 1024 + 30 - len(suffix))
    path.write_bytes(b"".join(map(encode, rows)))
    visited = []
    original = reader._apply_rollout_record

    def track(obj, *args):
        visited.append(obj["ordinal"])
        original(obj, *args)

    monkeypatch.setattr(reader, "_apply_rollout_record", track)
    args = {"since_ms": _an_hour_ago_ms(), "homes": [tmp_path], "thread_id": CHILD}
    for full in (False, True):
        (agent,) = codex_subagents(PARENT, include_events=full, **args)
        assert agent.prompt == "Review this"
        assert (agent.summary, agent.status) == ("Found nothing.", "done")
        assert len(agent.events) == (4 if full else 0)
    assert min(visited) == 3
    with path.open("ab") as handle:
        handle.write(encode(_item(10, {"type": "task_started"}, "event_msg")))
        handle.write(encode(_item(11, {"type": "turn_aborted"}, "event_msg"))[:-1])
    assert codex_subagents(PARENT, include_events=False, **args)[0].status == "running"
    with path.open("ab") as handle:
        handle.write(b"\n")
    assert codex_subagents(PARENT, **args)[0].status == "stopped"


def test_known_batch_checks_identity_and_only_reads_requested_launches(tmp_path, monkeypatch):
    from dodaios.agent_chat import subagent_transcripts as reader

    _write(tmp_path, CHILD, _child_lines())
    _write(tmp_path, OTHER, [_meta(OTHER, PARENT, start=1, path="/root/sibling")])
    _write(tmp_path, GRANDCHILD, [_meta(OTHER, PARENT, start=1, path="/root/mismatch")])
    monkeypatch.setattr(reader, "codex_homes", lambda _: [tmp_path])
    original = reader.read_codex_subagent
    reads = []

    def read(path, meta, **kwargs):
        reads.append((meta["payload"]["id"], kwargs["include_events"]))
        return original(path, meta, **kwargs)

    monkeypatch.setattr(reader, "read_codex_subagent", read)
    agents = reader.discover_subagents(
        "codex-cli", PARENT, since_ms=_an_hour_ago_ms(),
        known_threads=(CHILD, GRANDCHILD, "../bad"), include_events=False,
    )
    assert reads == [(CHILD, False)]
    assert [(a.thread_id, a.status, a.events) for a in agents] == [(CHILD, "done", [])]


def test_codex_agent_message_extracts_plaintext_or_marks_encrypted(tmp_path: Path) -> None:
    from dodaios.agent_chat.subagent_transcripts import clear_rollout_cache

    clear_rollout_cache()
    args = {"homes": [tmp_path], "since_ms": _an_hour_ago_ms()}

    # Unforked child (no subagent_history_start_ordinal) with plaintext NEW_TASK agent_message.
    plain_meta = _meta(CHILD, PARENT, start=0, path="/root/plain_worker")
    del plain_meta["payload"]["subagent_history_start_ordinal"]
    _write(
        tmp_path,
        CHILD,
        [
            plain_meta,
            _item(1, {"type": "task_started"}, "event_msg"),
            _user(2, "# AGENTS.md instructions\n<environment_context>...</environment_context>"),
            _item(
                3,
                {
                    "type": "agent_message",
                    "author": "/root",
                    "recipient": "/root/plain_worker",
                    "content": [
                        {
                            "type": "input_text",
                            "text": (
                                "Message Type: NEW_TASK\n"
                                "Task name: /root/plain_worker\n"
                                "Sender: /root\n"
                                "Payload:\n"
                                "Check the mobile layout and report regressions."
                            ),
                        }
                    ],
                },
            ),
            _item(4, {"type": "task_complete", "last_agent_message": "Looks good."}, "event_msg"),
        ],
    )

    # Child whose NEW_TASK payload is server-side encrypted (e.g. gpt-6.3-astra).
    enc_meta = _meta(OTHER, PARENT, start=0, path="/root/browser_qa")
    del enc_meta["payload"]["subagent_history_start_ordinal"]
    _write(
        tmp_path,
        OTHER,
        [
            enc_meta,
            _item(1, {"type": "task_started"}, "event_msg"),
            _item(
                2,
                {
                    "type": "agent_message",
                    "author": "/root",
                    "recipient": "/root/browser_qa",
                    "content": [
                        {
                            "type": "input_text",
                            "text": (
                                "Message Type: NEW_TASK\n"
                                "Task name: /root/browser_qa\n"
                                "Sender: /root\n"
                                "Payload:\n"
                            ),
                        },
                        {"type": "encrypted_content", "encrypted_content": "gAAAAAB..."},
                    ],
                },
            ),
        ],
    )

    for include in (False, True):
        by_id = {
            a.thread_id: a for a in codex_subagents(PARENT, include_events=include, **args)
        }
        assert by_id[CHILD].prompt == "Check the mobile layout and report regressions."
        assert by_id[CHILD].prompt_encrypted is False
        assert "prompt_encrypted" not in by_id[CHILD].to_dict()

        assert by_id[OTHER].prompt == ""
        assert by_id[OTHER].prompt_encrypted is True
        assert by_id[OTHER].to_dict()["prompt_encrypted"] is True
