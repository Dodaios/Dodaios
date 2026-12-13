"""Native title wiring for Claude Code, GLM, and disk-backed coding CLIs."""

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
from dodaios.agent_chat.runner_cli.claude import (
    CLAUDE_TITLE_REQUEST_PREFIX,
    claude_reported_title,
    claude_title_request,
    clean_claude_title_description,
)
from dodaios.agent_chat.runner_cli.claude_stream import _ClaudeState, translate_claude_line
from dodaios.agent_chat.runner_cli.titles import _finish_cli_title
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agentic_ide import cli_title


class _FakeStdin:
    def __init__(self, on_write: Any = None) -> None:
        self.writes: list[str] = []
        self._closing = False
        self._on_write = on_write

    def write(self, data: bytes) -> None:
        text = data.decode("utf-8", errors="replace")
        self.writes.append(text)
        if self._on_write is not None:
            self._on_write(text)

    async def drain(self) -> None:
        await asyncio.sleep(0)

    def is_closing(self) -> bool:
        return self._closing

    def close(self) -> None:
        self._closing = True


class _FakePipe:
    def __init__(self) -> None:
        self._queue: asyncio.Queue[bytes] = asyncio.Queue()

    def push_json(self, obj: dict[str, Any]) -> None:
        self._queue.put_nowait((json.dumps(obj) + "\n").encode("utf-8"))

    def push_eof(self) -> None:
        self._queue.put_nowait(b"")

    async def readline(self) -> bytes:
        return await self._queue.get()


class _FakeProc:
    def __init__(self, on_stdin: Any = None) -> None:
        self.pid = 424242
        self.returncode: int | None = None
        self.stdout = _FakePipe()
        self.stderr = _FakePipe()
        self.stdin = _FakeStdin(on_write=on_stdin)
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


def test_clean_claude_title_description_strips_harness_and_skips_bare_commands() -> None:
    raw = (
        "<jarvis_turn_settings>\nReasoning effort for this turn: high\n</jarvis_turn_settings>\n\n"
        "Fix the native sidebar titles across coding agents"
    )
    assert (
        clean_claude_title_description(raw) == "Fix the native sidebar titles across coding agents"
    )
    assert clean_claude_title_description("/goal Fix all flaky tests") == "Fix all flaky tests"
    assert clean_claude_title_description("/compact") == ""
    assert clean_claude_title_description("/clear   ") == ""


def test_claude_title_request_and_response_parsing() -> None:
    req = json.loads(claude_title_request("jarvis-title-t1", "Fix sidebar titles", persist=True))
    assert req == {
        "type": "control_request",
        "request_id": "jarvis-title-t1",
        "request": {
            "subtype": "generate_session_title",
            "description": "Fix sidebar titles",
            "persist": True,
        },
    }
    ok_resp = {
        "type": "control_response",
        "response": {
            "subtype": "success",
            "request_id": "jarvis-title-t1",
            "response": {"title": "  Sidebar Native Titles  "},
        },
    }
    assert claude_reported_title(ok_resp, "jarvis-title-t1") == (True, "Sidebar Native Titles")
    assert claude_reported_title(ok_resp, "jarvis-title-other") == (False, "")
    assert claude_reported_title(ok_resp) == (True, "Sidebar Native Titles")

    null_resp = {
        "type": "control_response",
        "response": {
            "subtype": "success",
            "request_id": "jarvis-title-t1",
            "response": {"title": None},
        },
    }
    assert claude_reported_title(null_resp, "jarvis-title-t1") == (True, "")

    err_resp = {
        "type": "control_response",
        "response": {
            "subtype": "error",
            "request_id": "jarvis-title-t1",
            "error": "rate_limited",
        },
    }
    assert claude_reported_title(err_resp, "jarvis-title-t1") == (True, "")

    init_resp = {
        "type": "control_response",
        "response": {"subtype": "success", "request_id": "jarvis-init", "response": {}},
    }
    assert claude_reported_title(init_resp, "jarvis-title-t1") == (False, "")


