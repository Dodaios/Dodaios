"""A coding thread moves between machines and clouds: what it keeps, and when."""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat import runner_cli, thread_moves
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatSession, AgentChatStore
from dodaios.agentic_ide import remote
from dodaios.computers.service import ComputerError
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.ui.web import agent_chat_routes

UUID = "11111111-2222-3333-4444-555555555555"


def _session(**kw: Any) -> SimpleNamespace:
    base = {
        "computer_id": "",
        "vendor_session": UUID,
        "pending_move": "",
        "conversation_on": "",
    }
    return SimpleNamespace(**{**base, **kw})


# --------------------------------------------------------------- move_fields


def test_a_move_between_machines_keeps_a_file_conversation() -> None:
    up = thread_moves.move_fields(_session(), "vps-1", "claude-cli")
    assert up == {"computer_id": "vps-1", "pending_move": "", "conversation_on": "here"}
    down = thread_moves.move_fields(_session(computer_id="vps-1"), "", "codex-cli")
    assert down == {"computer_id": "", "pending_move": "", "conversation_on": "vps-1"}
    # Moved on before a turn ran: the file is still where it first was.
    on = thread_moves.move_fields(
        _session(computer_id="vps-1", conversation_on="here"), "vps-2", "claude-cli"
    )
    assert on["conversation_on"] == "here"


def test_moving_back_to_the_holder_before_a_turn_carries_nothing() -> None:
    back = thread_moves.move_fields(
        _session(computer_id="vps-1", conversation_on="here"), "", "claude-cli"
    )
    assert back == {"computer_id": "", "pending_move": "", "conversation_on": ""}


@pytest.mark.parametrize(
    ("runner", "vendor", "target"),
    [
        ("kimi-cli", UUID, "vps-1"),  # its conversation is not a file the app carries
        ("claude-cli", "fork:" + UUID, "vps-1"),  # a pending fork reads its source here
        ("claude-cli", UUID, "cloud"),  # a cloud session is another conversation
    ],
)
def test_other_moves_start_a_new_conversation(runner: str, vendor: str, target: str) -> None:
    fields = thread_moves.move_fields(_session(vendor_session=vendor), target, runner)
    assert fields["vendor_session"] == "" and fields["conversation_on"] == ""
    assert thread_moves.conversation_after(fields, _session()) == "fresh"


def test_a_cloud_session_that_continues_locally_is_teleported_here() -> None:
    cloud = _session(computer_id="cloud", vendor_session="session_01ABC")
    fields = thread_moves.move_fields(cloud, "", "claude-cli")
    assert fields["vendor_session"] == "teleport:session_01ABC"
    assert thread_moves.conversation_after(fields, cloud) == "teleport"
    # A portal URL names the same session.
    url = _session(computer_id="cloud", vendor_session="https://claude.ai/code/session_01ABC/")
    assert thread_moves.move_fields(url, "", "claude-cli")["vendor_session"] == (
        "teleport:session_01ABC"
    )
    # Codex Cloud has no way to bring its task's conversation here.
    codex = _session(computer_id="cloud", vendor_session="task_e_1")
    assert thread_moves.move_fields(codex, "", "codex-cli")["vendor_session"] == ""
    # Nor does a cloud session going to another computer.
    assert thread_moves.move_fields(cloud, "vps-1", "claude-cli")["vendor_session"] == ""


def test_back_to_the_cloud_before_the_teleport_ran_keeps_the_cloud_session() -> None:
    here = _session(computer_id="", vendor_session="teleport:session_01ABC")
    assert thread_moves.move_fields(here, "cloud", "claude-cli")["vendor_session"] == (
        "session_01ABC"
    )


def test_picking_the_current_place_only_drops_a_waiting_move() -> None:
    assert thread_moves.move_fields(_session(computer_id="vps-1"), "vps-1", "claude-cli") == {}
    waiting = _session(computer_id="vps-1", pending_move="here")
    assert thread_moves.move_fields(waiting, "vps-1", "claude-cli") == {"pending_move": ""}


