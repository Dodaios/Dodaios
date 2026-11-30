"""A Devin thread continues its conversation, and says so when it cannot."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat import runner_cli as rc
from dodaios.agent_chat.devin_gates import check_devin_cloud_git
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.runner_api import TurnHandle
from dodaios.agent_chat.runner_cli.devin import plan_devin, plan_devin_cloud
from dodaios.agent_chat.store import AgentChatStore

_FAKE = Path(__file__).resolve().parents[2] / "fakes" / "fake_acp_agent.py"
_EARLIER = "EARLIER-ANSWER-FROM-ANOTHER-AGENT"
_PLANNERS = {"devin-cli": plan_devin, "devin-cloud-cli": plan_devin_cloud}


class _Thread:
    def __init__(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        runner: str = "devin-cli",
        *,
        env: dict[str, str] | None = None,
    ) -> None:
        self.runner = runner
        self.work = tmp_path / "work"
        self.work.mkdir()
        self.database = tmp_path / "chat.db"
        self.store = AgentChatStore(self.database)
        self.store.create_session(
            provider="devin" if runner == "devin-cli" else "devin-cloud",
            model="",
            effort="",
            cwd=str(self.work),
            permission_mode="ask",
            session_id="thread",
        )
        self.frames_file = tmp_path / "frames.jsonl"
        self.events: list[dict[str, Any]] = []
        self.history: list[dict[str, Any]] = []
        extra = {
            "FAKE_ACP_LOG": str(self.frames_file),
            "FAKE_ACP_STORE": str(tmp_path / "sessions.json"),
            "FAKE_ACP_SESSION": json.dumps(
                {"modes": {"currentModeId": "ask", "availableModes": [{"id": "ask"}]}}
            ),
            **(env or {}),
        }

        def plan(**kwargs: Any) -> rc.CliPlan:
            described = _PLANNERS[runner](**kwargs)
            described.argv = [sys.executable, str(_FAKE)]
            described.env.update(extra)
            return described

        monkeypatch.setattr(
            "dodaios.agent_chat.runner_cli.devin.resolve_devin_binary", lambda: "devin"
        )
        monkeypatch.setitem(rc._PLANNERS, runner, plan)

    def answered_by_another_agent(self) -> None:
        self.history = [
            {"seq": 1, "kind": "user_message", "payload": {"text": "build it"}},
            {"seq": 2, "kind": "turn_started", "payload": {"runner": "codex-cli"}},
            {"seq": 3, "kind": "assistant_text", "payload": {"text": _EARLIER}},
        ]

    async def send(self, message: str) -> str | None:
        async def emit(event: dict[str, Any]) -> None:
            self.events.append(event)

        async def ask(*_args: Any) -> str:
            return "deny"

        handle = TurnHandle(
            session=self.store.get_session("thread"),
            turn_id="turn-1",
            emit=emit,
            request_approval=ask,
            cancel=asyncio.Event(),
            control_service=SimpleNamespace(store=self.store),
            history=self.history,
        )
        return await rc.run_cli_turn(handle, message, self.runner)

    def frames(self) -> list[dict[str, Any]]:
        if not self.frames_file.exists():
            return []
        return [
            json.loads(line) for line in self.frames_file.read_text(encoding="utf-8").splitlines()
        ]

    def sent(self) -> list[str]:
        return [frame["method"] for frame in self.frames() if "method" in frame]

    def prompts(self) -> list[str]:
        return [
            "".join(block["text"] for block in frame["params"]["prompt"])
            for frame in self.frames()
            if frame.get("method") == "session/prompt"
        ]

    def notices(self) -> list[str]:
        return [e["payload"]["kind"] for e in self.events if e["kind"] == "notice"]

    def finished(self) -> dict[str, Any]:
        return [e["payload"] for e in self.events if e["kind"] == "turn_finished"][-1]


async def test_the_next_message_after_a_restart_continues_the_same_conversation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _Thread(tmp_path, monkeypatch)
    conversation = await thread.send("first")
    thread.store.update_session("thread", vendor_session=conversation)
    thread.store = AgentChatStore(thread.database)

    again = await thread.send("second")

    assert again == conversation
    loads = [f for f in thread.frames() if f.get("method") == "session/load"]
    assert loads[-1]["params"]["sessionId"] == conversation
    assert "devin_conversation_lost" not in thread.notices()


async def test_a_conversation_devin_lost_restarts_with_the_history_and_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _Thread(tmp_path, monkeypatch)
    thread.answered_by_another_agent()
    thread.store.update_session("thread", vendor_session="gone")

    conversation = await thread.send("carry on")

    assert conversation and conversation != "gone"
    assert thread.sent().count("session/prompt") == 1
    assert _EARLIER in thread.prompts()[0]
    assert thread.notices().count("devin_conversation_lost") == 1
    assert thread.finished()["status"] == "done"


async def test_a_refused_task_is_not_sent_again_as_if_the_conversation_were_lost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _Thread(
        tmp_path, monkeypatch, env={"FAKE_ACP_PROMPT_ERROR": "That model does not exist"}
    )
    conversation = "kept"
    (tmp_path / "sessions.json").write_text(json.dumps({conversation: []}), encoding="utf-8")
    thread.store.update_session("thread", vendor_session=conversation)

    await thread.send("task")

    assert thread.sent().count("session/prompt") == 1
    assert "session/new" not in thread.sent()
    assert thread.finished()["status"] == "error"


async def test_a_thread_coming_from_another_agent_tells_devin_what_was_done(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _Thread(tmp_path, monkeypatch)
    thread.answered_by_another_agent()

    await thread.send("carry on")

    assert _EARLIER in thread.prompts()[0]


async def test_a_new_cloud_session_after_an_end_follows_the_earlier_choice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _Thread(tmp_path, monkeypatch, "devin-cloud-cli")
    thread.answered_by_another_agent()
    thread.store.append_event("thread", make_event("turn_started", {"runner": "codex-cli"}))
    thread.store.save_devin_thread_state(
        "thread",
        history_choice="send",
        history_decided_through_seq=1,
        cloud_session_id="cloud-1",
        cloud_git_consent_digest=check_devin_cloud_git(thread.work).digest,
    )
    thread.store.confirm_devin_cloud_end("thread")

    await thread.send("carry on")

    assert "session/new" in thread.sent()
    assert _EARLIER in thread.prompts()[0]


@pytest.mark.parametrize("command", ["/handoff", "  /handoff fix the tests"])
async def test_devins_unverified_handoff_never_reaches_devin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    thread = _Thread(tmp_path, monkeypatch)

    await thread.send(command)

    assert thread.frames() == []
    assert thread.finished()["status"] == "error"
    assert "Devin Cloud" in thread.finished()["error"]
