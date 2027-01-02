"""Experimental Codex Cloud App-Server WebSocket client with live confirmations.

Connects to OpenAI's durable Codex Cloud App-Server WebSocket
(``wss://codex-cloud-backend.chatgpt.com/``) speaking Codex's JSON-RPC 2.0
``app-server`` v2 protocol so Dodaios can:

* pass the thread's permission mode (``approvalPolicy``, ``sandbox``,
  ``approvalsReviewer``) directly to Codex Cloud,
* stream live reasoning, tool activity and assistant text deltas, and
* answer mid-session server-initiated approval cards, user-input questions and
  MCP elicitations directly inside Dodaios's native composer UI, closing cards
  automatically on ``serverRequest/resolved``.

Because OpenAI's Cloud App-Server WebSocket is experimental and account-gated,
every pre-admission failure (connect error, handshake rejection, missing
feature flag, ``thread/start`` or ``turn/start`` rejection) returns
``CodexWsOutcome(attempted=True, admitted=False, ...)`` so ``cloud_runner``
falls back cleanly to WHAM without ever duplicating an admitted turn.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shlex
import time
import uuid
from dataclasses import dataclass
from typing import Any, Final

from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.image_activity import native_result, operation
from dodaios.agent_chat.permissions import normalize_permission
from dodaios.agent_chat.questions import (
    CANCELLED,
    MAX_QUESTIONS,
    SINGLE,
    TEXT,
    QuestionOption,
    QuestionSpec,
)
from dodaios.agent_chat.runner_cli.cloud_prompts import (
    answer_elicitation_prompt,
    ask_cloud_approval,
    ask_cloud_questions,
    format_question_answer_text,
)
from dodaios.agent_chat.runner_cli.codex_cloud_wham import _sleep_cancel
from dodaios.agent_chat.terminal_activity import TerminalActivity, exit_fields

log = logging.getLogger("dodaios.agent_chat.runner_cli.codex_cloud_ws")

_TOOL_ITEMS = {
    "commandExecution",
    "fileChange",
    "mcpToolCall",
    "webSearch",
    "imageView",
    "imageGeneration",
}
_DEFAULT_WS_URL: Final[str] = "wss://codex-cloud-backend.chatgpt.com/"
_WS_OPEN_TIMEOUT_S: Final[float] = 5.0
_RPC_TIMEOUT_S: Final[float] = 15.0
_WS_MAX_SIZE: Final[int] = 16 * 1024 * 1024
_DISABLED_VALUES: Final[frozenset[str]] = frozenset({"0", "false", "no", "off"})

_APPROVAL_DECISION_V2: Final[dict[str, str]] = {
    "allow": "accept",
    "allow_always": "acceptForSession",
    "deny": "decline",
    "cancel": "cancel",
}
_APPROVAL_DECISION_LEGACY: Final[dict[str, str]] = {
    "allow": "approved",
    "allow_always": "approved_for_session",
    "deny": "denied",
    "cancel": "abort",
}


@dataclass(frozen=True)
class CodexWsOutcome:
    """Outcome of a Codex Cloud App-Server WebSocket attempt."""

    attempted: bool
    admitted: bool
    status: str = "done"
    error: str | None = None
    thread_id: str | None = None
    fallback_reason: str = ""
    retryable: bool = False


class _RpcError(RuntimeError):
    """JSON-RPC error returned by the Codex Cloud App-Server."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def codex_cloud_ws_enabled() -> bool:
    """Whether the experimental Codex Cloud App-Server WebSocket is enabled."""
    raw = (os.environ.get("DODAIOS_CODEX_CLOUD_WS") or "").strip().lower()
    return raw not in _DISABLED_VALUES


def codex_cloud_ws_url() -> str:
    """Endpoint URL for Codex Cloud App-Server WebSocket (overrideable in tests)."""
    # The desktop adopts the new prefix at import. Tests may set it after import.
    custom = (
        os.environ.get("DODAIOS_CODEX_CLOUD_WS_URL")
        or os.environ.get("JARVIS_CODEX_CLOUD_WS_URL")
        or ""
    ).strip()
    return custom or _DEFAULT_WS_URL


def is_cloud_environment_config(value: str) -> bool:
    """Saved configs may include an account prefix. They are not live executor IDs."""
    return value.rsplit("~", 1)[-1].startswith(("asenvcfg_", "cecfg_"))


def is_durable_codex_thread_id(vendor_session: str | None) -> bool:
    """Whether ``vendor_session`` looks like a durable WS thread ID rather than a WHAM task."""
    sid = (vendor_session or "").strip()
    return bool(sid) and not sid.startswith("task_")


def codex_ws_policy(permission_mode: str) -> tuple[str, str, str]:
    """Map Dodaios's Codex permission mode to ``(approvalPolicy, sandbox, approvalsReviewer)``."""
    raw = (permission_mode or "").strip()
    try:
        mode = normalize_permission("codex-cli", raw) if raw else "auto"
    except ValueError as exc:
        log.debug("codex cloud ws: unknown permission mode %r (%s); using auto", raw, exc)
        mode = "auto"
    if mode == "plan":
        return "on-request", "read-only", "user"
    if mode == "full-access":
        return "never", "danger-full-access", "user"
    if mode == "approve-for-me":
        return "on-request", "workspace-write", "auto_review"
    return "on-request", "workspace-write", "user"


def _ws_headers(access_token: str, account_id: str) -> dict[str, str]:
    headers = {
        "Authorization": f"Bearer {access_token}",
        "x-openai-product-sku": "codex",
        "User-Agent": "dodaios/codex-cloud",
    }
    if account_id:
        headers["chatgpt-account-id"] = account_id
    return headers


def _string_field(data: dict[str, Any], *keys: str) -> str:
    for key in keys:
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _tool_item_name(item_type: str, item: dict[str, Any]) -> str:
    if item_type == "commandExecution":
        return "Bash"
    if item_type == "fileChange":
        return "Edit"
    if item_type == "webSearch":
        return "WebSearch"
    if item_type == "mcpToolCall":
        server = _string_field(item, "server", "serverName")
        tool = _string_field(item, "tool", "toolName", "name")
        return f"{server}:{tool}" if server and tool else (tool or "mcp_tool")
    return item_type or "tool"