def test_claude_system_session_title_changed_updates_state() -> None:
    st = _ClaudeState(turn_id="t1")
    translate_claude_line(
        {"type": "system", "subtype": "session_title_changed", "title": "  Live Claude Topic "},
        st,
    )
    assert st.cli_title == "Live Claude Topic"
    # Placeholders must be ignored.
    translate_claude_line(
        {"type": "system", "subtype": "session_title_changed", "title": "New Session"},
        st,
    )
    assert st.cli_title == "Live Claude Topic"


@pytest.mark.parametrize(
    ("runner", "provider"),
    [("claude-cli", "claude-code"), ("glm-cli", "glm")],
)
def test_drive_cli_requests_native_title_for_claude_and_glm_coding_threads(
    tmp_path: Path, runner: str, provider: str
) -> None:
    store = AgentChatStore(tmp_path / "chat.sqlite")
    session = store.create_session(
        provider=provider,
        model="",
        effort="",
        cwd=str(tmp_path),
        permission_mode="default",
        surface="agent",
    )
    store.append_event(
        session.session_id, make_event("user_message", {"text": "fix the terminal titles"})
    )
    session = store.get_session(session.session_id)
    assert session is not None

    events: list[dict[str, Any]] = []
    title_requests: list[dict[str, Any]] = []

    async def _run() -> None:
        def on_stdin(chunk: str) -> None:
            for line in chunk.splitlines():
                line = line.strip()
                if not line:
                    continue
                obj = json.loads(line)
                req = obj.get("request") if isinstance(obj.get("request"), dict) else {}
                if obj.get("type") == "control_request" and req.get("subtype") == (
                    "generate_session_title"
                ):
                    title_requests.append(obj)
                    proc.stdout.push_json(
                        {
                            "type": "control_response",
                            "response": {
                                "subtype": "success",
                                "request_id": obj["request_id"],
                                "response": {"title": "Fix Terminal Titles"},
                            },
                        }
                    )
                    proc.stdout.push_json(
                        {
                            "type": "assistant",
                            "message": {
                                "id": "m1",
                                "content": [{"type": "text", "text": "All fixed."}],
                            },
                        }
                    )
                    proc.stdout.push_json(
                        {"type": "result", "subtype": "success", "result": "All fixed."}
                    )
                    proc.finish(0)

        proc = _FakeProc(on_stdin=on_stdin)
        proc.stdout.push_json(
            {
                "type": "control_response",
                "response": {"subtype": "success", "request_id": "jarvis-init", "response": {}},
            }
        )
        proc.stdout.push_json({"type": "system", "subtype": "init", "session_id": "cl-sid-1"})

        plan = rc.CliPlan(
            argv=["claude"],
            env={},
            stdin_text=json.dumps({"type": "user", "message": {"role": "user", "content": "hi"}})
            + "\n",
            shape="claude",
            vendor_session=None,
            keep_stdin=True,
            control_init=rc.claude_control_init(),
        )

        async def emit(ev: dict[str, Any]) -> None:
            events.append(ev)

        async def ask(*args: Any, **kwargs: Any) -> str:
            return "allow"

        handle = TurnHandle(
            session=session,
            turn_id="turn-1",
            emit=emit,
            request_approval=ask,
            cancel=asyncio.Event(),
            control_service=SimpleNamespace(store=store),
        )
        outcome = await rc._drive_cli(
            handle,
            proc,
            plan,
            runner,
            cwd=tmp_path,
            started_at=0.0,
            placement=None,
            tree=None,
            bridge=None,
            title_prompt=(
                "<jarvis_turn_settings>effort: high</jarvis_turn_settings>\n\n"
                "fix the terminal titles"
            ),
            is_identity=False,
        )
        assert outcome.status == "done"

    asyncio.run(_run())
    assert len(title_requests) == 1
    assert title_requests[0]["request_id"].startswith(CLAUDE_TITLE_REQUEST_PREFIX)
    assert title_requests[0]["request"]["description"] == "fix the terminal titles"
    assert title_requests[0]["request"]["persist"] is True
    updated = store.get_session(session.session_id)
    assert updated is not None and updated.cli_title == "Fix Terminal Titles"
    assert any(
        e["kind"] == "session_updated" and e["payload"].get("cli_title") == "Fix Terminal Titles"
        for e in events
    )


