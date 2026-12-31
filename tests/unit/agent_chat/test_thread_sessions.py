"""Fork a thread, and continue an existing CLI session in a thread."""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat import runner_cli, thread_sessions
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agent_chat.turn_errors import runner_label
from dodaios.core.route_safety import ASSISTANT_CALL_HEADER
from dodaios.ui.web import agent_chat_routes

UUID = "11111111-2222-3333-4444-555555555555"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr("dodaios.agent_chat.service._claude_cli_installed", lambda: True)
    app = FastAPI()
    app.include_router(agent_chat_routes.router)
    app.state.agent_chat = AgentChatService(AgentChatStore(tmp_path / "chat.db"))
    return TestClient(app), app.state.agent_chat


def test_ollama_harness_survives_reopen_with_the_advertised_permissions(client):
    http, svc = client
    catalog = http.get("/api/agent-chat/catalog", params={"surface": "agent"}).json()
    seats = [row for row in catalog["providers"] if row.get("harness")]
    assert len(seats) == 4
    for row in seats:
        response = http.post(
            "/api/agent-chat/sessions",
            json={"surface": "agent", "provider": row["id"], "model": "code:latest"},
        )
        assert response.status_code == 201
        saved = svc.store.get_session(response.json()["session_id"])
        assert (saved.provider, saved.model) == (row["id"], "code:latest")
        assert saved.permission_mode == row["default_permission_mode"]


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


def test_fork_copies_whole_turns_without_pointing_at_a_mutable_conversation(client):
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
    assert not copy.vendor_session
    kinds = [e["kind"] for e in svc.store.list_events(copy.session_id)]
    assert kinds == ["user_message", "turn_started", "assistant_text", "turn_finished"]
    # Even advancing the parent before the first send cannot affect a nested fork.
    svc.store.append_event(src.session_id, make_event("turn_finished", {"turn_id": "t2"}))
    again = http.post(f"/api/agent-chat/sessions/{copy.session_id}/fork", json={})
    nested = svc.store.get_session(again.json()["session_id"])
    assert not nested.vendor_session
    assert svc.store.list_events(nested.session_id) == svc.store.list_events(copy.session_id)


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
    assert not latest_session.vendor_session
    assert [m.content for m in thread_sessions.fork_messages(
        svc.store.list_events(latest_session.session_id)
    )] == ["turn one", "answer one", "turn two", "answer two"]

    count_before = len(svc.store.list_sessions(surface="agent"))
    bad = http.post(
        f"/api/agent-chat/sessions/{src.session_id}/fork", json={"up_to_turn_id": "missing"}
    )
    assert bad.status_code == 400
    assert len(svc.store.list_sessions(surface="agent")) == count_before


def test_fork_capability_covers_all_cli_acp_and_api_runners(client):
    from dodaios.agent_chat.runner_cli.plans import CLI_RUNNERS

    for runner in (*CLI_RUNNERS, "api"):
        cap = thread_sessions.fork_capability_for_runner(runner)
        assert cap["supported"] is True
        assert cap["at_turn"] is True
        assert cap["native"] is False
        assert cap["mode"] == ("replay" if runner == "api" else "transcript")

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


def test_fork_earlier_turn_allowed_while_newer_turn_is_running(client):
    http, svc = client
    src = svc.store.create_session(
        provider="claude-api", model="m", effort="", cwd="", title="Multi turn", surface="agent"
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
        ("user_message", {"text": "turn three"}),
        ("turn_started", {"turn_id": "t3"}),
    ):
        svc.store.append_event(src.session_id, make_event(kind, payload))
    svc._running[src.session_id] = SimpleNamespace(task=None)  # noqa: SLF001 — simulate active turn

    # Whole-thread fork still waits for the active turn; in-flight turn id is rejected.
    whole = http.post(f"/api/agent-chat/sessions/{src.session_id}/fork", json={})
    assert whole.status_code == 409
    inflight = http.post(
        f"/api/agent-chat/sessions/{src.session_id}/fork", json={"up_to_turn_id": "t3"}
    )
    assert inflight.status_code == 400

    # Forking an earlier completed turn (2 prompts ago) succeeds without touching the live CLI.
    earlier = http.post(
        f"/api/agent-chat/sessions/{src.session_id}/fork", json={"up_to_turn_id": "t1"}
    )
    assert earlier.status_code == 201
    copy = svc.store.get_session(earlier.json()["session_id"])
    assert copy is not None
    assert copy.forked_from == src.session_id
    assert not copy.vendor_session
    texts = [
        e["payload"].get("text")
        for e in svc.store.list_events(copy.session_id)
        if e["kind"] in ("user_message", "assistant_text")
    ]
    assert texts == ["turn one", "answer one"]


