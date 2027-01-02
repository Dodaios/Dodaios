"""Unit tests for pre-session and mid-session cloud confirmations (Claude Cloud & Codex Cloud)."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat.questions import PERSON, QuestionAnswer, QuestionOption, QuestionSpec
from dodaios.agent_chat.runner_cli import (
    claude_cloud_stream,
    cloud_prompts,
    cloud_pty,
    cloud_runner,
    codex_cloud_wham,
    codex_cloud_ws,
)
from dodaios.agent_chat.runner_cli import (
    cloud as cloud_mod,
)
from dodaios.agent_chat.runner_cli.cloud_prompts import leave_cloud_plan_mode
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.core.tool_read_only import set_chat_read_only
from dodaios.safety.bypass import ORDER, OUTSIDE, asks_first


@pytest.fixture(autouse=True)
def _no_real_cloud_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    """Never read the developer's real Claude or Codex login in unit tests."""
    monkeypatch.setattr(cloud_runner, "load_claude_cloud_auth", lambda _env=None: None)
    monkeypatch.setattr(claude_cloud_stream, "load_claude_cloud_auth", lambda _env=None: None)
    monkeypatch.setattr(cloud_mod, "_codex_auth_tokens", lambda _env=None: ("", ""))
    monkeypatch.setattr(codex_cloud_wham, "_codex_auth_tokens", lambda _env=None: ("", ""))


class _InteractiveControlService:
    """Minimal interactive service double supporting questions, session rules and deny feedback."""

    def __init__(self, *, store: Any = None) -> None:
        self.store = store
        self.question_calls: list[tuple[str, tuple[QuestionSpec, ...], str]] = []
        self.cancelled_questions: list[tuple[str, str]] = []
        self._question_handler: Any = None
        self._rules: dict[str, list[dict[str, Any]]] = {}
        self._deny_feedback: dict[tuple[str, str], str] = {}
        self._open_futures: dict[str, asyncio.Future[list[QuestionAnswer]]] = {}

    def cli_session_rules(self, session_id: str) -> list[dict[str, Any]]:
        return self._rules.setdefault(session_id, [])

    def set_deny_feedback(self, session_id: str, call_id: str, text: str) -> None:
        self._deny_feedback[(session_id, call_id)] = text

    def take_deny_feedback(self, session_id: str, call_id: str) -> str:
        return self._deny_feedback.pop((session_id, call_id), "")

    async def open_questions(
        self,
        session_id: str,
        specs: tuple[QuestionSpec, ...],
        *,
        asker: str = "",
        timeout_s: float | None = None,
        rationed: bool = True,
    ) -> str:
        del timeout_s, rationed
        qid = f"q-{len(self.question_calls) + 1}"
        self.question_calls.append((session_id, specs, asker))
        fut: asyncio.Future[list[QuestionAnswer]] = asyncio.get_running_loop().create_future()
        self._open_futures[qid] = fut
        if callable(self._question_handler):
            res = self._question_handler(qid, specs, fut)
            if asyncio.iscoroutine(res):
                asyncio.create_task(res)
        return qid

    async def wait_questions(
        self, session_id: str, question_id: str, timeout_s: float | None = None
    ) -> list[QuestionAnswer] | None:
        del session_id, timeout_s
        fut = self._open_futures[question_id]
        return await fut

    def cancel_question(self, session_id: str, question_id: str) -> bool:
        self.cancelled_questions.append((session_id, question_id))
        fut = self._open_futures.pop(question_id, None)
        if fut is not None and not fut.done():
            fut.set_result([QuestionAnswer("", None, "cancelled")])
            return True
        return False


class _InteractiveHandle:
    """Turn handle double with approval & question UI surfaces."""

    def __init__(
        self,
        *,
        turn_id: str = "t-cloud",
        session_id: str = "sess-1",
        permission_mode: str = "default",
        build_mode: str = "auto",
        surface: str = "agent",
        store: Any = None,
    ) -> None:
        self.turn_id = turn_id
        self.cancel = asyncio.Event()
        self.events: list[dict[str, Any]] = []
        self.conversations: list[str] = []
        self.approval_calls: list[tuple[str, str, dict[str, Any], str]] = []
        self.approval_handler: Any = None
        self.control_service = _InteractiveControlService(store=store)
        self.session = SimpleNamespace(
            session_id=session_id,
            surface=surface,
            model="",
            permission_mode=permission_mode,
            build_mode=build_mode,
            cloud_repo="",
            cloud_branch="",
        )

    async def emit(self, event: dict[str, Any]) -> None:
        self.events.append(event)

    def on_conversation(self, sid: str) -> None:
        self.conversations.append(sid)

    async def request_approval(
        self, call_id: str, name: str, args: dict[str, Any], summary: str
    ) -> str:
        self.approval_calls.append((call_id, name, dict(args), summary))
        if callable(self.approval_handler):
            res = self.approval_handler(call_id, name, args, summary)
            return await res if asyncio.iscoroutine(res) else str(res)
        return "allow"


# ----------------------------------------------------------------- capability parity


def test_cloud_capabilities_report_approvals_and_permission_mode_honestly() -> None:
    claude = cloud_mod.cloud_capability("claude-cli")
    codex = cloud_mod.cloud_capability("codex-cli")
    devin = cloud_mod.cloud_capability("devin-cli")
    assert (
        claude is not None
        and claude.supports_approvals is True
        and claude.supports_permission_mode is True
    )
    assert (
        codex is not None
        and codex.supports_approvals is True
        and codex.supports_permission_mode is True
    )
    assert (
        devin is not None
        and devin.supports_approvals is False
        and devin.supports_permission_mode is False
    )


# ----------------------------------------------------------------- QuestionsMixin.cancel_question


@pytest.mark.asyncio
async def test_service_cancel_question_resolves_single_open_card(tmp_path: Path) -> None:
    store = AgentChatStore(tmp_path / "chat.db")
    try:
        svc = AgentChatService(store, default_cwd=lambda *_: str(tmp_path))
        session = svc.create_session(provider="claude-api", surface="agent", cwd=str(tmp_path))
        # Mark a live running turn so open_questions accepts the card.
        gate = asyncio.Event()
        dummy_task = asyncio.create_task(gate.wait())
        running: dict[str, Any] = svc._running
        running[session.session_id] = SimpleNamespace(
            turn_id="turn-q1",
            task=dummy_task,
            asks=0,
            has_output=False,
            is_output=lambda _ev: False,
        )
        try:
            spec = QuestionSpec(
                question="Use staging environment?",
                options=(QuestionOption("Staging"), QuestionOption("Production")),
            )
            qid = await svc.open_questions(
                session.session_id, (spec,), asker="Claude Cloud", timeout_s=None, rationed=False
            )
            assert qid in svc.pending_questions(session.session_id)
            assert svc.cancel_question(session.session_id, qid) is True
            assert svc.cancel_question(session.session_id, qid) is False
            await asyncio.sleep(0.05)
            assert svc.pending_questions(session.session_id) == []
            events = store.list_events(session.session_id)
            resolved = [e for e in events if e["kind"] == "question_resolved"]
            assert len(resolved) == 1
            assert resolved[0]["payload"]["answers"][0]["source"] == "cancelled"
        finally:
            gate.set()
            await dummy_task
    finally:
        store.close()


# ----------------------------------------------------------------- PTY startup prompt bridge


