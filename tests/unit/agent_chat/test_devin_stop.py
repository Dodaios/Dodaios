"""Stop ends local work; on Cloud it cancels the reply and says what may go on."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import psutil
import pytest

from dodaios.agent_chat import devin_watch
from dodaios.agent_chat import runner_cli as rc
from dodaios.agent_chat.devin_gates import check_devin_cloud_git
from dodaios.agent_chat.runner_api import TurnHandle
from dodaios.agent_chat.runner_cli.devin import plan_devin, plan_devin_cloud
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore

_FAKE = Path(__file__).resolve().parents[2] / "fakes" / "fake_acp_agent.py"
_LINK = "https://app.devin.ai/sessions/abc"
_PLANNERS = {"devin-cli": plan_devin, "devin-cloud-cli": plan_devin_cloud}


class _Thread:
    def __init__(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        runner: str,
        env: dict[str, str] | None = None,
    ) -> None:
        self.runner = runner
        work = tmp_path / "work"
        work.mkdir()
        self.store = AgentChatStore(":memory:")
        self.store.create_session(
            provider="devin" if runner == "devin-cli" else "devin-cloud",
            model="",
            effort="",
            cwd=str(work),
            permission_mode="ask",
            session_id="thread",
        )
        self.store.save_devin_thread_state(
            "thread", cloud_git_consent_digest=check_devin_cloud_git(work).digest
        )
        self.service = AgentChatService(self.store)
        self.frames_file = tmp_path / "frames.jsonl"
        self.child_file = tmp_path / "child.pid"
        self.events: list[dict[str, Any]] = []
        self.cancel = asyncio.Event()
        self.env = {
            "FAKE_ACP_LOG": str(self.frames_file),
            "FAKE_ACP_STORE": str(tmp_path / "sessions.json"),
            "FAKE_ACP_CHILD_FILE": str(self.child_file),
            "FAKE_ACP_SESSION": json.dumps(
                {
                    "modes": {"currentModeId": "ask", "availableModes": [{"id": "ask"}]},
                    "_meta": {"url": _LINK},
                }
            ),
            **(env or {}),
        }

        def plan(**kwargs: Any) -> rc.CliPlan:
            described = _PLANNERS[runner](**kwargs)
            described.argv = [sys.executable, str(_FAKE)]
            described.env.update(self.env)
            return described

        monkeypatch.setattr(
            "dodaios.agent_chat.runner_cli.devin.resolve_devin_binary", lambda: "devin"
        )
        monkeypatch.setitem(rc._PLANNERS, runner, plan)
        monkeypatch.setattr(rc, "_ACP_WATCH_TICK_S", 0.05)
        monkeypatch.setattr(devin_watch, "TICK_S", 0.05)

    async def _emit(self, event: dict[str, Any]) -> None:
        self.events.append(event)

    async def _ask(self, *_args: Any) -> str:
        return "deny"

    def turn(self, message: str) -> asyncio.Task[Any]:
        self.cancel = asyncio.Event()
        session = self.store.get_session("thread")
        handle = TurnHandle(
            session=session,
            turn_id="turn-1",
            emit=self._emit,
            request_approval=self._ask,
            cancel=self.cancel,
            control_service=self.service,
        )
        resume = session.vendor_session or None
        return asyncio.create_task(rc._run_cli_once(handle, message, self.runner, resume))

    async def working(self) -> None:
        async with asyncio.timeout(20):
            while not any(e["kind"] == "text_delta" for e in self.events):  # noqa: ASYNC110
                await asyncio.sleep(0.02)

    def frames(self) -> list[dict[str, Any]]:
        return [
            json.loads(line) for line in self.frames_file.read_text(encoding="utf-8").splitlines()
        ]

    def sent(self) -> list[str]:
        return [frame["method"] for frame in self.frames() if "method" in frame]

    def notices(self) -> list[dict[str, Any]]:
        return [e["payload"] for e in self.events if e["kind"] == "notice"]

    def warnings(self) -> list[dict[str, Any]]:
        return [n for n in self.notices() if n["kind"] == "devin_cloud_stop_warning"]


async def test_local_stop_ends_background_work_and_keeps_the_conversation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _Thread(tmp_path, monkeypatch, "devin-cli")
    running = thread.turn("SLOW SETSID task")
    await thread.working()
    child = int(thread.child_file.read_text(encoding="utf-8"))
    assert psutil.pid_exists(child)

    async with asyncio.timeout(15):
        thread.cancel.set()
        outcome = await running
    async with asyncio.timeout(5):
        while psutil.pid_exists(child):  # noqa: ASYNC110
            await asyncio.sleep(0.05)

    assert outcome.status == "cancelled"
    assert "session/cancel" in thread.sent()
    assert outcome.vendor_session
    assert thread.warnings() == []
    thread.store.update_session("thread", vendor_session=outcome.vendor_session)
    assert (await thread.turn("go on")).status == "done"
    loads = [f for f in thread.frames() if f.get("method") == "session/load"]
    assert loads[-1]["params"]["sessionId"] == outcome.vendor_session


async def test_cloud_stop_warns_that_the_session_may_go_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _Thread(tmp_path, monkeypatch, "devin-cloud-cli")
    running = thread.turn("SLOW task")
    await thread.working()

    async with asyncio.timeout(15):
        thread.cancel.set()
        outcome = await running

    assert outcome.status == "cancelled"
    assert "session/cancel" in thread.sent()
    [warning] = thread.warnings()
    assert warning["cloud_url"] == _LINK and warning["turn_id"] == "turn-1"
    assert "may" in warning["text"] and "credit" in warning["text"]
    state = thread.store.devin_thread_state("thread")
    assert state.cloud_session_id and state.cloud_end_confirmed_ms == 0
    assert not any(n["kind"] == "devin_cloud_end_confirmed" for n in thread.notices())

    assert (await thread.turn("again")).status == "done"
    assert thread.sent().count("session/new") == 1 and "session/load" in thread.sent()


async def test_stop_reaches_a_watched_relay_after_its_turn_ended(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _Thread(tmp_path, monkeypatch, "devin-cloud-cli")
    monkeypatch.setattr(devin_watch, "QUIET_LIMIT_S", 0.3)
    assert (await thread.turn("SLOW build")).status == "done"

    async with asyncio.timeout(15):
        assert await thread.service.stop_cloud_relay("thread") is True

    assert "session/cancel" in thread.sent()
    assert len(thread.warnings()) == 1
    assert await thread.service.stop_cloud_relay("thread") is False


async def test_a_session_devin_no_longer_has_is_recorded_as_ended(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _Thread(
        tmp_path,
        monkeypatch,
        "devin-cloud-cli",
        env={"FAKE_ACP_LOAD_ERROR": "Session not found"},
    )
    thread.store.save_devin_thread_state("thread", cloud_session_id="cloud-1", cloud_url=_LINK)

    outcome = await thread.turn("continue")

    assert outcome.status == "error" and "again" in outcome.error
    assert thread.store.devin_thread_state("thread").cloud_end_confirmed_ms > 0
    assert thread.store.devin_thread_state("thread").cloud_url == _LINK
    ended = next(n for n in thread.notices() if n["kind"] == "devin_cloud_end_confirmed")
    assert ended["cloud_session_id"] == "cloud-1" and ended["cloud_url"] == _LINK
    assert "session/prompt" not in thread.sent() and "session/new" not in thread.sent()


@pytest.mark.parametrize("error", ["Network unreachable", "Not logged in", ""])
async def test_an_unclear_load_failure_never_counts_as_an_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: str
) -> None:
    # An empty message stands for the fake's empty result for an unknown id.
    env = {"FAKE_ACP_LOAD_ERROR": error} if error else {}
    thread = _Thread(tmp_path, monkeypatch, "devin-cloud-cli", env=env)
    thread.store.save_devin_thread_state("thread", cloud_session_id="cloud-1")

    outcome = await thread.turn("continue")

    assert outcome.status == "error"
    assert thread.store.devin_thread_state("thread").cloud_end_confirmed_ms == 0
    assert "session/new" not in thread.sent()


async def test_closing_a_watched_relay_sends_the_cloud_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = _Thread(tmp_path, monkeypatch, "devin-cloud-cli")
    monkeypatch.setattr(devin_watch, "QUIET_LIMIT_S", 0.3)
    assert (await thread.turn("SLOW build")).status == "done"

    devin_watch.close("thread")
    async with asyncio.timeout(15):
        while rc._LINGERING.get("thread"):  # noqa: ASYNC110
            await asyncio.sleep(0.05)

    assert "session/cancel" not in thread.sent()
    assert thread.warnings() == []
    assert not devin_watch.is_watched("thread")
