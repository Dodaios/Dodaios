"""A quiet cloud session frees the thread and stays watched, never cancelled by accident."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat import devin_watch
from dodaios.agent_chat import runner_cli as rc
from dodaios.agent_chat.devin_gates import check_devin_cloud_git
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.runner_api import TurnHandle
from dodaios.agent_chat.runner_cli.devin import plan_devin_cloud
from dodaios.agent_chat.store import AgentChatStore

_FAKE = Path(__file__).resolve().parents[2] / "fakes" / "fake_acp_agent.py"


class _Cloud:
    def __init__(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, quiet_s: float = 1.5
    ) -> None:
        work = tmp_path / "work"
        work.mkdir()
        self.store = AgentChatStore(":memory:")
        self.store.create_session(
            provider="devin-cloud",
            model="",
            effort="",
            cwd=str(work),
            permission_mode="ask",
            session_id="thread",
        )
        self.store.save_devin_thread_state(
            "thread", cloud_git_consent_digest=check_devin_cloud_git(work).digest
        )
        self.frames_file = tmp_path / "frames.jsonl"
        self.sessions_file = tmp_path / "sessions.json"
        self.events: list[dict[str, Any]] = []
        self.release = asyncio.Event()
        self.cancel = asyncio.Event()
        extra = {
            "FAKE_ACP_LOG": str(self.frames_file),
            "FAKE_ACP_STORE": str(self.sessions_file),
            "FAKE_ACP_QUIET_S": str(quiet_s),
            "FAKE_ACP_SESSION": json.dumps({"_meta": {"url": "https://app.devin.ai/sessions/abc"}}),
        }

        def plan(**kwargs: Any) -> rc.CliPlan:
            described = plan_devin_cloud(**kwargs)
            described.argv = [sys.executable, str(_FAKE)]
            described.env.update(extra)
            return described

        monkeypatch.setattr(
            "dodaios.agent_chat.runner_cli.devin.resolve_devin_binary", lambda: "devin"
        )
        monkeypatch.setitem(rc._PLANNERS, "devin-cloud-cli", plan)
        monkeypatch.setattr(rc, "_ACP_WATCH_TICK_S", 0.05)
        monkeypatch.setattr(devin_watch, "TICK_S", 0.05)
        monkeypatch.setattr(devin_watch, "QUIET_LIMIT_S", 0.4)

    async def _emit(self, event: dict[str, Any]) -> None:
        self.events.append(event)
        self.store.append_event("thread", event)

    async def _ask(self, *_args: Any) -> str:
        await self.release.wait()
        return "deny"

    def turn(self, message: str, turn_id: str = "turn-1") -> asyncio.Task[Any]:
        self.cancel = asyncio.Event()
        handle = TurnHandle(
            session=self.store.get_session("thread"),
            turn_id=turn_id,
            emit=self._emit,
            request_approval=self._ask,
            cancel=self.cancel,
            control_service=SimpleNamespace(store=self.store),
        )
        return asyncio.create_task(rc._run_cli_once(handle, message, "devin-cloud-cli", None))

    def frames(self) -> list[dict[str, Any]]:
        if not self.frames_file.exists():
            return []
        return [
            json.loads(line) for line in self.frames_file.read_text(encoding="utf-8").splitlines()
        ]

    def sent(self) -> list[str]:
        return [frame["method"] for frame in self.frames() if "method" in frame]

    def said(self) -> list[str]:
        return [e["payload"]["text"] for e in self.events if e["kind"] == "assistant_text"]

    def notices(self) -> list[str]:
        return [e["payload"]["kind"] for e in self.events if e["kind"] == "notice"]

    async def settled(self) -> None:
        """Wait for a watched relay to end by itself."""
        async with asyncio.timeout(20):
            while rc._LINGERING.get("thread"):  # noqa: ASYNC110
                await asyncio.sleep(0.05)


async def _until(condition: Any) -> None:
    async with asyncio.timeout(20):
        while not condition():  # noqa: ASYNC110
            await asyncio.sleep(0.02)


async def test_a_quiet_turn_ends_as_still_working_and_the_thread_fills_later(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cloud = _Cloud(tmp_path, monkeypatch)

    outcome = await cloud.turn("QUIET build")

    assert outcome.status == "done" and outcome.error is None
    assert outcome.vendor_session == cloud.store.devin_thread_state("thread").cloud_session_id
    assert cloud.notices().count("devin_cloud_still_working") == 1
    still = next(
        e["payload"]
        for e in cloud.events
        if e["payload"].get("kind") == "devin_cloud_still_working"
    )
    assert still["cloud_url"] == "https://app.devin.ai/sessions/abc"
    assert "finished later" not in " ".join(cloud.said())

    await cloud.settled()

    assert "finished later" in " ".join(cloud.said())
    assert cloud.store.devin_thread_state("thread").cloud_end_confirmed_ms == 0
    assert "session/cancel" not in cloud.sent()


async def test_a_silent_cloud_session_is_not_reported_as_stalled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cloud = _Cloud(tmp_path, monkeypatch, quiet_s=1.0)
    monkeypatch.setattr(rc, "_ACP_IDLE_TIMEOUT_S", 0.2)
    monkeypatch.setattr(devin_watch, "QUIET_LIMIT_S", 60.0)

    outcome = await cloud.turn("QUIET build")

    assert outcome.status == "done" and outcome.error is None
    assert "finished later" in " ".join(cloud.said())


async def test_the_next_message_closes_the_watched_relay_without_cancelling_the_reply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cloud = _Cloud(tmp_path, monkeypatch, quiet_s=60)
    await cloud.turn("QUIET build")
    first = cloud.store.devin_thread_state("thread").cloud_session_id

    async with asyncio.timeout(30):
        outcome = await cloud.turn("and the docs", "turn-2")

    assert outcome.status == "done"
    assert "session/cancel" not in cloud.sent()
    assert cloud.sent().count("session/new") == 1 and "session/load" in cloud.sent()
    assert cloud.store.devin_thread_state("thread").cloud_session_id == first


async def test_stop_still_reaches_a_watched_relay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cloud = _Cloud(tmp_path, monkeypatch, quiet_s=3)
    await cloud.turn("QUIET build")

    cloud.cancel.set()
    await cloud.settled()

    assert "session/cancel" in cloud.sent()


async def test_closing_dodaios_does_not_cancel_the_cloud_reply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cloud = _Cloud(tmp_path, monkeypatch, quiet_s=60)
    monkeypatch.setattr(devin_watch, "QUIET_LIMIT_S", 60.0)
    running = cloud.turn("QUIET build")
    await _until(lambda: "session/prompt" in cloud.sent())

    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running

    assert "session/cancel" not in cloud.sent()
    assert cloud.store.devin_thread_state("thread").cloud_session_id


async def test_stop_during_a_cloud_turn_cancels_the_reply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cloud = _Cloud(tmp_path, monkeypatch)
    monkeypatch.setattr(devin_watch, "QUIET_LIMIT_S", 60.0)
    running = cloud.turn("SLOW build")
    await _until(lambda: any(e["kind"] == "text_delta" for e in cloud.events))

    cloud.cancel.set()
    outcome = await running

    assert outcome.status == "cancelled"
    assert "session/cancel" in cloud.sent()


async def test_a_waiting_approval_keeps_the_turn_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cloud = _Cloud(tmp_path, monkeypatch)

    running = cloud.turn("ASK before pushing")
    await _until(lambda: "devin_cloud_approval_waiting" in cloud.notices())
    await asyncio.sleep(1.0)

    assert not running.done()
    assert "devin_cloud_still_working" not in cloud.notices()
    cloud.release.set()
    assert (await running).status == "done"


@pytest.mark.parametrize("already_shown", [False, True])
async def test_what_the_session_did_meanwhile_is_filled_in_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, already_shown: bool
) -> None:
    cloud = _Cloud(tmp_path, monkeypatch)
    cloud.sessions_file.write_text(json.dumps({"cloud-1": ["old task"]}), encoding="utf-8")
    cloud.store.save_devin_thread_state("thread", cloud_session_id="cloud-1")
    if already_shown:
        cloud.store.append_event(
            "thread",
            make_event(
                "assistant_text",
                {"turn_id": "turn-0", "message_id": "m", "text": "replayed answer"},
            ),
        )

    outcome = await cloud.turn("continue")

    assert outcome.status == "done"
    assert cloud.said().count("replayed answer") == (0 if already_shown else 1)
