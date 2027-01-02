"""Restart-survival parity across every coding-agent CLI runner."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from dodaios.agent_chat import runner_api, turn_host_client
from dodaios.agent_chat import service as service_mod
from dodaios.agent_chat.runner_cli.base import CliPlan
from dodaios.agent_chat.runner_cli.drive import _survives_restart
from dodaios.agent_chat.runner_cli.plans import CLI_RUNNERS
from dodaios.agent_chat.runner_cli.turn import (
    _hosted_plan_from_meta,
    hosted_spawn_args,
    hosted_turn_meta,
)
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agent_runtimes.acp import AcpTurn

_RUNNER_SPECS: dict[str, dict[str, Any]] = {
    "claude-cli": {
        "shape": "claude",
        "keep_stdin": True,
        "control_init": '{"type":"control_request"}\n',
        "stdin_text": '{"type":"user"}\n',
        "env": {"CLAUDE_CONFIG_DIR": "claude-acc-dir"},
        "close_on": "result",
    },
    "glm-cli": {
        "shape": "claude",
        "keep_stdin": True,
        "control_init": '{"type":"control_request"}\n',
        "stdin_text": '{"type":"user"}\n',
        "env": {},
        "close_on": "result",
    },
    "grok-cli": {
        "shape": "claude",
        "keep_stdin": False,
        "control_init": None,
        "stdin_text": None,
        "env": {},
        "close_on": "",
    },
    "codex-cli": {
        "shape": "codex",
        "keep_stdin": False,
        "control_init": None,
        "stdin_text": "fix bug",
        "env": {"CODEX_HOME": "codex-home-dir"},
        "close_on": "",
    },
    "agy-cli": {
        "shape": "acp",
        "keep_stdin": True,
        "control_init": None,
        "stdin_text": None,
        "env": {},
        "acp": True,
        "close_on": "acp_prompt",
    },
    "devin-cli": {
        "shape": "acp",
        "keep_stdin": True,
        "control_init": None,
        "stdin_text": None,
        "env": {},
        "acp": True,
        "close_on": "acp_prompt",
    },
    "devin-cloud-cli": {
        "shape": "acp",
        "keep_stdin": True,
        "control_init": None,
        "stdin_text": None,
        "env": {},
        "acp": True,
        "close_on": "acp_prompt",
    },
    "opencode-cli": {
        "shape": "opencode",
        "keep_stdin": False,
        "control_init": None,
        "stdin_text": None,
        "env": {},
        "close_on": "",
    },
    "kimi-cli": {
        "shape": "kimi",
        "keep_stdin": False,
        "control_init": None,
        "stdin_text": None,
        "env": {},
        "discover": True,
        "close_on": "",
    },
    "cursor-cli": {
        "shape": "cursor",
        "keep_stdin": False,
        "control_init": None,
        "stdin_text": None,
        "env": {},
        "close_on": "",
    },
    "dsh-cli": {
        "shape": "text",
        "keep_stdin": False,
        "control_init": None,
        "stdin_text": None,
        "env": {},
        "close_on": "",
    },
    "custom-cli": {
        "shape": "text",
        "keep_stdin": False,
        "control_init": None,
        "stdin_text": "hello",
        "env": {},
        "close_on": "",
    },
}


def test_every_cli_runner_is_covered_by_restart_parity_specs() -> None:
    assert set(_RUNNER_SPECS) == set(CLI_RUNNERS)


@pytest.mark.parametrize("runner", sorted(CLI_RUNNERS))
def test_every_coding_agent_runner_round_trips_hosted_restart_metadata(
    runner: str, tmp_path: Path
) -> None:
    spec = _RUNNER_SPECS[runner]
    store = AgentChatStore(":memory:")
    try:
        session = store.create_session(
            provider="claude-api",
            model="",
            effort="medium",
            cwd=str(tmp_path),
            surface="agent",
        )

        async def _noop(*_args: Any, **_kwargs: Any) -> Any:
            return "allow"

        handle = runner_api.TurnHandle(
            session=session,
            turn_id=f"turn-{runner}",
            emit=_noop,
            request_approval=_noop,
            cancel=asyncio.Event(),
        )
        assert _survives_restart(handle, identity=None)

        acp = (
            AcpTurn(
                turn_id="",
                cwd=str(tmp_path),
                prompt_text="ship it",
                auto_allow=True,
                idle_limit=False,
                runner=runner,
            )
            if spec.get("acp")
            else None
        )
        plan = CliPlan(
            argv=[runner],
            env=dict(spec["env"]),
            stdin_text=spec["stdin_text"],
            shape=spec["shape"],
            vendor_session="sess-123",
            keep_stdin=spec["keep_stdin"],
            control_init=spec["control_init"],
            discover=(lambda *_a: None) if spec.get("discover") else None,
            acp=acp,
        )

        stdin, close_on = hosted_spawn_args(plan)
        assert close_on == spec["close_on"]
        if acp is not None:
            assert stdin is not None and '"initialize"' in stdin
        elif spec["stdin_text"] is not None:
            assert stdin == (spec["control_init"] or "") + spec["stdin_text"]
        else:
            assert stdin is None

        meta = hosted_turn_meta(handle, runner, plan, tmp_path, 1234.0)
        rebuilt = _hosted_plan_from_meta(handle.turn_id, meta)
        assert rebuilt.shape == spec["shape"]
        assert rebuilt.keep_stdin == spec["keep_stdin"]
        assert rebuilt.vendor_session == "sess-123"
        assert (rebuilt.control_init is not None) == (spec["control_init"] is not None)
        assert (rebuilt.discover is not None) == bool(spec.get("discover"))
        assert (rebuilt.acp is not None) == bool(spec.get("acp"))
        if acp is not None:
            assert rebuilt.acp is not None
            assert rebuilt.acp.runner == runner
            assert rebuilt.acp.turn_id == handle.turn_id
            assert rebuilt.acp.prompt_text == "ship it"
        for key, value in spec["env"].items():
            assert rebuilt.env.get(key) == value
    finally:
        store.close()


async def test_turns_a_restart_would_end_flags_preparing_and_unhosted_turns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = AgentChatService(AgentChatStore(":memory:"))
    try:
        s_hosted = svc.store.create_session(
            provider="antigravity", model="", effort="", cwd=str(tmp_path), surface="agent"
        )
        s_fallback = svc.store.create_session(
            provider="antigravity", model="", effort="", cwd=str(tmp_path), surface="agent"
        )
        s_prep = svc.store.create_session(
            provider="antigravity", model="", effort="", cwd=str(tmp_path), surface="agent"
        )
        svc._running[s_hosted.session_id] = service_mod._Running("t-hosted", asyncio.Event())
        svc._running[s_fallback.session_id] = service_mod._Running("t-fallback", asyncio.Event())
        svc._preparing[s_prep.session_id] = service_mod._Running("t-prep", asyncio.Event())

        monkeypatch.setattr(turn_host_client, "host_available", lambda: True)
        monkeypatch.setattr(turn_host_client, "restart_safe_turn_ids", lambda: {"t-hosted"})

        would_end = svc.turns_a_restart_would_end()
        assert s_hosted.session_id not in would_end
        assert s_fallback.session_id in would_end
        assert s_prep.session_id in would_end
    finally:
        svc.store.close()


async def test_cancel_all_skips_detached_and_held_turns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = AgentChatService(AgentChatStore(":memory:"))
    try:
        s_held = svc.store.create_session(
            provider="antigravity", model="", effort="", cwd=str(tmp_path), surface="agent"
        )
        run = service_mod._Running("t-held", asyncio.Event())
        run.setup_task = None
        svc._running[s_held.session_id] = run
        svc._held_for_reattach.add(s_held.session_id)

        cancelled: list[str] = []

        async def _record_cancel(sid: str, **_kwargs: Any) -> bool:
            cancelled.append(sid)
            return True

        monkeypatch.setattr(svc, "cancel", _record_cancel)
        monkeypatch.setattr(turn_host_client, "live_turn_ids", set)
        monkeypatch.setattr(turn_host_client, "detach_all", lambda: None)

        await svc.cancel_all()
        assert s_held.session_id not in cancelled
    finally:
        svc.store.close()
