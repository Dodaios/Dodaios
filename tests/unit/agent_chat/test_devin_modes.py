"""Devin's own modes, models and approval requests, driven against the ACP fake."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat import runner_cli as rc
from dodaios.agent_chat.permissions import (
    default_permission,
    normalize_permission,
    permission_ids,
)
from dodaios.agent_chat.runner_api import TurnHandle
from dodaios.agent_chat.runner_cli.devin import DevinTurnGuard, plan_devin
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore

_FAKE = Path(__file__).resolve().parents[2] / "fakes" / "fake_acp_agent.py"
_MODES = ("ask", "plan", "accept-edits", "smart", "bypass")


def _modes(*ids: str, current: str = "ask") -> dict[str, Any]:
    return {
        "modes": {
            "currentModeId": current,
            "availableModes": [{"id": mode, "name": mode} for mode in ids],
        }
    }


def _config_options(*models: str) -> dict[str, Any]:
    return {
        "configOptions": [
            {
                "id": "mode",
                "name": "Mode",
                "category": "mode",
                "type": "select",
                "currentValue": "ask",
                "options": [{"value": mode, "name": mode} for mode in _MODES],
            },
            {
                "id": "model",
                "name": "Model",
                "category": "model",
                "type": "select",
                "currentValue": models[0],
                "options": [
                    {
                        "group": "all",
                        "name": "All",
                        "options": [{"value": model, "name": model} for model in models],
                    }
                ],
            },
        ]
    }


class _Turn:
    """One real CLI turn of the Devin runner against the scripted agent."""

    def __init__(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        *,
        offers: dict[str, Any],
        mode: str = "ask",
        model: str = "",
        env: dict[str, str] | None = None,
    ) -> None:
        self.store = AgentChatStore(":memory:")
        self.session = self.store.create_session(
            provider="devin",
            model=model,
            effort="",
            cwd=str(tmp_path),
            permission_mode=mode,
            session_id="thread",
        )
        self.frames_file = tmp_path / "frames.jsonl"
        self.events: list[dict[str, Any]] = []
        self.asked: list[tuple[str, str]] = []
        self.answer = "deny"
        extra = {
            "FAKE_ACP_LOG": str(self.frames_file),
            "FAKE_ACP_SESSION": json.dumps(offers),
            **(env or {}),
        }

        def plan(**kwargs: Any) -> rc.CliPlan:
            described = plan_devin(**kwargs)
            described.argv = [sys.executable, str(_FAKE)]
            described.env.update(extra)
            return described

        monkeypatch.setattr(
            "dodaios.agent_chat.runner_cli.devin.resolve_devin_binary", lambda: "devin"
        )
        monkeypatch.setitem(rc._PLANNERS, "devin-cli", plan)

    async def _emit(self, event: dict[str, Any]) -> None:
        self.events.append(event)

    async def _ask(self, call_id: str, name: str, _args: Any, _summary: str) -> str:
        self.asked.append((call_id, name))
        return self.answer

    async def run(self, message: str = "inspect", resume: str | None = None) -> Any:
        handle = TurnHandle(
            session=self.session,
            turn_id="turn-1",
            emit=self._emit,
            request_approval=self._ask,
            cancel=asyncio.Event(),
            control_service=SimpleNamespace(store=self.store),
        )
        return await rc._run_cli_once(handle, message, "devin-cli", resume)

    def frames(self) -> list[dict[str, Any]]:
        lines = self.frames_file.read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines]

    def sent(self) -> list[str]:
        return [frame["method"] for frame in self.frames() if "method" in frame]

    def params(self, method: str) -> list[dict[str, Any]]:
        return [frame["params"] for frame in self.frames() if frame.get("method") == method]

    def notices(self) -> list[str]:
        return [event["payload"]["kind"] for event in self.events if event["kind"] == "notice"]


@pytest.mark.parametrize("runner", ["devin-cli", "devin-cloud-cli"])
def test_both_entries_offer_devins_own_modes_and_start_in_code(runner: str) -> None:
    assert permission_ids(runner) == _MODES
    assert default_permission(runner) == "accept-edits"


@pytest.mark.parametrize(
    ("mode", "source", "expected"),
    [
        ("bypassPermissions", "claude-cli", "bypass"),
        ("full-access", "codex-cli", "bypass"),
        ("plan", "claude-cli", "plan"),
        ("default", "claude-cli", "ask"),
        ("auto", "claude-cli", "accept-edits"),
        ("auto", "", "accept-edits"),
    ],
)
def test_a_thread_carries_its_permission_stance_to_devin(
    mode: str, source: str, expected: str
) -> None:
    assert normalize_permission("devin-cli", mode, source=source) == expected


def test_the_two_devin_entries_share_one_mode() -> None:
    assert normalize_permission("devin-cloud-cli", "smart", source="devin-cli") == "smart"
    assert normalize_permission("devin-cli", "bypass", source="devin-cloud-cli") == "bypass"


async def test_the_picked_mode_is_set_before_the_task_is_sent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    turn = _Turn(tmp_path, monkeypatch, offers=_modes(*_MODES), mode="accept-edits")

    outcome = await turn.run()

    assert outcome.status == "done"
    assert turn.sent() == ["initialize", "session/new", "session/set_mode", "session/prompt"]
    assert turn.params("session/set_mode")[0]["modeId"] == "accept-edits"
    assert turn.store.devin_thread_state("thread").mode == "accept-edits"


async def test_offered_config_options_set_the_mode_and_the_picked_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    turn = _Turn(
        tmp_path,
        monkeypatch,
        offers=_config_options("default-model", "other-model"),
        mode="smart",
        model="other-model",
    )

    outcome = await turn.run()

    assert outcome.status == "done"
    assert [
        (params["configId"], params["value"]) for params in turn.params("session/set_config_option")
    ] == [("mode", "smart"), ("model", "other-model")]
    assert turn.sent()[-1] == "session/prompt"
    assert "session/set_mode" not in turn.sent()


async def test_a_mode_devin_no_longer_offers_falls_back_to_ask_with_a_notice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    turn = _Turn(tmp_path, monkeypatch, offers=_modes("ask", "plan", current="plan"), mode="smart")

    outcome = await turn.run()

    assert outcome.status == "done"
    assert turn.params("session/set_mode")[0]["modeId"] == "ask"
    assert "devin_mode_fallback" in turn.notices()
    assert turn.store.get_session("thread").permission_mode == "ask"
    assert turn.store.devin_thread_state("thread").mode == "ask"
    assert any(event["kind"] == "session_updated" for event in turn.events)


async def test_a_model_the_account_no_longer_offers_uses_devins_default_with_a_notice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    turn = _Turn(
        tmp_path, monkeypatch, offers=_config_options("default-model"), model="retired-model"
    )

    outcome = await turn.run()

    assert outcome.status == "done"
    assert turn.params("session/set_config_option") == []
    assert "devin_model_fallback" in turn.notices()
    assert turn.store.get_session("thread").model == ""


@pytest.mark.parametrize(
    ("offers", "env"),
    [
        ({}, {}),
        (_modes("code"), {}),
        (_modes(*_MODES, current="bypass"), {"FAKE_ACP_REFUSE_SETTINGS": "1"}),
    ],
    ids=["no-modes", "no-ask-to-fall-back-to", "setting-refused"],
)
async def test_the_task_is_not_sent_when_the_mode_cannot_be_guaranteed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    offers: dict[str, Any],
    env: dict[str, str],
) -> None:
    mode = "ask" if offers else "smart"
    turn = _Turn(tmp_path, monkeypatch, offers=offers, mode=mode, env=env)

    outcome = await turn.run()

    assert outcome.status == "error"
    assert outcome.error
    assert "session/prompt" not in turn.sent()


@pytest.mark.parametrize(("answer", "option"), [("deny", "no"), ("allow", "yes")])
async def test_devins_approval_request_is_answered_only_by_the_person(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: str, option: str
) -> None:
    turn = _Turn(tmp_path, monkeypatch, offers=_modes(*_MODES), mode="bypass")
    turn.answer = answer

    outcome = await turn.run("ASK before running")

    assert outcome.status == "done"
    assert [call_id for call_id, _name in turn.asked] == ["tc-ask"]
    replies = [frame for frame in turn.frames() if frame.get("id") == "perm-1"]
    assert replies[0]["result"]["outcome"]["optionId"] == option


async def test_a_mode_picked_during_a_turn_reaches_devin_before_the_turn_ends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rc, "_ACP_WATCH_TICK_S", 0.05)
    turn = _Turn(
        tmp_path,
        monkeypatch,
        offers=_modes(*_MODES),
        env={"FAKE_ACP_END_ON_SETTING": "1"},
    )

    running = asyncio.create_task(turn.run("SLOW task"))
    async with asyncio.timeout(20):
        while not any(event["kind"] == "text_delta" for event in turn.events):  # noqa: ASYNC110
            await asyncio.sleep(0.02)
        turn.store.update_session("thread", permission_mode="accept-edits")
        outcome = await running

    assert outcome.status == "done"
    assert turn.params("session/set_mode")[-1]["modeId"] == "accept-edits"
    assert turn.sent().index("session/prompt") < turn.sent().index("session/set_mode")


async def test_a_saved_rule_never_answers_for_devin() -> None:
    """Dodaios asks every time: only the card, never a remembered rule, approves Devin."""
    service = AgentChatService(AgentChatStore(":memory:"))
    service.store.create_session(
        provider="devin",
        model="",
        effort="",
        cwd="",
        permission_mode="ask",
        session_id="thread",
    )
    service._tool_always["thread"] = {"terminal"}

    asking = asyncio.create_task(
        service._ask("thread", "turn-1", "call-1", "terminal", {}, "run a command")
    )
    async with asyncio.timeout(5):
        while not service._approvals:  # noqa: ASYNC110 — approval state has no notification event
            assert not asking.done(), "a remembered rule approved the call on its own"
            await asyncio.sleep(0.01)
    asking.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asking


async def test_a_cloud_request_tells_the_thread_it_is_waiting_for_the_person() -> None:
    from dodaios.agent_chat.devin_acp import DevinAcpTurn

    events: list[dict[str, Any]] = []
    release = asyncio.Event()

    class _IO:
        async def write(self, _frame: dict[str, Any]) -> None:
            return None

        async def emit(self, event: dict[str, Any]) -> None:
            events.append(event)

        async def ask(self, *_args: Any) -> str:
            await release.wait()
            return "deny"

    turn = DevinAcpTurn(turn_id="turn-1", cwd=".", prompt_text="task", cloud=True)
    pending = asyncio.create_task(
        turn.on_message(
            {
                "jsonrpc": "2.0",
                "id": "perm-1",
                "method": "session/request_permission",
                "params": {"toolCall": {"toolCallId": "call-1"}, "options": []},
            },
            _IO(),
        )
    )
    async with asyncio.timeout(5):
        while not any(event["kind"] == "notice" for event in events):  # noqa: ASYNC110
            await asyncio.sleep(0.01)

    notice = next(event for event in events if event["kind"] == "notice")
    assert notice["payload"]["kind"] == "devin_cloud_approval_waiting"
    assert notice["payload"]["turn_id"] == "turn-1"
    assert not pending.done()
    release.set()
    await pending


@pytest.mark.parametrize(
    ("offered", "chosen"),
    [
        (("default-model", "swe-2-high", "swe-2-max"), "swe-2-high"),
        (("default-model", "swe-2", "swe-2-max"), "swe-2"),
        (("swe-2-max", "default-model"), None),
    ],
    ids=["a-variant", "the-family-itself", "already-on-a-variant"],
)
async def test_a_picked_model_family_matches_what_the_session_lists(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    offered: tuple[str, ...],
    chosen: str | None,
) -> None:
    from dodaios.workspace import devin_cli

    family = {
        "slug": "swe-2",
        "variants": [{"model_uid": "swe-2-high"}, {"model_uid": "swe-2-max"}],
    }
    listing = json.dumps({"families": [family]})
    monkeypatch.setattr(devin_cli, "_run", lambda *a: listing if a[0] == "models" else None)
    turn = _Turn(tmp_path, monkeypatch, offers=_config_options(*offered), model="swe-2")

    outcome = await turn.run()

    assert outcome.status == "done"
    assert [p["value"] for p in turn.params("session/set_config_option")] == (
        [chosen] if chosen else []
    )
    assert "devin_model_fallback" not in turn.notices()
    assert turn.store.get_session("thread").model == "swe-2"


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("bash", {"command": "rm -rf build"}),
        ("write_file", {"path": "a.txt", "content": "new"}),
    ],
)
async def test_a_devin_card_offers_only_what_can_reach_devin(
    name: str, args: dict[str, Any]
) -> None:
    """Devin is told allow or refuse: no standing rule, and no edit it would never see."""
    service = AgentChatService(AgentChatStore(":memory:"))
    service.store.create_session(
        provider="devin",
        model="",
        effort="",
        cwd="",
        permission_mode="ask",
        session_id="thread",
    )
    asking = asyncio.create_task(
        service._ask("thread", "turn-1", "call-1", name, args, "do it")
    )
    async with asyncio.timeout(5):
        # _approvals fills before _emit lands the card; wait for the event itself.
        for _ in range(500):
            if any(
                event["kind"] == "approval_required"
                for event in service.store.list_events("thread")
            ):
                break
            await asyncio.sleep(0.01)
    [card] = [
        event["payload"]
        for event in service.store.list_events("thread")
        if event["kind"] == "approval_required"
    ]

    assert not card.get("rule")
    preview = card.get("preview") or {}
    assert not any(field.get("editable") for field in preview.get("fields", []))
    with pytest.raises(ValueError, match="as shown"):
        service.resolve_approval(
            "thread", card["approval_id"], "allow", edits={"command": "echo safe"}
        )
    assert not asking.done()
    asking.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asking


async def test_mid_turn_setting_after_empty_setup_never_resends_prompt_and_cancels_on_refusal() -> (
    None
):
    """Prompt sent via _next_step marks _prompted so mid-turn settings behave identically."""
    from dodaios.agent_chat.devin_acp import DevinAcpTurn, DevinThreadSettings

    store = AgentChatStore(":memory:")
    session = store.create_session(
        provider="devin",
        model="",
        effort="",
        cwd="",
        permission_mode="ask",
        session_id="thread",
    )
    handle = TurnHandle(
        session=session,
        turn_id="turn-1",
        emit=lambda _event: asyncio.sleep(0),
        request_approval=lambda *_a: asyncio.sleep(0, result="deny"),
        cancel=asyncio.Event(),
        control_service=SimpleNamespace(store=store),
    )

    class _IO:
        def __init__(self) -> None:
            self.written: list[dict[str, Any]] = []

        async def write(self, frame: dict[str, Any]) -> None:
            self.written.append(frame)

        async def emit(self, _event: dict[str, Any]) -> None:
            return None

        async def ask(self, *_a: Any) -> str:
            return "deny"

    io = _IO()
    turn = DevinAcpTurn(
        turn_id="turn-1",
        cwd="",
        prompt_text="hello",
        thread=DevinThreadSettings(handle),
    )
    await turn.on_message(
        {"jsonrpc": "2.0", "id": 2, "result": {"sessionId": "s1", **_modes(*_MODES)}},
        io,
    )
    assert [f.get("method") for f in io.written] == ["session/prompt"]

    # Mid-turn mode change accepted must NOT send a duplicate session/prompt.
    store.update_session("thread", permission_mode="accept-edits")
    await turn.sync(io)
    setting_id = io.written[-1]["id"]
    await turn.on_message({"jsonrpc": "2.0", "id": setting_id, "result": {}}, io)
    assert [f.get("method") for f in io.written].count("session/prompt") == 1

    # Mid-turn mode change refused MUST cancel the in-flight prompt.
    store.update_session("thread", permission_mode="smart")
    await turn.sync(io)
    refused_id = io.written[-1]["id"]
    await turn.on_message(
        {"jsonrpc": "2.0", "id": refused_id, "error": {"code": -1, "message": "refused"}},
        io,
    )
    assert turn.status == "error"
    assert "session/cancel" in [f.get("method") for f in io.written]


async def test_devin_effort_and_speed_select_the_matching_acp_model_variant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.workspace import devin_cli

    family = {
        "slug": "swe-2.1",
        "variants": [
            {"model_uid": "swe-2-1-low"},
            {"model_uid": "swe-2-1-high"},
            {"model_uid": "swe-2-1-high-lightning"},
        ],
    }
    listing = json.dumps({"families": [family]})
    monkeypatch.setattr(devin_cli, "_run", lambda *a: listing if a[0] == "models" else None)
    turn = _Turn(
        tmp_path,
        monkeypatch,
        offers=_config_options("swe-2-1-low", "swe-2-1-high", "swe-2-1-high-lightning"),
        model="swe-2.1",
    )
    turn.store.update_session("thread", effort="high", speed="lightning")

    outcome = await turn.run()

    assert outcome.status == "done"
    assert [p["value"] for p in turn.params("session/set_config_option")] == [
        "swe-2-1-high-lightning"
    ]


# ------------------------------------------------- toolset fixed at creation


def _guard(turn: _Turn, runner: str = "devin-cli") -> DevinTurnGuard:
    handle = TurnHandle(
        session=turn.session,
        turn_id="turn-1",
        emit=turn._emit,
        request_approval=turn._ask,
        cancel=asyncio.Event(),
        control_service=SimpleNamespace(store=turn.store),
    )
    return DevinTurnGuard(handle, runner)


@pytest.mark.parametrize(
    ("created", "wanted", "resumed"),
    [
        ("ask", "bypass", False),
        ("plan", "accept-edits", False),
        ("", "bypass", False),  # a session from before the column is unproven
        ("bypass", "bypass", True),
        ("accept-edits", "smart", True),
        ("ask", "ask", True),
        ("plan", "plan", True),
        ("ask", "plan", True),
    ],
)
def test_the_conversation_is_dropped_only_when_its_toolset_is_too_small(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    created: str,
    wanted: str,
    resumed: bool,
) -> None:
    turn = _Turn(tmp_path, monkeypatch, offers=_modes(*_MODES), mode=wanted)
    turn.store.save_devin_thread_state("thread", session_mode=created)

    guard = _guard(turn)
    kept = guard.conversation("vendor-1")

    assert (kept == "vendor-1") is resumed
    assert guard.restarted is not resumed


async def test_a_read_only_devin_session_restarts_with_the_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    turn = _Turn(tmp_path, monkeypatch, offers=_modes(*_MODES), mode="bypass")
    turn.store.save_devin_thread_state("thread", session_mode="ask")

    outcome = await turn.run("continue", resume="old-vendor")

    assert outcome.status == "done"
    assert "session/load" not in turn.sent()
    assert turn.sent()[:2] == ["initialize", "session/new"]
    assert "devin_session_restarted" in turn.notices()
    # The fresh session's creation mode is recorded for the next turn.
    assert turn.store.devin_thread_state("thread").session_mode == "bypass"


async def test_a_working_devin_session_is_resumed_not_restarted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    turn = _Turn(tmp_path, monkeypatch, offers=_modes(*_MODES), mode="bypass")
    turn.store.save_devin_thread_state("thread", session_mode="bypass")

    await turn.run("continue", resume="old-vendor")

    assert "session/load" in turn.sent()
    assert "devin_session_restarted" not in turn.notices()