def test_drive_cli_waits_briefly_when_result_precedes_title_response(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rc, "_CLAUDE_TITLE_GRACE_S", 1.5)
    monkeypatch.setattr(rc, "_RESULT_EXIT_GRACE_S", 0.05)
    store = AgentChatStore(tmp_path / "chat.sqlite")
    session = store.create_session(
        provider="claude-code",
        model="",
        effort="",
        cwd=str(tmp_path),
        permission_mode="default",
        surface="agent",
    )
    store.append_event(session.session_id, make_event("user_message", {"text": "quick question"}))
    session = store.get_session(session.session_id)
    assert session is not None

    events: list[dict[str, Any]] = []

    async def _run() -> None:
        loop = asyncio.get_running_loop()

        def on_stdin(chunk: str) -> None:
            for line in chunk.splitlines():
                line = line.strip()
                if not line:
                    continue
                obj = json.loads(line)
                req = obj.get("request") if isinstance(obj.get("request"), dict) else {}
                if obj.get("type") == "control_request" and req.get("subtype") == (
                    "generate_session_title"
                ):
                    # Result arrives immediately BEFORE the title response.
                    proc.stdout.push_json(
                        {"type": "result", "subtype": "success", "result": "Done."}
                    )

                    def _late_title(rid: str = obj["request_id"]) -> None:
                        proc.stdout.push_json(
                            {
                                "type": "control_response",
                                "response": {
                                    "subtype": "success",
                                    "request_id": rid,
                                    "response": {"title": "Quick Question"},
                                },
                            }
                        )
                        proc.finish(0)

                    loop.call_later(0.05, _late_title)

        proc = _FakeProc(on_stdin=on_stdin)
        proc.stdout.push_json({"type": "system", "subtype": "init", "session_id": "cl-sid-fast"})
        plan = rc.CliPlan(
            argv=["claude"],
            env={},
            stdin_text=json.dumps({"type": "user", "message": {"role": "user", "content": "hi"}})
            + "\n",
            shape="claude",
            vendor_session=None,
            keep_stdin=True,
            control_init=rc.claude_control_init(),
        )

        async def emit(ev: dict[str, Any]) -> None:
            events.append(ev)

        async def ask(*args: Any, **kwargs: Any) -> str:
            return "allow"

        handle = TurnHandle(
            session=session,
            turn_id="turn-fast",
            emit=emit,
            request_approval=ask,
            cancel=asyncio.Event(),
            control_service=SimpleNamespace(store=store),
        )
        outcome = await rc._drive_cli(
            handle,
            proc,
            plan,
            "claude-cli",
            cwd=tmp_path,
            started_at=0.0,
            placement=None,
            tree=None,
            bridge=None,
            title_prompt="quick question",
            is_identity=False,
        )
        assert outcome.status == "done"

    asyncio.run(_run())
    updated = store.get_session(session.session_id)
    assert updated is not None and updated.cli_title == "Quick Question"
    assert any(
        e["kind"] == "session_updated" and e["payload"].get("cli_title") == "Quick Question"
        for e in events
    )