def _tool_item_summary(item_type: str, item: dict[str, Any]) -> str:
    if item_type == "commandExecution":
        cmd = item.get("command")
        if isinstance(cmd, list):
            return " ".join(str(p) for p in cmd)[:240]
        return str(cmd or "Run command")[:240]
    if item_type == "fileChange":
        changes = item.get("changes")
        if isinstance(changes, list) and changes:
            paths = [str(c.get("path") or "") for c in changes if isinstance(c, dict)]
            listed = ", ".join(p for p in paths if p)
            if listed:
                return f"Edit {listed}"[:240]
        return "Apply file changes"
    if item_type == "webSearch":
        return _string_field(item, "query") or "Web search"
    return _tool_item_name(item_type, item)


def _mcp_output(item: dict[str, Any], is_error: bool) -> tuple[str, bool]:
    err = item.get("error")
    if err:
        return str(err), True
    res = item.get("result")
    if isinstance(res, dict) and operation(_tool_item_name("mcpToolCall", item), item):
        return json.dumps(res, ensure_ascii=False), is_error or bool(res.get("isError"))
    return (
        json.dumps(res, ensure_ascii=False)[:4000]
        if isinstance(res, (dict, list))
        else str(res or "done")
    ), is_error


def _tool_item_output(item_type: str, item: dict[str, Any]) -> tuple[str, bool]:
    if item_type in ("imageGeneration", "imageView"):
        return native_result(item)
    status = str(item.get("status") or "").lower()
    is_error = status in ("failed", "declined", "error")
    if item_type == "commandExecution":
        out = str(item.get("aggregatedOutput") or item.get("output") or "").strip()
        exit_code = item.get("exitCode")
        if isinstance(exit_code, int) and exit_code != 0:
            is_error = True
        return out or (f"exit {exit_code}" if exit_code is not None else "done"), is_error
    if item_type == "fileChange":
        return status or "done", is_error
    if item_type == "mcpToolCall":
        return _mcp_output(item, is_error)
    return str(item.get("text") or status or "done"), is_error


def _parse_codex_user_input_specs(
    raw_questions: list[Any],
) -> tuple[list[str], tuple[QuestionSpec, ...]] | None:
    """Convert Codex ``item/tool/requestUserInput`` questions into ``QuestionSpec``s."""
    ids: list[str] = []
    specs: list[QuestionSpec] = []
    for idx, row in enumerate(raw_questions[:MAX_QUESTIONS]):
        if not isinstance(row, dict):
            continue
        qid = str(row.get("id") or f"q{idx}")
        question = str(row.get("question") or "").strip()[:500]
        if not question:
            continue
        raw_opts = row.get("options")
        opts: list[QuestionOption] = []
        if isinstance(raw_opts, list):
            for opt in raw_opts[:4]:
                if isinstance(opt, dict):
                    lbl = str(opt.get("label") or "").strip()[:80]
                    desc = str(opt.get("description") or "").strip()[:240]
                    if lbl:
                        opts.append(QuestionOption(label=lbl, description=desc))
        if len(opts) >= 2:
            spec = QuestionSpec(
                question=question, options=tuple(opts), kind=SINGLE, recommended_count=1
            )
        else:
            spec = QuestionSpec(
                question=question, options=tuple(opts), kind=TEXT, recommended_count=0
            )
        ids.append(qid)
        specs.append(spec)
    if not specs:
        return None
    return ids, tuple(specs)


def _format_command_approval(params: dict[str, Any]) -> tuple[str, dict[str, Any], str]:
    raw_cmd = params.get("command")
    cmd = (
        shlex.join(str(p) for p in raw_cmd)
        if isinstance(raw_cmd, list)
        else str(raw_cmd or "").strip()
    )
    cwd = _string_field(params, "cwd")
    reason = _string_field(params, "reason")
    args: dict[str, Any] = {}
    if cmd:
        args["command"] = cmd
    if cwd:
        args["cwd"] = cwd
    if reason:
        args["detail"] = reason
    summary = reason or (f"Run `{cmd}`" if cmd else "Approve command in Codex Cloud")
    return "Bash", args, summary[:240]


def _format_file_approval(params: dict[str, Any]) -> tuple[str, dict[str, Any], str]:
    reason = _string_field(params, "reason")
    grant_root = _string_field(params, "grantRoot", "grant_root")
    changes = params.get("fileChanges") or params.get("changes")
    detail_parts: list[str] = []
    if grant_root:
        detail_parts.append(f"Directory: {grant_root}")
    if isinstance(changes, dict):
        detail_parts.extend(str(p) for p in list(changes.keys())[:10])
    elif isinstance(changes, list):
        for entry in changes[:10]:
            if isinstance(entry, dict) and entry.get("path"):
                detail_parts.append(str(entry["path"]))
    args: dict[str, Any] = {}
    if grant_root:
        args["path"] = grant_root
    if detail_parts:
        args["detail"] = "\n".join(detail_parts)
    elif reason:
        args["detail"] = reason
    summary = reason or "Approve file changes in Codex Cloud"
    return "Edit", args, summary[:240]


def _format_permissions_approval(params: dict[str, Any]) -> tuple[str, dict[str, Any], str]:
    reason = _string_field(params, "reason")
    perms = params.get("permissions")
    cwd = _string_field(params, "cwd")
    detail = json.dumps(perms, ensure_ascii=False, indent=2)[:1500] if perms else reason
    args: dict[str, Any] = {"detail": detail or "Additional sandbox permissions"}
    if cwd:
        args["path"] = cwd
    summary = reason or "Codex Cloud requested additional permissions"
    return "CloudPermissions", args, summary[:240]