# --------------------------------------------------------------- the route


class _Computers:
    def get(self, computer_id: str) -> Any:
        if computer_id not in {"vps-1", "vps-2"}:
            raise ComputerError("This computer does not exist.", status=404)
        return SimpleNamespace(
            id=computer_id, name=computer_id.upper(), enabled=True,
            health=SimpleNamespace(status="online"),
        )


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("dodaios.agent_chat.service._claude_cli_installed", lambda: True)
    monkeypatch.setattr("dodaios.computers.service.get_service", lambda: _Computers())
    app = FastAPI()
    app.include_router(agent_chat_routes.router)
    svc = AgentChatService(AgentChatStore(tmp_path / "chat.db"))
    app.state.agent_chat = svc
    return TestClient(app), svc


def _agent_thread(svc: AgentChatService) -> AgentChatSession:
    return svc.store.create_session(
        provider="claude-api", model="", effort="", cwd="", surface="agent"
    )


def _on(store: AgentChatStore, computer_id: str) -> AgentChatSession:
    return store.create_session(
        provider="claude-api", model="", effort="", cwd="", computer_id=computer_id
    )


def _stored(store: AgentChatStore, session_id: str) -> AgentChatSession:
    session = store.get_session(session_id)
    assert session is not None
    return session


def _notices(svc: AgentChatService, session_id: str) -> list[dict[str, Any]]:
    return [
        e["payload"]
        for e in svc.store.list_events(session_id)
        if e["kind"] == "notice" and e["payload"].get("kind") == thread_moves.MOVED_NOTICE_KIND
    ]


def test_an_idle_thread_moves_at_once_and_says_so(client) -> None:
    http, svc = client
    s = _agent_thread(svc)
    svc.store.update_session(s.session_id, vendor_session=UUID)
    res = http.patch(f"/api/agent-chat/sessions/{s.session_id}", json={"computer_id": "vps-1"})
    assert res.status_code == 200
    body = res.json()
    assert (body["computer_id"], body["vendor_session"], body["conversation_on"]) == (
        "vps-1",
        UUID,
        "here",
    )
    [notice] = _notices(svc, s.session_id)
    assert (notice["phase"], notice["to_kind"], notice["to_name"], notice["conversation"]) == (
        "moved",
        "computer",
        "VPS-1",
        "kept",
    )


def test_a_move_picked_while_the_agent_works_waits_for_its_answer(client, monkeypatch) -> None:
    http, svc = client
    s = _agent_thread(svc)
    svc.store.update_session(s.session_id, vendor_session=UUID)
    monkeypatch.setattr(svc, "is_running", lambda _sid: True)
    url = f"/api/agent-chat/sessions/{s.session_id}"
    res = http.patch(url, json={"computer_id": "vps-1"})
    assert res.status_code == 200
    assert (res.json()["computer_id"], res.json()["pending_move"]) == ("", "vps-1")
    assert _notices(svc, s.session_id) == []
    # Picking where it already is takes the waiting move back.
    assert http.patch(url, json={"computer_id": ""}).json()["pending_move"] == ""
    http.patch(url, json={"computer_id": "vps-2"})

    # The turn ends: the move is made, with the conversation the turn left.
    svc.store.keep_vendor_session(svc.store.get_session(s.session_id), "after-turn")
    monkeypatch.setattr(svc, "is_running", lambda _sid: False)
    asyncio.run(svc._make_waiting_move(s.session_id))
    moved = svc.store.get_session(s.session_id)
    assert (moved.computer_id, moved.pending_move, moved.vendor_session) == (
        "vps-2",
        "",
        "after-turn",
    )
    assert moved.conversation_on == "here"
    [notice] = _notices(svc, s.session_id)
    assert notice["to_name"] == "VPS-2" and notice["conversation"] == "kept"


