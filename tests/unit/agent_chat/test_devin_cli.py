"""Devin over ACP: what must be settled before a message is sent, and its login.

Every turn runs through the real planner and CLI pump; only the ``devin``
program is replaced, by the scripted agent in ``tests/fakes``.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios import devin_auth
from dodaios.agent_chat import dodaios_harness
from dodaios.agent_chat import runner_cli as rc
from dodaios.agent_chat.runner_api import TurnHandle
from dodaios.agent_chat.runner_cli.base import _REMOTE_PLANNING
from dodaios.agent_chat.store import AgentChatSession

_AGENT = Path(__file__).resolve().parents[2] / "fakes" / "fake_acp_agent.py"

#: What ``devin acp`` (2026.4.29 and 3000.15.14) answered to ``session/new``.
MODES = {
    "currentModeId": "accept-edits",
    "availableModes": [
        {"id": "accept-edits", "name": "Code"},
        {"id": "ask", "name": "Ask"},
        {"id": "plan", "name": "Plan"},
        {"id": "bypass", "name": "Bypass Permissions"},
    ],
}


def _models(current: str, *values: tuple[str, str], grouped: bool = False) -> list[dict[str, Any]]:
    options: list[dict[str, Any]] = [{"value": v, "name": n} for v, n in values]
    if grouped:
        options = [{"group": "all", "name": "All", "options": options}]
    return [
        {"id": "mode", "category": "mode", "type": "select", "currentValue": "accept-edits"},
        {
            "id": "model",
            "category": "model",
            "type": "select",
            "currentValue": current,
            "options": options,
        },
    ]


@pytest.fixture(autouse=True)
def _signed_in(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A scripted Devin and a made-up login; the real ones are never touched."""
    monkeypatch.delenv("WINDSURF_API_KEY", raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    login = tmp_path / "data" / "devin" / "credentials.toml"
    login.parent.mkdir(parents=True)
    login.write_text("made-up", encoding="utf-8")
    monkeypatch.setattr(rc, "devin_argv_prefix", lambda: [sys.executable, str(_AGENT)])
    monkeypatch.setenv("FAKE_ACP_STORE", str(tmp_path / "store.json"))
    monkeypatch.setenv("FAKE_ACP_LOG", str(tmp_path / "frames.jsonl"))
    monkeypatch.setenv("FAKE_ACP_SESSION", json.dumps({"modes": MODES}))


def _turn(
    tmp_path: Path,
    text: str = "hello",
    *,
    mode: str = "bypass",
    model: str = "",
    resume: str | None = None,
) -> SimpleNamespace:
    events: list[dict[str, Any]] = []
    asked: list[str] = []

    async def emit(event: dict[str, Any]) -> None:
        events.append(event)

    async def ask(call_id: str, name: str, args: dict[str, Any], summary: str) -> str:
        asked.append(name)
        return "deny"

    session = AgentChatSession(
        session_id="thread-1",
        title="Thread",
        provider="devin",
        model=model,
        effort="",
        cwd=str(tmp_path),
        permission_mode=mode,
        vendor_session=resume,
        created_ms=0,
        updated_ms=0,
        message_count=0,
        preview="",
        surface="agent",
    )

    async def run() -> str | None:
        handle = TurnHandle(
            session=session,
            turn_id="turn-1",
            emit=emit,
            request_approval=ask,
            cancel=asyncio.Event(),
        )
        return await rc.run_cli_turn(handle, text, "devin-cli")

    vendor = asyncio.run(run())
    log = tmp_path / "frames.jsonl"
    lines = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    frames = [json.loads(line) for line in lines]
    return SimpleNamespace(
        vendor=vendor,
        events=events,
        asked=asked,
        frames=frames,
        methods=[frame.get("method") for frame in frames],
        finished=next(e["payload"] for e in events if e["kind"] == "turn_finished"),
        texts=[e["payload"]["text"] for e in events if e["kind"] == "assistant_text"],
    )


def _params(turn: SimpleNamespace, method: str) -> dict[str, Any]:
    return next(frame["params"] for frame in turn.frames if frame.get("method") == method)


# ------------------------------------------------------------- permission mode


@pytest.mark.parametrize("mode", ["plan", "bypass"])
def test_the_mode_is_confirmed_before_the_message_is_sent(tmp_path: Path, mode: str) -> None:
    turn = _turn(tmp_path, mode=mode)
    assert turn.finished["status"] == "done", turn.finished
    assert turn.methods == ["initialize", "session/new", "session/set_mode", "session/prompt"]
    assert _params(turn, "session/set_mode")["modeId"] == mode


def test_a_session_already_in_the_mode_is_not_switched(tmp_path: Path) -> None:
    turn = _turn(tmp_path, mode="accept-edits")
    assert turn.methods == ["initialize", "session/new", "session/prompt"]


def test_a_refused_mode_sends_nothing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("FAKE_ACP_ERRORS", json.dumps({"session/set_mode": -32602}))
    turn = _turn(tmp_path, mode="plan")
    assert turn.finished["status"] == "error"
    assert "not sent" in turn.finished["error"]
    assert "session/prompt" not in turn.methods


@pytest.mark.parametrize("session", [{}, {"modes": None}, {"modes": {"availableModes": []}}])
def test_a_mode_the_agent_does_not_offer_sends_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, session: dict[str, Any]
) -> None:
    monkeypatch.setenv("FAKE_ACP_SESSION", json.dumps(session))
    turn = _turn(tmp_path, mode="plan")
    assert turn.finished["status"] == "error"
    assert "session/prompt" not in turn.methods