def _git_ok(repo, *args):
    import subprocess

    res = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert res.returncode == 0, f"git {args} failed: {res.stderr or res.stdout}"
    return res.stdout.strip()


@pytest.mark.parametrize(("asked_by", "ran"), [({}, True), ({ASSISTANT_CALL_HEADER: "1"}, False)])
def test_only_the_person_starts_the_repositorys_setup_in_a_new_worktree(
    client, approved_chat_folder, asked_by, ran
):
    from pathlib import Path

    http, svc = client
    repo = approved_chat_folder
    _git_ok(repo, "init")
    _git_ok(repo, "config", "user.name", "Test")
    _git_ok(repo, "config", "user.email", "test@example.com")
    _git_ok(repo, "commit", "--allow-empty", "-m", "initial")
    (repo / "dodaios.json").write_text('{"setup": ["echo x> setup-ran"]}', encoding="utf-8")
    src = svc.store.create_session(
        provider="claude-api", model="m", effort="", cwd=str(repo), title="Launch", surface="agent"
    )
    handed = {"provider": "claude-api", "mode": "new_thread"}
    for call, body in (("fork", {}), ("handover", handed)):
        made = http.post(
            f"/api/agent-chat/sessions/{src.session_id}/{call}",
            json={"worktree": True, "name": f"by-{call}", **body},
            headers=asked_by,
        )
        assert made.status_code in (200, 201), made.text
        cwd = made.json().get("cwd") or made.json()["session"]["cwd"]
        assert Path(cwd).name == f"by-{call}"
        assert (Path(cwd) / "setup-ran").exists() is ran, call