@pytest.mark.parametrize(
    ("surface", "is_identity", "manual_title"),
    [
        ("jarvis", False, ""),
        ("agent", True, ""),
        ("agent", False, "User Custom Name"),
    ],
)
def test_drive_cli_skips_title_request_for_jarvis_identity_and_manual_title(
    tmp_path: Path, surface: str, is_identity: bool, manual_title: str
) -> None:
    store = AgentChatStore(tmp_path / "chat.sqlite")
    session = store.create_session(
        provider="claude-code",
        model="",
        effort="",
        cwd=str(tmp_path),
        permission_mode="default",
        surface=surface,
        title=manual_title,
    )
    store.append_event(session.session_id, make_event("user_message", {"text": "fix something"}))
    if manual_title:
        store.update_session(session.session_id, title=manual_title)
    session = store.get_session(session.session_id)
    assert session is not None

    title_requests: list[dict[str, Any]] = []

    async def _run() -> None:
        def on_stdin(chunk: str) -> None:
            for line in chunk.splitlines():
                line = line.strip()
                if not line:
                    continue
                obj = json.loads(line)
                req = obj.get("request") if isinstance(obj.get("request"), dict) else {}
                if obj.get("type") == "control_request" and req.get("subtype") == (
                    "generate_session_title"
                ):
                    title_requests.append(obj)

        proc = _FakeProc(on_stdin=on_stdin)
        proc.stdout.push_json({"type": "system", "subtype": "init", "session_id": "cl-sid-skip"})
        proc.stdout.push_json({"type": "result", "subtype": "success", "result": "OK"})
        proc.finish(0)
        plan = rc.CliPlan(
            argv=["claude"],
            env={},
            stdin_text=json.dumps({"type": "user", "message": {"role": "user", "content": "hi"}})
            + "\n",
            shape="claude",
            vendor_session=None,
            keep_stdin=True,
            control_init=rc.claude_control_init(),
        )

        async def emit(ev: dict[str, Any]) -> None:
            return None

        async def ask(*args: Any, **kwargs: Any) -> str:
            return "allow"

        handle = TurnHandle(
            session=session,
            turn_id="turn-skip",
            emit=emit,
            request_approval=ask,
            cancel=asyncio.Event(),
            control_service=SimpleNamespace(store=store),
        )
        await rc._drive_cli(
            handle,
            proc,
            plan,
            "claude-cli",
            cwd=tmp_path,
            started_at=0.0,
            placement=None,
            tree=None,
            bridge=None,
            title_prompt="fix something",
            is_identity=is_identity,
        )

    asyncio.run(_run())
    assert title_requests == []


def test_finish_cli_title_picks_up_disk_rename_and_schedules_late_recheck(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli_title.reset_for_tests()
    monkeypatch.setattr(rc, "_LATE_TITLE_RECHECK_S", 0.02)
    monkeypatch.setattr(cli_title.agent_sessions, "_grok_home", lambda home=None: tmp_path)
    store = AgentChatStore(tmp_path / "chat.sqlite")
    session = store.create_session(
        provider="grok-build",
        model="",
        effort="",
        cwd=str(tmp_path),
        permission_mode="default",
        surface="agent",
    )
    store.append_event(session.session_id, make_event("user_message", {"text": "build feature"}))
    session = store.get_session(session.session_id)
    assert session is not None

    emitted: list[dict[str, Any]] = []
    late_emitted: list[tuple[str, dict[str, Any]]] = []

    async def _run() -> None:
        async def emit(ev: dict[str, Any]) -> None:
            emitted.append(ev)

        async def svc_emit(sid: str, ev: dict[str, Any]) -> None:
            late_emitted.append((sid, ev))

        async def ask(*args: Any, **kwargs: Any) -> str:
            return "allow"

        handle = TurnHandle(
            session=session,
            turn_id="turn-late",
            emit=emit,
            request_approval=ask,
            cancel=asyncio.Event(),
            control_service=SimpleNamespace(store=store, _emit=svc_emit),
        )
        state = SimpleNamespace(cli_title="")
        kept = [""]

        # Summary file does not exist yet at turn end -> schedules late recheck.
        await _finish_cli_title(handle, session, kept, state, "grok-late-1", local=True)
        assert emitted == []

        # Grok flushes summary.json slightly after process exit.
        summary_dir = tmp_path / "sessions" / "proj" / "grok-late-1"
        summary_dir.mkdir(parents=True)
        (summary_dir / "summary.json").write_text(
            json.dumps({"generated_title": "Late Grok Title"}), encoding="utf-8"
        )
        await asyncio.sleep(0.08)

        # Follow-up turn where the title on disk was renamed updates kept_title too.
        (summary_dir / "summary.json").write_text(
            json.dumps({"session_summary": "Renamed Grok Title"}), encoding="utf-8"
        )
        kept = ["Late Grok Title"]
        await _finish_cli_title(handle, session, kept, state, "grok-late-1", local=True)

    asyncio.run(_run())
    assert any(
        sid == session.session_id
        and ev["kind"] == "session_updated"
        and ev["payload"].get("cli_title") == "Late Grok Title"
        for sid, ev in late_emitted
    )
    assert any(
        ev["kind"] == "session_updated" and ev["payload"].get("cli_title") == "Renamed Grok Title"
        for ev in emitted
    )
    updated = store.get_session(session.session_id)
    assert updated is not None and updated.cli_title == "Renamed Grok Title"
