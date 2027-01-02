"""A provider-cloud turn reports what a local turn reports.

Three gaps a cloud thread had against the same thread on this computer:
the turn's tokens and cost never reached ``turn_finished``, a long cloud turn
was declared done after 30 minutes while the cloud still worked, and an
attached picture vanished (dropped from the prompt as "seen directly", then
never sent).
"""

from __future__ import annotations

import asyncio
import json
import urllib.error
from email.message import Message
from pathlib import Path
from typing import Any

import httpx
import pytest

from dodaios.agent_chat import plain_chat
from dodaios.agent_chat.runner_api import TurnHandle
from dodaios.agent_chat.runner_cli import (
    claude_cloud_stream,
    cloud_runner,
    codex_cloud_wham,
    codex_cloud_ws,
)
from dodaios.agent_chat.runner_cli import cloud as cloud_mod
from dodaios.agent_chat.runner_cli import drive as drive_mod
from dodaios.agent_chat.store import AgentChatSession


@pytest.fixture(autouse=True)
def _no_real_cloud_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    """Never read the developer's real Claude or Codex login in unit tests."""
    monkeypatch.setattr(cloud_runner, "load_claude_cloud_auth", lambda _env=None: None)
    monkeypatch.setattr(claude_cloud_stream, "load_claude_cloud_auth", lambda _env=None: None)
    monkeypatch.setattr(cloud_mod, "_codex_auth_tokens", lambda _env=None: ("", ""))
    monkeypatch.setattr(codex_cloud_wham, "_codex_auth_tokens", lambda _env=None: ("", ""))


class _Handle(TurnHandle):
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

        async def emit(event: dict[str, Any]) -> None:
            self.events.append(event)

        async def approve(*args: Any) -> str:
            pytest.fail("Unexpected approval request")

        session = AgentChatSession(
            session_id="s",
            title="",
            provider="claude-api",
            model="",
            effort="",
            cwd="",
            permission_mode="",
            vendor_session=None,
            created_ms=0,
            updated_ms=0,
            message_count=0,
            preview="",
            computer_id="cloud",
        )
        super().__init__(session, "turn-1", emit, approve, asyncio.Event())