def test_fork_earlier_turn_into_worktree_restores_checkpoint_without_touching_source(
    client, approved_chat_folder
):
    from pathlib import Path

    from dodaios.agentic_ide.turn_checkpoints import capture_turn_checkpoint

    http, svc = client
    repo = approved_chat_folder
    _git_ok(repo, "init")
    _git_ok(repo, "config", "user.name", "Test")
    _git_ok(repo, "config", "user.email", "test@example.com")
    (repo / "app.txt").write_text("v1\n", encoding="utf-8")
    _git_ok(repo, "add", "app.txt")
    _git_ok(repo, "commit", "-m", "initial")
    c1 = _git_ok(repo, "rev-parse", "HEAD")

    src = svc.store.create_session(
        provider="claude-api", model="m", effort="", cwd=str(repo), title="Launch", surface="agent"
    )
    for kind, payload in (
        ("user_message", {"text": "setup"}),
        ("turn_started", {"turn_id": "t1"}),
        ("assistant_text", {"turn_id": "t1", "text": "done setup"}),
        ("turn_finished", {"turn_id": "t1", "status": "done"}),
    ):
        svc.store.append_event(src.session_id, make_event(kind, payload))

    # End of turn 1: modified tracked file + untracked note.
    (repo / "app.txt").write_text("v2-from-t1\n", encoding="utf-8")
    (repo / "t1_note.txt").write_text("note-from-t1\n", encoding="utf-8")
    # ... and one behind a content filter that only this repository defines.
    _git_ok(repo, "config", "filter.own.clean", "tr a-z A-Z")
    (repo / ".git" / "info" / "attributes").write_text("*.key filter=own\n", encoding="utf-8")
    (repo / "t1.key").write_text("from-t1\n", encoding="utf-8")
    assert capture_turn_checkpoint(repo, src.session_id, "t1") is not None

    # Turn 2 advances HEAD, removes t1_note.txt, and adds t2_extra.txt.
    (repo / "app.txt").write_text("v3-from-t2\n", encoding="utf-8")
    (repo / "t1_note.txt").unlink()
    (repo / "t2_extra.txt").write_text("from-t2\n", encoding="utf-8")
    _git_ok(repo, "add", "-A")
    _git_ok(repo, "commit", "-m", "turn 2 commit")
    for kind, payload in (
        ("user_message", {"text": "marketing"}),
        ("turn_started", {"turn_id": "t2"}),
        ("assistant_text", {"turn_id": "t2", "text": "done marketing"}),
        ("turn_finished", {"turn_id": "t2", "status": "done"}),
        ("user_message", {"text": "more marketing"}),
        ("turn_started", {"turn_id": "t3"}),
    ):
        svc.store.append_event(src.session_id, make_event(kind, payload))
    assert capture_turn_checkpoint(repo, src.session_id, "t2") is not None

    # Turn 3 is currently running and editing files in the original repo.
    (repo / "app.txt").write_text("v4-t3-wip\n", encoding="utf-8")
    svc._running[src.session_id] = SimpleNamespace(task=None)  # noqa: SLF001

    res = http.post(
        f"/api/agent-chat/sessions/{src.session_id}/fork",
        json={"up_to_turn_id": "t1", "worktree": True, "name": "fork-from-t1"},
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["checkpoint_restored"] is True
    assert body["worktree_branch"] == "fork-from-t1"
    assert body["not_restored"] == ["t1.key"]

    wt = Path(body["cwd"])
    assert wt.is_dir() and wt != repo
    # Branch starts cleanly on c1 (no synthetic turn-checkpoint commit in git log).
    assert _git_ok(wt, "rev-parse", "HEAD") == c1
    assert _git_ok(wt, "log", "-1", "--format=%s") == "initial"
    assert (wt / "app.txt").read_text(encoding="utf-8") == "v2-from-t1\n"
    assert (wt / "t1_note.txt").read_text(encoding="utf-8") == "note-from-t1\n"
    assert not (wt / "t2_extra.txt").exists()

    # Original working folder is completely untouched.
    assert (repo / "app.txt").read_text(encoding="utf-8") == "v4-t3-wip\n"
    assert (repo / "t2_extra.txt").exists()


def test_fork_earlier_turn_into_worktree_works_on_unborn_repo_with_checkpoint(
    client, approved_chat_folder
):
    from pathlib import Path

    from dodaios.agentic_ide.turn_checkpoints import capture_turn_checkpoint

    http, svc = client
    repo = approved_chat_folder
    _git_ok(repo, "init")

    src = svc.store.create_session(
        provider="claude-api", model="m", effort="", cwd=str(repo), title="Unborn", surface="agent"
    )
    for kind, payload in (
        ("user_message", {"text": "init docs"}),
        ("turn_started", {"turn_id": "t1"}),
        ("assistant_text", {"turn_id": "t1", "text": "created docs"}),
        ("turn_finished", {"turn_id": "t1", "status": "done"}),
        ("user_message", {"text": "next step"}),
        ("turn_started", {"turn_id": "t2"}),
    ):
        svc.store.append_event(src.session_id, make_event(kind, payload))

    (repo / "README.md").write_text("v1\n", encoding="utf-8")
    assert capture_turn_checkpoint(repo, src.session_id, "t1") is not None

    # Turn 2 changes files while still unborn and running.
    (repo / "README.md").write_text("v2-running\n", encoding="utf-8")
    (repo / "later.md").write_text("later\n", encoding="utf-8")
    svc._running[src.session_id] = SimpleNamespace(task=None)  # noqa: SLF001

    res = http.post(
        f"/api/agent-chat/sessions/{src.session_id}/fork",
        json={"up_to_turn_id": "t1", "worktree": True, "name": "unborn-t1"},
    )
    assert res.status_code == 201, res.text
    wt = Path(res.json()["cwd"])
    assert (wt / "README.md").read_text(encoding="utf-8") == "v1\n"
    assert not (wt / "later.md").exists()
    assert (repo / "README.md").read_text(encoding="utf-8") == "v2-running\n"
    assert (repo / "later.md").exists()


def test_split_fork():
    assert thread_sessions.split_fork(None) == (None, None)
    assert thread_sessions.split_fork("abc") == ("abc", None)
    assert thread_sessions.split_fork(f"{thread_sessions.FORK_PREFIX}src") == (None, "src")
    assert thread_sessions.split_fork(thread_sessions.FORK_PREFIX) == (None, None)


def test_clean_vendor_session():
    assert thread_sessions.clean_vendor_session("claude-cli", f" {UUID} ") == UUID
    assert thread_sessions.clean_vendor_session("codex-cli", f" {UUID} ") == UUID
    assert thread_sessions.clean_vendor_session("anything", "  ") == ""
    with pytest.raises(ValueError, match="existing session is supported for") as exc:
        thread_sessions.clean_vendor_session("gemini-cli", UUID)
    assert f"{runner_label('claude-cli')} and {runner_label('codex-cli')}" in str(exc.value)
    with pytest.raises(ValueError, match="not a valid session id"):
        thread_sessions.clean_vendor_session("claude-cli", "not-a-uuid")
