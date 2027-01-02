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
from dodaios.agent_chat import runner_cli as rc
from dodaios.agent_chat.devin_acp import DevinThreadSettings
from dodaios.agent_chat.runner_api import TurnHandle
from dodaios.agent_chat.store import AgentChatStore
from dodaios.workspace import devin_cli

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
        {
            "id": "mode",
            "category": "mode",
            "type": "select",
            "currentValue": "accept-edits",
            "options": [
                {"value": mode, "name": mode}
                for mode in ("ask", "plan", "accept-edits", "smart", "bypass")
            ],
        },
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
    monkeypatch.setenv("FAKE_ACP_STORE", str(tmp_path / "store.json"))
    monkeypatch.setenv("FAKE_ACP_LOG", str(tmp_path / "frames.jsonl"))
    monkeypatch.setenv("FAKE_ACP_SESSION", json.dumps({"modes": MODES}))
    # Signed in without asking the real CLI; the not-signed-in test overrides.
    monkeypatch.setattr(
        devin_cli, "auth_status", lambda: devin_cli.DevinAccount(signed_in=True)
    )
    monkeypatch.setattr(
        "dodaios.agent_chat.runner_cli.devin.resolve_devin_binary", lambda: "devin"
    )

    real_plan = dict(rc._PLANNERS)["devin-cli"]

    def fake_plan(**kwargs: Any) -> rc.CliPlan:
        described = real_plan(**kwargs)
        described.argv = [sys.executable, str(_AGENT)]
        described.env.update(
            {
                key: os.environ[key]
                for key in ("FAKE_ACP_STORE", "FAKE_ACP_LOG", "FAKE_ACP_SESSION")
                if key in os.environ
            }
        )
        return described

    monkeypatch.setitem(rc._PLANNERS, "devin-cli", fake_plan)


def _turn(
    tmp_path: Path,
    text: str = "hello",
    *,
    mode: str = "bypass",
    model: str = "",
    resume: str | None = None,
    session_mode: str = "",
) -> SimpleNamespace:
    events: list[dict[str, Any]] = []
    asked: list[str] = []

    async def emit(event: dict[str, Any]) -> None:
        events.append(event)

    async def ask(call_id: str, name: str, args: dict[str, Any], summary: str) -> str:
        asked.append(name)
        return "deny"

    store = AgentChatStore(":memory:")
    session = store.create_session(
        provider="devin",
        model=model,
        effort="",
        cwd=str(tmp_path),
        permission_mode=mode,
        session_id="thread-1",
    )
    if resume:
        store.keep_vendor_session(session, resume)
        if session_mode:
            store.save_devin_thread_state("thread-1", session_mode=session_mode)
        session = store.get_session("thread-1")

    async def run() -> str | None:
        handle = TurnHandle(
            session=session,
            turn_id="turn-1",
            emit=emit,
            request_approval=ask,
            cancel=asyncio.Event(),
            control_service=SimpleNamespace(store=store),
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


def _params_all(turn: SimpleNamespace, method: str) -> list[dict[str, Any]]:
    return [frame["params"] for frame in turn.frames if frame.get("method") == method]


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
    assert turn.finished["error"]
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


@pytest.mark.parametrize("mode", ["plan", "accept-edits", "bypass"])
def test_an_approval_request_is_answered_only_by_the_person(tmp_path: Path, mode: str) -> None:
    # Devin's own modes gate the agent; a request that still arrives is the
    # person's to answer, in every mode.
    turn = _turn(tmp_path, "ASK now", mode=mode)
    assert turn.asked == ["terminal"]
    assert turn.texts == ["permission: no"]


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
    store = AgentChatStore(":memory:")
    session = store.create_session(
        provider="devin",
        model=str(changes.pop("model", "") or ""),
        effort="",
        cwd=str(tmp_path),
        permission_mode=str(changes.pop("permission_mode", "bypass") or "bypass"),
    )
    handle = SimpleNamespace(
        session=session,
        turn_id="turn-1",
        control_service=SimpleNamespace(store=store),
        cancel=asyncio.Event(),
    )
    wanted: dict[str, Any] = {
        "prompt": "hello",
        "cwd": tmp_path,
        "resume": None,
        "turn_id": "turn-1",
        "thread": DevinThreadSettings(handle),
    }
    return rc.plan_devin(**(wanted | changes))


def test_the_model_and_message_never_reach_argv_or_env(tmp_path: Path) -> None:
    plan = _plan(tmp_path, model="opus", prompt="a private message")
    assert "a private message" not in " ".join(plan.argv)
    assert "DEVIN_MODEL" not in plan.env
    # The pick reaches the agent through the ACP session's model option.
    assert plan.acp.thread.model() == "opus"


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
    model_sets = [
        p for p in _params_all(turn, "session/set_config_option") if p.get("configId") == "model"
    ]
    assert model_sets == []


def test_a_model_the_account_does_not_have_falls_back_with_a_notice(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session = {"modes": MODES, "configOptions": _models("swe-1", ("swe-1", "SWE"))}
    monkeypatch.setenv("FAKE_ACP_SESSION", json.dumps(session))
    turn = _turn(tmp_path, model="opus")
    assert turn.finished["status"] == "done", turn.finished
    assert "devin_model_fallback" in [
        event["payload"]["kind"] for event in turn.events if event["kind"] == "notice"
    ]
    # No model switch was sent; the prompt still went out on the default.
    model_sets = [
        p for p in _params_all(turn, "session/set_config_option") if p.get("configId") == "model"
    ]
    assert model_sets == []
    assert "session/prompt" in turn.methods


def test_a_resumed_conversation_keeps_its_model_fallback(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "store.json").write_text(json.dumps({"quiet-fern": ["before"]}), encoding="utf-8")
    session = {"modes": MODES, "configOptions": _models("swe-1", ("swe-1", "SWE"))}
    monkeypatch.setenv("FAKE_ACP_SESSION", json.dumps(session))
    turn = _turn(tmp_path, model="opus", resume="quiet-fern", session_mode="bypass")
    # The conversation is kept; only the pick falls back to Devin's default.
    assert turn.vendor == "quiet-fern"
    assert "session/load" in turn.methods and "session/new" not in turn.methods
    assert "session/prompt" in turn.methods


def test_an_error_about_a_model_is_no_lost_conversation() -> None:
    # Otherwise the message would be sent, and paid for, a second time.
    assert not rc.turn._resume_was_lost("The model does not exist", "devin-cli")
    assert rc.turn._resume_was_lost("ACP session not found: unknown id", "devin-cli")


# ---------------------------------------------------------- login and the rest


def test_without_a_login_devin_is_not_started(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        devin_cli, "auth_status", lambda: devin_cli.DevinAccount(signed_in=False)
    )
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
    turn = _turn(tmp_path, resume="quiet-fern", session_mode="bypass")
    assert "Connect" in turn.finished["error"]
    assert "session/new" not in turn.methods


def test_a_thinking_agent_has_no_time_limit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert _plan(tmp_path).acp.idle_limit is False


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
