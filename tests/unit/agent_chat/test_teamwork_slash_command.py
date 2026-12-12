"""Tests for the universal /teamwork slash command and sidebar team-member payload."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat import thread_commands, typeahead
from dodaios.agent_chat.team import SeatPick, TeamError, TeamThreads, TeamThreadStore

ALL_CODING_RUNNERS = (
    "claude-cli",
    "glm-cli",
    "codex-cli",
    "agy-cli",
    "grok-cli",
    "opencode-cli",
    "kimi-cli",
    "cursor-cli",
    "devin-cli",
    "dsh-cli",
)


@pytest.fixture(autouse=True)
def _clean_caches() -> Any:
    typeahead.forget_cli_commands()
    typeahead.forget_folder()
    yield
    typeahead.forget_cli_commands()
    typeahead.forget_folder()


def test_teamwork_suggested_across_all_coding_runners(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(typeahead, "cli_commands", lambda runner, folder=None: [])
    for runner in ALL_CODING_RUNNERS:
        got = typeahead.suggest(
            runner=runner,
            cwd=tmp_path,
            trigger="/",
            query="team",
            surface="agent",
            limit=50,
        )
        values = {row["value"] for row in got["items"]}
        assert "teamwork" in values, f"/teamwork missing for runner {runner}"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("", ("peers", "")),
        ("Build OAuth login", ("peers", "Build OAuth login")),
        ("--mode planner_builder Build OAuth login", ("planner_builder", "Build OAuth login")),
        ("--planned Build OAuth login", ("planner_builder", "Build OAuth login")),
        ("--mode plan Fix tests", ("planner_builder", "Fix tests")),
        ("--peers Review PR", ("peers", "Review PR")),
    ],
)
def test_parse_teamwork_args(raw: str, expected: tuple[str, str]) -> None:
    assert thread_commands.parse_teamwork_args(raw) == expected


def test_teamwork_handles_every_coding_runner() -> None:
    session = SimpleNamespace(session_id="s1", surface="agent", cwd=".")
    for runner in ALL_CODING_RUNNERS:
        assert thread_commands.handles(session, runner, "/teamwork Build feature")
        assert thread_commands.handles(session, runner, "/team Build feature")
        assert thread_commands.handles(session, runner, "/teamwork")
    jarvis_session = SimpleNamespace(session_id="s2", surface="jarvis", cwd=".")
    assert not thread_commands.handles(jarvis_session, "codex-cli", "/teamwork Build feature")


def test_teamwork_execute_starts_team_and_emits_notice(tmp_path: Path) -> None:
    emitted: list[tuple[str, dict[str, Any]]] = []
    started: list[dict[str, Any]] = []

    async def _emit(sid: str, event: dict[str, Any]) -> None:
        emitted.append((sid, event))

    async def _starter(*, task: str, cwd: str, mode: str) -> dict[str, Any]:
        started.append({"task": task, "cwd": cwd, "mode": mode})
        return {
            "team_id": "t-123",
            "title": "Auth refactor",
            "members": [{"member_id": "m1"}, {"member_id": "m2"}],
        }

    service = SimpleNamespace(_emit=_emit, team_starter=_starter)
    session = SimpleNamespace(session_id="s1", surface="agent", cwd=str(tmp_path))

    outcome = asyncio.run(
        thread_commands.execute(
            service, session, "claude-cli", "/teamwork --mode planner_builder Refactor auth"
        )
    )
    assert outcome.handled is True
    assert outcome.prompt is None
    assert started == [{"task": "Refactor auth", "cwd": str(tmp_path), "mode": "planner_builder"}]
    assert len(emitted) == 1
    assert emitted[0][0] == "s1"
    assert "Auth refactor" in emitted[0][1]["payload"]["text"]
    assert "2 agents" in emitted[0][1]["payload"]["text"]


def test_teamwork_execute_handles_empty_args_and_refusal(tmp_path: Path) -> None:
    emitted: list[tuple[str, dict[str, Any]]] = []

    async def _emit(sid: str, event: dict[str, Any]) -> None:
        emitted.append((sid, event))

    async def _failing_starter(*, task: str, cwd: str, mode: str) -> dict[str, Any]:
        raise TeamError("No coding agent is ready.")

    service = SimpleNamespace(_emit=_emit, team_starter=_failing_starter)
    session = SimpleNamespace(session_id="s1", surface="agent", cwd=str(tmp_path))

    usage_outcome = asyncio.run(thread_commands.execute(service, session, "codex-cli", "/teamwork"))
    assert usage_outcome.handled is True
    assert "Usage: /teamwork" in emitted[-1][1]["payload"]["text"]

    err_outcome = asyncio.run(
        thread_commands.execute(service, session, "codex-cli", "/teamwork Fix bug")
    )
    assert err_outcome.handled is True
    assert "No coding agent is ready." in emitted[-1][1]["payload"]["text"]


def test_team_threads_list_includes_sidebar_member_fields(tmp_path: Path) -> None:
    class _StubPort:
        def __init__(self) -> None:
            self.n = 0

        def open(self, **kwargs: Any) -> str:
            self.n += 1
            return f"sess-{self.n}"

        async def run(self, session_id: str, prompt: str, **kwargs: Any) -> Any:
            await asyncio.sleep(5)
            return SimpleNamespace(text="", cost_usd=None, error="")

        def cancel(self, session_id: str) -> None:
            pass

        def waiting(self, session_id: str) -> bool:
            return session_id == "sess-1"

        def delete(self, session_id: str) -> None:
            pass

    async def _run() -> list[dict[str, Any]]:
        store = TeamThreadStore(tmp_path / "team_threads.db")
        engine = TeamThreads(store, _StubPort())
        try:
            await engine.start(
                task="Ship bundled sidebar",
                cwd=str(tmp_path),
                seats=[
                    SeatPick(
                        provider="claude-api",
                        model="claude-opus",
                        name="Agent A",
                        family="claude",
                    ),
                    SeatPick(provider="codex-cli", model="gpt-5", name="Agent B", family="openai"),
                ],
                mode="planner_builder",
            )
            await asyncio.sleep(0.05)
            return engine.threads()
        finally:
            await engine.close()

    rows = asyncio.run(_run())
    assert len(rows) == 1
    members = rows[0]["members"]
    assert len(members) == 2
    assert members[0]["session_id"] == "sess-1"
    assert members[0]["model"] == "claude-opus"
    assert members[0]["role"] == "planner"
    assert isinstance(members[0]["working"], bool)
    assert isinstance(members[0]["waiting"], bool)
    assert members[1]["session_id"] == "sess-2"
    assert members[1]["role"] == "builder"