def test_parse_pty_prompt_recognizes_claude_trust_menu_and_yn() -> None:
    trust_screen = """
╭────────────────────────────────────────────────────────╮
│ Do you trust the files in this folder?                 │
│ /workspace/Dodaios                                     │
│                                                        │
│ ❯ 1. Yes, proceed                                      │
│   2. No, exit                                          │
│                                                        │
│ Enter to confirm · Esc to cancel                       │
╰────────────────────────────────────────────────────────╯
"""
    parsed = cloud_prompts.parse_pty_prompt(trust_screen)
    assert parsed is not None
    assert parsed.kind == "menu"
    assert [lbl for lbl, _ in parsed.options] == ["Yes, proceed", "No, exit"]
    assert parsed.options[0][1] == "\r"
    assert parsed.options[1][1] == "\x1b[B\r"

    yn = cloud_prompts.parse_pty_prompt("Configure cloud environment now? [y/N] ")
    assert yn is not None
    assert yn.kind == "yes_no"
    assert yn.options == (("Yes", "y\r"), ("No", "n\r"))


@pytest.mark.asyncio
async def test_pty_prompt_bridge_approves_declines_selects_and_pauses_timeout(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    class _InteractiveFakePty:
        def __init__(self, initial_chunks: list[str], on_write: Any) -> None:
            self.writes: list[str] = []
            self.terminated = False
            self._alive = True
            self._chunks = list(initial_chunks)
            self._on_write = on_write

        @property
        def pid(self) -> int:
            return 1001

        @property
        def exitstatus(self) -> int | None:
            return None if self._alive else 0

        def write(self, data: str) -> None:
            self.writes.append(data)
            reply = self._on_write(data)
            if reply:
                self._chunks.append(reply)

        def setwinsize(self, rows: int, cols: int) -> None:
            del rows, cols

        def read(self, size: int) -> str:
            del size
            if self._chunks:
                return self._chunks.pop(0)
            if not self._alive:
                raise EOFError
            return ""

        def isalive(self) -> bool:
            return self._alive

        def terminate(self, force: bool) -> None:
            del force
            self.terminated = True
            self._alive = False

    # Case 1: Claude trust menu approved even when human waits longer than timeout_s.
    pty_trust = _InteractiveFakePty(
        [
            "Do you trust the files in this folder?\r\n"
            "❯ 1. Yes, proceed\r\n"
            "  2. No, exit\r\n"
            "Enter to confirm · Esc to cancel\r\n"
        ],
        lambda keys: "https://claude.ai/code/session_trusted_1\r\n" if keys == "\r" else "",
    )
    monkeypatch.setattr(
        "dodaios.terminal.backend.make_pty_backend",
        lambda: SimpleNamespace(spawn=lambda **kw: pty_trust),
    )

    handle = _InteractiveHandle()

    async def _slow_approve(_cid: str, name: str, args: dict[str, Any], _summary: str) -> str:
        assert name == "CloudStartupPrompt"
        assert args["allow_always"] is False
        await asyncio.sleep(0.25)  # longer than timeout_s=0.18!
        return "allow"

    handle.approval_handler = _slow_approve
    seen: set[str] = set()

    async def _on_prompt(cleaned: str) -> cloud_pty.PtyPromptAction | None:
        p = cloud_prompts.parse_pty_prompt(cleaned)
        if p is None or p.fingerprint in seen:
            return None
        seen.add(p.fingerprint)
        keys, declined = await cloud_prompts.answer_pty_prompt(
            handle, p, provider_label="Claude Cloud"
        )
        return cloud_pty.PtyPromptAction(
            keys=keys or "", abort=declined, abort_error="Declined" if declined else ""
        )

    code, raw, err, cancelled = await cloud_pty.run_pty_for_url(
        ["claude", "--cloud", "hi"],
        cwd=tmp_path,
        env={},
        url_pattern=cloud_runner._CLAUDE_URL_RE,
        timeout_s=0.18,
        grace_s=0.04,
        on_prompt=_on_prompt,
        prompt_idle_s=0.04,
    )
    assert (code, err, cancelled) == (0, "", False)
    assert "session_trusted_1" in raw
    assert "\r" in pty_trust.writes

    # Case 2: Multi-option cloud environment menu chooses option #2 via QuestionCard.
    pty_menu = _InteractiveFakePty(
        [
            "Select a cloud environment:\r\n"
            "❯ 1. Default\r\n"
            "  2. GPU Sandbox\r\n"
            "  3. Staging\r\n"
            "Enter to confirm · Esc to cancel\r\n"
        ],
        lambda keys: "https://claude.ai/code/session_env2\r\n" if keys == "\x1b[B\r" else "",
    )
    monkeypatch.setattr(
        "dodaios.terminal.backend.make_pty_backend",
        lambda: SimpleNamespace(spawn=lambda **kw: pty_menu),
    )
    handle2 = _InteractiveHandle()
    handle2.control_service._question_handler = lambda _qid, _specs, fut: fut.set_result(
        [QuestionAnswer("GPU Sandbox", 1, PERSON)]
    )
    seen2: set[str] = set()

    async def _on_menu(cleaned: str) -> cloud_pty.PtyPromptAction | None:
        p = cloud_prompts.parse_pty_prompt(cleaned)
        if p is None or p.fingerprint in seen2:
            return None
        seen2.add(p.fingerprint)
        keys, declined = await cloud_prompts.answer_pty_prompt(
            handle2, p, provider_label="Claude Cloud"
        )
        return cloud_pty.PtyPromptAction(keys=keys or "", abort=declined)

    code2, raw2, err2, cancelled2 = await cloud_pty.run_pty_for_url(
        ["claude", "--cloud", "hi"],
        cwd=tmp_path,
        env={},
        url_pattern=cloud_runner._CLAUDE_URL_RE,
        timeout_s=2.0,
        grace_s=0.04,
        on_prompt=_on_menu,
        prompt_idle_s=0.04,
    )
    assert (code2, err2, cancelled2) == (0, "", False)
    assert "session_env2" in raw2
    assert pty_menu.writes == ["\x1b[B\r"]

    # Case 3: Decline aborts cleanly with abort_error.
    pty_yn = _InteractiveFakePty(["Create new cloud environment? [y/N] "], lambda _k: "")
    monkeypatch.setattr(
        "dodaios.terminal.backend.make_pty_backend",
        lambda: SimpleNamespace(spawn=lambda **kw: pty_yn),
    )
    handle3 = _InteractiveHandle()
    handle3.approval_handler = lambda *_a: "deny"
    seen3: set[str] = set()

    async def _on_decline(cleaned: str) -> cloud_pty.PtyPromptAction | None:
        p = cloud_prompts.parse_pty_prompt(cleaned)
        if p is None or p.fingerprint in seen3:
            return None
        seen3.add(p.fingerprint)
        keys, declined = await cloud_prompts.answer_pty_prompt(
            handle3, p, provider_label="Claude Cloud"
        )
        return cloud_pty.PtyPromptAction(
            keys=keys or "",
            abort=declined,
            abort_error="Claude Cloud startup confirmation was declined." if declined else "",
        )

    code3, _, err3, cancelled3 = await cloud_pty.run_pty_for_url(
        ["claude", "--cloud", "hi"],
        cwd=tmp_path,
        env={},
        url_pattern=cloud_runner._CLAUDE_URL_RE,
        timeout_s=2.0,
        grace_s=0.04,
        on_prompt=_on_decline,
        prompt_idle_s=0.04,
    )
    assert code3 != 0 and cancelled3 is False and "declined" in err3.lower()
    assert pty_yn.writes == ["n\r"]


@pytest.mark.skipif(os.name == "nt", reason="POSIX openpty fallback test")
@pytest.mark.asyncio
async def test_posix_openpty_fallback_bridges_live_prompt(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Real child process inside stdlib pty.openpty() asks [y/N] and prints URL after approval."""
    script = (
        "import sys; "
        "sys.stdout.write('Allow cloud setup? [y/N] '); sys.stdout.flush(); "
        "ans = sys.stdin.readline().strip().lower(); "
        "print('https://claude.ai/code/session_posix_ok' if ans == 'y' else 'ABORTED', flush=True)"
    )

    class _UnavailableBackend:
        def spawn(self, **_kw: Any) -> Any:
            raise RuntimeError("ptyprocess unavailable")

    monkeypatch.setattr("dodaios.terminal.backend.make_pty_backend", lambda: _UnavailableBackend())
    handle = _InteractiveHandle()
    handle.approval_handler = lambda *_a: "allow"
    seen: set[str] = set()

    async def _on_prompt(cleaned: str) -> cloud_pty.PtyPromptAction | None:
        p = cloud_prompts.parse_pty_prompt(cleaned)
        if p is None or p.fingerprint in seen:
            return None
        seen.add(p.fingerprint)
        keys, declined = await cloud_prompts.answer_pty_prompt(
            handle, p, provider_label="Claude Cloud"
        )
        return cloud_pty.PtyPromptAction(keys=keys or "", abort=declined)

    code, raw, err, cancelled = await cloud_pty.run_pty_for_url(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        env=dict(os.environ),
        url_pattern=cloud_runner._CLAUDE_URL_RE,
        timeout_s=10.0,
        grace_s=0.05,
        on_prompt=_on_prompt,
        prompt_idle_s=0.08,
    )
    assert (code, err, cancelled) == (0, "", False)
    assert "session_posix_ok" in raw
    assert len(handle.approval_calls) == 1


# ----------------------------------------------------------------- Claude Cloud mid-session


class _QueueSseClient:
    """Fake httpx.AsyncClient driving SSE lines via an asyncio.Queue and capturing POSTs."""

    def __init__(self, queue: asyncio.Queue[str | None], on_post: Any = None) -> None:
        self.queue = queue
        self.on_post = on_post
        self.posts: list[tuple[str, dict[str, str], dict[str, Any]]] = []

    async def __aenter__(self) -> _QueueSseClient:
        return self

    async def __aexit__(self, *_a: Any) -> None:
        return None

    async def post(self, url: str, *, headers: dict[str, str], json: dict[str, Any]) -> Any:
        self.posts.append((url, dict(headers), json))
        if callable(self.on_post):
            res = self.on_post(url, headers, json)
            if asyncio.iscoroutine(res):
                await res
        return SimpleNamespace(status_code=200)

    def stream(self, method: str, url: str, headers: dict[str, str]) -> Any:
        del method, url, headers
        queue = self.queue

        class _Resp:
            status_code = 200

            async def __aenter__(self) -> _Resp:
                return self

            async def __aexit__(self, *_a: Any) -> None:
                return None

            async def aiter_lines(self):
                while True:
                    item = await queue.get()
                    if item is None:
                        break
                    yield item

        return _Resp()


def _sse_client_event(seq: int, payload: dict[str, Any], source: str = "worker") -> list[str]:
    env = {"sequence_num": str(seq), "source": source, "payload": payload}
    return ["event: client_event", f"id: {seq}", f"data: {json.dumps(env)}", ""]


@pytest.mark.asyncio
async def test_claude_cloud_mid_session_approvals_questions_plan_dialog_elicitation_and_sync(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = AgentChatStore(tmp_path / "chat.db")
    try:
        db_sess = store.create_session(
            provider="claude-api",
            model="",
            effort="",
            surface="agent",
            cwd=str(tmp_path),
            permission_mode="plan",
            build_mode="default",
            computer_id="cloud",
        )
        handle = _InteractiveHandle(
            turn_id="turn-claude-interactive",
            session_id=db_sess.session_id,
            permission_mode="plan",
            build_mode="default",
            store=store,
        )
        handle.session = db_sess

        queue: asyncio.Queue[str | None] = asyncio.Queue()

        def push(seq: int, payload: dict[str, Any], source: str = "worker") -> None:
            for line in _sse_client_event(seq, payload, source=source):
                queue.put_nowait(line)

        # Sequence driven reactively as each POST arrives!
        decisions = iter(["allow", "allow_always", "deny", "allow", "allow"])

        def _approve(call_id: str, name: str, args: dict[str, Any], _summary: str) -> str:
            dec = next(decisions)
            if dec == "deny":
                handle.control_service.set_deny_feedback(
                    db_sess.session_id, call_id, "Do not delete dist"
                )
            return dec

        handle.approval_handler = _approve

        q_step = 0

        def _answer_q(_qid: str, specs: tuple[QuestionSpec, ...], fut: Any) -> None:
            nonlocal q_step
            q_step += 1
            if q_step == 1:
                # AskUserQuestion
                fut.set_result([QuestionAnswer("Postgres", 1, PERSON)])
            elif q_step == 2:
                # request_user_dialog choices
                fut.set_result([QuestionAnswer("Staging", 0, PERSON)])
            else:
                # MCP form elicitation (enum + boolean + integer)
                assert len(specs) == 3
                fut.set_result(
                    [
                        QuestionAnswer("prod", 1, PERSON),
                        QuestionAnswer("Yes", 0, PERSON),
                        QuestionAnswer("3", None, PERSON),
                    ]
                )

        handle.control_service._question_handler = _answer_q

        # Enqueue initial stream events: init (worker in auto -> sync to plan), then prompts.
        push(1, {"type": "system", "subtype": "init", "permissionMode": "auto"})
        push(
            2,
            {
                "type": "control_request",
                "request_id": "req-bash-1",
                "request": {
                    "subtype": "can_use_tool",
                    "tool_name": "Bash",
                    "tool_use_id": "tu-1",
                    "input": {"command": "pytest -q"},
                },
            },
        )
        push(
            3,
            {
                "type": "control_request",
                "request_id": "req-read-always",
                "request": {
                    "subtype": "can_use_tool",
                    "tool_name": "Read",
                    "tool_use_id": "tu-2",
                    "input": {"file_path": "/workspace/a.py"},
                },
            },
        )
        push(
            4,
            {
                "type": "control_request",
                "request_id": "req-rm-deny",
                "request": {
                    "subtype": "can_use_tool",
                    "tool_name": "Bash",
                    "tool_use_id": "tu-3",
                    "input": {"command": "rm -rf dist"},
                },
            },
        )
        push(
            5,
            {
                "type": "control_request",
                "request_id": "req-ask",
                "request": {
                    "subtype": "can_use_tool",
                    "tool_name": "AskUserQuestion",
                    "tool_use_id": "tu-4",
                    "input": {
                        "questions": [
                            {
                                "question": "Which DB?",
                                "header": "DB",
                                "options": [{"label": "SQLite"}, {"label": "Postgres"}],
                            }
                        ]
                    },
                },
            },
        )
        push(
            6,
            {
                "type": "control_request",
                "request_id": "req-plan",
                "request": {
                    "subtype": "can_use_tool",
                    "tool_name": "ExitPlanMode",
                    "tool_use_id": "tu-5",
                    "input": {"plan": "1. Build cloud bridge"},
                },
            },
        )
        push(
            7,
            {
                "type": "control_request",
                "request_id": "req-dialog",
                "request": {
                    "subtype": "request_user_dialog",
                    "title": "Deploy target",
                    "options": [
                        {"label": "Staging", "value": "stg"},
                        {"label": "Prod", "value": "prd"},
                    ],
                },
            },
        )
        push(
            8,
            {
                "type": "control_request",
                "request_id": "req-elicit-form",
                "request": {
                    "subtype": "elicitation",
                    "mcp_server_name": "deploy-mcp",
                    "message": "Configure deployment",
                    "requestedSchema": {
                        "type": "object",
                        "properties": {
                            "env": {"type": "string", "enum": ["dev", "prod"]},
                            "confirm": {"type": "boolean"},
                            "retries": {"type": "integer"},
                        },
                    },
                },
            },
        )
        push(
            9,
            {
                "type": "control_request",
                "request_id": "req-elicit-url",
                "request": {
                    "subtype": "elicitation",
                    "mcp_server_name": "oauth-mcp",
                    "mode": "url",
                    "url": "https://example.com/auth",
                    "message": "Authorize tool",
                },
            },
        )

        posted_by_req: dict[str, dict[str, Any]] = {}
        set_mode_posts: list[dict[str, Any]] = []
        sent_second_read = False

        def _on_post(url: str, headers: dict[str, str], body: dict[str, Any]) -> None:
            nonlocal sent_second_read
            assert url.endswith("/v1/code/sessions/cse_live1/events")
            assert headers["anthropic-client-platform"] == "web_claude_ai"
            ev = body["events"][0]["payload"]
            if ev.get("type") == "control_request":
                set_mode_posts.append(ev)
                return
            if ev.get("type") == "control_response":
                rid = ev["response"]["request_id"]
                posted_by_req[rid] = ev["response"]
                # Once Read was allow_always'd, trigger a second Read that must auto-allow!
                if rid == "req-read-always" and not sent_second_read:
                    sent_second_read = True
                    push(
                        10,
                        {
                            "type": "control_request",
                            "request_id": "req-read-auto",
                            "request": {
                                "subtype": "can_use_tool",
                                "tool_name": "Read",
                                "tool_use_id": "tu-6",
                                "input": {"file_path": "/workspace/b.py"},
                            },
                        },
                    )
                if len(posted_by_req) == 9:
                    push(
                        11,
                        {
                            "type": "assistant",
                            "message": {
                                "id": "m-done",
                                "content": [{"type": "text", "text": "All confirmed."}],
                            },
                        },
                    )
                    push(12, {"type": "result", "subtype": "success", "is_error": False})
                    queue.put_nowait(None)

        fake_client = _QueueSseClient(queue, on_post=_on_post)
        monkeypatch.setattr(claude_cloud_stream.httpx, "AsyncClient", lambda *a, **kw: fake_client)

        auth = claude_cloud_stream.ClaudeCloudAuth(access_token="tok", org_uuid="org-1")  # noqa: S106
        outcome = await claude_cloud_stream.stream_claude_cloud_turn(
            handle,
            sid="session_live1",
            auth=auth,
            env={},
            start_seq=0,
            session_url="https://claude.ai/code/session_live1",
            cancel=handle.cancel,
            new_session=True,
            permission_mode="plan",
        )
        assert outcome.streamed is True and outcome.status == "done"

        # 1. Permission mode synced to "plan" after system/init reported "auto".
        assert any(
            p["request"] == {"subtype": "set_permission_mode", "mode": "plan"}
            for p in set_mode_posts
        )
        # 2. Bash allowed once.
        assert posted_by_req["req-bash-1"]["response"]["behavior"] == "allow"
        assert posted_by_req["req-bash-1"]["tool_use_id"] == "tu-1"
        # 3. Read allow_always sent updatedPermissions AND auto-allowed second Read!
        assert posted_by_req["req-read-always"]["response"]["updatedPermissions"]
        assert posted_by_req["req-read-auto"]["response"]["behavior"] == "allow"
        assert len([c for c in handle.approval_calls if c[1] == "Read"]) == 1
        # 4. Bash deny carried feedback.
        assert posted_by_req["req-rm-deny"]["response"] == {
            "behavior": "deny",
            "message": "Do not delete dist",
        }
        # 5. AskUserQuestion sent answers.
        assert posted_by_req["req-ask"]["response"]["updatedInput"]["answers"] == {
            "Which DB?": "Postgres"
        }
        # 6. ExitPlanMode transitioned plan -> default and sent setMode updatedPermissions.
        assert posted_by_req["req-plan"]["response"]["updatedPermissions"] == [
            {"type": "setMode", "mode": "default", "destination": "session"}
        ]
        assert store.get_session(db_sess.session_id).permission_mode == "default"
        assert any(e["kind"] == "session_updated" for e in handle.events)
        # 7. request_user_dialog completed with chosen value.
        assert posted_by_req["req-dialog"]["response"] == {
            "status": "completed",
            "result": {"selected": "Staging", "value": "stg", "index": 0},
        }
        # 8. Form elicitation coerced types cleanly.
        assert posted_by_req["req-elicit-form"]["response"] == {
            "action": "accept",
            "content": {"env": "prod", "confirm": True, "retries": 3},
        }
        # 9. URL elicitation accepted.
        assert posted_by_req["req-elicit-url"]["response"] == {"action": "accept", "content": {}}
    finally:
        store.close()


@pytest.mark.parametrize(
    ("ordered", "stance", "goes_on_in"),
    [
        ("", "", "bypassPermissions"),
        (ORDER, "", "default"),
        (OUTSIDE, "", "default"),
        ("", "plan", "plan"),  # a turn that only reads
    ],
)
async def test_an_approved_cloud_plan_lifts_no_limit_of_the_turn_that_made_it(
    tmp_path: Path, ordered: str, stance: str, goes_on_in: str
) -> None:
    store = AgentChatStore(":memory:")
    thread = store.create_session(
        provider="claude-api", model="", effort="", cwd=str(tmp_path),
        permission_mode="bypassPermissions",
    )
    handle: Any = _InteractiveHandle(store=store)
    handle.session, handle.stance = thread, stance
    try:
        with asks_first(ordered):
            assert await leave_cloud_plan_mode(handle, "claude-cli") == goes_on_in
    finally:
        set_chat_read_only(thread.session_id, False)
    assert handle.session.permission_mode == goes_on_in
    assert store.get_session(thread.session_id).permission_mode == "bypassPermissions"


async def test_a_cloud_turn_that_only_reads_still_does_after_a_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.agent_chat import remote_turn_resume
    from dodaios.agent_chat.service import _Running

    store = AgentChatStore(":memory:")
    service = AgentChatService(store)
    thread = store.create_session(
        provider="claude-api", model="", effort="", cwd=str(tmp_path),
        permission_mode="bypassPermissions",
    )
    went_on_in: list[str] = []

    async def goes_on(handle: Any, _record: dict[str, Any], **_kwargs: Any) -> None:
        went_on_in.append(await leave_cloud_plan_mode(handle, "claude-cli"))

    monkeypatch.setattr(remote_turn_resume, "resume_remote_turn", goes_on)
    run = _Running("t1", asyncio.Event())
    service._running[thread.session_id] = run  # noqa: SLF001
    state = {"runner": "claude-cli", "stance": "plan"}
    service._resume_remote_turn(thread, run, {"state": state}, [])  # noqa: SLF001
    await asyncio.wait_for(run.task, 10)
    assert went_on_in == ["plan"]


@pytest.mark.asyncio
async def test_claude_cloud_external_settlement_closes_open_card_without_posting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    handle = _InteractiveHandle()
    card_opened = asyncio.Event()
    card_cancelled = asyncio.Event()

    async def _hanging_approval(*_a: Any) -> str:
        card_opened.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            card_cancelled.set()
            raise

    handle.approval_handler = _hanging_approval
    queue: asyncio.Queue[str | None] = asyncio.Queue()

    async def _feed() -> None:
        for line in _sse_client_event(
            1,
            {
                "type": "control_request",
                "request_id": "req-ext-1",
                "request": {
                    "subtype": "can_use_tool",
                    "tool_name": "Bash",
                    "tool_use_id": "tu-ext",
                    "input": {"command": "echo hi"},
                },
            },
        ):
            queue.put_nowait(line)
        await asyncio.wait_for(card_opened.wait(), timeout=2.0)
        # Settled externally in claude.ai web UI!
        for line in _sse_client_event(
            2,
            {"type": "control_response", "response": {"request_id": "req-ext-1"}},
            source="client",
        ):
            queue.put_nowait(line)
        await asyncio.wait_for(card_cancelled.wait(), timeout=2.0)
        for line in _sse_client_event(
            3,
            {
                "type": "assistant",
                "message": {"id": "m1", "content": [{"type": "text", "text": "Done"}]},
            },
        ):
            queue.put_nowait(line)
        for line in _sse_client_event(
            4, {"type": "result", "subtype": "success", "is_error": False}
        ):
            queue.put_nowait(line)
        queue.put_nowait(None)

    fake_client = _QueueSseClient(queue)
    monkeypatch.setattr(claude_cloud_stream.httpx, "AsyncClient", lambda *a, **kw: fake_client)
    feeder = asyncio.create_task(_feed())
    try:
        outcome = await claude_cloud_stream.stream_claude_cloud_turn(
            handle,
            sid="session_ext1",
            auth=claude_cloud_stream.ClaudeCloudAuth(access_token="tok"),  # noqa: S106
            env={},
            start_seq=0,
            session_url="",
            cancel=handle.cancel,
            new_session=False,
        )
    finally:
        await feeder

    assert outcome.streamed is True and outcome.status == "done"
    assert card_cancelled.is_set()
    assert fake_client.posts == []


# ----------------------------------------------------------------- Codex pre-session & CaaS


def test_codex_caas_environment_discovery_filters_drafts_and_deduplicates(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("dodaios.agent_chat.runner_cli._account_env", lambda _p: {})
    monkeypatch.setattr(cloud_mod, "_codex_auth_tokens", lambda _env: ("tok", "acct"))
    monkeypatch.setattr(cloud_mod, "_codex_cloud_environments", lambda _cwd: [])

    def _fake_get(url: str, _tok: str, _acct: str) -> Any:
        if "scope=user" in url and "v2/environment-configs" in url:
            return {
                "data": [
                    {"id": "asenvcfg_1", "name": "Dodaios Dev", "status": "ready"},
                    {"id": "asenvcfg_draft", "name": "Draft Env", "status": "draft"},
                ]
            }
        if "scope=workspace" in url and "v2/environment-configs" in url:
            return {
                "data": [
                    {"id": "asenvcfg_1", "name": "Dodaios Dev", "status": "ready"},
                    {"id": "asenvcfg_ws", "name": "Team Env", "status": "ready"},
                ]
            }
        return []

    monkeypatch.setattr(cloud_mod, "_chatgpt_get_json", _fake_get)
    res = cloud_mod.resolve_codex_environment("Dodaios/Dodaios", tmp_path)
    assert res.caas_only is True
    assert [e["id"] for e in res.caas_environments] == ["asenvcfg_1", "asenvcfg_ws"]
    listed = cloud_mod.list_cloud_environments("codex-cli", tmp_path, repo="Dodaios/Dodaios")
    assert [e["id"] for e in listed["environments"]] == ["asenvcfg_1", "asenvcfg_ws"]


@pytest.mark.asyncio
async def test_codex_pre_session_provision_confirmation_respects_decline_and_approve(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("DODAIOS_CODEX_CLOUD_WS", "0")
    monkeypatch.setattr(cloud_runner._rc, "_account_env", lambda _p: {})
    monkeypatch.setattr(codex_cloud_wham, "_codex_auth_tokens", lambda _env: ("tok", "acct"))
    monkeypatch.setattr(
        cloud_runner,
        "resolve_codex_environment",
        lambda repo, cwd, auto_provision=False: cloud_mod.CodexEnvResolution(),
    )

    provisioned: list[str] = []
    monkeypatch.setattr(
        cloud_runner,
        "provision_codex_wham_environment",
        lambda repo, tok, acct: (
            provisioned.append(repo),
            {"id": "env_new_1", "label": repo, "detail": repo},
        )[1],
    )

    # Decline -> zero POSTs, turn cancelled cleanly!
    h_deny = _InteractiveHandle(turn_id="t-deny")
    h_deny.approval_handler = lambda *_a: "deny"
    st, err, sid = await cloud_runner.run_async_cloud_turn(
        h_deny,
        runner="codex-cli",
        prompt="Run tests",
        cwd=tmp_path,
        model="",
        effort="",
        resume=None,
        cloud_env="",
        cloud_repo="Dodaios/Dodaios",
        cloud_branch="main",
    )
    assert (st, err, sid) == ("cancelled", None, None)
    assert provisioned == []
    assert h_deny.approval_calls[0][1] == "CloudEnvironmentSetup"
    assert h_deny.approval_calls[0][2]["allow_always"] is False

    # Approve -> provisions and submits task!
    h_ok = _InteractiveHandle(turn_id="t-ok")
    h_ok.approval_handler = lambda *_a: "allow"
    submitted_envs: list[str] = []
    monkeypatch.setattr(
        cloud_runner,
        "submit_wham_turn",
        lambda prompt, target, env: (
            submitted_envs.append(target["new_task"]["environment_id"]),
            codex_cloud_wham.WhamTurnReceipt("task_created_1", "u1"),
        )[1],
    )

    async def _fast_poll(*_a: Any, **_kw: Any):
        return (
            codex_cloud_wham.CodexTaskDetails(
                task_id="task_created_1",
                state="ready",
                turn_status="completed",
                title="Run tests",
                assistant_messages=("All green.",),
                worklog_steps=(),
                diff="",
                error="",
            ),
            False,
        )

    monkeypatch.setattr(cloud_runner, "poll_wham_task", _fast_poll)
    st2, err2, sid2 = await cloud_runner.run_async_cloud_turn(
        h_ok,
        runner="codex-cli",
        prompt="Run tests",
        cwd=tmp_path,
        model="",
        effort="",
        resume=None,
        cloud_env="",
        cloud_repo="Dodaios/Dodaios",
        cloud_branch="main",
    )
    assert (st2, err2, sid2) == ("done", None, "task_created_1")
    assert provisioned == ["Dodaios/Dodaios"]
    assert submitted_envs == ["env_new_1"]


@pytest.mark.asyncio
async def test_codex_pre_session_disambiguates_multiple_environments_via_question_card(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("DODAIOS_CODEX_CLOUD_WS", "0")
    monkeypatch.setattr(cloud_runner._rc, "_account_env", lambda _p: {})
    monkeypatch.setattr(codex_cloud_wham, "_codex_auth_tokens", lambda _env: ("tok", "acct"))
    monkeypatch.setattr(
        cloud_runner,
        "resolve_codex_environment",
        lambda repo, cwd, auto_provision=False: cloud_mod.CodexEnvResolution(
            environments=(
                {"id": "env_a", "label": "Frontend", "detail": "org/web"},
                {"id": "env_b", "label": "Backend", "detail": "org/api"},
            )
        ),
    )

    chosen_envs: list[str] = []
    monkeypatch.setattr(
        cloud_runner,
        "submit_wham_turn",
        lambda prompt, target, env: (
            chosen_envs.append(target["new_task"]["environment_id"]),
            codex_cloud_wham.WhamTurnReceipt("task_pick_1", "u1"),
        )[1],
    )

    async def _fast_poll(*_a: Any, **_kw: Any):
        return (
            codex_cloud_wham.CodexTaskDetails(
                task_id="task_pick_1",
                state="ready",
                turn_status="completed",
                title="Check",
                assistant_messages=("Checked.",),
                worklog_steps=(),
                diff="",
                error="",
            ),
            False,
        )

    monkeypatch.setattr(cloud_runner, "poll_wham_task", _fast_poll)

    handle = _InteractiveHandle()
    handle.control_service._question_handler = lambda _qid, _specs, fut: fut.set_result(
        [QuestionAnswer("Backend", 1, PERSON)]
    )
    st, err, sid = await cloud_runner.run_async_cloud_turn(
        handle,
        runner="codex-cli",
        prompt="Check",
        cwd=tmp_path,
        model="",
        effort="",
        resume=None,
        cloud_env="",
        cloud_repo="",
        cloud_branch="main",
    )
    assert (st, err, sid) == ("done", None, "task_pick_1")
    assert chosen_envs == ["env_b"]
    assert len(handle.control_service.question_calls) == 1


# ----------------------------------------------------------------- Codex Cloud App-Server WS


def test_codex_ws_policy_maps_all_permission_modes() -> None:
    assert codex_cloud_ws.codex_ws_policy("plan") == ("on-request", "read-only", "user")
    assert codex_cloud_ws.codex_ws_policy("auto") == ("on-request", "workspace-write", "user")
    assert codex_cloud_ws.codex_ws_policy("approve-for-me") == (
        "on-request",
        "workspace-write",
        "auto_review",
    )
    assert codex_cloud_ws.codex_ws_policy("full-access") == (
        "never",
        "danger-full-access",
        "user",
    )


@pytest.mark.asyncio
async def test_codex_cloud_ws_end_to_end_approvals_questions_elicitations_and_resume(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from websockets.asyncio.server import serve

    seen_headers: list[dict[str, str]] = []
    rpc_log: list[tuple[str, dict[str, Any]]] = []
    server_replies: dict[Any, dict[str, Any]] = {}
    ext_card_opened = asyncio.Event()
    ext_card_cancelled = asyncio.Event()

    async def _server(ws: Any) -> None:
        seen_headers.append(dict(ws.request.headers))
        async for raw in ws:
            msg = json.loads(raw)
            method = msg.get("method")
            req_id = msg.get("id")
            if method is None and req_id is not None:
                server_replies[req_id] = msg.get("result", {})
                continue
            params = msg.get("params") or {}
            rpc_log.append((method, params))
            if method == "initialize":
                await ws.send(
                    json.dumps({"jsonrpc": "2.0", "id": req_id, "result": {"server": "fake"}})
                )
            elif method == "thread/start":
                await ws.send(
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "result": {"thread": {"id": "thr-cloud-1"}},
                        }
                    )
                )
            elif method == "thread/resume":
                await ws.send(
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "result": {"thread": {"id": params["threadId"]}},
                        }
                    )
                )
            elif method == "turn/start":
                turn_id = (
                    "turn-2"
                    if params.get("input", [{}])[0].get("text") == "Follow up"
                    else "turn-1"
                )
                await ws.send(
                    json.dumps(
                        {"jsonrpc": "2.0", "id": req_id, "result": {"turn": {"id": turn_id}}}
                    )
                )
                if turn_id == "turn-1":
                    await ws.send(
                        json.dumps(
                            {
                                "jsonrpc": "2.0",
                                "method": "item/reasoning/summaryTextDelta",
                                "params": {"delta": "Checking workspace...\n"},
                            }
                        )
                    )
                    # 1. Command approval
                    await ws.send(
                        json.dumps(
                            {
                                "jsonrpc": "2.0",
                                "id": "srv-cmd-1",
                                "method": "item/commandExecution/requestApproval",
                                "params": {
                                    "threadId": "thr-cloud-1",
                                    "turnId": "turn-1",
                                    "itemId": "it-1",
                                    "command": ["pytest", "-q"],
                                    "cwd": "/workspace",
                                    "reason": "Run unit tests",
                                },
                            }
                        )
                    )
                    # 2. File change approval
                    await ws.send(
                        json.dumps(
                            {
                                "jsonrpc": "2.0",
                                "id": "srv-file-1",
                                "method": "item/fileChange/requestApproval",
                                "params": {
                                    "threadId": "thr-cloud-1",
                                    "turnId": "turn-1",
                                    "itemId": "it-2",
                                    "reason": "Edit config.py",
                                    "grantRoot": "/workspace/src",
                                },
                            }
                        )
                    )
                    # 3. Extra permissions approval
                    await ws.send(
                        json.dumps(
                            {
                                "jsonrpc": "2.0",
                                "id": "srv-perm-1",
                                "method": "item/permissions/requestApproval",
                                "params": {
                                    "threadId": "thr-cloud-1",
                                    "turnId": "turn-1",
                                    "itemId": "it-3",
                                    "reason": "Allow network access to PyPI",
                                    "permissions": {"network": {"hosts": ["pypi.org"]}},
                                },
                            }
                        )
                    )
                    # 4. User input question
                    await ws.send(
                        json.dumps(
                            {
                                "jsonrpc": "2.0",
                                "id": "srv-ask-1",
                                "method": "item/tool/requestUserInput",
                                "params": {
                                    "threadId": "thr-cloud-1",
                                    "turnId": "turn-1",
                                    "itemId": "it-4",
                                    "questions": [
                                        {
                                            "id": "target",
                                            "header": "Target",
                                            "question": "Which target?",
                                            "options": [
                                                {"label": "Linux", "description": "Ubuntu"},
                                                {"label": "Windows", "description": "Win11"},
                                            ],
                                        }
                                    ],
                                },
                            }
                        )
                    )
                    # 5. MCP elicitation (form)
                    await ws.send(
                        json.dumps(
                            {
                                "jsonrpc": "2.0",
                                "id": "srv-elicit-1",
                                "method": "mcpServer/elicitation/request",
                                "params": {
                                    "threadId": "thr-cloud-1",
                                    "serverName": "github-mcp",
                                    "request": {
                                        "mode": "form",
                                        "message": "Confirm PR merge",
                                        "requestedSchema": {
                                            "type": "object",
                                            "properties": {"squash": {"type": "boolean"}},
                                        },
                                    },
                                },
                            }
                        )
                    )
                    # 6. Server request resolved externally
                    await ws.send(
                        json.dumps(
                            {
                                "jsonrpc": "2.0",
                                "id": "srv-ext-1",
                                "method": "item/commandExecution/requestApproval",
                                "params": {
                                    "threadId": "thr-cloud-1",
                                    "turnId": "turn-1",
                                    "itemId": "it-ext",
                                    "command": "echo external",
                                },
                            }
                        )
                    )
                    await asyncio.wait_for(ext_card_opened.wait(), timeout=3.0)
                    await ws.send(
                        json.dumps(
                            {
                                "jsonrpc": "2.0",
                                "method": "serverRequest/resolved",
                                "params": {"requestId": "srv-ext-1"},
                            }
                        )
                    )
                    await asyncio.wait_for(ext_card_cancelled.wait(), timeout=3.0)

                    # Wait briefly until all 5 interactive replies arrive.
                    for _ in range(50):
                        if len(server_replies) >= 5:
                            break
                        await asyncio.sleep(0.02)

                    await ws.send(
                        json.dumps(
                            {
                                "jsonrpc": "2.0",
                                "method": "item/agentMessage/delta",
                                "params": {"delta": "All Codex approvals handled."},
                            }
                        )
                    )
                    await ws.send(
                        json.dumps(
                            {
                                "jsonrpc": "2.0",
                                "method": "item/completed",
                                "params": {
                                    "item": {
                                        "id": "msg-1",
                                        "type": "agentMessage",
                                        "text": "All Codex approvals handled.",
                                    }
                                },
                            }
                        )
                    )
                    await ws.send(
                        json.dumps(
                            {
                                "jsonrpc": "2.0",
                                "method": "turn/completed",
                                "params": {"turn": {"id": "turn-1", "status": "completed"}},
                            }
                        )
                    )
                else:
                    await ws.send(
                        json.dumps(
                            {
                                "jsonrpc": "2.0",
                                "method": "item/completed",
                                "params": {
                                    "item": {
                                        "id": "msg-2",
                                        "type": "agentMessage",
                                        "text": "Resumed WS thread.",
                                    }
                                },
                            }
                        )
                    )
                    await ws.send(
                        json.dumps(
                            {
                                "jsonrpc": "2.0",
                                "method": "turn/completed",
                                "params": {"turn": {"id": "turn-2", "status": "completed"}},
                            }
                        )
                    )

    async with serve(_server, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        monkeypatch.setenv("DODAIOS_CODEX_CLOUD_WS", "1")
        monkeypatch.setenv("DODAIOS_CODEX_CLOUD_WS_URL", f"ws://127.0.0.1:{port}/")
        monkeypatch.setattr(cloud_runner._rc, "_account_env", lambda _p: {})
        monkeypatch.setattr(
            codex_cloud_wham, "_codex_auth_tokens", lambda _env: ("ws-tok", "acct-9")
        )
        monkeypatch.setattr(
            cloud_runner,
            "resolve_codex_environment",
            lambda repo, cwd, auto_provision=False: cloud_mod.CodexEnvResolution(
                caas_only=True,
                caas_environments=(
                    {"id": "asenvcfg_99", "label": "Dodaios/Dodaios", "detail": "Dodaios/Dodaios"},
                ),
            ),
        )

        handle = _InteractiveHandle(permission_mode="auto")

        async def _approve_ws(call_id: str, name: str, args: dict[str, Any], _summary: str) -> str:
            if call_id == "it-ext":
                ext_card_opened.set()
                try:
                    await asyncio.Future()
                except asyncio.CancelledError:
                    ext_card_cancelled.set()
                    raise
            if name == "Bash":
                return "allow"
            if name == "Edit":
                return "allow_always"
            if name == "CloudPermissions":
                return "allow_always"
            return "allow"

        handle.approval_handler = _approve_ws
        q_idx = 0

        def _answer_ws_q(_qid: str, _specs: Any, fut: Any) -> None:
            nonlocal q_idx
            q_idx += 1
            if q_idx == 1:
                fut.set_result([QuestionAnswer("Linux", 0, PERSON)])
            else:
                fut.set_result([QuestionAnswer("Yes", 0, PERSON)])

        handle.control_service._question_handler = _answer_ws_q

        # Turn 1 over WS!
        st1, err1, sid1 = await cloud_runner.run_async_cloud_turn(
            handle,
            runner="codex-cli",
            prompt="Run and fix",
            cwd=tmp_path,
            model="",
            effort="",
            resume=None,
            cloud_env="",
            cloud_repo="Dodaios/Dodaios",
            cloud_branch="main",
        )
        assert (st1, err1, sid1) == ("done", None, "thr-cloud-1")
        assert seen_headers[0]["authorization"] == "Bearer ws-tok"
        assert seen_headers[0]["chatgpt-account-id"] == "acct-9"
        assert seen_headers[0]["x-openai-product-sku"] == "codex"
        start_call = next(p for m, p in rpc_log if m == "thread/start")
        assert start_call["approvalPolicy"] == "on-request"
        assert start_call["sandbox"] == "workspace-write"
        assert start_call["approvalsReviewer"] == "user"
        assert start_call["environments"] == [
            {"environmentConfigId": "asenvcfg_99", "cwd": "/workspace"}
        ]

        assert server_replies["srv-cmd-1"] == {"decision": "accept"}
        assert server_replies["srv-file-1"] == {"decision": "acceptForSession"}
        assert server_replies["srv-perm-1"] == {
            "permissions": {"network": {"hosts": ["pypi.org"]}},
            "scope": "session",
        }
        assert server_replies["srv-ask-1"] == {"answers": {"target": {"answers": ["Linux"]}}}
        assert server_replies["srv-elicit-1"] == {"action": "accept", "content": {"squash": True}}
        assert "srv-ext-1" not in server_replies
        assert any(
            e["kind"] == "assistant_text" and "All Codex approvals handled." in e["payload"]["text"]
            for e in handle.events
        )

        # Turn 2 resumes the durable WS thread via thread/resume!
        handle2 = _InteractiveHandle(turn_id="t-2", permission_mode="auto")
        st2, err2, sid2 = await cloud_runner.run_async_cloud_turn(
            handle2,
            runner="codex-cli",
            prompt="Follow up",
            cwd=tmp_path,
            model="",
            effort="",
            resume="thr-cloud-1",
            cloud_env="",
        )
        assert (st2, err2, sid2) == ("done", None, "thr-cloud-1")
        assert any(m == "thread/resume" and p["threadId"] == "thr-cloud-1" for m, p in rpc_log)
        assert any(
            e["kind"] == "assistant_text" and "Resumed WS thread." in e["payload"]["text"]
            for e in handle2.events
        )


@pytest.mark.asyncio
async def test_codex_cloud_ws_pre_admission_failure_falls_back_to_wham_cleanly(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from websockets.asyncio.server import serve

    async def _rejecting_server(ws: Any) -> None:
        async for raw in ws:
            msg = json.loads(raw)
            if msg.get("method") == "initialize":
                await ws.send(
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": msg["id"],
                            "error": {"code": -32001, "message": "feature not enabled"},
                        }
                    )
                )

    async with serve(_rejecting_server, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        monkeypatch.setenv("DODAIOS_CODEX_CLOUD_WS", "1")
        monkeypatch.setenv("DODAIOS_CODEX_CLOUD_WS_URL", f"ws://127.0.0.1:{port}/")
        monkeypatch.setattr(cloud_runner._rc, "_account_env", lambda _p: {})
        monkeypatch.setattr(codex_cloud_wham, "_codex_auth_tokens", lambda _env: ("tok", "acct"))
        monkeypatch.setattr(
            cloud_runner,
            "resolve_codex_environment",
            lambda repo, cwd, auto_provision=False: cloud_mod.CodexEnvResolution(
                env_id="env_wham_fb", label="Dodaios/Dodaios"
            ),
        )
        monkeypatch.setattr(
            cloud_runner,
            "submit_wham_turn",
            lambda prompt, target, env: codex_cloud_wham.WhamTurnReceipt("task_fb_1", "u1"),
        )

        async def _fast_poll(*_a: Any, **_kw: Any):
            return (
                codex_cloud_wham.CodexTaskDetails(
                    task_id="task_fb_1",
                    state="ready",
                    turn_status="completed",
                    title="Fallback",
                    assistant_messages=("WHAM fallback succeeded.",),
                    worklog_steps=(),
                    diff="",
                    error="",
                ),
                False,
            )

        monkeypatch.setattr(cloud_runner, "poll_wham_task", _fast_poll)

        handle = _InteractiveHandle()
        st, err, sid = await cloud_runner.run_async_cloud_turn(
            handle,
            runner="codex-cli",
            prompt="Run fallback",
            cwd=tmp_path,
            model="",
            effort="",
            resume=None,
            cloud_env="",
            cloud_repo="Dodaios/Dodaios",
            cloud_branch="main",
        )
        assert (st, err, sid) == ("done", None, "task_fb_1")
        assert any(
            e["kind"] == "assistant_text" and "WHAM fallback succeeded." in e["payload"]["text"]
            for e in handle.events
        )


# ----------------------------------------------------------------- codex cloud model pick


def _model_recording_server(rpc_log: list[tuple[str, dict[str, Any]]]) -> Any:
    """A Codex Cloud App-Server double that records params and ends each turn at once."""

    async def _server(ws: Any) -> None:
        async for raw in ws:
            msg = json.loads(raw)
            method = msg.get("method")
            req_id = msg.get("id")
            if method is None:
                continue
            params = msg.get("params") or {}
            rpc_log.append((method, params))
            if method == "initialize":
                result: dict[str, Any] = {}
            elif method == "thread/start":
                result = {"thread": {"id": "thr-model-1"}}
            elif method == "thread/resume":
                result = {"thread": {"id": params["threadId"]}}
            elif method == "thread/turns/list":
                assert params["itemsView"] == "full"
                result = {
                    "data": [
                        {"id": "other", "items": [{"type": "agentMessage", "text": "Stale"}]},
                        {"id": "turn-m", "items": [{"type": "agentMessage", "text": "Recovered"}]},
                    ]
                }
            elif method == "turn/start":
                result = {"turn": {"id": "turn-m"}}
            else:
                continue
            await ws.send(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": result}))
            if method == "turn/start" and not any(m == "thread/resume" for m, _ in rpc_log):
                await ws.send(
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "method": "item/agentMessage/delta",
                            "params": {"itemId": "msg-1", "delta": "Done."},
                        }
                    )
                )
            if method == "turn/start":
                await ws.send(
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "method": "turn/completed",
                            "params": {"turn": {"id": "turn-m", "status": "completed"}},
                        }
                    )
                )

    return _server


@pytest.mark.asyncio
@pytest.mark.parametrize("selection", ["", "account~asenvcfg_1", "account~cecfg_2"])
async def test_codex_cloud_ws_sends_the_picked_model_and_effort(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, selection: str
) -> None:
    """The thread's model reaches Codex Cloud on start and again on a follow-up."""
    from websockets.asyncio.server import serve

    rpc_log: list[tuple[str, dict[str, Any]]] = []
    async with serve(_model_recording_server(rpc_log), "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        monkeypatch.setenv("DODAIOS_CODEX_CLOUD_WS", "1")
        monkeypatch.setenv("DODAIOS_CODEX_CLOUD_WS_URL", f"ws://127.0.0.1:{port}/")
        monkeypatch.setattr(cloud_runner._rc, "_account_env", lambda _p: {})
        monkeypatch.setattr(codex_cloud_wham, "_codex_auth_tokens", lambda _env: ("tok", "acct"))
        monkeypatch.setattr(
            cloud_runner,
            "resolve_codex_environment",
            lambda repo, cwd, auto_provision=False: cloud_mod.CodexEnvResolution(
                caas_environments=(
                    {
                        "id": "asenvcfg_1",
                        "repository_ids": "github-123",
                        "label": "Dodaios/Dodaios",
                        "detail": "Dodaios/Dodaios",
                        "provider": "caas",
                    },
                ),
            ),
        )

        monkeypatch.setattr(cloud_runner, "_github_numeric_repo_id", lambda repo: 123)
        handle = _InteractiveHandle()
        st, err, sid = await cloud_runner.run_async_cloud_turn(
            handle,
            runner="codex-cli",
            prompt="Start",
            cwd=tmp_path,
            model="gpt-6.3-astra",
            effort="high",
            resume=None,
            cloud_env=selection,
            cloud_repo="Dodaios/Dodaios",
            cloud_branch="main",
        )
        assert (st, err, sid) == ("done", None, "thr-model-1")
        start = next(p for m, p in rpc_log if m == "thread/start")
        assert start["model"] == "gpt-6.3-astra"
        assert start["deferredEnvironment"] is True
        assert start["environments"] == [
            {
                "environmentConfigId": selection or "asenvcfg_1",
                "cwd": "/workspace",
                "overrides": {"repositories": [{"repositoryId": "github-123", "ref": "main"}]},
            }
        ]
        first_turn = next(p for m, p in rpc_log if m == "turn/start")
        assert first_turn["effort"] == "high"
        assert (
            next(e for e in handle.events if e["kind"] == "text_delta")["payload"]["message_id"]
            == "msg-1"
        )
        assert not any(e["kind"] == "notice" for e in handle.events)

        rpc_log.clear()
        follow = _InteractiveHandle(turn_id="t-2")
        st2, err2, sid2 = await cloud_runner.run_async_cloud_turn(
            follow,
            runner="codex-cli",
            prompt="Follow up",
            cwd=tmp_path,
            model="gpt-6.3-astra-mini",
            effort="low",
            resume="thr-model-1",
            cloud_env="",
        )
        assert (st2, err2, sid2) == ("done", None, "thr-model-1")
        assert [e["payload"]["text"] for e in follow.events if e["kind"] == "assistant_text"] == [
            "Recovered"
        ]
        assert sum(m == "turn/start" for m, _ in rpc_log) == 1
        turn = next(p for m, p in rpc_log if m == "turn/start")
        assert (turn["model"], turn["effort"]) == ("gpt-6.3-astra-mini", "low")


@pytest.mark.asyncio
@pytest.mark.parametrize(("model", "noticed"), [("gpt-6.3-astra", True), ("", False)])
async def test_codex_cloud_wham_fallback_says_the_picked_model_was_not_used(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, model: str, noticed: bool
) -> None:
    """A turn that falls back to WHAM tells the thread its model pick did not apply, and why."""
    from websockets.asyncio.server import serve

    async def _rejecting_server(ws: Any) -> None:
        async for raw in ws:
            msg = json.loads(raw)
            if msg.get("method") == "initialize":
                await ws.send(
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": msg["id"],
                            "error": {"code": -32001, "message": "feature not enabled"},
                        }
                    )
                )

    async with serve(_rejecting_server, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        monkeypatch.setenv("DODAIOS_CODEX_CLOUD_WS", "1")
        monkeypatch.setenv("DODAIOS_CODEX_CLOUD_WS_URL", f"ws://127.0.0.1:{port}/")
        monkeypatch.setattr(cloud_runner._rc, "_account_env", lambda _p: {})
        monkeypatch.setattr(codex_cloud_wham, "_codex_auth_tokens", lambda _env: ("tok", "acct"))
        monkeypatch.setattr(
            cloud_runner,
            "resolve_codex_environment",
            lambda repo, cwd, auto_provision=False: cloud_mod.CodexEnvResolution(
                env_id="env_wham_fb", label="Dodaios/Dodaios"
            ),
        )
        monkeypatch.setattr(
            cloud_runner,
            "submit_wham_turn",
            lambda prompt, target, env: codex_cloud_wham.WhamTurnReceipt("task_fb_2", "u1"),
        )

        async def _fast_poll(*_a: Any, **_kw: Any):
            return (
                codex_cloud_wham.CodexTaskDetails(
                    task_id="task_fb_2",
                    state="ready",
                    turn_status="completed",
                    title="Fallback",
                    assistant_messages=("Ran on WHAM.",),
                    worklog_steps=(),
                    diff="",
                    error="",
                ),
                False,
            )

        monkeypatch.setattr(cloud_runner, "poll_wham_task", _fast_poll)

        handle = _InteractiveHandle()
        handle.output_language = "en"
        st, err, sid = await cloud_runner.run_async_cloud_turn(
            handle,
            runner="codex-cli",
            prompt="Run fallback",
            cwd=tmp_path,
            model=model,
            effort="",
            resume=None,
            cloud_env="",
            cloud_repo="Dodaios/Dodaios",
            cloud_branch="main",
        )
        assert (st, err, sid) == ("done", None, "task_fb_2")
        notices = [
            e["payload"]
            for e in handle.events
            if e["kind"] == "notice" and e["payload"].get("kind") == "cloud_model_default"
        ]
        if not noticed:
            assert notices == []
            return
        assert len(notices) == 1
        assert notices[0]["model"] == "gpt-6.3-astra"
        assert "gpt-6.3-astra" in notices[0]["text"]
        assert "feature not enabled" in notices[0]["text"]