def _sse(*payloads: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    for seq, payload in enumerate(payloads, start=1):
        envelope = {"sequence_num": str(seq), "payload": payload}
        lines += ["event: client_event", f"data: {json.dumps(envelope)}", ""]
    return lines


class _Resp:
    def __init__(self, lines: list[str], status: int = 200) -> None:
        self.status_code = status
        self._lines = lines

    async def __aenter__(self) -> _Resp:
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    async def aiter_lines(self):
        for line in self._lines:
            yield line

    def json(self) -> Any:
        return self._body

    _body: Any = None


def _client_class(streams: list[list[str]], working: str) -> type:
    """An httpx.AsyncClient stand-in: one SSE answer per connection.

    The session reports ``working`` while answers are left to stream, then idle.
    """

    class _Client:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> _Client:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        def stream(self, method: str, url: str, headers: dict[str, str]) -> _Resp:
            return _Resp(streams.pop(0) if streams else [])

        async def get(self, url: str, headers: dict[str, str]) -> _Resp:
            resp = _Resp([])
            resp._body = {"worker_status": working if streams else "idle"}
            return resp

        async def post(self, *args: Any, **kwargs: Any) -> _Resp:
            return _Resp([])

    return _Client


@pytest.mark.asyncio
async def test_claude_cloud_turn_reports_its_tokens_and_cost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cloud's ``result`` line fills ``turn_finished`` like a local turn's."""
    result = {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "result": "Done.",
        "usage": {"input_tokens": 5400, "output_tokens": 820},
        "total_cost_usd": 0.42,
    }
    lines = _sse(
        {
            "type": "assistant",
            "message": {"id": "m1", "content": [{"type": "text", "text": "Done."}]},
        },
        result,
    )
    monkeypatch.setattr(claude_cloud_stream.httpx, "AsyncClient", _client_class([lines], "running"))
    auth = claude_cloud_stream.ClaudeCloudAuth(access_token="bearer")  # noqa: S106
    monkeypatch.setattr(cloud_runner, "load_claude_cloud_auth", lambda _env=None: auth)
    monkeypatch.setattr(cloud_runner._rc, "claude_argv_prefix", lambda: ["claude"])
    monkeypatch.setattr(cloud_runner._rc, "_account_env", lambda _p: {})

    async def _created(*args: Any, **kwargs: Any):
        return 0, "https://claude.ai/code/session_01abcdefgh\n", "", False

    monkeypatch.setattr(cloud_runner, "run_pty_for_url", _created)
    handle = _Handle()
    is_cloud, _env, outcome = await drive_mod._maybe_run_async_cloud_turn(
        handle,
        runner="claude-cli",
        prompt="Fix it",
        cwd=tmp_path,
        effort="",
        resume=None,
        computer_id="cloud",
    )
    assert is_cloud is True and outcome is not None
    assert outcome.status == "done"
    assert outcome.usage == {"input_tokens": 5400, "output_tokens": 820}
    assert outcome.cost_usd == pytest.approx(0.42)
    assert outcome.vendor_session == "session_01abcdefgh"


@pytest.mark.asyncio
async def test_quiet_cloud_turn_stays_open_while_the_session_works(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Silence alone never ends a cloud turn; the answer after it still arrives."""
    # Every gap counts as long silence: the session's own status decides.
    monkeypatch.setattr(claude_cloud_stream, "_IDLE_LIMIT_S", 0.0)

    async def _no_wait(delay: float, cancel: Any) -> bool:
        return False

    monkeypatch.setattr(claude_cloud_stream, "_sleep_cancel", _no_wait)
    answer = _sse(
        {
            "type": "assistant",
            "message": {"id": "m9", "content": [{"type": "text", "text": "Late answer"}]},
        },
        {"type": "result", "subtype": "success", "is_error": False, "result": "Late answer"},
    )
    # Two quiet connections while the worker reports it runs, then the answer.
    client = _client_class([[], [], answer], "running")
    monkeypatch.setattr(claude_cloud_stream.httpx, "AsyncClient", client)
    handle = _Handle()
    outcome = await claude_cloud_stream.stream_claude_cloud_turn(
        handle,
        sid="session_01quiet",
        auth=claude_cloud_stream.ClaudeCloudAuth(access_token="bearer"),  # noqa: S106
        env={},
        start_seq=0,
        session_url="",
        cancel=handle.cancel,
        new_session=False,
    )
    assert outcome.streamed and outcome.status == "done"
    texts = [e["payload"]["text"] for e in handle.events if e["kind"] == "assistant_text"]
    assert texts == ["Late answer"]


@pytest.mark.asyncio
async def test_quiet_cloud_turn_ends_once_the_session_stopped_working(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A turn whose session went idle without a word is let go, not watched forever."""
    # Every gap counts as long silence: the session's own status decides.
    monkeypatch.setattr(claude_cloud_stream, "_IDLE_LIMIT_S", 0.0)

    async def _no_wait(delay: float, cancel: Any) -> bool:
        return False

    monkeypatch.setattr(claude_cloud_stream, "_sleep_cancel", _no_wait)
    started = _sse({"type": "system", "subtype": "init", "model": "claude-opus-5-5"})
    client = _client_class([started, [], []], "running")
    monkeypatch.setattr(claude_cloud_stream.httpx, "AsyncClient", client)
    handle = _Handle()
    outcome = await asyncio.wait_for(
        claude_cloud_stream.stream_claude_cloud_turn(
            handle,
            sid="session_01idle",
            auth=claude_cloud_stream.ClaudeCloudAuth(access_token="bearer"),  # noqa: S106
            env={},
            start_seq=0,
            session_url="",
            cancel=handle.cancel,
            new_session=False,
        ),
        timeout=5,
    )
    assert outcome.streamed is True


@pytest.mark.parametrize(
    ("runner", "computer_id", "reaches"),
    [
        ("claude-cli", "", True),
        ("codex-cli", "", True),
        ("claude-cli", "cloud", False),
        ("codex-cli", "cloud:env_1", False),
        ("claude-cli", "pc-42", True),  # base64 image blocks on stdin travel over SSH
        ("glm-cli", "pc-42", True),
        ("codex-cli", "pc-42", False),  # --image=<this computer's path> names nothing there
        ("opencode-cli", "", False),
    ],
)
def test_pictures_go_natively_only_where_they_arrive(
    runner: str, computer_id: str, reaches: bool
) -> None:
    """Where the CLI cannot take the picture, its description stays in the prompt."""
    assert plain_chat.native_images_reach(runner, computer_id) is reaches


@pytest.mark.asyncio
async def test_cloud_wait_has_no_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    loop = asyncio.get_running_loop()
    clock = loop.time
    elapsed = 0.0
    monkeypatch.setattr(loop, "time", lambda: clock() + elapsed)
    client = codex_cloud_ws._CodexCloudWsClient(None, _Handle(), new_thread=False)
    task = asyncio.create_task(codex_cloud_ws._wait_for_turn_or_cancel(client, None))
    await asyncio.sleep(0)
    elapsed += 7 * 86400
    for _ in range(10):
        await asyncio.sleep(0)
    assert not task.done()
    client.turn_done.set()
    assert await task is False
    assert client.turn_status == "done"


@pytest.mark.asyncio
async def test_unchanged_pending_status_survives_days(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loop = asyncio.get_running_loop()
    clock = loop.time
    elapsed = 0.0
    monkeypatch.setattr(loop, "time", lambda: clock() + elapsed)

    async def advance(*args: Any) -> bool:
        nonlocal elapsed
        elapsed += 86400
        return False

    replies = iter(["[PENDING]", "[PENDING]", "[READY]"])

    async def status(*args: Any, **kwargs: Any):
        return 1, next(replies), "", False

    monkeypatch.setattr(cloud_runner, "_run_subproc", status)
    monkeypatch.setattr(cloud_runner, "_sleep_cancellable", advance)
    state, _, stopped = await cloud_runner._poll_codex_task(
        ["codex"], "task", cwd=tmp_path, env={}, cancel=None
    )
    assert (state, stopped) == ("ready", False)
    queued = codex_cloud_wham.CodexTaskDetails("task", "pending", "queued", "", (), (), "", "")
    ready = codex_cloud_wham.CodexTaskDetails("task", "ready", "completed", "", (), (), "", "")
    snapshots = iter([queued, None, queued, ready])
    monkeypatch.setattr(codex_cloud_wham, "_sleep_wait", advance)
    monkeypatch.setattr(codex_cloud_wham, "get_wham_task_details", lambda *a, **kw: next(snapshots))
    assert await codex_cloud_wham.poll_wham_task(
        _Handle(), "task", env={}, cancel=None, reattach=True
    ) == (ready, False)


def _quiet_session() -> claude_cloud_stream._CloudStreamSession:
    auth = claude_cloud_stream.ClaudeCloudAuth(access_token="fake")  # noqa: S106
    ctx = claude_cloud_stream._CloudStreamSession(_Handle(), "s", auth, {}, 0, "", False)
    ctx.last_activity -= 86400
    return ctx


@pytest.mark.asyncio
async def test_quiet_stream_retries_unknown_status(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(claude_cloud_stream, "_IDLE_LIMIT_S", 0.0)
    ctx = _quiet_session()

    async def offline(*args: Any) -> str:
        return ""

    monkeypatch.setattr(claude_cloud_stream, "_session_status", offline)
    async with httpx.AsyncClient() as client:
        assert await claude_cloud_stream._still_working(client, ctx)


@pytest.mark.asyncio
@pytest.mark.parametrize("acknowledged", [False, True])
async def test_socket_loss_resumes_without_repeating_prompt_or_progress(
    monkeypatch: pytest.MonkeyPatch,
    acknowledged: bool,
) -> None:
    from websockets.asyncio.server import serve

    calls = []
    progress = {"id": "p", "type": "agentMessage", "text": "Working", "phase": "commentary"}
    final = {"id": "f", "type": "agentMessage", "text": "Done"}
    turn = {"id": "original", "status": "completed", "items": [progress, final]}

    async def server(ws: Any) -> None:
        async for raw in ws:
            req = json.loads(raw)
            method = req["method"]
            calls.append(method)
            if "id" not in req:
                continue
            result: dict[str, Any] = {}
            if method == "turn/start":
                if not acknowledged:
                    await ws.close()
                    return
                result = {"turn": {"id": "original"}}
            elif method == "thread/start":
                result = {"thread": {"id": "thread"}}
            elif method == "thread/resume":
                assert req["params"] == {"threadId": "thread"}
                result = {"thread": {"id": "thread", "turns": [turn]}}
            await ws.send(json.dumps({"id": req["id"], "result": result}))
            if method == "turn/start":
                frame = {"method": "item/completed", "params": {"item": progress}}
                await ws.send(json.dumps(frame))
                await ws.close()

    handle = _Handle()
    async with serve(server, "127.0.0.1", 0) as listener:
        port = listener.sockets[0].getsockname()[1]
        monkeypatch.setenv("DODAIOS_CODEX_CLOUD_WS", "1")
        monkeypatch.setenv("DODAIOS_CODEX_CLOUD_WS_URL", f"ws://127.0.0.1:{port}/")
        async with asyncio.timeout(8):
            result = await codex_cloud_ws.run_codex_cloud_ws_turn(
                handle,
                prompt="Go",
                access_token="fake",  # noqa: S106
                cancel=handle.cancel,
            )
    if not acknowledged:
        assert result.admitted and result.status == "error"
        assert calls.count("turn/start") == 1
        return
    assert result.admitted and result.status == "done"
    assert calls.count("turn/start") == calls.count("thread/resume") == 1
    assert [e["payload"]["text"] for e in handle.events if e["kind"] == "assistant_text"] == [
        "Working",
        "Done",
    ]


@pytest.mark.asyncio
async def test_rejected_cloud_read_ends_even_while_waiting_for_followup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def denied(*args: Any) -> None:
        raise urllib.error.HTTPError("https://example.invalid", 403, "Denied", Message(), None)

    monkeypatch.setattr(codex_cloud_wham, "_codex_auth_tokens", lambda env: ("fake", "acct"))
    monkeypatch.setattr(codex_cloud_wham, "_chatgpt_get_json", denied)
    async with asyncio.timeout(5):
        result, stopped = await codex_cloud_wham.poll_wham_task(
            _Handle(), "task", env={}, cancel=None, parent_id="parent"
        )
    assert not stopped and result is not None
    assert result.state == "failed" and "403" in result.error


@pytest.mark.asyncio
async def test_stop_interrupts_the_active_cloud_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []

    async def call(method: str, params: dict[str, str], **kwargs: Any) -> None:
        calls.append((method, params))

    handle = _Handle()
    client = codex_cloud_ws._CodexCloudWsClient(None, handle, new_thread=False)
    client.restore("thread", "active")
    monkeypatch.setattr(client, "call", call)
    handle.cancel.set()
    assert await codex_cloud_ws._wait_for_turn_or_cancel(client, handle.cancel)
    assert calls == [("turn/interrupt", {"threadId": "thread", "turnId": "active"})]


@pytest.mark.asyncio
async def test_offline_reattach_does_not_finish_after_silence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    replies = iter([503, 200])
    ctx = _quiet_session()
    monkeypatch.setattr(ctx, "is_turn_done", lambda: True)

    async def fetch(*args: Any, **kwargs: Any) -> int:
        return next(replies)

    async def backoff(*args: Any) -> bool:
        return False

    monkeypatch.setattr(claude_cloud_stream, "_fetch_paged_events", fetch)
    monkeypatch.setattr(claude_cloud_stream, "_wait_backoff", backoff)
    async with httpx.AsyncClient() as client:
        outcome = await claude_cloud_stream._catch_up_on_reattach(client, ctx, "s", None, None)
    assert outcome == (True, None)
    assert list(replies) == []