def test_a_waiting_move_to_a_computer_that_left_is_dropped(client) -> None:
    _http, svc = client
    s = _agent_thread(svc)
    svc.store.update_session(s.session_id, pending_move="gone-box")
    asyncio.run(svc._make_waiting_move(s.session_id))
    after = svc.store.get_session(s.session_id)
    assert (after.computer_id, after.pending_move) == ("", "")
    [notice] = _notices(svc, s.session_id)
    assert notice["phase"] == "dropped"


def test_a_waiting_move_is_made_before_the_next_turn_after_a_restart(client, monkeypatch) -> None:
    _http, svc = client
    s = _agent_thread(svc)
    svc.store.update_session(s.session_id, pending_move="vps-1")

    async def refuse(_st: Any) -> bool:
        return True  # stop after the session was read: the move is what counts here

    monkeypatch.setattr(svc, "_send_admit", refuse)
    asyncio.run(svc.send(s.session_id, "go on"))
    assert svc.store.get_session(s.session_id).computer_id == "vps-1"


def test_a_cloud_thread_continues_here_by_teleport(client) -> None:
    http, svc = client
    s = svc.store.create_session(
        provider="claude-api", model="", effort="", cwd="", surface="agent", computer_id="cloud"
    )
    svc.store.update_session(s.session_id, vendor_session="session_01ABC")
    res = http.patch(f"/api/agent-chat/sessions/{s.session_id}", json={"computer_id": ""})
    assert res.json()["vendor_session"] == "teleport:session_01ABC"
    [notice] = _notices(svc, s.session_id)
    assert (notice["to_kind"], notice["conversation"]) == ("here", "teleport")


def test_the_catalog_names_the_cloud_that_continues_locally() -> None:
    from dodaios.agent_chat.runner_cli.cloud import cloud_capability_dict

    claude, codex = cloud_capability_dict("claude-cli"), cloud_capability_dict("codex-cli")
    assert claude is not None and codex is not None
    assert claude["continues_locally"] is True
    assert codex["continues_locally"] is False


def test_a_new_conversation_id_settles_where_the_conversation_is(tmp_path: Path) -> None:
    store = AgentChatStore(tmp_path / "chat.db")
    s = _on(store, "vps-1")
    store.update_session(s.session_id, conversation_on="here")
    store.keep_vendor_session(_stored(store, s.session_id), "new-id")
    assert _stored(store, s.session_id).conversation_on == ""


# --------------------------------------------------------------- the next turn


def _handle(store: AgentChatStore, session_id: str) -> SimpleNamespace:
    events: list[dict[str, Any]] = []

    async def emit(event: dict[str, Any]) -> None:
        events.append(event)

    return SimpleNamespace(
        session=store.get_session(session_id),
        turn_id="t1",
        emit=emit,
        events=events,
        control_service=SimpleNamespace(store=store),
    )