def test_a_resumed_conversation_gets_its_mode_too(tmp_path: Path) -> None:
    (tmp_path / "store.json").write_text(json.dumps({"quiet-fern": ["before"]}), encoding="utf-8")
    turn = _turn(tmp_path, mode="plan", resume="quiet-fern")
    assert turn.vendor == "quiet-fern"
    assert turn.methods == ["initialize", "session/load", "session/set_mode", "session/prompt"]
    assert "replayed answer" not in turn.texts


def test_plan_refuses_and_every_other_mode_asks_the_person(tmp_path: Path) -> None:
    plan = _turn(tmp_path, "ASK now", mode="plan")
    assert (plan.asked, plan.texts) == ([], ["permission: no"])


@pytest.mark.parametrize("mode", ["accept-edits", "bypass"])
def test_what_still_asks_is_never_answered_for_the_person(tmp_path: Path, mode: str) -> None:
    # In bypass only an organisation's own rule asks.
    turn = _turn(tmp_path, "ASK now", mode=mode)
    assert turn.asked == ["terminal"]
    assert turn.texts == ["permission: no"]


def test_an_agent_that_leaves_plan_mode_is_stopped(tmp_path: Path) -> None:
    turn = _turn(tmp_path, "LEAVEMODE", mode="plan")
    assert turn.finished["status"] == "error"
    assert "left the permission mode 'plan'" in turn.finished["error"]
    assert turn.methods[-1] == "session/cancel"


def test_a_mode_message_before_the_prompt_stops_nothing() -> None:
    from dodaios.agent_runtimes.acp import AcpTurn

    written: list[dict[str, Any]] = []

    async def write(frame: dict[str, Any]) -> None:
        written.append(frame)

    turn = AcpTurn("t", "/work", "hi", mode="plan", auto_deny=True)
    update = {"sessionUpdate": "current_mode_update", "currentModeId": "accept-edits"}
    frame = {"method": "session/update", "params": {"update": update}}
    asyncio.run(turn.on_message(frame, SimpleNamespace(write=write)))
    assert turn.status == "done" and written == []


