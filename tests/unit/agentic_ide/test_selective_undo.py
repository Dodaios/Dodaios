"""The real chat loop, history, Git plumbing and web routes with a scripted local runner."""

from __future__ import annotations

import asyncio
import os
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agentic_ide import selective_undo
from dodaios.agentic_ide.change_history import history, safe_path
from dodaios.agentic_ide.turn_changes import Change, ChangeError, edits, inverse
from dodaios.agentic_ide.turn_checkpoints import TurnStart, capture_turn_checkpoint
from dodaios.ui.web.checkpoint_routes import router
from tests.unit.agent_chat.send_rig import Rig
from tests.unit.agentic_ide.test_turn_checkpoints import _git, _init_repo


async def sample(rig: Rig) -> tuple[str, str]:
    repo = _init_repo(Path(rig.cwd))
    app = repo / "app.py"
    app.write_bytes(b"theme = 'sand'\r\nsize = 12\r\nregion = 'west'\r\nlimit = 10\r\n")
    _git(repo, "add", "app.py")
    app.write_bytes(app.read_bytes() + b"draft = True\r\n")
    (repo / "private.txt").write_text("unrelated", encoding="utf-8")
    _git(repo, "config", "filter.own.clean", "tr a-z A-Z")
    (repo / ".git" / "info" / "attributes").write_text("*.key filter=own\n", encoding="utf-8")
    session = rig.session()

    async def work(call: Any) -> None:
        content = app.read_bytes()
        if call.prompt.startswith("Switch"):
            content = content.replace(b"sand", b"ocean").replace(b"10", b"20")
            (repo / "a.key").write_text("behind a filter\n", encoding="utf-8")
            reply = "Switched the theme to ocean and raised the limit to 20."
        elif call.prompt.startswith("Increase"):
            content = content.replace(b"12", b"16")
            reply = "Increased the type size to 16."
        else:
            content += b"cache = True\r\n"
            reply = "Enabled caching."
        app.write_bytes(content)
        await call.handle.emit(
            make_event(
                "assistant_text",
                {
                    "turn_id": call.handle.turn_id,
                    "message_id": call.handle.turn_id,
                    "text": reply,
                },
            )
        )

    rig.on_run = work
    first = await rig.turn(session, "Switch to the ocean theme and double the limit.")
    app.write_bytes(app.read_bytes().replace(b"west", b"north"))
    await rig.turn(session, "Increase the type size.")
    await rig.turn(session, "Enable caching.")
    return session.session_id, first


