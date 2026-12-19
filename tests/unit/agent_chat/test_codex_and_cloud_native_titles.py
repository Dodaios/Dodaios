"""Tests for Codex local/cloud and Claude Cloud native thread titles."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat import runner_cli as rc
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.runner_api import TurnHandle
from dodaios.agent_chat.runner_cli import claude_cloud_stream, codex_cloud_wham, codex_title
from dodaios.agent_chat.store import AgentChatStore


class _FakePipe:
    def __init__(self) -> None:
        self._queue: asyncio.Queue[bytes] = asyncio.Queue()

    def push_json(self, obj: dict[str, Any]) -> None:
        self._queue.put_nowait((json.dumps(obj) + "\n").encode("utf-8"))

    def push_eof(self) -> None:
        self._queue.put_nowait(b"")

    async def readline(self) -> bytes:
        return await self._queue.get()


class _FakeCodexProc:
    def __init__(self) -> None:
        self.pid = 515151
        self.returncode: int | None = None
        self.stdout = _FakePipe()
        self.stderr = _FakePipe()
        self.stdin = None
        self._exit = asyncio.Event()

    def finish(self, code: int = 0) -> None:
        self.returncode = code
        self.stdout.push_eof()
        self.stderr.push_eof()
        self._exit.set()

    async def wait(self) -> int:
        await self._exit.wait()
        return self.returncode or 0

    def kill(self) -> None:
        self.finish(-9)


def test_pick_codex_title_model_prefers_lightweight_visible_model(tmp_path: Path) -> None:
    cache = {
        "models": [
            {"slug": "gpt-6.2-sol", "visibility": "list", "priority": 1},
            {"slug": "gpt-5.6-luna", "visibility": "hide", "priority": 2},
            {"slug": "gpt-6-luna", "visibility": "list", "priority": 7},
        ]
    }
    (tmp_path / "models_cache.json").write_text(json.dumps(cache), encoding="utf-8")
    assert codex_title.pick_codex_title_model({"CODEX_HOME": str(tmp_path)}) == "gpt-6-luna"


def test_request_codex_native_title_sends_thread_title_metadata_and_parses_sse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    auth = {"tokens": {"access_token": "tok-abc", "account_id": "acct-9"}}
    (tmp_path / "auth.json").write_text(json.dumps(auth), encoding="utf-8")
    (tmp_path / "models_cache.json").write_text(
        json.dumps({"models": [{"slug": "gpt-6-luna", "visibility": "list", "priority": 1}]}),
        encoding="utf-8",
    )
    captured: dict[str, Any] = {}

    class _FakeResp:
        status = 200

        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def read(self) -> bytes:
            lines = [
                'data: {"type":"response.output_text.delta","delta":"Faction Analysis "}',
                'data: {"type":"response.output_text.delta","delta":"for Dawn of War IV."}',
                'data: {"type":"response.completed","response":{}}',
                "data: [DONE]",
            ]
            return ("\n".join(lines) + "\n").encode("utf-8")

    def fake_urlopen(req: Any, timeout: float = 0.0) -> _FakeResp:
        captured["url"] = req.full_url
        captured["headers"] = {k.lower(): v for k, v in req.header_items()}
        captured["body"] = json.loads(req.data.decode("utf-8"))
        return _FakeResp()

    monkeypatch.setattr(codex_title.urllib.request, "urlopen", fake_urlopen)
    title = codex_title.request_codex_native_title(
        "Warhammer 40,000: Dawn of War IV analyze the factions",
        {"CODEX_HOME": str(tmp_path)},
    )
    assert title == "Faction Analysis for Dawn of War IV"
    assert captured["url"] == "https://chatgpt.com/backend-api/codex/responses"
    assert captured["headers"]["authorization"] == "Bearer tok-abc"
    assert captured["headers"]["chatgpt-account-id"] == "acct-9"
    assert json.loads(captured["headers"]["x-codex-turn-metadata"]) == {
        "thread_source": "thread_title"
    }
    assert captured["body"]["model"] == "gpt-6-luna"
    assert captured["body"]["tool_choice"] == "none"


def test_record_codex_session_name_appends_once_and_preserves_existing(tmp_path: Path) -> None:
    env = {"CODEX_HOME": str(tmp_path)}
    assert codex_title.record_codex_session_name(env, "01a2-thread", "Dawn of War IV") is True
    # Must never overwrite an already recorded thread name (e.g. from /rename).
    assert codex_title.record_codex_session_name(env, "01a2-thread", "Other Name") is False
    lines = (tmp_path / "session_index.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    row = json.loads(lines[0])
    assert row["id"] == "01a2-thread"
    assert row["thread_name"] == "Dawn of War IV"


def test_drive_cli_runs_codex_native_title_and_uses_opening_prompt_on_followup(
    tmp_path: Path,
) -> None:
    store = AgentChatStore(tmp_path / "chat.sqlite")
    session = store.create_session(
        provider="openai-codex",
        model="gpt-6.2-sol",
        effort="high",
        cwd=str(tmp_path),
        permission_mode="full-access",
        surface="agent",
    )
    opener = "Inspect the plugins section in detail"
    first_ev = make_event("user_message", {"text": opener, "typed": opener})
    second_ev = make_event("user_message", {"text": "Continue", "typed": "Continue"})
    store.append_event(session.session_id, first_ev)
    store.append_event(session.session_id, second_ev)
    session = store.get_session(session.session_id)
    assert session is not None

    seen_prompts: list[str] = []
    recorded: list[tuple[str, str]] = []
    events: list[dict[str, Any]] = []

    def fake_native_title(prompt: str) -> str:
        seen_prompts.append(prompt)
        return "Plugins Section Review"

    def fake_record_title(sid: str, named: str) -> bool:
        recorded.append((sid, named))
        return True

    async def _run() -> None:
        codex_tid = "01a25f3f-1916-7952-943a-8db85d3b037c"
        proc = _FakeCodexProc()
        proc.stdout.push_json({"type": "thread.started", "thread_id": codex_tid})
        proc.stdout.push_json(
            {
                "type": "item.completed",
                "item": {"id": "i1", "type": "agent_message", "text": "Done."},
            }
        )
        proc.stdout.push_json({"type": "turn.completed", "usage": {"input_tokens": 5}})
        proc.finish(0)
        plan = rc.CliPlan(
            argv=["codex", "exec"],
            env={"CODEX_HOME": str(tmp_path)},
            stdin_text="Continue",
            shape="codex",
            vendor_session=None,
            native_title=fake_native_title,
            record_title=fake_record_title,
        )

        async def emit(ev: dict[str, Any]) -> None:
            events.append(ev)

        async def ask(*args: Any, **kwargs: Any) -> str:
            return "allow"

        handle = TurnHandle(
            session=session,
            turn_id="turn-codex-1",
            emit=emit,
            request_approval=ask,
            cancel=asyncio.Event(),
            history=[first_ev, second_ev],
            control_service=SimpleNamespace(store=store),
        )
        outcome = await rc._drive_cli(
            handle,
            proc,
            plan,
            "codex-cli",
            cwd=tmp_path,
            started_at=0.0,
            placement=None,
            tree=None,
            bridge=None,
            title_prompt="Continue",
            is_identity=False,
        )
        assert outcome.status == "done"
        await asyncio.sleep(0.05)

    asyncio.run(_run())
    assert seen_prompts == [opener]
    assert recorded == [("01a25f3f-1916-7952-943a-8db85d3b037c", "Plugins Section Review")]
    updated = store.get_session(session.session_id)
    assert updated is not None and updated.cli_title == "Plugins Section Review"
    assert any(
        e["kind"] == "session_updated" and e["payload"].get("cli_title") == "Plugins Section Review"
        for e in events
    )


def test_codex_cloud_wham_poll_persists_and_emits_native_task_title(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = AgentChatStore(tmp_path / "chat.sqlite")
    session = store.create_session(
        provider="openai-codex",
        model="",
        effort="",
        cwd=str(tmp_path),
        permission_mode="full-access",
        surface="agent",
    )
    store.append_event(session.session_id, make_event("user_message", {"text": "fix cloud title"}))
    session = store.get_session(session.session_id)
    assert session is not None

    monkeypatch.setattr(
        codex_cloud_wham,
        "get_wham_task_details",
        lambda task_id, *, env, current_turn_only=True: codex_cloud_wham.CodexTaskDetails(
            task_id=task_id,
            state="ready",
            turn_status="completed",
            title="Fix Cloud Sidebar Title",
            assistant_messages=("Done.",),
            worklog_steps=(),
            diff="",
            error="",
        ),
    )
    events: list[dict[str, Any]] = []

    async def _run() -> None:
        async def emit(ev: dict[str, Any]) -> None:
            events.append(ev)

        handle = SimpleNamespace(
            turn_id="t-wham",
            session=session,
            emit=emit,
            control_service=SimpleNamespace(store=store),
            history=[],
        )
        details, cancelled = await codex_cloud_wham.poll_wham_task(
            handle, "task_e_123", env={}, cancel=None
        )
        assert not cancelled and details is not None

    asyncio.run(_run())
    updated = store.get_session(session.session_id)
    assert updated is not None and updated.cli_title == "Fix Cloud Sidebar Title"
    assert any(
        e["kind"] == "session_updated"
        and e["payload"].get("cli_title") == "Fix Cloud Sidebar Title"
        for e in events
    )


def test_claude_cloud_extracts_and_syncs_native_session_title(tmp_path: Path) -> None:
    assert (
        claude_cloud_stream.extract_claude_cloud_title(
            {"response_shape": {"title": "Publish Next Release"}}
        )
        == "Publish Next Release"
    )
    assert claude_cloud_stream.extract_claude_cloud_title({"title": "New Session"}) == ""

    store = AgentChatStore(tmp_path / "chat.sqlite")
    session = store.create_session(
        provider="claude-api",
        model="",
        effort="",
        cwd=str(tmp_path),
        permission_mode="default",
        surface="agent",
    )
    store.append_event(session.session_id, make_event("user_message", {"text": "publish release"}))
    session = store.get_session(session.session_id)
    assert session is not None
    events: list[dict[str, Any]] = []

    async def _run() -> None:
        async def emit(ev: dict[str, Any]) -> None:
            events.append(ev)

        handle = SimpleNamespace(
            turn_id="t-ccloud",
            session=session,
            emit=emit,
            control_service=SimpleNamespace(store=store),
        )
        auth = claude_cloud_stream.ClaudeCloudAuth(access_token="tok")  # noqa: S106
        ctx = claude_cloud_stream._CloudStreamSession(
            handle, "session_01abc", auth, {}, 0, "https://claude.ai/code/session_01abc", True
        )

        class _FakeResp:
            status_code = 200

            def json(self) -> dict[str, Any]:
                return {
                    "response_shape": {
                        "status": "active",
                        "worker_status": "idle",
                        "title": "Publish Next Release",
                    }
                }

        class _FakeClient:
            async def get(self, url: str, headers: dict[str, str]) -> _FakeResp:
                return _FakeResp()

        client: Any = _FakeClient()
        for title in ("New Session", "Prepare Release", "Prepare Release"):
            await claude_cloud_stream._dispatch_sse_frame(
                client, ctx, "session_update", json.dumps({"title": title})
            )
        assert [e["payload"] for e in events if e["kind"] == "session_updated"] == [
            {"cli_title": "Prepare Release", "title_pending": False}
        ]
        saved = store.get_session(session.session_id)
        assert saved is not None and saved.cli_title == "Prepare Release"

        info = await claude_cloud_stream._fetch_session_status(client, ctx)
        assert info == ("idle", "")

    asyncio.run(_run())
    updated = store.get_session(session.session_id)
    assert updated is not None and updated.cli_title == "Publish Next Release"
    assert any(
        e["kind"] == "session_updated" and e["payload"].get("cli_title") == "Publish Next Release"
        for e in events
    )


def test_first_turn_stale_blank_session_still_triggers_codex_title_immediately(
    tmp_path: Path,
) -> None:
    """Turn 1 must generate a native title even if the handle holds a blank-title snapshot."""
    store = AgentChatStore(tmp_path / "chat.sqlite")
    stale_session = store.create_session(
        provider="openai-codex",
        model="gpt-6.3-astra",
        effort="xhigh",
        cwd=str(tmp_path),
        permission_mode="full-access",
        surface="agent",
    )
    assert stale_session.title == ""
    opener = "Fix the coding agent terminal titles across all runners"
    store.append_event(stale_session.session_id, make_event("user_message", {"text": opener}))
    # Stale snapshot still has title == "", yet title_is_automatic must return True.
    assert store.title_is_automatic(stale_session) is True

    events: list[dict[str, Any]] = []
    title_emitted = asyncio.Event()

    async def _run() -> None:
        proc = _FakeCodexProc()
        plan = rc.CliPlan(
            argv=["codex", "exec"],
            env={"CODEX_HOME": str(tmp_path)},
            stdin_text=opener,
            shape="codex",
            vendor_session=None,
            native_title=lambda _prompt: "Fix Coding Agent Terminal Titles",
            record_title=lambda _sid, _name: True,
        )

        async def emit(ev: dict[str, Any]) -> None:
            events.append(ev)
            if ev.get("kind") == "session_updated" and ev.get("payload", {}).get("cli_title"):
                title_emitted.set()

        async def ask(*args: Any, **kwargs: Any) -> str:
            return "allow"

        handle = TurnHandle(
            session=stale_session,
            turn_id="turn-codex-turn1",
            emit=emit,
            request_approval=ask,
            cancel=asyncio.Event(),
            history=[],
            control_service=SimpleNamespace(store=store),
        )
        drive_task = asyncio.create_task(
            rc._drive_cli(
                handle,
                proc,
                plan,
                "codex-cli",
                cwd=tmp_path,
                started_at=0.0,
                placement=None,
                tree=None,
                bridge=None,
                title_prompt=opener,
                is_identity=False,
            )
        )
        # Native title must arrive BEFORE the CLI emits a single stdout line.
        await asyncio.wait_for(title_emitted.wait(), timeout=2.0)
        proc.stdout.push_json(
            {"type": "thread.started", "thread_id": "00000000-0000-4000-8000-000000000001"}
        )
        proc.stdout.push_json(
            {"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": "Ok."}}
        )
        proc.stdout.push_json({"type": "turn.completed", "usage": {"input_tokens": 5}})
        proc.finish(0)
        outcome = await drive_task
        assert outcome.status == "done", outcome.error

    asyncio.run(_run())
    updated = store.get_session(stale_session.session_id)
    assert updated is not None and updated.cli_title == "Fix Coding Agent Terminal Titles"
    assert any(
        e["kind"] == "session_updated"
        and e["payload"]
        == {"cli_title": "Fix Coding Agent Terminal Titles", "title_pending": False}
        for e in events
    )


def test_hosted_plan_from_meta_restores_codex_title_hooks() -> None:
    from dodaios.agent_chat.runner_cli.turn import _hosted_plan_from_meta

    plan = _hosted_plan_from_meta(
        "t-hosted-codex",
        {"shape": "codex", "model": "gpt-6.3-astra", "identity": False, "codex_home": ""},
    )
    assert callable(plan.native_title)
    assert callable(plan.record_title)

    identity_plan = _hosted_plan_from_meta(
        "t-hosted-lead",
        {"shape": "codex", "model": "gpt-6.3-astra", "identity": True, "codex_home": ""},
    )
    assert identity_plan.native_title is None
    assert identity_plan.record_title is None