def test_a_leftover_permission_variable_is_not_passed_on(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("DEVIN_PERMISSION_MODE", "dangerous")
    plan = _plan(tmp_path, permission_mode="plan")
    assert "DEVIN_PERMISSION_MODE" not in plan.env


# ----------------------------------------------------------------------- model


def _plan(tmp_path: Path, **changes: Any) -> Any:
    wanted: dict[str, Any] = {
        "prompt": "hello",
        "cwd": tmp_path,
        "model": "",
        "effort": "",
        "permission_mode": "bypass",
        "resume": None,
    }
    return rc.plan_devin(**(wanted | changes))


def test_the_model_travels_in_the_environment_and_the_message_never_on_argv(
    tmp_path: Path,
) -> None:
    plan = _plan(tmp_path, model="opus", prompt="a private message")
    assert plan.env["DEVIN_MODEL"] == "opus"
    assert plan.argv == [sys.executable, str(_AGENT), "acp"]


@pytest.mark.parametrize("grouped", [False, True])
def test_an_exact_model_is_set_before_the_mode(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, grouped: bool
) -> None:
    options = _models("swe-1-6", ("swe-1-6", "SWE"), ("gpt-9", "GPT 9"), grouped=grouped)
    session = {"modes": MODES, "configOptions": options}
    monkeypatch.setenv("FAKE_ACP_SESSION", json.dumps(session))
    # Set again although the session already had it: a new model may reset it.
    turn = _turn(tmp_path, mode="accept-edits", model="gpt-9")
    assert turn.methods[2:] == [
        "session/set_config_option",
        "session/set_mode",
        "session/prompt",
    ]
    sent = _params(turn, "session/set_config_option")
    assert (sent["configId"], sent["value"]) == ("model", "gpt-9")


@pytest.mark.parametrize(
    "options",
    [
        _models("claude-opus-9", ("claude-opus-9", "Claude 9"), ("swe-1", "SWE")),
        _models("MODEL_17", ("MODEL_17", "Claude Opus 9"), ("swe-1", "SWE")),
        # A signed-out session lists none: nothing to compare with.
        _models("swe-1-6-fast"),
    ],
)
def test_a_family_name_accepts_its_own_models(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, options: list[dict[str, Any]]
) -> None:
    session = {"modes": MODES, "configOptions": options}
    monkeypatch.setenv("FAKE_ACP_SESSION", json.dumps(session))
    turn = _turn(tmp_path, model="opus")
    assert turn.finished["status"] == "done", turn.finished
    assert "session/set_config_option" not in turn.methods


def test_a_model_the_account_does_not_have_sends_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session = {"modes": MODES, "configOptions": _models("swe-1", ("swe-1", "SWE"))}
    monkeypatch.setenv("FAKE_ACP_SESSION", json.dumps(session))
    turn = _turn(tmp_path, model="opus")
    assert turn.finished["status"] == "error"
    assert "opus" in turn.finished["error"]
    assert "session/prompt" not in turn.methods


def test_another_family_in_a_running_conversation_starts_a_new_one(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "store.json").write_text(json.dumps({"quiet-fern": ["before"]}), encoding="utf-8")
    session = {"modes": MODES, "configOptions": _models("swe-1", ("swe-1", "SWE"))}
    monkeypatch.setenv("FAKE_ACP_SESSION", json.dumps(session))
    turn = _turn(tmp_path, model="opus", resume="quiet-fern")
    # The old conversation got no message; a new one was opened for this model.
    assert turn.methods.count("session/load") == turn.methods.count("session/new") == 1
    assert turn.methods.index("session/load") < turn.methods.index("session/new")
    assert "session/prompt" not in turn.methods


def test_an_error_about_a_model_is_no_lost_conversation() -> None:
    # Otherwise the message would be sent, and paid for, a second time.
    assert not rc.turn._resume_was_lost("The model does not exist", "devin-cli")
    assert rc.turn._resume_was_lost("ACP session not found: unknown id", "devin-cli")


# ---------------------------------------------------------- login and the rest


def test_without_a_login_devin_is_not_started(tmp_path: Path) -> None:
    devin_auth.credentials_path().unlink()
    turn = _turn(tmp_path)
    assert turn.finished["status"] == "error"
    assert "Connect" in turn.finished["error"]
    assert turn.frames == []


@pytest.mark.parametrize("method", ["session/new", "session/prompt"])
def test_an_expired_login_says_how_to_sign_in(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, method: str
) -> None:
    monkeypatch.setenv("FAKE_ACP_ERRORS", json.dumps({method: -32000}))
    turn = _turn(tmp_path)
    assert turn.finished["status"] == "error"
    assert "Connect" in turn.finished["error"]


def test_an_expired_login_keeps_the_conversation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("FAKE_ACP_ERRORS", json.dumps({"session/load": -32000}))
    turn = _turn(tmp_path, resume="quiet-fern")
    assert "Connect" in turn.finished["error"]
    assert "session/new" not in turn.methods


def test_devin_does_not_run_on_another_computer(tmp_path: Path) -> None:
    token = _REMOTE_PLANNING.set(True)
    try:
        with pytest.raises(rc.CliUnavailable, match="this computer only"):
            _plan(tmp_path)
    finally:
        _REMOTE_PLANNING.reset(token)


def test_a_thinking_agent_has_no_time_limit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert _plan(tmp_path).acp.idle_limit is False


@pytest.mark.parametrize("http", [True, False])
def test_dodaios_tools_go_only_to_a_devin_that_can_use_them(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, http: bool
) -> None:
    monkeypatch.setattr(dodaios_harness, "endpoint", lambda: "http://127.0.0.1:1/mcp")
    monkeypatch.setattr(dodaios_harness, "control_key", lambda: "made-up")
    identity = dodaios_harness.Identity("jarvis:1", "who", "who")

    # Both a plain coding thread and an identity turn mount the shared Dodaios MCP hub,
    # gated on Devin advertising HTTP MCP support during ACP initialize.
    thread_plan = _plan(tmp_path)
    assert "made-up" not in " ".join(thread_plan.argv)
    thread_plan.acp._take_initialize({"agentCapabilities": {"mcpCapabilities": {"http": http}}})
    assert len(thread_plan.acp._session_params()["mcpServers"]) == int(http)

    plan = _plan(tmp_path, identity=identity)
    assert "made-up" not in " ".join(plan.argv)
    plan.acp._take_initialize({"agentCapabilities": {"mcpCapabilities": {"http": http}}})
    servers = plan.acp._session_params()["mcpServers"]
    assert len(servers) == int(http)
    if http:
        header_names = {h["name"] for h in servers[0]["headers"]}
        assert dodaios_harness.HEADER_NAME in header_names


def test_the_login_is_read_by_presence_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    service = devin_auth.DevinAuthService()
    monkeypatch.setattr(service.__class__, "_binary", lambda self: "/opt/devin")
    status = service.status()
    assert (status.connected, status.mode) == (True, "subscription")
    assert "made-up" not in json.dumps(status.to_dict())
    devin_auth.credentials_path().write_text("", encoding="utf-8")
    assert service.status().connected is False
    monkeypatch.setenv("WINDSURF_API_KEY", "made-up")
    status = service.status()
    assert (status.connected, status.mode) == (True, "api_key")
    assert "made-up" not in json.dumps(status.to_dict())
    monkeypatch.setattr(service.__class__, "_binary", lambda self: None)
    assert service.status().installed is False


@pytest.mark.parametrize(
    ("code", "still_there", "ok"),
    [(0, False, True), (0, True, False), (1, False, False)],
)
def test_a_sign_out_is_reported_only_when_it_happened(
    monkeypatch: pytest.MonkeyPatch, code: int, still_there: bool, ok: bool
) -> None:
    def run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        assert argv[1:] == ["auth", "logout"]
        assert "creationflags" in kwargs
        if not still_there:
            devin_auth.credentials_path().unlink()
        return subprocess.CompletedProcess(argv, code, "", "")

    monkeypatch.setattr(devin_auth.DevinAuthService, "_binary", lambda self: "/opt/devin")
    monkeypatch.setattr(devin_auth.subprocess, "run", run)
    assert devin_auth.DevinAuthService().logout_blocking()[0] is ok


@pytest.mark.parametrize(
    ("platform", "expected"),
    [
        ("win32", ("roaming", "devin")),
        ("linux", ("share", "devin")),
        ("darwin", ("share", "devin")),
    ],
)
def test_the_login_file_is_found_on_every_system(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, platform: str, expected: tuple[str, ...]
) -> None:
    monkeypatch.setattr(devin_auth, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    wanted = tmp_path.joinpath(*expected, "credentials.toml")
    assert devin_auth.credentials_path() == wanted
    assert os.fspath(wanted)


def test_the_routes_start_no_sign_in_without_devin(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi import HTTPException

    from dodaios.ui.web import devin_routes

    monkeypatch.setattr(devin_auth.DevinAuthService, "_binary", lambda self: None)
    assert asyncio.run(devin_routes.devin_status())["installed"] is False
    assert asyncio.run(devin_routes.devin_test())["ok"] is False
    with pytest.raises(HTTPException) as missing:
        asyncio.run(devin_routes.devin_login())
    assert missing.value.status_code == 409