@pytest.fixture
def example(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    rig = Rig(monkeypatch, tmp_path / "workspace")
    try:
        sid, first = asyncio.run(sample(rig))
        app = FastAPI()
        app.include_router(router)
        app.state.agent_chat = rig.svc
        with TestClient(app) as client:
            yield rig, client, f"/api/agent-chat/sessions/{sid}/checkpoints/{first}/changes"
    finally:
        rig.close()


def test_turn_undo_redo_and_reopen(example, tmp_path):
    rig, client, url = example
    repo = Path(rig.cwd)
    path = repo / "app.py"
    original = path.read_bytes()
    staged = _git(repo, "diff", "--cached")
    assert "sand" in staged
    result = client.get(url)
    assert result.status_code == 200, result.text
    files = result.json()["files"]
    assert [file["path"] for file in files] == ["app.py"]
    assert result.json()["left_out"] == ["a.key"]
    assert [edit["added"].strip() for edit in files[0]["edits"]] == [
        "theme = 'ocean'",
        "limit = 20",
    ]
    selected = {"selected": ["0.0"]}
    preview = client.post(url + "/preview", json=selected).json()
    assert "+theme = 'sand'" in preview["files"][0]["patch"]
    assert path.read_bytes() == original
    apply = {**selected, "token": preview["token"], "state": preview["state"]}
    assert client.post(url + "/apply", json={**apply, "selected": ["0.1"]}).status_code == 409
    assert path.read_bytes() == original
    done = client.post(url + "/apply", json=apply)
    assert done.status_code == 200, done.text
    assert path.read_bytes() == original.replace(b"ocean", b"sand")
    assert client.post(url + "/apply", json=apply).status_code == 409
    entries = [
        event["payload"]
        for event in rig.stored(rig.sids[0])
        if event["kind"] == "notice" and event["payload"].get("kind") == "turn_edit"
    ]
    assert entries == [
        {
            "kind": "turn_edit",
            "turn_id": url.split("/")[-2],
            "action": done.json()["action"],
            "redo": True,
            "count": 1,
            "file": "app.py",
        }
    ]

    # Load a fresh service and a fresh connection from the durable event log.
    db = tmp_path / "chat.db"
    sid = rig.sids[0]
    with rig.store._lock:
        with sqlite3.connect(db) as copy:
            rig.store._conn.backup(copy)
        copy.close()
    store = AgentChatStore(db)
    try:
        client.app.state.agent_chat = AgentChatService(store)
        assert len(store.list_events_of(sid, ["turn_finished"])) == 3
        action = client.get(url).json()["actions"][0]
        assert action["id"] == done.json()["action"]
        assert store.list_events_of(sid, ["notice"])[-1]["payload"] == entries[0]
        path.write_bytes(b"# later\r\n" + path.read_bytes())
        redo = {**selected, "source": action["id"]}
        assert client.get(url, params={"source": action["id"]}).json()["redo"]
        again = client.post(url + "/preview", json=redo).json()
        applied = client.post(url + "/apply", json={**redo, "token": again["token"]})
        assert applied.status_code == 200, applied.text
        latest = store.list_events_of(sid, ["notice"])[-1]["payload"]
        assert latest["action"] == applied.json()["action"] and not latest["redo"]
        assert path.read_bytes() == b"# later\r\n" + original
        assert _git(repo, "diff", "--cached") == staged
        assert (repo / "private.txt").read_text() == "unrelated"
        assert len(rig.calls) == 3
    finally:
        store.close()


def test_a_left_out_name_that_is_no_utf8_is_shown(example, monkeypatch):
    _rig, client, url = example
    name = "\udcff.key"  # how Python reads such a byte
    monkeypatch.setattr("dodaios.ui.web.checkpoint_routes.left_out_files", lambda *_: {name})
    assert client.get(url).json()["left_out"] == ["?.key"]


def test_overlap_cancel_resolution_stale_and_redo(example):
    rig, client, url = example
    repo = Path(rig.cwd)
    path = repo / "app.py"
    original = path.read_bytes().replace(b"ocean", b"forest")
    path.write_bytes(original)
    refs = _git(repo, "show-ref")
    selection = {"selected": ["0.0", "0.1"]}
    preview = client.post(url + "/preview", json=selection).json()
    assert not preview["token"]
    assert preview["conflicts"][0]["current"].strip() == "theme = 'forest'"
    assert path.read_bytes() == original
    assert _git(repo, "show-ref") == refs
    assert client.post(url + "/apply", json={**selection, "token": "0" * 64}).status_code == 409
    assert path.read_bytes() == original
    for choice in ("keep", "restore", "edit:theme = 'sky'\n"):
        body = {**selection, "state": preview["state"], "decisions": {"0.0": choice}}
        decision = client.post(url + "/preview", json=body).json()
        assert decision["token"] and not decision["conflicts"]
        assert path.read_bytes() == original
    path.write_bytes(original + b"# race\r\n")
    stale = client.post(url + "/apply", json={**body, "token": decision["token"]})
    assert stale.status_code == 409 and stale.json()["detail"] == "stale"
    assert path.read_bytes() == original + b"# race\r\n"
    assert client.post(url + "/preview", json=body).status_code == 409
    path.write_bytes(original)
    done = client.post(url + "/apply", json={**body, "token": decision["token"]})
    assert done.status_code == 200
    assert path.read_bytes() == original.replace(b"forest", b"sky").replace(b"20", b"10")
    action = done.json()["action"]
    path.write_bytes(path.read_bytes().replace(b"sky", b"new"))
    redo = client.post(url + "/preview", json={**selection, "source": action}).json()
    assert not redo["token"] and "forest" in redo["conflicts"][0]["restore"]


def test_line_selection_and_ambiguous_context():
    change = Change("x", "a\nb\nc\n", "a\nB\nC\n")
    first = edits(change, 0)[:1]
    assert inverse(change, first, "head\na\nB\nC\n", {}, []) == "head\na\nb\nC\n"
    conflicts: list[dict[str, Any]] = []
    current = "a\nB\nC\na\nB\nC\n"
    assert inverse(change, first, current, {}, conflicts) == current
    assert conflicts[0]["manual"]
    for before, after in (("a\n", "a\nb\nc\n"), ("a\nb\nc\n", "a\n")):
        change = Change("x", before, after)
        assert inverse(change, edits(change, 0), after, {}, []) == before


def test_overlap_between_runners_is_not_attributed(tmp_path):
    repo = _init_repo(tmp_path)
    a, b = TurnStart(), TurnStart()
    try:
        a.capture(str(repo))
        b.capture(str(repo))
        (repo / "app.py").write_text("edited")
        for key, start in (("a", a), ("b", b)):
            cp = capture_turn_checkpoint(repo, "id", key, start)
            assert cp and not cp.before
    finally:
        a.close()
        b.close()


def test_failed_history_save_rolls_back(example, monkeypatch):
    rig, client, url = example
    file = Path(rig.cwd) / "app.py"
    original = file.read_bytes()
    selected = {"selected": ["0.0"]}
    token = client.post(url + "/preview", json=selected).json()["token"]

    def fail(*args):
        raise OSError("storage full")

    monkeypatch.setattr(selective_undo.History, "save", fail)
    assert client.post(url + "/apply", json={**selected, "token": token}).status_code == 409
    assert file.read_bytes() == original
    assert not client.get(url).json()["actions"]


def test_new_file_lines_deletion_and_multi_file_revalidation(tmp_path):
    repo = _init_repo(tmp_path)
    start = TurnStart()
    added, deleted = repo / "added.py", repo / "app.py"
    _git(repo, "config", "core.autocrlf", "true")
    original = b"print('v1')\r\n"
    deleted.write_bytes(original)
    _git(repo, "add", "app.py")
    try:
        start.capture(str(repo))
        added.write_bytes(b"first\nsecond\n")
        deleted.unlink()
        (repo / "image.bin").write_bytes(b"test\0image")
        cp = capture_turn_checkpoint(repo, "session", "turn", start)
    finally:
        start.close()
    assert cp and cp.before
    book = history(str(repo), "session", "turn", cp.to_dict(), "turn")
    assert [item.path for item in book.changes] == ["added.py", "app.py", "image.bin"]
    assert book.changes[-1].blocked
    added.write_bytes(b"first\nsecond\nlater\n")
    preview = selective_undo.plan(book, ["0.0", "1.0"], {}, "")
    assert preview.updates[0].after == "second\nlater\n"
    assert preview.updates[1].after == original.decode()
    deleted.write_bytes(b"another writer\n")
    with pytest.raises(ChangeError, match="stale"):
        preview.apply(book, preview.token())
    assert added.read_bytes() == b"first\nsecond\nlater\n"
    assert deleted.read_bytes() == b"another writer\n"
    with pytest.raises(ChangeError):
        selective_undo.plan(book, ["2.0"], {}, "")
    deleted.unlink()
    added.write_bytes(b"first\nsecond\n")
    undo = selective_undo.plan(book, ["0.0", "0.1", "1.0"], {}, "")
    receipt = undo.apply(book, undo.token())
    assert not added.exists() and deleted.read_bytes() == original
    redo = history(str(repo), "session", "turn", cp.to_dict(), receipt)
    plan = selective_undo.plan(redo, ["0.0", "1.0"], {}, "")
    plan.apply(redo, plan.token())
    assert added.read_bytes() == b"first\nsecond\n" and not deleted.exists()


def test_refuse_untrusted_paths_and_duplicate_or_moved_line(tmp_path):
    for name in ("../other", "nested/../../other", ".git/config", ".env", "C:/file"):
        with pytest.raises(ChangeError):
            safe_path(tmp_path, tmp_path, name)
    # Held back from copies to another computer; here the person sees and undoes the change.
    for name in ("dev.env", "token.json", "secrets.toml"):
        assert safe_path(tmp_path, tmp_path, name) == tmp_path / name
    change = Change("x", "top\nold\nend\n", "top\nnew\nend\n")
    for current in ("top\nmanual\nend\nnew\n", "top\nnew\nnew\nend\n", None):
        conflicts = []
        assert inverse(change, edits(change, 0), current, {}, conflicts) == current
        assert conflicts


def test_only_the_original_local_checkout_may_write(example):
    rig, client, url = example
    selected = {"selected": ["0.0"]}
    token = client.post(url + "/preview", json=selected).json()["token"]
    apply = {**selected, "token": token}
    sid = rig.sids[0]
    rig.store.update_session(sid, permission_mode="plan")
    assert client.post(url + "/apply", json=apply).status_code == 403
    rig.store.update_session(sid, permission_mode="ask")
    start = TurnStart()
    try:
        start.capture(rig.cwd)
        assert client.post(url + "/apply", json=apply).json()["detail"] == "busy"
    finally:
        start.close()
    rig.store.update_session(sid, computer_id="elsewhere")
    assert client.post(url + "/apply", json=apply).status_code == 404
    assert b"ocean" in (Path(rig.cwd) / "app.py").read_bytes()


def test_multi_line_insert_and_delete_do_not_consume_the_following_line():
    short = "header\nfooter\n"
    long = "header\nfirst\nsecond\nfooter\n"
    for before, after, partial in (
        (short, long, "header\nsecond\nfooter\n"),
        (long, short, "header\nfirst\nfooter\n"),
    ):
        change = Change("x", before, after)
        all_edits = edits(change, 0)
        assert len(all_edits) == 2
        assert inverse(change, all_edits[:1], after, {}, []) == partial
        assert inverse(change, all_edits, after, {}, []) == before


def test_same_size_edit_in_one_timestamp_tick_is_checkpointed(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "core.trustctime", "false")
    _git(repo, "config", "core.checkStat", "minimal")
    app = repo / "app.py"
    stamp = (1_700_000_000, 1_700_000_000)
    app.write_bytes(b"v1\n")
    os.utime(app, stamp)
    _git(repo, "add", "app.py")
    index = repo / ".git" / "index"
    os.utime(index, stamp)
    staged = index.read_bytes()
    start = TurnStart()
    try:
        start.capture(str(repo))
        app.write_bytes(b"v2\n")
        os.utime(app, stamp)
        cp = capture_turn_checkpoint(repo, "session", "turn", start)
    finally:
        start.close()
    assert cp and cp.files_changed == 1
    assert _git(repo, "show", f"{cp.before}:app.py") == "v1\n"
    assert _git(repo, "show", f"{cp.commit}:app.py") == "v2\n"
    assert index.read_bytes() == staged
    assert index.stat().st_mtime == stamp[1]


def test_new_ignore_rule_and_nested_repository_protect_later_work(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    start = TurnStart()
    local = repo / "local notes.txt"
    nested = repo / "sub" / "app.py"
    try:
        start.capture(str(repo))
        nested.parent.mkdir()
        nested.write_bytes(b"nested file\n")
        local.write_bytes(b"turn edit\n")
        cp = capture_turn_checkpoint(repo, "s", "t", start)
    finally:
        start.close()
    assert cp and cp.before
    book = history(str(repo), "s", "t", cp.to_dict(), "turn")
    preview = selective_undo.plan(book, ["0.0"], {}, "")
    (repo / ".gitignore").write_bytes(b"local notes.txt\n")
    with pytest.raises(ChangeError, match="unsupported"):
        preview.apply(book, preview.token())
    (nested.parent / ".git").mkdir()
    blocked = history(str(repo), "s", "t", cp.to_dict(), "turn")
    assert len(blocked.changes) == 2
    assert all(c.blocked and c.after is None for c in blocked.changes)
    assert local.read_bytes() == b"turn edit\n" and nested.read_bytes() == b"nested file\n"


def test_new_commit_invalidates_preview_even_with_unchanged_files(example):
    rig, client, url = example
    selected = {"selected": ["0.0"]}
    preview = client.post(url + "/preview", json=selected).json()
    path = Path(rig.cwd) / "app.py"
    original = path.read_bytes()
    _git(Path(rig.cwd), "commit", "--allow-empty", "-m", "New checkout state")
    response = client.post(url + "/apply", json={**selected, "token": preview["token"]})
    assert response.status_code == 409 and response.json()["detail"] == "stale"
    assert path.read_bytes() == original
    assert not client.get(url).json()["actions"]