@pytest.fixture
def copies(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    done: list[tuple[str, ...]] = []

    async def bring(runner: str, conversation: str, source: str, _cwd: Path, _home: Any) -> bool:
        done.append(("here", runner, conversation, source))
        return source != "dead-box"

    async def send(
        runner: str, conversation: str, target: str, _cwd: Path, _home: Any, thread_id: str
    ) -> bool:
        assert thread_id
        done.append(("there", runner, conversation, target))
        return True

    monkeypatch.setattr(thread_moves, "_bring_here", bring)
    monkeypatch.setattr(thread_moves, "_send_there", send)
    monkeypatch.setattr(runner_cli.base, "_carry_thread_conversation", lambda *_a: None)
    return done


def test_the_next_turn_brings_the_conversation_and_settles(tmp_path: Path, copies) -> None:
    store = AgentChatStore(tmp_path / "chat.db")
    s = store.create_session(provider="claude-api", model="", effort="", cwd="", computer_id="")
    store.update_session(s.session_id, vendor_session=UUID, conversation_on="vps-1")
    handle = _handle(store, s.session_id)
    got = asyncio.run(thread_moves.carry_for_turn(handle, "claude-cli", UUID, cwd=tmp_path))
    assert got == UUID
    assert copies == [("here", "claude-cli", UUID, "vps-1")]
    assert _stored(store, s.session_id).conversation_on == ""


def test_from_one_computer_to_another_goes_through_this_one(tmp_path: Path, copies) -> None:
    store = AgentChatStore(tmp_path / "chat.db")
    s = _on(store, "vps-2")
    store.update_session(s.session_id, vendor_session=UUID, conversation_on="vps-1")
    handle = _handle(store, s.session_id)
    assert asyncio.run(thread_moves.carry_for_turn(handle, "codex-cli", UUID, cwd=tmp_path)) == UUID
    assert copies == [("here", "codex-cli", UUID, "vps-1"), ("there", "codex-cli", UUID, "vps-2")]


def test_a_failed_copy_starts_fresh_with_the_handover(tmp_path: Path, copies) -> None:
    store = AgentChatStore(tmp_path / "chat.db")
    s = store.create_session(provider="claude-api", model="", effort="", cwd="", computer_id="")
    store.update_session(s.session_id, vendor_session=UUID, conversation_on="dead-box")
    handle = _handle(store, s.session_id)
    assert (
        asyncio.run(thread_moves.carry_for_turn(handle, "claude-cli", UUID, cwd=tmp_path)) is None
    )
    [notice] = handle.events
    assert notice["payload"]["phase"] == "carry_failed"
    assert _stored(store, s.session_id).conversation_on == ""


def test_a_turn_without_a_conversation_only_settles(tmp_path: Path, copies) -> None:
    store = AgentChatStore(tmp_path / "chat.db")
    s = store.create_session(provider="claude-api", model="", effort="", cwd="", computer_id="")
    store.update_session(s.session_id, conversation_on="vps-1")
    handle = _handle(store, s.session_id)
    assert (
        asyncio.run(thread_moves.carry_for_turn(handle, "claude-cli", None, cwd=tmp_path)) is None
    )
    assert copies == [] and _stored(store, s.session_id).conversation_on == ""


# --------------------------------------------------------------- teleport and folders


def test_the_claude_planner_teleports_a_cloud_session_here(monkeypatch) -> None:
    monkeypatch.setattr(runner_cli, "claude_argv_prefix", lambda: ["claude"])
    plan = runner_cli.plan_claude(
        prompt="go on",
        cwd=Path("."),
        model="",
        effort="",
        permission_mode="",
        resume="teleport:session_01ABC",
    )
    assert plan.argv[plan.argv.index("--teleport") + 1] == "session_01ABC"
    assert "--resume" not in plan.argv and "--session-id" not in plan.argv
    # The id the CLI continues under comes from its first stream line.
    assert plan.vendor_session is None


class _Pool:
    async def home(self) -> str:
        return "/home/me"


_POOL = cast(Any, _Pool())


def test_a_conversation_is_filed_where_the_code_will_be(tmp_path: Path) -> None:
    repo = tmp_path / "proj"
    (repo / "pkg").mkdir(parents=True)
    subprocess.run(
        ["git", "init", "-q", str(repo)], check=True, creationflags=NO_WINDOW_CREATIONFLAGS
    )
    top = remote.remote_folder_for("/home/me", repo.resolve())
    assert asyncio.run(remote.remote_folder_of(_POOL, repo / "pkg")) == f"{top}/pkg"
    assert asyncio.run(remote.remote_folder_of(_POOL, repo)) == top
    loose = tmp_path / "loose"
    loose.mkdir()
    assert asyncio.run(remote.remote_folder_of(_POOL, loose)) == remote.remote_folder_for(
        "/home/me", loose
    )