class _CodexCloudWsClient:
    """Bidirectional JSON-RPC 2.0 session over Codex Cloud App-Server WebSocket."""

    def __init__(
        self,
        ws: Any,
        handle: Any,
        *,
        new_thread: bool,
        ws_error_types: tuple[type[Exception], ...] = (OSError, TimeoutError),
    ) -> None:
        self.ws = ws
        self.handle = handle
        self.new_thread = new_thread
        self._ws_error_types = ws_error_types
        self.thread_id = ""
        self.active_turn_id = ""
        self.turn_status = "done"
        self.turn_error: str | None = None
        self.turn_done = asyncio.Event()
        self.disconnected = False
        self._next_id = 0
        self._send_lock = asyncio.Lock()
        self._pending_rpc: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._pending_prompts: dict[str, tuple[asyncio.Task[None], asyncio.Event]] = {}
        self._resolved_prompt_ids: set[str] = set()
        self._terminals = TerminalActivity()
        self._emitted_tool_ids: set[str] = set()
        self._tool_started_at: dict[str, float] = {}
        self.restoring = False
        self.completed_items: set[str] = set()
        self._streamed_text = False
        self._emitted_answer = False
        from dodaios.agent_chat.usage_telemetry import LiveUsageTracker

        self.usage: dict[str, int] = {}
        self._usage_tracker = LiveUsageTracker(
            turn_id=handle.turn_id,
            runner="codex-cli",
            context_model=str(getattr(handle.session, "model", "") or ""),
        )

    def _foreign_turn(self, params: dict[str, Any]) -> bool:
        turn = params.get("turn")
        tid = params.get("turnId") or (turn.get("id") if isinstance(turn, dict) else "")
        thread = params.get("threadId")
        return bool((tid and tid != self.active_turn_id) or (thread and thread != self.thread_id))

    def restore(self, thread_id: str, turn_id: str) -> None:
        """Seed replay filters before the socket reader can emit a notification."""
        self.restoring = True
        self.thread_id = thread_id
        self.active_turn_id = turn_id
        for event in getattr(self.handle, "history", ()):
            payload = event.get("payload") or {}
            if payload.get("turn_id") != self.handle.turn_id:
                continue
            if event["kind"] == "tool_call":
                self._emitted_tool_ids.add(str(payload.get("call_id")))
            elif event["kind"] in ("assistant_text", "reasoning", "tool_result"):
                self.completed_items.add(str(payload.get("message_id") or payload.get("call_id")))

    def _key(self, req_id: Any) -> str:
        return json.dumps(req_id, sort_keys=True)

    async def _send(self, frame: dict[str, Any]) -> None:
        raw = json.dumps(frame, ensure_ascii=False)
        async with self._send_lock:
            await self.ws.send(raw)

    async def call(
        self, method: str, params: dict[str, Any], *, timeout_s: float = _RPC_TIMEOUT_S
    ) -> dict[str, Any]:
        self._next_id += 1
        req_id = self._next_id
        key = self._key(req_id)
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending_rpc[key] = fut
        try:
            await self._send({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
            return await asyncio.wait_for(fut, timeout=timeout_s)
        finally:
            self._pending_rpc.pop(key, None)

    async def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        frame: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            frame["params"] = params
        await self._send(frame)

    async def reply_result(self, req_id: Any, result: dict[str, Any]) -> None:
        await self._send({"jsonrpc": "2.0", "id": req_id, "result": result})

    async def reply_error(self, req_id: Any, code: int, message: str) -> None:
        await self._send(
            {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}
        )

    def _has_interactive_surface(self) -> bool:
        if callable(getattr(self.handle, "request_approval", None)):
            return True
        svc = getattr(self.handle, "control_service", None)
        return callable(getattr(svc, "open_questions", None)) or callable(
            getattr(svc, "ask_questions", None)
        )

    def resolve_prompt_externally(self, req_id: Any) -> None:
        key = self._key(req_id)
        self._resolved_prompt_ids.add(key)
        entry = self._pending_prompts.get(key)
        if entry is not None:
            _, cancel_ev = entry
            cancel_ev.set()

    def _settle_all_prompts(self) -> None:
        for key, (_, cancel_ev) in list(self._pending_prompts.items()):
            self._resolved_prompt_ids.add(key)
            cancel_ev.set()

    async def close_prompts(self) -> None:
        entries = list(self._pending_prompts.values())
        for _, cancel_ev in entries:
            cancel_ev.set()
        tasks = [task for task, _ in entries if not task.done()]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._pending_prompts.clear()

    def _fail_pending_rpcs(self, exc: Exception) -> None:
        for fut in list(self._pending_rpc.values()):
            if not fut.done():
                fut.set_exception(exc)
        self._pending_rpc.clear()

    async def read_loop(self) -> None:
        try:
            async for raw in self.ws:
                if not isinstance(raw, str):
                    raw = raw.decode("utf-8", errors="replace")
                try:
                    msg = json.loads(raw)
                except ValueError:
                    log.debug("codex cloud ws: skipped malformed JSON frame")
                    continue
                if not isinstance(msg, dict):
                    continue
                await self._dispatch_message(msg)
        except asyncio.CancelledError:
            raise
        except self._ws_error_types as exc:
            log.debug("codex cloud ws read loop ended: %s", exc)
        finally:
            self._fail_pending_rpcs(ConnectionError("Codex Cloud WebSocket closed"))
            if not self.turn_done.is_set():
                self.disconnected = True
                self.turn_done.set()

    async def _dispatch_message(self, msg: dict[str, Any]) -> None:
        method = msg.get("method")
        has_id = "id" in msg and msg["id"] is not None
        raw_params = msg.get("params")
        params: dict[str, Any] = raw_params if isinstance(raw_params, dict) else {}
        if self.restoring and isinstance(method, str) and self._foreign_turn(params):
            return
        if isinstance(method, str) and has_id:
            self._spawn_server_request(msg["id"], method, params)
            return
        if isinstance(method, str):
            await self._handle_notification(method, params)
            return
        if has_id:
            key = self._key(msg["id"])
            fut = self._pending_rpc.get(key)
            if fut is None or fut.done():
                return
            err = msg.get("error")
            if isinstance(err, dict):
                fut.set_exception(
                    _RpcError(int(err.get("code") or -32000), str(err.get("message") or err))
                )
            else:
                res = msg.get("result")
                fut.set_result(res if isinstance(res, dict) else {"value": res})

    def _spawn_server_request(self, req_id: Any, method: str, params: dict[str, Any]) -> None:
        key = self._key(req_id)
        if key in self._resolved_prompt_ids or key in self._pending_prompts:
            return
        cancel_ev = asyncio.Event()
        task = asyncio.create_task(
            self._handle_server_request(req_id, key, method, params, cancel_ev),
            name=f"codex-cloud-req-{key[:12]}",
        )
        self._pending_prompts[key] = (task, cancel_ev)

        def _cleanup(_done: asyncio.Task[None]) -> None:
            self._pending_prompts.pop(key, None)

        task.add_done_callback(_cleanup)

    async def _handle_server_request(
        self,
        req_id: Any,
        key: str,
        method: str,
        params: dict[str, Any],
        cancel_ev: asyncio.Event,
    ) -> None:
        try:
            result, externally = await self._answer_server_request(
                req_id, method, params, cancel_ev
            )
        except asyncio.CancelledError:
            log.debug("codex cloud ws: server request %s cancelled", req_id)
            return
        if externally or key in self._resolved_prompt_ids:
            return
        self._resolved_prompt_ids.add(key)
        if result is None:
            await self.reply_error(req_id, -32601, f"Unsupported server request: {method}")
            return
        await self.reply_result(req_id, result)

    async def _answer_server_request(
        self,
        req_id: Any,
        method: str,
        params: dict[str, Any],
        cancel_ev: asyncio.Event,
    ) -> tuple[dict[str, Any] | None, bool]:
        if not self._has_interactive_surface():
            return None, False
        call_id = _string_field(params, "approvalId", "itemId", "callId") or f"codex-ws-{req_id}"
        if method in ("item/commandExecution/requestApproval", "execCommandApproval"):
            name, args, summary = _format_command_approval(params)
            decision, _, externally = await ask_cloud_approval(
                self.handle, call_id, name, args, summary, cancel_event=cancel_ev
            )
            if externally:
                return None, True
            table = (
                _APPROVAL_DECISION_LEGACY
                if method == "execCommandApproval"
                else _APPROVAL_DECISION_V2
            )
            return {"decision": table.get(decision, "decline")}, False

        if method in ("item/fileChange/requestApproval", "applyPatchApproval"):
            name, args, summary = _format_file_approval(params)
            decision, _, externally = await ask_cloud_approval(
                self.handle, call_id, name, args, summary, cancel_event=cancel_ev
            )
            if externally:
                return None, True
            table = (
                _APPROVAL_DECISION_LEGACY
                if method == "applyPatchApproval"
                else _APPROVAL_DECISION_V2
            )
            return {"decision": table.get(decision, "decline")}, False

        if method == "item/permissions/requestApproval":
            return await self._answer_permissions_request(call_id, params, cancel_ev)

        if method == "item/tool/requestUserInput":
            return await self._answer_user_input_request(params, cancel_ev)

        if method == "mcpServer/elicitation/request":
            return await self._answer_elicitation_request(str(req_id), params, cancel_ev)

        return None, False

    async def _answer_permissions_request(
        self, call_id: str, params: dict[str, Any], cancel_ev: asyncio.Event
    ) -> tuple[dict[str, Any] | None, bool]:
        name, args, summary = _format_permissions_approval(params)
        decision, _, externally = await ask_cloud_approval(
            self.handle, call_id, name, args, summary, cancel_event=cancel_ev
        )
        if externally:
            return None, True
        raw_perms = params.get("permissions")
        requested: dict[str, Any] = raw_perms if isinstance(raw_perms, dict) else {}
        if decision == "allow":
            return {"permissions": requested, "scope": "turn"}, False
        if decision == "allow_always":
            return {"permissions": requested, "scope": "session"}, False
        return {"permissions": {}, "scope": "turn"}, False

    async def _answer_user_input_request(
        self, params: dict[str, Any], cancel_ev: asyncio.Event
    ) -> tuple[dict[str, Any] | None, bool]:
        raw_qs = params.get("questions")
        parsed = _parse_codex_user_input_specs(raw_qs if isinstance(raw_qs, list) else [])
        if parsed is None:
            return {"answers": {}}, False
        ids, specs = parsed
        answers, externally = await ask_cloud_questions(
            self.handle, specs, asker="Codex Cloud", cancel_event=cancel_ev
        )
        if externally:
            return None, True
        if not answers or any(a.source == CANCELLED for a in answers):
            return {"answers": {}}, False
        mapped = {
            qid: {"answers": [format_question_answer_text(ans)]}
            for qid, ans in zip(ids, answers, strict=True)
        }
        return {"answers": mapped}, False

    async def _answer_elicitation_request(
        self, req_id: str, params: dict[str, Any], cancel_ev: asyncio.Event
    ) -> tuple[dict[str, Any] | None, bool]:
        raw_nested = params.get("request")
        nested: dict[str, Any] = raw_nested if isinstance(raw_nested, dict) else params
        return await answer_elicitation_prompt(
            self.handle,
            request_id=req_id,
            server_name=_string_field(params, "serverName", "server_name") or "Codex Cloud",
            message=_string_field(nested, "message") or _string_field(params, "message"),
            mode=_string_field(nested, "mode") or _string_field(params, "mode"),
            url=_string_field(nested, "url") or _string_field(params, "url"),
            requested_schema=nested.get("requestedSchema")
            or nested.get("requested_schema")
            or params.get("requestedSchema"),
            cancel_event=cancel_ev,
        )

    async def _emit_stream_delta(self, kind: str, delta: str, item_id: str = "") -> None:
        if not delta:
            return
        if kind == "text_delta":
            self._streamed_text = True
        payload = {"turn_id": self.handle.turn_id, "text": delta}
        if item_id:
            payload["message_id"] = item_id
        await self.handle.emit(make_event(kind, payload))
        usage_ev = self._usage_tracker.note_stream_text(delta)
        if usage_ev is not None:
            await self.handle.emit(usage_ev)

    async def _command_output_delta(self, params: dict[str, Any]) -> None:
        item_id = _string_field(params, "itemId", "item_id")
        if item_id in self._emitted_tool_ids and item_id not in self.completed_items:
            for event in self._terminals.preview(
                self.handle.turn_id,
                item_id,
                params.get("delta"),
                delta=True,
            ):
                await self.handle.emit(event)

    async def _handle_notification(self, method: str, params: dict[str, Any]) -> None:
        if method == "serverRequest/resolved":
            req_id = params.get("requestId") if "requestId" in params else params.get("request_id")
            if req_id is not None:
                self.resolve_prompt_externally(req_id)
            return
        if method == "item/commandExecution/outputDelta":
            await self._command_output_delta(params)
            return
        if method == "item/agentMessage/delta":
            await self._emit_stream_delta(
                "text_delta",
                str(params.get("delta") or ""),
                _string_field(params, "itemId", "item_id"),
            )
            return
        if method in ("item/reasoning/summaryTextDelta", "item/reasoning/textDelta"):
            await self._emit_stream_delta("reasoning_delta", str(params.get("delta") or ""))
            return
        if method in ("thread/tokenUsage/updated", "turn/tokenUsage/updated"):
            await self._handle_token_usage_updated(params)
            return
        if method == "item/started":
            await self._handle_item_started(params.get("item"))
            return
        if method == "item/completed":
            await self._handle_item_completed(params.get("item"))
            return
        if method == "turn/completed":
            await self._finish_from_turn_completed(params)
            return
        if method == "error" and not params.get("willRetry"):
            err = params.get("error")
            msg = (
                str(err.get("message") or err)
                if isinstance(err, dict)
                else str(err or "Cloud error")
            )
            self.turn_status = "error"
            self.turn_error = msg
            self._settle_all_prompts()
            self.turn_done.set()

    async def _handle_item_started(self, raw_item: Any) -> None:
        if not isinstance(raw_item, dict):
            return
        itype = str(raw_item.get("type") or "")
        if itype not in _TOOL_ITEMS:
            return
        item_id = _string_field(raw_item, "id") or f"ws-item-{uuid.uuid4().hex[:8]}"
        if item_id in self._emitted_tool_ids:
            return
        self._emitted_tool_ids.add(item_id)
        self._tool_started_at[item_id] = time.perf_counter()
        await self.handle.emit(
            make_event(
                "tool_call",
                {
                    "turn_id": self.handle.turn_id,
                    "call_id": item_id,
                    "name": _tool_item_name(itype, raw_item),
                    "input": (
                        {}
                        if itype == "imageGeneration"
                        else {k: v for k, v in raw_item.items() if k != "result"}
                    ),
                    "summary": _tool_item_summary(itype, raw_item),
                },
            )
        )

    @staticmethod
    def _extract_reasoning_text(raw_item: dict[str, Any]) -> str:
        parts: list[str] = []
        for field in ("summary", "content"):
            val = raw_item.get(field)
            if isinstance(val, list):
                for entry in val:
                    text = (
                        entry.strip()
                        if isinstance(entry, str)
                        else str(entry.get("text") or "").strip()
                        if isinstance(entry, dict)
                        else ""
                    )
                    if text:
                        parts.append(text)
            elif isinstance(val, str) and val.strip():
                parts.append(val.strip())
        if not parts:
            fallback = str(raw_item.get("text") or "").strip()
            if fallback:
                parts.append(fallback)
        return "\n\n".join(parts)

    async def _handle_item_completed(self, raw_item: Any) -> None:
        if not isinstance(raw_item, dict):
            return
        itype = str(raw_item.get("type") or "")
        item_id = _string_field(raw_item, "id") or f"ws-item-{uuid.uuid4().hex[:8]}"
        if item_id in self.completed_items:
            return
        self.completed_items.add(item_id)
        if itype == "agentMessage":
            text = str(raw_item.get("text") or "").strip()
            if text:
                self._emitted_answer = True
                payload: dict[str, Any] = {
                    "turn_id": self.handle.turn_id,
                    "message_id": item_id,
                    "text": text,
                }
                if str(raw_item.get("phase") or "").strip().lower() == "commentary":
                    payload["phase"] = "commentary"
                await self.handle.emit(make_event("assistant_text", payload))
            return
        if itype == "reasoning":
            reasoning_text = self._extract_reasoning_text(raw_item)
            if reasoning_text:
                await self.handle.emit(
                    make_event(
                        "reasoning",
                        {
                            "turn_id": self.handle.turn_id,
                            "message_id": item_id,
                            "text": reasoning_text,
                            "duration_ms": None,
                        },
                    )
                )
            return
        if itype in _TOOL_ITEMS:
            await self._handle_item_started(raw_item)
            self._terminals.clear(item_id)
            output, is_error = _tool_item_output(itype, raw_item)
            started = self._tool_started_at.pop(item_id, None)
            duration_ms = int((time.perf_counter() - started) * 1000) if started else None
            await self.handle.emit(
                make_event(
                    "tool_result",
                    {
                        "turn_id": self.handle.turn_id,
                        "call_id": item_id,
                        "output": output,
                        "is_error": is_error,
                        "duration_ms": duration_ms,
                        **exit_fields(
                            raw_item.get("exitCode") if itype == "commandExecution" else None
                        ),
                    },
                )
            )

    async def _handle_token_usage_updated(self, params: dict[str, Any]) -> None:
        from dodaios.agent_chat.usage_telemetry import normalize_usage, usage_context_tokens

        raw = params.get("tokenUsage") or params.get("usage") or params
        if not isinstance(raw, dict):
            return
        last = raw.get("last") or raw.get("last_token_usage")
        total = raw.get("total") or raw.get("total_token_usage") or raw
        norm_total = normalize_usage(total, input_includes_cache=True)
        # Only explicit per-step ``last`` represents current context fullness;
        # ``total`` is cumulative across every model call in the turn.
        norm_last = (
            normalize_usage(last, input_includes_cache=True) if isinstance(last, dict) else {}
        )
        ctx_used = usage_context_tokens(norm_last) if norm_last else 0
        raw_win = raw.get("modelContextWindow") or raw.get("model_context_window")
        ctx_win = int(raw_win) if isinstance(raw_win, int | float) and raw_win > 0 else None
        if norm_total:
            self.usage.update(norm_total)
        ev = self._usage_tracker.note_cumulative_usage(
            norm_total,
            context_used=ctx_used or None,
            context_window=ctx_win,
        )
        if ev is not None:
            await self.handle.emit(ev)

    async def recover_missing_answer(self) -> None:
        """Read only this turn when the live stream delivered completion without text."""
        if self._emitted_answer or self._streamed_text or not self.active_turn_id:
            return
        errors: tuple[type[Exception], ...] = (*self._ws_error_types, _RpcError, ConnectionError)
        for delay in (0.0, 0.6, 1.5):
            if delay:
                await asyncio.sleep(delay)
            if self._emitted_answer or self._streamed_text:
                return
            try:
                result = await self.call(
                    "thread/turns/list",
                    {
                        "threadId": self.thread_id,
                        "itemsView": "full",
                        "limit": 3,
                        "sortDirection": "desc",
                    },
                    timeout_s=5.0,
                )
            except errors as exc:
                log.info("Could not read completed cloud turn: %s", exc)
                return
            if self._emitted_answer or self._streamed_text:
                return
            for turn in result.get("data") or []:
                if not isinstance(turn, dict) or turn.get("id") != self.active_turn_id:
                    continue
                for item in turn.get("items") or []:
                    if isinstance(item, dict) and item.get("type") == "agentMessage":
                        await self._handle_item_completed(item)
                if self._emitted_answer:
                    return

    async def _finish_from_turn_completed(self, params: dict[str, Any]) -> None:
        self.disconnected = False
        raw_turn = params.get("turn")
        turn: dict[str, Any] = raw_turn if isinstance(raw_turn, dict) else params
        if isinstance(turn.get("usage"), dict) or isinstance(params.get("usage"), dict):
            await self._handle_token_usage_updated(
                {"usage": turn.get("usage") or params.get("usage")}
            )
        ctx_ev = self._usage_tracker.finish_context_event()
        if ctx_ev is not None:
            await self.handle.emit(ctx_ev)
        status = str(turn.get("status") or "completed").lower()
        if status == "interrupted":
            self.turn_status = "cancelled"
            self.turn_error = None
        elif status == "failed":
            err = turn.get("error")
            msg = (
                str(err.get("message") or err)
                if isinstance(err, dict)
                else str(err or "Codex Cloud turn failed.")
            )
            self.turn_status = "error"
            self.turn_error = msg
        else:
            self.turn_status = "done"
            self.turn_error = None
        self._settle_all_prompts()
        self.turn_done.set()


def _build_thread_start_params(
    *,
    permission_mode: str,
    model: str,
    environment_id: str,
    checkout: dict[str, str] | None = None,
) -> dict[str, Any]:
    approval_policy, sandbox, reviewer = codex_ws_policy(permission_mode)
    params: dict[str, Any] = {
        "approvalPolicy": approval_policy,
        "sandbox": sandbox,
        "approvalsReviewer": reviewer,
    }
    if model:
        params["model"] = model
    if is_cloud_environment_config(environment_id):
        params["environments"] = [{"environmentConfigId": environment_id, "cwd": "/workspace"}]
        if checkout:
            params["environments"][0]["overrides"] = {"repositories": [checkout]}
        params["deferredEnvironment"] = True
    elif environment_id:
        params["environments"] = [{"environmentId": environment_id, "cwd": "/workspace"}]
    return params


def _build_turn_start_params(
    *,
    thread_id: str,
    prompt: str,
    permission_mode: str,
    effort: str,
    model: str = "",
) -> dict[str, Any]:
    approval_policy, _, _ = codex_ws_policy(permission_mode)
    params: dict[str, Any] = {
        "threadId": thread_id,
        "input": [{"type": "text", "text": prompt}],
        "approvalPolicy": approval_policy,
    }
    # A resumed thread keeps the model it started on unless the turn names
    # another, so a model picked mid-thread travels with the turn.
    if model:
        params["model"] = model
    if effort:
        params["effort"] = effort
    return params


def _extract_thread_id(result: dict[str, Any]) -> str:
    thread = result.get("thread")
    if isinstance(thread, dict):
        tid = _string_field(thread, "id", "threadId")
        if tid:
            return tid
    return _string_field(result, "threadId", "id")


def _extract_turn_id(result: dict[str, Any]) -> str:
    turn = result.get("turn")
    if isinstance(turn, dict):
        tid = _string_field(turn, "id", "turnId")
        if tid:
            return tid
    return _string_field(result, "turnId", "id")


async def _wait_for_turn_or_cancel(
    client: _CodexCloudWsClient,
    cancel: asyncio.Event | None,
) -> bool:
    """Wait for ``turn/completed`` or ``cancel``; returns True when interrupted."""
    done_task = asyncio.create_task(client.turn_done.wait())
    cancel_task = asyncio.create_task(cancel.wait()) if cancel is not None else None
    waiters: set[asyncio.Task[Any]] = {done_task}
    if cancel_task is not None:
        waiters.add(cancel_task)
    try:
        done, pending = await asyncio.wait(
            waiters, return_when=asyncio.FIRST_COMPLETED
        )
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        if cancel_task is not None and cancel_task in done and done_task not in done:
            try:
                await client.call(
                    "turn/interrupt",
                    {"threadId": client.thread_id, "turnId": client.active_turn_id},
                    timeout_s=4.0,
                )
            except (TimeoutError, _RpcError, OSError) as exc:
                log.debug("codex cloud ws turn/interrupt best-effort failed: %s", exc)
            return True
        return False
    finally:
        for task in waiters:
            if not task.done():
                task.cancel()


def _retryable_connection_error(exc: Exception) -> bool:
    status = getattr(getattr(exc, "response", None), "status_code", None)
    return isinstance(exc, OSError) or status in (408, 429, 500, 502, 503, 504)


async def run_codex_cloud_ws_turn(
    handle: Any,
    *,
    prompt: str,
    access_token: str,
    account_id: str = "",
    resume: str | None = None,
    environment_id: str = "",
    checkout: dict[str, str] | None = None,
    permission_mode: str = "",
    model: str = "",
    effort: str = "",
    cancel: asyncio.Event | None = None,
    existing_turn: str = "",
    submit_only: bool = False,
) -> CodexWsOutcome:
    """Attempt one interactive Codex Cloud turn over the App-Server WebSocket.

    Returns ``admitted=False`` on any pre-admission failure so the caller can
    fall back to WHAM cleanly without risking a duplicate remote task.
    """
    if existing_turn and (not resume or prompt):
        raise ValueError("Reattachment requires a thread and no new input")
    if not access_token or not codex_cloud_ws_enabled():
        return CodexWsOutcome(
            attempted=False, admitted=False, fallback_reason="disabled_or_no_auth"
        )

    try:
        from websockets.asyncio.client import connect
        from websockets.exceptions import WebSocketException
    except ImportError as exc:
        log.debug("codex cloud ws unavailable (websockets missing): %s", exc)
        return CodexWsOutcome(attempted=False, admitted=False, fallback_reason="websockets_missing")

    ws_errors: tuple[type[Exception], ...] = (WebSocketException, OSError, TimeoutError)
    url = codex_cloud_ws_url()
    headers = _ws_headers(access_token, account_id)
    client: _CodexCloudWsClient | None = None
    delay = 1.0
    while True:
        try:
            ws = await connect(
                url, additional_headers=headers, open_timeout=_WS_OPEN_TIMEOUT_S,
                ping_interval=20.0, ping_timeout=20.0, max_size=_WS_MAX_SIZE,
            )
        except ws_errors as exc:
            outcome = CodexWsOutcome(
                attempted=True, admitted=False, fallback_reason=f"connect_failed: {exc}",
                retryable=_retryable_connection_error(exc),
            )
        else:
            if client is None:
                client = _CodexCloudWsClient(
                    ws, handle, new_thread=not resume, ws_error_types=ws_errors
                )
                if existing_turn:
                    client.restore(resume or "", existing_turn)
            else:
                client.ws = ws
                client.turn_done.clear()
                client.disconnected = False
            outcome = await _watch_socket(
                client, prompt=prompt, resume=resume, environment_id=environment_id,
                checkout=checkout, permission_mode=permission_mode, model=model, effort=effort,
                cancel=cancel, submit_only=submit_only,
            )
        if client is None or not client.active_turn_id or not client.thread_id:
            return outcome
        if not outcome.retryable:
            if outcome.admitted or not client.restoring:
                return outcome
            # A failed resume must never fall back to submitting the prompt again.
            return CodexWsOutcome(
                attempted=True, admitted=True, status="error", thread_id=client.thread_id,
                error=outcome.fallback_reason,
            )
        resume = client.thread_id
        client.restoring = True
        prompt = ""
        if await _sleep_cancel(delay, cancel):
            return CodexWsOutcome(
                attempted=True, admitted=True, status="cancelled", thread_id=resume
            )
        delay = min(delay * 2, 60.0)


async def _watch_socket(
    client: _CodexCloudWsClient, *, prompt: str, resume: str | None,
    environment_id: str, checkout: dict[str, str] | None, permission_mode: str,
    model: str, effort: str, cancel: asyncio.Event | None, submit_only: bool,
) -> CodexWsOutcome:
    handle = client.handle
    reader_task = asyncio.create_task(client.read_loop(), name="codex-cloud-ws-reader")
    try:
        admitted_or_fallback = await _admit_ws_turn(
            client,
            prompt=prompt,
            resume=resume,
            environment_id=environment_id,
            checkout=checkout,
            permission_mode=permission_mode,
            model=model,
            effort=effort,
        )
        if admitted_or_fallback is not None:
            return admitted_or_fallback

        if submit_only:
            # Handoffs verify the submitted prompt via a separate read connection.
            return CodexWsOutcome(
                attempted=True, admitted=bool(client.active_turn_id), thread_id=client.thread_id
            )

        if not resume:
            await handle.emit(
                make_event(
                    "setup_step",
                    {"turn_id": handle.turn_id, "step": "connect", "where": "Codex Cloud"},
                )
            )
            await handle.emit(
                make_event(
                    "setup_step", {"turn_id": handle.turn_id, "step": "start", "cli": "Codex"}
                )
            )
        hook = getattr(handle, "on_conversation", None)
        if callable(hook) and client.thread_id:
            try:
                hook(client.thread_id)
            except (OSError, RuntimeError, ValueError) as exc:
                log.debug("codex cloud ws on_conversation hook failed: %s", exc)

        cancelled = await _wait_for_turn_or_cancel(client, cancel)
        thread_id = client.thread_id or resume
        if cancelled:
            return CodexWsOutcome(
                attempted=True,
                admitted=True,
                status="cancelled",
                error=None,
                thread_id=thread_id,
            )
        if client.disconnected:
            # Surface a broken event handler instead of retrying it forever.
            await reader_task
            return CodexWsOutcome(
                attempted=True, admitted=True, status="error", thread_id=thread_id,
                error="Cloud connection lost before turn completion.",
                retryable=bool(thread_id and client.active_turn_id),
            )
        if client.turn_status == "done":
            await client.recover_missing_answer()
        return CodexWsOutcome(
            attempted=True,
            admitted=True,
            status=client.turn_status,
            error=client.turn_error,
            thread_id=thread_id,
        )
    finally:
        await client.close_prompts()
        reader_task.cancel()
        await asyncio.gather(reader_task, return_exceptions=True)
        try:
            await client.ws.close()
        except client._ws_error_types as exc:
            log.debug("codex cloud ws close skipped: %s", exc)


async def _admit_ws_turn(
    client: _CodexCloudWsClient,
    *,
    prompt: str,
    resume: str | None,
    environment_id: str,
    checkout: dict[str, str] | None = None,
    permission_mode: str,
    model: str,
    effort: str,
) -> CodexWsOutcome | None:
    """Run ``initialize`` + ``thread/start|resume`` + ``turn/start``.

    Returns ``None`` on success (turn admitted) or a ``CodexWsOutcome(admitted=False)``
    on any pre-admission failure.
    """
    submitting = False
    catch_errors: tuple[type[Exception], ...] = (
        *client._ws_error_types,
        _RpcError,
        ConnectionError,
    )
    try:
        await client.call(
            "initialize",
            {
                "clientInfo": {"name": "dodaios", "version": "1.0.0"},
                "capabilities": {"experimentalApi": True},
            },
        )
        await client.notify("initialized")

        if resume:
            res = await client.call("thread/resume", {"threadId": resume})
            if client.restoring:
                return await _restore_snapshot(client, res)
            client.thread_id = _extract_thread_id(res) or resume
        else:
            start_params = _build_thread_start_params(
                permission_mode=permission_mode,
                model=model,
                environment_id=environment_id,
                checkout=checkout,
            )
            res = await client.call("thread/start", start_params)
            client.thread_id = _extract_thread_id(res)
            if not client.thread_id:
                return CodexWsOutcome(
                    attempted=True,
                    admitted=False,
                    fallback_reason="thread/start returned no threadId",
                )

        turn_params = _build_turn_start_params(
            thread_id=client.thread_id,
            prompt=prompt,
            permission_mode=permission_mode,
            effort=effort,
            model=model if resume else "",
        )
        submitting = True
        turn_res = await client.call("turn/start", turn_params)
        client.active_turn_id = _extract_turn_id(turn_res)
        hook = getattr(client.handle, "on_remote_turn", None)
        if callable(hook) and client.active_turn_id:
            hook("codex_cloud", {
                "runner": "codex-cli",
                "vendor_session": client.thread_id,
                "transport": "websocket",
                "remote_turn_id": client.active_turn_id,
                "started_at": time.time(),
            })
        return None
    except catch_errors as exc:
        if submitting and not isinstance(exc, _RpcError):
            # A lost acknowledgement does not mean the provider rejected the prompt.
            return CodexWsOutcome(
                attempted=True, admitted=True, status="error", thread_id=client.thread_id,
                error="Cloud submission could not be confirmed.",
            )
        log.debug("codex cloud ws pre-admission failed: %s", exc)
        return CodexWsOutcome(
            attempted=True,
            admitted=False,
            fallback_reason=f"pre_admission_failed: {exc}",
            retryable=_retryable_connection_error(exc),
        )


async def _restore_snapshot(
    client: _CodexCloudWsClient, result: dict[str, Any]
) -> CodexWsOutcome | None:
    """Collect work done while away, then follow only the original remote turn."""
    thread = result.get("thread")
    if isinstance(thread, dict) and _extract_thread_id(result) == client.thread_id:
        for turn in thread.get("turns") or ():
            if not isinstance(turn, dict) or turn.get("id") != client.active_turn_id:
                continue
            status = turn.get("status")
            for item in turn.get("items") or ():
                if not isinstance(item, dict) or not item.get("id"):
                    continue
                if item.get("status") == "inProgress":
                    await client._handle_item_started(item)
                else:
                    await client._handle_item_completed(item)
            if status in ("completed", "failed", "interrupted"):
                await client._finish_from_turn_completed({"turn": turn})
                return None
            if status == "inProgress":
                return None
            break
    return CodexWsOutcome(
        attempted=True, admitted=False, fallback_reason="Original cloud turn unavailable"
    )


def _read_rpc(ws: Any, request_id: int, method: str, params: dict[str, Any]) -> dict[str, Any]:
    ws.send(json.dumps({"id": request_id, "method": method, "params": params}))
    deadline = time.monotonic() + _RPC_TIMEOUT_S
    while time.monotonic() < deadline:
        frame = json.loads(ws.recv(timeout=max(0.01, deadline - time.monotonic())))
        if not isinstance(frame, dict) or frame.get("id") != request_id or "method" in frame:
            continue
        result = frame.get("result")
        if not isinstance(result, dict):
            raise OSError(f"Cloud read failed for {method}")
        return result
    raise TimeoutError(method)


def read_ws_turn(thread_id: str, access: str, account_id: str) -> dict[str, Any]:
    """Read the latest durable turn without resuming or submitting work."""
    if not access:
        raise OSError("Cloud credentials unavailable")
    try:
        from websockets.exceptions import WebSocketException
        from websockets.sync.client import connect
    except ImportError as exc:
        raise OSError("Cloud transport unavailable") from exc
    try:
        with connect(
            codex_cloud_ws_url(),
            additional_headers=_ws_headers(access, account_id),
            open_timeout=_WS_OPEN_TIMEOUT_S,
            max_size=_WS_MAX_SIZE,
        ) as ws:
            _read_rpc(
                ws,
                1,
                "initialize",
                {
                    "clientInfo": {"name": "dodaios", "version": "1.0.0"},
                    "capabilities": {"experimentalApi": True},
                },
            )
            ws.send(json.dumps({"method": "initialized"}))
            result = _read_rpc(
                ws,
                2,
                "thread/turns/list",
                {
                    "threadId": thread_id,
                    "itemsView": "full",
                    "limit": 1,
                    "sortDirection": "desc",
                },
            )
    except (WebSocketException, ValueError) as exc:
        raise OSError("Cloud thread unavailable") from exc
    rows = result.get("data")
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        raise OSError("Cloud turn unavailable")
    return rows[0]
