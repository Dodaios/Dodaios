"""The Agentic IDE's thread layout: the backend pieces it reads.

A thread is an agent-chat session on the IDE's own surface. Its list row is
named by the title the coding CLI gave the conversation itself (unless the
person renamed it), it reports waiting approvals, its diff panel reads the
thread's folder — a worktree no workspace has open included — and its
terminal drawer opens a shell in that folder.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import time
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agentic_ide import cli_title, thread_folders
from dodaios.ui.web import workspace_routes
from dodaios.ui.web.agent_chat_routes import router as chat_router
from dodaios.ui.web.agentic_ide_git_routes import router as git_router


@pytest.fixture(autouse=True)
def _fresh_titles(monkeypatch):
    monkeypatch.setattr(cli_title, "RECHECK_S", 0.0)
    cli_title.reset_for_tests()
    yield
    cli_title.reset_for_tests()


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row) + "\n")


def _settled(agent: str, sid: str, expected: str) -> str:
    """The thread title once the background read caught up (it never blocks the list)."""
    deadline = time.monotonic() + 3.0
    title = cli_title.session_title(agent, sid)
    while title != expected and time.monotonic() < deadline:
        time.sleep(0.02)
        title = cli_title.session_title(agent, sid)
    return title


# ------------------------------------------------------------ CLI titles


def test_a_thread_takes_claude_s_own_title_from_its_seat_s_folder(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(cli_title, "_account_home", lambda agent, account: tmp_path)
    sid = "6f1c2d1e-0000-4000-8000-000000000001"
    transcript = tmp_path / "projects" / "C--repo" / f"{sid}.jsonl"
    _write_jsonl(transcript, [{"type": "user", "message": "fix the login test"}])
    assert _settled("claude", sid, "") == ""

    _write_jsonl(transcript, [{"type": "ai-title", "aiTitle": "Fix login test"}])
    assert _settled("claude", sid, "Fix login test") == "Fix login test"

    _write_jsonl(transcript, [{"type": "custom-title", "customTitle": "Login fix"}])
    assert _settled("claude", sid, "Login fix") == "Login fix"


def test_a_thread_takes_codex_s_thread_name(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(cli_title, "_account_home", lambda agent, account: tmp_path)
    _write_jsonl(
        tmp_path / "session_index.jsonl", [{"id": "thread-1", "thread_name": "Speed up the build"}]
    )
    # The first read answers from the (empty) cache at once; the record lands next.
    assert _settled("codex", "thread-1", "Speed up the build") == "Speed up the build"


def test_a_thread_takes_grok_build_s_own_session_summary(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(cli_title, "_account_home", lambda agent, account: tmp_path)
    sid = "562e6e6d-896f-4921-8f07-78ac3cf449e8"
    folder = tmp_path / "sessions" / "C%3A%5Crepo" / sid
    folder.mkdir(parents=True)
    (folder / "summary.json").write_text(
        json.dumps({"info": {"id": sid}, "session_summary": "PR 1191 shader pets"}),
        encoding="utf-8",
    )
    assert _settled("grok-build", sid, "PR 1191 shader pets") == "PR 1191 shader pets"


def test_a_thread_takes_glm_s_own_title_from_claude_transcript(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(cli_title, "_account_home", lambda agent, account: tmp_path)
    sid = "7f1c2d1e-0000-4000-8000-000000000002"
    transcript = tmp_path / "projects" / "C--repo" / f"{sid}.jsonl"
    _write_jsonl(transcript, [{"type": "ai-title", "aiTitle": "Audit GLM endpoints"}])
    assert _settled("glm", sid, "Audit GLM endpoints") == "Audit GLM endpoints"


def test_a_thread_takes_opencode_s_own_title_and_ignores_placeholders(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(cli_title, "_account_home", lambda agent, account: tmp_path)
    db = tmp_path / "opencode.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE session (id TEXT PRIMARY KEY, title TEXT)")
    con.execute(
        "INSERT INTO session (id, title) VALUES (?, ?)",
        ("ses_placeholder", "New session - 2026-12-09T15:46:22.738Z"),
    )
    con.execute(
        "INSERT INTO session (id, title) VALUES (?, ?)",
        ("ses_child", "Child session - 2026-12-09T15:46:22.738Z"),
    )
    con.execute(
        "INSERT INTO session (id, title) VALUES (?, ?)",
        ("ses_real", "PR 2048: Check model switch context"),
    )
    con.commit()
    con.close()

    assert _settled("opencode", "ses_placeholder", "") == ""
    assert _settled("opencode", "ses_child", "") == ""
    assert (
        _settled("opencode", "ses_real", "PR 2048: Check model switch context")
        == "PR 2048: Check model switch context"
    )

    # Once OpenCode replaces the timestamp placeholder with a real title, it is picked up.
    con = sqlite3.connect(db)
    con.execute(
        "UPDATE session SET title = ? WHERE id = ?",
        ("Inspect sidebar title flicker", "ses_placeholder"),
    )
    con.commit()
    con.close()
    assert (
        _settled("opencode", "ses_placeholder", "Inspect sidebar title flicker")
        == "Inspect sidebar title flicker"
    )


def test_a_thread_takes_antigravity_s_own_title(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(cli_title, "_account_home", lambda agent, account: tmp_path)
    sid = "9acf4021-ea31-42aa-bfed-4233a1f0f847"
    cache = tmp_path / "antigravity-cli" / "cache"
    cache.mkdir(parents=True)
    rows = {"conversations": {sid: {"summary": {"ID": sid, "Title": "Git Push Run"}}}}
    (cache / "conversation_metadata.json").write_text(json.dumps(rows), encoding="utf-8")
    assert _settled("antigravity", sid, "Git Push Run") == "Git Push Run"


def test_a_thread_falls_back_to_antigravity_summary_db_and_never_uses_preview(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(cli_title, "_account_home", lambda agent, account: tmp_path)
    root = tmp_path / "antigravity-cli"
    root.mkdir(parents=True)
    db = root / "conversation_summaries.db"
    con = sqlite3.connect(db)
    con.execute(
        "CREATE TABLE conversation_summaries "
        "(conversation_id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '', "
        "preview TEXT NOT NULL DEFAULT '')"
    )
    con.execute(
        "INSERT INTO conversation_summaries (conversation_id, title, preview) VALUES (?, ?, ?)",
        ("agy-named", "Fix thread header", "raw first prompt"),
    )
    con.execute(
        "INSERT INTO conversation_summaries (conversation_id, title, preview) VALUES (?, ?, ?)",
        ("agy-headless", "", "<jarvis_turn_settings>"),
    )
    con.commit()
    con.close()

    assert _settled("antigravity", "agy-named", "Fix thread header") == "Fix thread header"
    assert _settled("antigravity", "agy-headless", "") == ""


def test_a_thread_takes_antigravity_s_annotation_pbtxt_title(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(cli_title, "_account_home", lambda agent, account: tmp_path)
    sid = "80d93e99-09e9-447b-8133-9abc47f716da"
    ann_dir = tmp_path / "antigravity-cli" / "annotations"
    ann_dir.mkdir(parents=True)
    (ann_dir / f"{sid}.pbtxt").write_text('title:"Fix \\"Dark\\" Mode Toggle"\n', encoding="utf-8")
    assert _settled("antigravity", sid, 'Fix "Dark" Mode Toggle') == 'Fix "Dark" Mode Toggle'
    assert cli_title.read_session_title_now("antigravity", sid) == 'Fix "Dark" Mode Toggle'


def test_a_thread_takes_kimi_s_state_title_and_ignores_new_session(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(cli_title, "_account_home", lambda agent, account: tmp_path)
    bucket = tmp_path / "sessions" / "wd_repo_1234"
    (bucket / "session_blank").mkdir(parents=True)
    (bucket / "session_blank" / "state.json").write_text(
        json.dumps({"title": "New Session"}), encoding="utf-8"
    )
    (bucket / "session_named").mkdir(parents=True)
    (bucket / "session_named" / "state.json").write_text(
        json.dumps({"title": "Audit Kimi tool schema"}), encoding="utf-8"
    )
    assert _settled("kimi", "session_blank", "") == ""
    assert _settled("kimi", "session_named", "Audit Kimi tool schema") == "Audit Kimi tool schema"


def test_a_thread_takes_cursor_s_store_db_name_and_ignores_placeholders(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(cli_title, "_account_home", lambda agent, account: tmp_path)

    def _seed(chat_id: str, name: str) -> None:
        folder = tmp_path / "chats" / "ws_hash" / chat_id
        folder.mkdir(parents=True)
        con = sqlite3.connect(folder / "store.db")
        con.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
        hex_payload = json.dumps({"name": name}).encode("utf-8").hex()
        con.execute("INSERT INTO meta (key, value) VALUES ('0', ?)", (hex_payload,))
        con.commit()
        con.close()

    _seed("chat_blank", "New Agent")
    _seed("chat_named", "Refactor auth guard")
    assert _settled("cursor", "chat_blank", "") == ""
    assert _settled("cursor", "chat_named", "Refactor auth guard") == "Refactor auth guard"


def test_no_title_for_other_clis_or_unsafe_ids(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(cli_title, "_account_home", lambda agent, account: tmp_path)
    assert cli_title.session_title("unknown", "abc") == ""
    assert cli_title.session_title("claude", "../escape") == ""
    assert cli_title.session_title("claude", "") == ""


# ------------------------------------------------------------ session list


def _chat_app(tmp_path: Path) -> tuple[FastAPI, AgentChatService]:
    service = AgentChatService(
        AgentChatStore(tmp_path / "db.sqlite"), default_cwd=lambda: str(tmp_path)
    )
    app = FastAPI()
    app.include_router(chat_router)
    app.state.agent_chat = service
    return app, service


def test_list_skips_opening_message_lookup_without_a_native_title(tmp_path, monkeypatch):
    app, service = _chat_app(tmp_path)
    store = service.store
    session = store.create_session(
        provider="claude-api", model="", effort="", cwd=str(tmp_path),
        permission_mode="default", surface="agent",
    )
    store.append_event(session.session_id, make_event("user_message", {"text": "Open the report"}))
    checks = []
    original = store.title_is_automatic

    def track(row):
        checks.append(row.session_id)
        return original(row)

    monkeypatch.setattr(store, "title_is_automatic", track)
    with TestClient(app) as client:
        row = client.get("/api/agent-chat/sessions?surface=agent").json()["sessions"][0]
        assert row["title"] == "Open the report" and row["cli_title"] == ""
        assert checks == []
        assert store.set_cli_title(session.session_id, "Report")
        assert checks == [session.session_id]
        checks.clear()
        row = client.get("/api/agent-chat/sessions?surface=agent").json()["sessions"][0]
        assert row["cli_title"] == "Report"
        assert checks == [session.session_id]

    saved = store.get_session(session.session_id)
    assert saved is not None
    saved.pending_handover = "private context"
    public = asdict(saved)
    assert public.pop("cli_title") == "Report"
    assert public.pop("pending_handover") == "private context"
    assert all(value is None or isinstance(value, (str, int)) for value in public.values())
    assert saved.to_dict() == public


def test_the_thread_list_offers_the_cli_title_until_the_person_renames(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(
        cli_title,
        "session_title",
        lambda agent, sid, account="": "Fix login test" if agent == "claude" else "",
    )
    app, service = _chat_app(tmp_path)
    session = service.store.create_session(
        provider="claude-api",
        model="",
        effort="",
        cwd=str(tmp_path),
        permission_mode="default",
        surface="agent",
    )
    service.store.append_event(
        session.session_id, make_event("user_message", {"text": "fix the login test please"})
    )
    service.store.update_session(
        session.session_id, vendor_session="6f1c2d1e-0000-4000-8000-000000000001"
    )

    with TestClient(app) as client:
        row = client.get("/api/agent-chat/sessions?surface=agent").json()["sessions"][0]
        assert row["title"] == "fix the login test please"
        assert row["cli_title"] == "Fix login test"
        assert row["pending_approvals"] == []

        client.patch(
            f"/api/agent-chat/sessions/{session.session_id}", json={"title": "My own name"}
        )
        row = client.get("/api/agent-chat/sessions?surface=agent").json()["sessions"][0]
        assert row["title"] == "My own name"
        assert row["cli_title"] == ""


def test_coding_threads_skip_the_dodaios_titler_while_jarvis_chats_keep_it(
    tmp_path, monkeypatch
) -> None:
    from dodaios.sessions import chat_titles

    seen_ids: list[str] = []

    class _Titler:
        def titles_for(self, requests):
            seen_ids.extend(r.conv_id for r in requests)
            return {(r.kind, r.conv_id): "Dodaios topic title" for r in requests}

    monkeypatch.setattr(chat_titles, "titler_for_state", lambda state: _Titler())
    monkeypatch.setattr(cli_title, "session_title", lambda *args, **kwargs: "")
    app, service = _chat_app(tmp_path)
    agent_session = service.store.create_session(
        provider="claude-api",
        model="",
        effort="",
        cwd=str(tmp_path),
        permission_mode="default",
        surface="agent",
    )
    service.store.append_event(
        agent_session.session_id,
        make_event("user_message", {"text": "Hello, keep the untouched first message"}),
    )
    jarvis_session = service.store.create_session(
        provider="claude-api",
        model="",
        effort="",
        cwd=str(tmp_path),
        permission_mode="",
        surface="jarvis",
    )
    service.store.append_event(
        jarvis_session.session_id,
        make_event("user_message", {"text": "Hello, plan the release checklist"}),
    )

    with TestClient(app) as client:
        agent_row = client.get("/api/agent-chat/sessions?surface=agent").json()["sessions"][0]
        assert agent_row["title"] == "Hello, keep the untouched first message"
        assert agent_row["cli_title"] == ""
        assert seen_ids == []

        jarvis_row = client.get("/api/agent-chat/sessions?surface=jarvis").json()["sessions"][0]
        assert jarvis_row["title"] == "Dodaios topic title"
        assert seen_ids == [jarvis_session.session_id]


def test_single_session_routes_and_snapshot_keep_the_list_title_and_cli_title(
    tmp_path, monkeypatch
) -> None:
    """Clicking a thread opens its WebSocket snapshot; it must carry the same title as the list."""
    from dodaios.sessions import chat_titles

    class _Titler:
        def titles_for(self, requests):
            return {(r.kind, r.conv_id): "Should never touch agent threads" for r in requests}

    monkeypatch.setattr(chat_titles, "titler_for_state", lambda state: _Titler())
    monkeypatch.setattr(cli_title, "session_title", lambda *args, **kwargs: "")
    app, service = _chat_app(tmp_path)
    session = service.store.create_session(
        provider="claude-api",
        model="",
        effort="",
        cwd=str(tmp_path),
        permission_mode="default",
        surface="agent",
    )
    raw = "Hello, I told you before that I want the sidebar thread title to stay put..."
    service.store.append_event(session.session_id, make_event("user_message", {"text": raw}))

    with TestClient(app) as client:
        listed = client.get("/api/agent-chat/sessions?surface=agent").json()["sessions"][0]
        assert listed["title"] == raw
        assert listed["cli_title"] == ""
        assert listed["code"] == session.session_id[:6]

        with client.websocket_connect(f"/api/agent-chat/sessions/{session.session_id}/ws") as ws:
            snap = ws.receive_json()["session"]
        assert snap["title"] == raw
        assert snap["cli_title"] == ""
        assert snap["code"] == session.session_id[:6]

        detail = client.get(f"/api/agent-chat/sessions/{session.session_id}").json()["session"]
        assert detail["title"] == raw
        assert detail["cli_title"] == ""
        assert detail["code"] == session.session_id[:6]

        patched = client.patch(
            f"/api/agent-chat/sessions/{session.session_id}", json={"effort": "low"}
        ).json()
        assert patched["title"] == raw
        assert patched["cli_title"] == ""
        assert patched["code"] == session.session_id[:6]

        # A manual rename stays verbatim and clears any CLI title.
        renamed = client.patch(
            f"/api/agent-chat/sessions/{session.session_id}", json={"title": "Hello custom title"}
        ).json()
        assert renamed["title"] == "Hello custom title"
        assert renamed["cli_title"] == ""

        with client.websocket_connect(f"/api/agent-chat/sessions/{session.session_id}/ws") as ws:
            snap_after = ws.receive_json()["session"]
        assert snap_after["title"] == "Hello custom title"
        assert snap_after["cli_title"] == ""

    # A thread whose coding CLI named its own conversation carries `cli_title` everywhere.
    monkeypatch.setattr(
        cli_title,
        "session_title",
        lambda agent, sid, account="": "Fix login test" if agent == "opencode" else "",
    )
    cli_session = service.store.create_session(
        provider="opencode",
        model="",
        effort="",
        cwd=str(tmp_path),
        permission_mode="default",
        surface="agent",
    )
    service.store.append_event(
        cli_session.session_id, make_event("user_message", {"text": "fix the login test please"})
    )
    service.store.update_session(cli_session.session_id, vendor_session="ses_0001")
    with TestClient(app) as client:
        with client.websocket_connect(
            f"/api/agent-chat/sessions/{cli_session.session_id}/ws"
        ) as ws:
            snap_cli = ws.receive_json()["session"]
        assert snap_cli["title"] == "fix the login test please"
        assert snap_cli["cli_title"] == "Fix login test"
        assert snap_cli["code"] == cli_session.session_id[:6]

        detail_cli = client.get(
            f"/api/agent-chat/sessions/{cli_session.session_id}"
        ).json()["session"]
        assert detail_cli["cli_title"] == "Fix login test"

        patched_cli = client.patch(
            f"/api/agent-chat/sessions/{cli_session.session_id}", json={"effort": "low"}
        ).json()
        assert patched_cli["cli_title"] == "Fix login test"

    # An ACP thread (e.g. Devin) persists its live session_info_update title on the session row,
    # serves it across all endpoints even without a disk index, and drops it on manual rename.
    monkeypatch.setattr(cli_title, "session_title", lambda *args, **kwargs: "")
    acp_session = service.store.create_session(
        provider="devin",
        model="",
        effort="",
        cwd=str(tmp_path),
        permission_mode="bypass",
        surface="agent",
    )
    service.store.append_event(
        acp_session.session_id, make_event("user_message", {"text": "fix the devin sidebar title"})
    )
    assert service.store.set_cli_title(acp_session.session_id, "Fix Devin Sidebar Title") is True
    with TestClient(app) as client:
        rows = client.get("/api/agent-chat/sessions?surface=agent").json()["sessions"]
        acp_row = next(r for r in rows if r["session_id"] == acp_session.session_id)
        assert acp_row["cli_title"] == "Fix Devin Sidebar Title"
        with client.websocket_connect(
            f"/api/agent-chat/sessions/{acp_session.session_id}/ws"
        ) as ws:
            snap_acp = ws.receive_json()["session"]
        assert snap_acp["cli_title"] == "Fix Devin Sidebar Title"

        renamed_acp = client.patch(
            f"/api/agent-chat/sessions/{acp_session.session_id}",
            json={"title": "Manual Devin Name"},
        ).json()
        assert renamed_acp["title"] == "Manual Devin Name"
        assert renamed_acp["cli_title"] == ""
        assert service.store.set_cli_title(acp_session.session_id, "Late CLI Title") is False


def test_cold_disk_titles_sync_on_detail_and_persist_after_background_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Single-session detail reads disk titles immediately; list backfills SQLite async."""
    cli_title.reset_for_tests()
    monkeypatch.setattr(cli_title, "RECHECK_S", 0.0)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    data_dir = tmp_path / "opencode"
    data_dir.mkdir(parents=True)
    db = data_dir / "opencode.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE session (id TEXT PRIMARY KEY, title TEXT)")
    con.execute(
        "INSERT INTO session (id, title) VALUES (?, ?)", ("ses_detail", "Instant Detail Title")
    )
    con.execute("INSERT INTO session (id, title) VALUES (?, ?)", ("ses_list", "Backfilled Title"))
    con.commit()
    con.close()

    app, service = _chat_app(tmp_path)
    detail_session = service.store.create_session(
        provider="opencode",
        model="",
        effort="",
        cwd=str(tmp_path),
        permission_mode="default",
        surface="agent",
    )
    service.store.append_event(
        detail_session.session_id, make_event("user_message", {"text": "check detail title"})
    )
    service.store.update_session(detail_session.session_id, vendor_session="ses_detail")

    list_session = service.store.create_session(
        provider="opencode",
        model="",
        effort="",
        cwd=str(tmp_path),
        permission_mode="default",
        surface="agent",
    )
    service.store.append_event(
        list_session.session_id, make_event("user_message", {"text": "check list backfill"})
    )
    service.store.update_session(list_session.session_id, vendor_session="ses_list")

    with TestClient(app) as client:
        # Cold single-session GET reads disk synchronously and persists into SQLite.
        detail = client.get(f"/api/agent-chat/sessions/{detail_session.session_id}").json()[
            "session"
        ]
        assert detail["cli_title"] == "Instant Detail Title"
        stored_detail = service.store.get_session(detail_session.session_id)
        assert stored_detail is not None and stored_detail.cli_title == "Instant Detail Title"

        # Cold list triggers background read + on_thread_title backfill into SQLite.
        client.get("/api/agent-chat/sessions?surface=agent")
        deadline = time.monotonic() + 2.0
        persisted = ""
        while time.monotonic() < deadline:
            row = service.store.get_session(list_session.session_id)
            if row is not None and row.cli_title:
                persisted = row.cli_title
                break
            time.sleep(0.02)
        assert persisted == "Backfilled Title"


