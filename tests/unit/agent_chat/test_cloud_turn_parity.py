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
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat import plain_chat
from dodaios.agent_chat.runner_cli import claude_cloud_stream, cloud_runner, codex_cloud_wham
from dodaios.agent_chat.runner_cli import cloud as cloud_mod
from dodaios.agent_chat.runner_cli import drive as drive_mod


@pytest.fixture(autouse=True)
def _no_real_cloud_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    """Never read the developer's real Claude or Codex login in unit tests."""
    monkeypatch.setattr(cloud_runner, "load_claude_cloud_auth", lambda _env=None: None)
    monkeypatch.setattr(claude_cloud_stream, "load_claude_cloud_auth", lambda _env=None: None)
    monkeypatch.setattr(cloud_mod, "_codex_auth_tokens", lambda _env=None: ("", ""))
    monkeypatch.setattr(codex_cloud_wham, "_codex_auth_tokens", lambda _env=None: ("", ""))


class _Handle:
    def __init__(self) -> None:
        self.turn_id = "turn-1"
        self.cancel = asyncio.Event()
        self.events: list[dict[str, Any]] = []
        self.session = SimpleNamespace(model="", cloud_repo="", cloud_branch="")

    async def emit(self, event: dict[str, Any]) -> None:
        self.events.append(event)

    def on_conversation(self, sid: str) -> None:
        return None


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
