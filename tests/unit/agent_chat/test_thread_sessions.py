"""Fork a thread, and continue an existing CLI session in a thread."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat import runner_cli, thread_sessions
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.ui.web import agent_chat_routes

UUID = "11111111-2222-3333-4444-555555555555"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr("dodaios.agent_chat.service._claude_cli_installed", lambda: True)
    app = FastAPI()
    app.include_router(agent_chat_routes.router)
    app.state.agent_chat = AgentChatService(AgentChatStore(tmp_path / "chat.db"))
    return TestClient(app), app.state.agent_chat


def test_create_thread_on_an_existing_session(client):
    http, svc = client
    ok = http.post(
        "/api/agent-chat/sessions", json={"provider": "claude-api", "vendor_session": UUID}
    )
    assert ok.status_code == 201
    assert svc.store.get_session(ok.json()["session_id"]).vendor_session == UUID
    bad = http.post(
        "/api/agent-chat/sessions", json={"provider": "claude-api", "vendor_session": "x"}
    )
    assert bad.status_code == 400
    other = http.post("/api/agent-chat/sessions", json={"provider": "kimi", "vendor_session": UUID})
    assert other.status_code == 400


def test_fork_copies_whole_turns_and_marks_the_claude_conversation(client):
    http, svc = client
    src = svc.store.create_session(
        provider="claude-api", model="m", effort="", cwd="", title="Plan", surface="agent"
    )
    svc.store.update_session(src.session_id, vendor_session=UUID)
    for kind, payload in (
        ("user_message", {"text": "hi"}),
        ("turn_started", {"turn_id": "t1"}),
        ("assistant_text", {"turn_id": "t1", "text": "hello"}),
        ("turn_finished", {"turn_id": "t1", "status": "done"}),
        ("user_message", {"text": "unfinished"}),
    ):
        svc.store.append_event(src.session_id, make_event(kind, payload))
    res = http.post(f"/api/agent-chat/sessions/{src.session_id}/fork", json={"title": "Copy"})
    assert res.status_code == 201
    copy = svc.store.get_session(res.json()["session_id"])
    assert copy.title == "Copy"
    assert copy.vendor_session == thread_sessions.FORK_PREFIX + UUID
    kinds = [e["kind"] for e in svc.store.list_events(copy.session_id)]
    assert kinds == ["user_message", "turn_started", "assistant_text", "turn_finished"]
    # A fork of a pending fork still points at the real conversation.
    again = http.post(f"/api/agent-chat/sessions/{copy.session_id}/fork", json={})
    assert svc.store.get_session(again.json()["session_id"]).vendor_session == copy.vendor_session


def test_codex_fork_starts_a_fresh_cli_conversation(client):
    http, svc = client
    src = svc.store.create_session(
        provider="openai-codex", model="", effort="", cwd="", surface="agent"
    )
    svc.store.update_session(src.session_id, vendor_session=UUID)
    res = http.post(f"/api/agent-chat/sessions/{src.session_id}/fork", json={})
    assert not svc.store.get_session(res.json()["session_id"]).vendor_session


def test_claude_planner_forks_a_pending_fork_and_resumes_a_plain_id(monkeypatch):
    monkeypatch.setattr(runner_cli, "claude_argv_prefix", lambda: ["claude"])

    def argv(resume):
        return runner_cli.plan_claude(
            prompt="x", cwd=__import__("pathlib").Path("."), model="", effort="",
            permission_mode="", resume=resume,
        ).argv

    forked = argv("fork:" + UUID)
    assert forked[forked.index("--resume") + 1] == UUID
    assert "--fork-session" in forked and "--session-id" in forked
    plain = argv(UUID)
    assert "--fork-session" not in plain and plain[plain.index("--resume") + 1] == UUID


def test_fork_records_source_bumps_recency_and_clears_dodaios_started_by(
    client, approved_chat_folder
):
    http, svc = client
    src = svc.store.create_session(
        provider="antigravity",
        model="gemini-4-neon",
        effort="",
        cwd=str(approved_chat_folder),
        title="Old chat",
        surface="agent",
    )
    old_ts = 1_700_000_000_000
    for kind, payload in (
        (
            "user_message",
            {"text": "First prompt", "author": {"agent_id": "jarvis", "name": "Dodaios"}},
        ),
        ("turn_started", {"turn_id": "t1"}),
        ("assistant_text", {"turn_id": "t1", "text": "First answer"}),
        ("turn_finished", {"turn_id": "t1", "status": "done"}),
    ):
        ev = make_event(kind, payload)
        ev["ts_ms"] = old_ts
        svc.store.append_event(src.session_id, ev)

    before_src = svc.store.get_session(src.session_id)
    assert before_src is not None and before_src.started_by == "jarvis"

    res = http.post(f"/api/agent-chat/sessions/{src.session_id}/fork", json={"title": "Old chat"})
    assert res.status_code == 201
    body = res.json()
    assert body["forked_from"] == src.session_id
    assert body["started_by"] == ""
    assert body["last_message_ms"] > old_ts
    assert body["updated_ms"] > old_ts

    listed = http.get("/api/agent-chat/sessions", params={"surface": "agent"}).json()["sessions"]
    fork_row = next(row for row in listed if row["session_id"] == body["session_id"])
    assert fork_row["forked_from"] == src.session_id


def test_fork_up_to_earlier_turn_slices_history_and_skips_native_fork(client):
    http, svc = client
    src = svc.store.create_session(
        provider="claude-api", model="m", effort="", cwd="", title="Two turns", surface="agent"
    )
    svc.store.update_session(src.session_id, vendor_session=UUID)
    for kind, payload in (
        ("user_message", {"text": "turn one"}),
        ("turn_started", {"turn_id": "t1"}),
        ("assistant_text", {"turn_id": "t1", "text": "answer one"}),
        ("turn_finished", {"turn_id": "t1", "status": "done"}),
        ("user_message", {"text": "turn two"}),
        ("turn_started", {"turn_id": "t2"}),
        ("assistant_text", {"turn_id": "t2", "text": "answer two"}),
        ("turn_finished", {"turn_id": "t2", "status": "done"}),
    ):
        svc.store.append_event(src.session_id, make_event(kind, payload))

    mid = http.post(f"/api/agent-chat/sessions/{src.session_id}/fork", json={"up_to_turn_id": "t1"})
    assert mid.status_code == 201
    mid_session = svc.store.get_session(mid.json()["session_id"])
    assert mid_session is not None
    assert mid_session.forked_from == src.session_id
    # Earlier-turn fork must NOT reuse native --fork-session (which contains t2).
    assert not mid_session.vendor_session
    mid_texts = [
        e["payload"].get("text")
        for e in svc.store.list_events(mid_session.session_id)
        if e["kind"] in ("user_message", "assistant_text")
    ]
    assert mid_texts == ["turn one", "answer one"]

    latest = http.post(
        f"/api/agent-chat/sessions/{src.session_id}/fork", json={"up_to_turn_id": "t2"}
    )
    assert latest.status_code == 201
    latest_session = svc.store.get_session(latest.json()["session_id"])
    assert latest_session is not None
    assert latest_session.vendor_session == thread_sessions.FORK_PREFIX + UUID

    count_before = len(svc.store.list_sessions(surface="agent"))
    bad = http.post(
        f"/api/agent-chat/sessions/{src.session_id}/fork", json={"up_to_turn_id": "missing"}
    )
    assert bad.status_code == 400
    assert len(svc.store.list_sessions(surface="agent")) == count_before


def test_fork_capability_covers_all_cli_acp_and_api_runners(client):
    from dodaios.agent_chat.runner_cli.plans import CLI_RUNNERS
    from dodaios.agent_runtimes import RUNNER_RUNTIMES

    for runner in (*CLI_RUNNERS, *RUNNER_RUNTIMES, "api"):
        cap = thread_sessions.fork_capability_for_runner(runner)
        assert cap["supported"] is True
        assert cap["at_turn"] is True
        if runner in {"claude-cli", "glm-cli"}:
            assert cap["mode"] == "native" and cap["native"] is True
        elif runner == "api":
            assert cap["mode"] == "replay" and cap["native"] is False
        else:
            assert cap["mode"] == "handover" and cap["native"] is False

    http, _ = client
    providers = http.get("/api/agent-chat/catalog", params={"surface": "agent"}).json()["providers"]
    assert providers
    for row in providers:
        assert row["thread_fork"]["supported"] is True
        assert row["thread_fork"]["at_turn"] is True


def test_store_migrates_old_db_adding_forked_from(tmp_path):
    import sqlite3

    from dodaios.agent_chat import store as store_mod

    db = tmp_path / "legacy.db"
    column = ",\n    forked_from      TEXT NOT NULL DEFAULT ''"
    old_schema = store_mod._SCHEMA.replace(column, "")
    assert "forked_from" not in old_schema
    conn = sqlite3.connect(db)
    conn.executescript(old_schema)
    conn.execute(
        "INSERT INTO agent_chat_sessions (session_id, provider, created_ms, updated_ms) "
        "VALUES ('legacy-1', 'claude-api', 100, 200)"
    )
    conn.commit()
    conn.close()

    migrated = AgentChatStore(db)
    row = migrated.get_session("legacy-1")
    assert row is not None and row.forked_from == ""
    migrated.close()


def test_fork_refuses_a_revoked_working_folder(client, tmp_path, monkeypatch):
    http, svc = client
    monkeypatch.setattr("dodaios.agentic_ide.thread_folders._known_roots", lambda: [])
    source = svc.store.create_session(
        provider="claude-api", model="m", effort="", cwd=str(tmp_path), surface="agent"
    )
    response = http.post(f"/api/agent-chat/sessions/{source.session_id}/fork", json={})
    assert response.status_code == 403
    assert [s.session_id for s in svc.store.list_sessions()] == [source.session_id]
