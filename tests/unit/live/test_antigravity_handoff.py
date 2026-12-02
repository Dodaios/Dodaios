from __future__ import annotations

import asyncio
import json
from pathlib import Path

import anyio
import pytest

from dodaios.live.antigravity_handoff import run_voice_client
from tests.fakes.fake_pty_manager import FakePtyManager


async def wait_for(check):
    async with asyncio.timeout(4):
        while not check():  # noqa: ASYNC110 - the shared fake records writes in a list
            await asyncio.sleep(0.01)


async def start(fake, statuses):
    async def report(state):
        statuses.append(state)

    task = asyncio.create_task(run_voice_client(fake, "agy", report))
    await wait_for(lambda: fake.spawns or task.done())
    return task


def publish(fake, tier, remaining=1):
    path = Path(fake.spawns[0]["cwd"]).parent / "account.json"
    path.write_text(
        json.dumps(
            {
                "plan_tier": tier,
                "agent_state": "idle",
                "quota": {"gemini-5h": {"remaining_fraction": remaining}},
            }
        ),
        encoding="utf-8",
    )


@pytest.mark.parametrize("tier", ["Google AI Ultra", "Pro", "Google AI Plus"])
async def test_entitled_client_starts_only_after_its_own_plan_report(monkeypatch, tier):
    monkeypatch.setenv("GEMINI_API_KEY", "excluded-test-value")
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
    fake = FakePtyManager()
    states = []
    task = await start(fake, states)
    spawn = fake.spawns[0]
    assert "GEMINI_API_KEY" not in spawn["env"]
    assert "GOOGLE_GENAI_USE_VERTEXAI" not in spawn["env"]
    argv = spawn["argv"]
    settings = json.loads(await anyio.Path(argv[argv.index("--settings") + 1]).read_text("utf-8"))
    assert settings["useG1Credits"] is False
    assert settings["modelProvider"] == ""
    await fake.emit("fake-pty-1", "Signed in with Google")
    assert not fake.writes
    publish(fake, tier)
    await wait_for(lambda: any("/voice live" in data for _, data in fake.writes))
    await wait_for(lambda: any(data == "\r" for _, data in fake.writes))
    assert "active" not in states
    await fake.emit("fake-pty-1", "Started voice chat")
    await wait_for(lambda: "active" in states)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert fake.closed
    assert not await anyio.Path(spawn["cwd"]).exists()


@pytest.mark.parametrize(
    ("tier", "remaining", "reason"),
    [
        ("Free", 1, "plan_required"),
        ("Enterprise", 1, "plan_required"),
        ("Google AI Pro", 0, "quota_exhausted"),
    ],
)
async def test_ineligible_client_never_starts_audio_or_fallback(tier, remaining, reason):
    fake = FakePtyManager()
    states = []
    task = await start(fake, states)
    publish(fake, tier, remaining)
    await asyncio.wait_for(task, 4)
    assert states[-1] == reason
    assert fake.writes == []
    assert len(fake.spawns) == 1
    assert fake.closed


async def test_expired_login_stops_before_requesting_audio():
    fake = FakePtyManager()
    states = []
    task = await start(fake, states)
    await fake.emit("fake-pty-1", "Your session has expired. Sign in again.")
    await asyncio.wait_for(task, 4)
    assert states[-1] == "sign_in"
    assert fake.writes == []
    assert len(fake.spawns) == 1
    assert fake.closed


async def test_provider_rejection_after_local_start_still_ends_without_fallback():
    fake = FakePtyManager()
    states = []
    task = await start(fake, states)
    publish(fake, "Google AI Pro")
    await wait_for(lambda: "\r" in fake.typed)
    await fake.emit("fake-pty-1", "Started voice chat")
    await wait_for(lambda: "active" in states)
    await fake.emit("fake-pty-1", "Error: Your session has expired. Sign in again.")
    await asyncio.wait_for(task, 4)
    assert states[-1] == "sign_in"
    assert fake.typed.count("/voice live") == 1
    assert len(fake.spawns) == 1
    assert fake.closed
