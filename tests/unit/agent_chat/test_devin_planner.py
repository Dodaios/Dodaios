"""ACP planning for a local Devin turn never starts the binary itself."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from dodaios.agent_chat import runner_cli as rc
from dodaios.agent_chat.devin_gates import accept_devin_folder_trust, check_local_devin_folder
from dodaios.agent_chat.runner_api import TurnHandle
from dodaios.agent_chat.runner_cli.devin import plan_devin
from dodaios.agent_chat.store import AgentChatSession, AgentChatStore
from dodaios.agent_runtimes.acp import AcpTurn

_FAKE = Path(__file__).resolve().parents[2] / "fakes" / "fake_acp_agent.py"


def _session(cwd: str) -> AgentChatSession:
    return AgentChatSession(
        session_id="thread", title="Devin", provider="devin", model="",
        effort="", cwd=cwd, permission_mode="ask", vendor_session=None,
        created_ms=0, updated_ms=0, message_count=0, preview="",
    )


def test_local_devin_plan_only_describes_an_acp_turn(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        "dodaios.agent_chat.runner_cli.devin.resolve_devin_binary", lambda: "devin"
    )

    plan = plan_devin(
        prompt="inspect the project",
        cwd=tmp_path,
        resume=None,
        turn_id="turn-1",
        thread=SimpleNamespace(),
    )

    assert plan.argv == ["devin", "acp", "--process-model", "in-process"]
    assert plan.shape == "acp"
    assert plan.acp is not None
    assert plan.acp.prompt_text == "inspect the project"
    assert plan.acp.resume is None


@pytest.mark.parametrize("folder_kind", ["missing", "absent", "untrusted", "unreadable"])
async def test_local_turn_refuses_unsafe_folder_before_planning_or_spawning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, folder_kind: str
) -> None:
    store = AgentChatStore(":memory:")
    cwd = "" if folder_kind == "missing" else str(tmp_path / "absent")
    if folder_kind in {"untrusted", "unreadable"}:
        cwd = str(tmp_path)
        settings = tmp_path / ".devin" / "config.json"
        settings.parent.mkdir()
        settings.write_text("{}", encoding="utf-8")
        if folder_kind == "unreadable":
            from dodaios.agent_chat import devin_gates

            original_read = devin_gates.Path.read_bytes

            def unreadable(path: Path) -> bytes:
                if path == settings:
                    raise PermissionError("unreadable settings")
                return original_read(path)

            monkeypatch.setattr(devin_gates.Path, "read_bytes", unreadable)
    handle = SimpleNamespace(
        session=_session(cwd),
        turn_id="turn-1",
        control_service=SimpleNamespace(store=store),
        cancel=SimpleNamespace(is_set=lambda: False),
    )
    calls: list[str] = []

    def forbidden(**_kwargs: object) -> None:
        calls.append("plan")

    monkeypatch.setitem(rc._PLANNERS, "devin-cli", forbidden)
    result = await rc._run_cli_once(handle, "inspect", "devin-cli", None)

    assert result.status == "error"
    assert calls == []


@pytest.mark.parametrize("message, expected_status", [("WRITE_FILE", "done"), ("EXIT", "error")])
async def test_local_devin_turn_uses_contained_acp_and_keeps_streamed_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, message: str, expected_status: str
) -> None:
    store = AgentChatStore(":memory:")
    settings = tmp_path / ".devin" / "config.json"
    settings.parent.mkdir()
    settings.write_text("{}", encoding="utf-8")
    accept_devin_folder_trust(store, tmp_path, check_local_devin_folder(store, tmp_path))
    frames = tmp_path / "frames.jsonl"
    events: list[dict[str, object]] = []

    def fake_plan(
        *, prompt: str, cwd: Path, resume: str | None, turn_id: str, **_: object
    ) -> rc.CliPlan:
        env = dict(os.environ)
        env["FAKE_ACP_LOG"] = str(frames)
        return rc.CliPlan(
            argv=[sys.executable, str(_FAKE)], env=env, stdin_text=None,
            shape="acp", vendor_session=None, keep_stdin=True,
            acp=AcpTurn(turn_id=turn_id, cwd=str(cwd), prompt_text=prompt, resume=resume),
        )

    monkeypatch.setitem(rc._PLANNERS, "devin-cli", fake_plan)

    async def emit(event: dict[str, object]) -> None:
        events.append(event)

    async def ask(_call_id: str, _name: str, _args: dict[str, object], _summary: str) -> str:
        return "deny"

    handle = TurnHandle(
        session=_session(str(tmp_path)), turn_id="turn-1", emit=emit,
        request_approval=ask, cancel=asyncio.Event(),
        control_service=SimpleNamespace(store=store),
    )
    outcome = await rc._run_cli_once(handle, message, "devin-cli", None)

    assert outcome.status == expected_status
    kinds = [event["kind"] for event in events]
    if expected_status == "done":
        assert "text_delta" in kinds and "tool_call" in kinds
        assert (tmp_path / "fake-acp-edit.txt").read_text(
            encoding="utf-8"
        ) == "edited by fake ACP agent\n"
    else:
        assert outcome.error and "exit" in outcome.error.lower()
        resumed = await rc._run_cli_once(handle, "next message", "devin-cli", None)
        assert resumed.status == "done"
    assert '"method": "session/new"' in frames.read_text(encoding="utf-8")


async def test_settings_changed_during_planning_prevent_acp_spawn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = AgentChatStore(":memory:")
    settings = tmp_path / ".devin" / "config.json"
    settings.parent.mkdir()
    settings.write_text("first", encoding="utf-8")
    accept_devin_folder_trust(store, tmp_path, check_local_devin_folder(store, tmp_path))
    frames = tmp_path / "frames.jsonl"

    def changing_plan(*, prompt: str, cwd: Path, turn_id: str, **_: object) -> rc.CliPlan:
        settings.write_text("second", encoding="utf-8")
        env = dict(os.environ)
        env["FAKE_ACP_LOG"] = str(frames)
        return rc.CliPlan(
            argv=[sys.executable, str(_FAKE)], env=env, stdin_text=None,
            shape="acp", vendor_session=None, keep_stdin=True,
            acp=AcpTurn(turn_id=turn_id, cwd=str(cwd), prompt_text=prompt),
        )

    monkeypatch.setitem(rc._PLANNERS, "devin-cli", changing_plan)

    async def emit(_event: dict[str, object]) -> None:
        pass

    async def ask(_call_id: str, _name: str, _args: dict[str, object], _summary: str) -> str:
        return "deny"

    handle = TurnHandle(
        session=_session(str(tmp_path)), turn_id="turn-1", emit=emit,
        request_approval=ask, cancel=asyncio.Event(),
        control_service=SimpleNamespace(store=store),
    )
    outcome = await rc._run_cli_once(handle, "inspect", "devin-cli", None)

    assert outcome.status == "error"
    assert "changed" in (outcome.error or "")
    assert not frames.exists()


def test_the_cloud_entry_never_plans_the_local_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Picking Devin Cloud must not let the local agent loose on this computer's files."""
    from dodaios.agent_chat.runner_cli.plans import _PLANNERS

    monkeypatch.setattr(
        "dodaios.agent_chat.runner_cli.devin.resolve_devin_binary", lambda: "devin"
    )

    plan = _PLANNERS["devin-cloud-cli"](
        prompt="inspect", cwd=tmp_path, resume=None, turn_id="turn-1", thread=SimpleNamespace()
    )

    assert plan.argv == ["devin", "acp", "--cloud", "--process-model", "in-process"]