def test_from_terminal_and_handover_decorate_cli_title_and_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Threads created via from-terminal and handover return decorated cli_title and code."""
    from dodaios.agentic_ide import session as ide_session
    from dodaios.agentic_ide.agent_sessions import ResumeHandle

    sid = "11111111-2222-3333-4444-555555555555"
    cli_title.reset_for_tests()
    monkeypatch.setattr(cli_title, "RECHECK_S", 0.0)
    monkeypatch.setattr(
        cli_title,
        "session_title",
        lambda agent, s, account="": "Terminal Topic" if s == sid else "",
    )
    app, service = _chat_app(tmp_path)

    class _FakeTerm:
        agent = "claude"
        resume = ResumeHandle(kind="claude_session", id=sid, captured_at=0.0)
        model = ""
        effort = ""
        permission_mode = "default"
        account = ""

        def cwd(self, folder: str) -> str:
            return folder

    class _FakeRegistry:
        sessions = [SimpleNamespace(folder=str(tmp_path))]

        def _locate(self, name: str, workspace_id: str):
            return self.sessions[0], _FakeTerm()

    monkeypatch.setattr(ide_session, "get_registry", lambda: _FakeRegistry())
    with TestClient(app) as client:
        created = client.post(
            "/api/agent-chat/sessions/from-terminal",
            json={"name": "T1", "workspace_id": "ws1"},
        )
        assert created.status_code == 201
        row = created.json()
        assert row["cli_title"] == "Terminal Topic"
        assert row["code"] == row["session_id"][:6]

        handed = client.post(
            f"/api/agent-chat/sessions/{row['session_id']}/handover",
            json={"provider": "opencode", "mode": "new_thread", "send_now": False},
        )
        assert handed.status_code == 201
        handed_row = handed.json()
        assert "cli_title" in handed_row
        assert handed_row["code"] == handed_row["session_id"][:6]


def test_the_titler_reads_the_person_s_words_of_a_message_with_files(
    tmp_path, monkeypatch
) -> None:
    """A first message with a file still gives an automatic title, never a typed one.

    The store titles the chat from the person's sentence (or the file's name);
    the titler must compare with the same words. Fed the composed prompt, it
    took every such title for one the person typed and never named the chat.
    """
    from dodaios.agent_chat import attachments as chat_attachments
    from dodaios.sessions import chat_titles

    seen: dict[str, chat_titles.TitleRequest] = {}

    class _Titler:
        def titles_for(self, requests):
            seen.update({r.seed: r for r in requests})
            return {}

    monkeypatch.setattr(chat_titles, "titler_for_state", lambda state: _Titler())
    monkeypatch.setattr(cli_title, "session_title", lambda *args, **kwargs: "")
    app, service = _chat_app(tmp_path)
    files = [{"name": "shot.png", "kind": "image"}]

    def chat(typed: str, title: str = "", *, before_the_fix: bool = False) -> str:
        prompt = chat_attachments.compose(typed, chat_attachments.to_analysis(files))
        # A chat from before the fix was named after the prompt written for the model.
        from_prompt = " ".join(prompt.split())[:79].rstrip() + "…"
        session = service.store.create_session(
            provider="claude-api", model="", effort="", cwd=str(tmp_path),
            permission_mode="", surface="jarvis",
            title=from_prompt if before_the_fix else title,
        )
        service.store.append_event(
            session.session_id,
            make_event("user_message", {"text": prompt, "typed": typed, "attachments": files}),
        )
        return from_prompt

    chat("look at this")
    chat("")
    old_title = chat("", before_the_fix=True)
    chat("look at this", title="My own name")

    with TestClient(app) as client:
        client.get("/api/agent-chat/sessions?surface=jarvis")

    def automatic(seed: str) -> bool:
        request = seen[seed]
        openers = [text for role, text in request.loader() if role == "user"]
        assert all("Files the user attached" not in text for text in openers)
        return seed in {request.auto_title(text) for text in openers}

    assert automatic("look at this")
    assert automatic("shot.png")
    assert automatic(old_title)
    assert not automatic("My own name")


def test_the_front_page_list_is_left_alone(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(cli_title, "session_title", lambda *args, **kwargs: "never")
    app, service = _chat_app(tmp_path)
    service.store.create_session(
        provider="claude-api",
        model="",
        effort="",
        cwd=str(tmp_path),
        permission_mode="",
        surface="jarvis",
    )
    monkeypatch.setattr("dodaios.ui.web.agent_chat_routes._title_chats", lambda *args: None)
    with TestClient(app) as client:
        row = client.get("/api/agent-chat/sessions?surface=jarvis").json()["sessions"][0]
        assert "cli_title" not in row


# ------------------------------------------------------------ folder diff


def _git(args: list[str], cwd: Path) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    folder = tmp_path / "repo"
    folder.mkdir()
    _git(["init", "-q"], folder)
    _git(["config", "user.email", "test@example.com"], folder)
    _git(["config", "user.name", "Test"], folder)
    (folder / "app.py").write_text("one\ntwo\n", encoding="utf-8")
    _git(["add", "app.py"], folder)
    _git(["commit", "-q", "-m", "init"], folder)
    return folder


def test_a_thread_s_diff_panel_reads_its_own_folder(repo: Path, monkeypatch) -> None:
    monkeypatch.setattr(thread_folders, "_known_roots", lambda: [repo.resolve()])
    (repo / "app.py").write_text("one\nthree\n", encoding="utf-8")
    (repo / "new.txt").write_text("hello\n", encoding="utf-8")
    app = FastAPI()
    app.include_router(git_router)
    with TestClient(app) as client:
        changes = client.get("/api/agentic-ide/git/changes", params={"folder": str(repo)}).json()
        assert changes["available"] is True
        assert {item["path"]: item["status"] for item in changes["files"]} == {
            "app.py": "modified",
            "new.txt": "untracked",
        }

        diff = client.get(
            "/api/agentic-ide/git/diff", params={"folder": str(repo), "path": "app.py"}
        ).json()
        kinds = [(line["kind"], line["text"]) for hunk in diff["hunks"] for line in hunk["lines"]]
        assert ("del", "two") in kinds and ("add", "three") in kinds

        outside = client.get(
            "/api/agentic-ide/git/diff", params={"folder": str(repo), "path": "../escape.txt"}
        )
        assert outside.status_code == 400


def test_the_folder_routes_read_only_connected_projects(repo: Path, tmp_path: Path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.setattr(thread_folders, "_known_roots", lambda: [project.resolve()])
    app = FastAPI()
    app.include_router(git_router)
    with TestClient(app) as client:
        changes = client.get("/api/agentic-ide/git/changes", params={"folder": str(repo)})
        assert changes.status_code == 403
        diff = client.get(
            "/api/agentic-ide/git/diff", params={"folder": str(repo), "path": "app.py"}
        )
        assert diff.status_code == 403


# ------------------------------------------------------------ title bar badges


def test_a_thread_s_github_and_done_gate_status_read_its_cli_session(
    repo: Path, tmp_path: Path, monkeypatch
) -> None:
    from dodaios.agentic_ide import done_gate_status, github_status

    monkeypatch.setattr(thread_folders, "_known_roots", lambda: [repo.resolve()])
    seen: dict[str, object] = {}

    def board(key, records, *, wait=0):
        seen["key"], seen["records"] = key, records
        return {"panes": {"thread": None}, "refreshing": False}

    def gates(records):
        seen["gates"] = records
        return {"thread": None}

    monkeypatch.setattr(github_status, "board", board)
    monkeypatch.setattr(done_gate_status, "board", gates)
    app, service = _chat_app(tmp_path)
    app.include_router(git_router)
    session = service.store.create_session(
        provider="claude-api",
        model="",
        effort="",
        cwd=str(repo),
        permission_mode="default",
        surface="agent",
    )
    vendor = "6f1c2d1e-0000-4000-8000-000000000002"
    service.store.update_session(session.session_id, vendor_session=vendor)
    with TestClient(app) as client:
        status = client.get(
            "/api/agentic-ide/git/thread-status",
            params={"session_id": session.session_id, "instant": "1"},
        )
        assert status.status_code == 200 and status.json()["panes"] == {"thread": None}
        assert seen["key"] == f"thread:{session.session_id}"
        (record,) = seen["records"]
        assert (record.pane, record.agent, record.session_id) == ("thread", "claude", vendor)
        assert Path(record.folder) == repo.resolve()
        # Its own record is read beside the transcript, and only once it has grown.
        before = record.events_stamp()
        service.store.append_event(
            session.session_id, {"kind": "user_message", "ts_ms": 1, "payload": {"text": "hi"}}
        )
        assert record.events_stamp() > before
        assert record.events()[-1]["kind"] == "user_message"

        gate = client.get(
            "/api/agentic-ide/git/thread-done-gate", params={"session_id": session.session_id}
        )
        assert gate.json() == {"panes": {"thread": None}}
        (gate_record,) = seen["gates"]
        assert gate_record.session_id == vendor

        missing = client.get("/api/agentic-ide/git/thread-status", params={"session_id": "nope"})
        assert missing.status_code == 404


def test_a_thread_outside_a_connected_project_never_has_its_folder_read(
    repo: Path, tmp_path: Path, monkeypatch
) -> None:
    """Another computer's thread, or a removed worktree's: only its own record is left."""
    from dodaios.agentic_ide import github_status

    monkeypatch.setattr(thread_folders, "_known_roots", lambda: [])
    seen: list[str] = []
    board = github_status.board

    def watched(key, records, *, wait=0):
        seen.extend(record.folder for record in records)
        return board(key, records, wait=wait)

    monkeypatch.setattr(github_status, "board", watched)
    app, service = _chat_app(tmp_path)
    app.include_router(git_router)
    session = service.store.create_session(
        provider="claude-api",
        model="",
        effort="",
        cwd=str(repo),
        permission_mode="default",
        surface="agent",
    )
    with TestClient(app) as client:
        status = client.get(
            "/api/agentic-ide/git/thread-status", params={"session_id": session.session_id}
        )
        assert status.json()["panes"] == {"thread": None}
        assert seen == [""]
        gate = client.get(
            "/api/agentic-ide/git/thread-done-gate", params={"session_id": session.session_id}
        )
        assert gate.json() == {"panes": {"thread": None}}


def test_thread_status_persists_verified_prs_across_backend_restart(
    tmp_path: Path, monkeypatch
) -> None:
    """Verified thread PRs stay visible across cache clear / restart and refresh."""
    from datetime import UTC, datetime

    from dodaios.agentic_ide import (
        github_link,
        github_status,
        session_branches,
        session_pull_requests,
    )

    pr_url = "https://github.com/owner/project/pull/91"
    monkeypatch.setattr(thread_folders, "_known_roots", lambda: [])
    monkeypatch.setattr(github_link, "credential", lambda: github_link.Credential("tok", "gh"))

    github_status._boards.clear()
    github_status._pull_slot.cache_clear()
    session_branches._cache.clear()
    session_pull_requests._known.clear()

    db_path = tmp_path / "restart.sqlite"
    app1 = FastAPI()
    service1 = AgentChatService(AgentChatStore(db_path), default_cwd=lambda: str(tmp_path))
    app1.state.agent_chat = service1
    app1.include_router(git_router)

    session = service1.store.create_session(
        provider="claude-api",
        model="",
        effort="",
        cwd=str(tmp_path),
        permission_mode="default",
        surface="agent",
    )
    opened_ms = session.created_ms + 5_000
    created_iso = datetime.fromtimestamp(opened_ms / 1000, UTC).isoformat().replace("+00:00", "Z")

    def fake_graphql(_token, query, variables=None):
        if variables:
            return {
                "data": {
                    "repository": {
                        "pullRequest": {
                            "number": 91,
                            "url": pr_url,
                            "state": "MERGED",
                            "title": "fix: keep PR icons",
                            "headRefName": "fix/pr-icons",
                            "additions": 10,
                            "deletions": 2,
                        }
                    }
                }
            }
        return {
            "data": {
                "r0": {
                    "pullRequest": {
                        "url": pr_url,
                        "createdAt": created_iso,
                    }
                }
            }
        }

    monkeypatch.setattr(github_link, "graphql", fake_graphql)

    service1.store.append_event(
        session.session_id,
        {
            "kind": "tool_call",
            "ts_ms": session.created_ms + 1_000,
            "payload": {"call_id": "c1", "name": "Bash", "input": {"command": "gh pr create"}},
        },
    )
    service1.store.append_event(
        session.session_id,
        {
            "kind": "tool_result",
            "ts_ms": session.created_ms + 10_000,
            "payload": {"call_id": "c1", "output": pr_url, "is_error": False},
        },
    )

    with TestClient(app1) as client1:
        res1 = client1.get(
            "/api/agentic-ide/git/thread-status", params={"session_id": session.session_id}
        ).json()
        assert res1["panes"]["thread"]["number"] == 91
        assert res1["panes"]["thread"]["state"] == "merged"

    # Full backend restart: new store instance, all in-memory caches wiped.
    github_status._boards.clear()
    github_status._pull_slot.cache_clear()
    session_branches._cache.clear()
    session_pull_requests._known.clear()

    app2 = FastAPI()
    service2 = AgentChatService(AgentChatStore(db_path), default_cwd=lambda: str(tmp_path))
    app2.state.agent_chat = service2
    app2.include_router(git_router)

    with TestClient(app2) as client2:
        # Even on instant=1 immediately after restart (before background read finishes),
        # the persisted PR #91 is returned right away.
        instant = client2.get(
            "/api/agentic-ide/git/thread-status",
            params={"session_id": session.session_id, "instant": "1"},
        ).json()
        assert instant["panes"]["thread"]["number"] == 91
        # And after waiting for refresh, it still reports the exact same PR #91.
        refreshed = client2.get(
            "/api/agentic-ide/git/thread-status", params={"session_id": session.session_id}
        ).json()
        assert refreshed["panes"]["thread"]["number"] == 91
        assert refreshed["panes"]["thread"]["state"] == "merged"

    # Clearing or deleting the session clears persisted PRs cleanly.
    service2.store.append_event(
        session.session_id,
        {"kind": "conversation_cleared", "ts_ms": session.created_ms + 20_000, "payload": {}},
    )
    assert service2.store.list_thread_prs(session.session_id) == []


# ------------------------------------------------------------ terminal drawer


def test_the_drawer_terminal_opens_only_inside_a_connected_project(tmp_path: Path, monkeypatch):
    project = tmp_path / "project"
    (project / ".worktrees" / "fix").mkdir(parents=True)
    monkeypatch.setattr(thread_folders, "_known_roots", lambda: [project.resolve()])
    assert workspace_routes._terminal_folder(str(project)) == project.resolve()
    worktree = project / ".worktrees" / "fix"
    assert workspace_routes._terminal_folder(str(worktree)) == worktree.resolve()
    assert workspace_routes._terminal_folder(str(tmp_path)) is None
    assert workspace_routes._terminal_folder("relative/path") is None
    assert workspace_routes._terminal_folder(str(tmp_path / "missing")) is None
    assert workspace_routes._terminal_folder("") is None
    assert workspace_routes._terminal_folder(None) is None