def test_the_persons_shell_settings_do_not_choose_devins_mode_or_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The thread decides: an exported bypass mode must not start a session in it."""
    monkeypatch.setattr(
        "dodaios.agent_chat.runner_cli.devin.resolve_devin_binary", lambda: "devin"
    )
    for name in ("DEVIN_PERMISSION_MODE", "DEVIN_MODEL", "DEVIN_REFUSAL_FALLBACK"):
        monkeypatch.setenv(name, "dangerous")

    plan = plan_devin(
        prompt="task", cwd=tmp_path, resume=None, turn_id="t", thread=SimpleNamespace()
    )

    assert not {"DEVIN_PERMISSION_MODE", "DEVIN_MODEL", "DEVIN_REFUSAL_FALLBACK"} & set(plan.env)


async def test_a_signed_out_account_starts_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.workspace import devin_cli

    monkeypatch.setattr(devin_cli, "_run", lambda *_a: "Not logged in.")
    calls: list[str] = []
    monkeypatch.setitem(rc._PLANNERS, "devin-cli", lambda **_: calls.append("plan"))
    events: list[dict[str, object]] = []

    async def emit(event: dict[str, object]) -> None:
        events.append(event)

    handle = SimpleNamespace(
        session=_session(str(tmp_path)),
        turn_id="turn-1",
        control_service=SimpleNamespace(store=AgentChatStore(":memory:")),
        cancel=SimpleNamespace(is_set=lambda: False),
        emit=emit,
    )

    result = await rc._run_cli_once(handle, "inspect", "devin-cli", None)

    assert result.status == "error" and "sign" in result.error.lower()
    assert calls == []
    assert [e["payload"]["kind"] for e in events] == ["devin_sign_in_required"]
