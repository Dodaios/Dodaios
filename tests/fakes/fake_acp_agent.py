"""A scripted Agent Client Protocol agent on stdio, for runtime tests.

Run as ``python tests/fakes/fake_acp_agent.py``. It speaks just enough ACP
(``initialize``, ``session/new``, ``session/load``, ``session/prompt``) for
the CLI runner's ACP path, the way Hermes and OpenClaw do, without a model.

Environment:

* ``FAKE_ACP_PROMPT_ERROR`` — refuse every prompt with this message.
``FAKE_ACP_LOAD_ERROR`` — refuse every ``session/load`` with this message.

A prompt containing ``QUIET`` streams ``starting``, says nothing for
``FAKE_ACP_QUIET_S`` seconds, then streams ``finished later`` and ends.

* ``FAKE_ACP_STORE`` — JSON file holding known session ids and their prompt
  history, so ``session/load`` works across processes like a real runtime.
* ``FAKE_ACP_LOG`` — optional file every received frame is appended to.

What a prompt does depends on its text:

* contains ``TOOL`` — one ``tool_call`` named ``mcp_jarvis_society_memory_recall``
  then its completed ``tool_call_update``, then text;
* contains ``ASK`` — a ``session/request_permission`` first; the answer's
  option id is echoed in the reply;
* contains ``FAIL`` — the prompt request answers a JSON-RPC error;
* contains ``NOTREADY`` — refuses the prompt as OpenClaw does while its
  Gateway finishes its start (UNAVAILABLE "has not completed startup
  inspection") ``FAKE_ACP_REFUSALS`` times (default 1, counted in
  ``FAKE_ACP_REFUSALS_FILE``), then answers like any prompt;
* contains ``STALEDB`` — always refuses it as a database that needs
  ``openclaw doctor --fix`` (counted the same way);
* contains ``HANG`` — answers, then keeps running after stdin closes (a
  runtime whose child holds the pipe);
* contains ``SLOW`` — streams "working", then waits; a ``session/cancel``
  ends the prompt with ``stopReason: cancelled`` (and is logged), unless
  ``FAKE_ACP_IGNORE_CANCEL`` is set;
* contains ``TOOLWAIT`` — starts a tool call and never finishes it;
* contains ``SETSID`` — starts a child in its own session (POSIX ``setsid``)
  that sleeps, writes its pid to ``FAKE_ACP_CHILD_FILE``, then answers;
* contains ``BIG`` — first sends one line of ``FAKE_ACP_BIG_BYTES`` bytes;
* contains ``LEAVEMODE`` — says it switched to ``accept-edits``, then waits
  for ``session/cancel``;
* contains ``EXIT`` — exits with status 3 without answering;
* contains ``WRITE_FILE`` — writes a harmless file in the process working folder
  and reports the edit as an ACP tool step;
* contains ``MAXTOK`` — answers text, then ``stopReason: max_tokens``;
* otherwise — ``echo: <text>`` streamed in two chunks plus a thought.

``FAKE_ACP_MODE=hang-after-init`` answers ``initialize`` and then nothing.

``FAKE_ACP_SESSION`` is a JSON object merged into the ``session/new`` and
``session/load`` results (``modes``, ``configOptions``). ``session/set_mode``
and ``session/set_config_option`` are accepted, or refused with
``FAKE_ACP_REFUSE_SETTINGS``. With ``FAKE_ACP_END_ON_SETTING`` a ``SLOW``
prompt ends once a setting arrives while it runs. ``FAKE_ACP_ERRORS`` maps a
method to the error code it answers with, and ``FAKE_ACP_HTTP_MCP`` announces
HTTP tool servers.

``session/load`` of an unknown id answers ``{}`` (Hermes' behaviour).
"""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from http.client import HTTPConnection
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


def _store_path() -> Path | None:
    raw = os.environ.get("FAKE_ACP_STORE")
    return Path(raw) if raw else None


def _load_store() -> dict[str, list[str]]:
    path = _store_path()
    if path is None or not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _save_store(store: dict[str, list[str]]) -> None:
    path = _store_path()
    if path is not None:
        path.write_text(json.dumps(store), encoding="utf-8")


def _send(frame: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(frame) + "\n")
    sys.stdout.flush()


def _update(session_id: str, update: dict[str, Any]) -> None:
    _send(
        {
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {"sessionId": session_id, "update": update},
        }
    )


def _text(session_id: str, text: str, kind: str = "agent_message_chunk") -> None:
    _update(session_id, {"sessionUpdate": kind, "content": {"type": "text", "text": text}})


def _read() -> dict[str, Any] | None:
    line = sys.stdin.readline()
    if not line:
        return None
    log = os.environ.get("FAKE_ACP_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as handle:
            handle.write(line)
    return json.loads(line)


_SETTING_METHODS = ("session/set_mode", "session/set_config_option")


def _session_extras() -> dict[str, Any]:
    return json.loads(os.environ.get("FAKE_ACP_SESSION") or "{}")


def _answer_setting(rid: Any) -> None:
    if os.environ.get("FAKE_ACP_REFUSE_SETTINGS"):
        _send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "not allowed"}})
        return
    _send({"jsonrpc": "2.0", "id": rid, "result": {}})


def _prompt(rid: Any, session_id: str, text: str, store: dict[str, list[str]]) -> None:
    store.setdefault(session_id, []).append(text)
    _save_store(store)
    if refusal := os.environ.get("FAKE_ACP_PROMPT_ERROR"):
        # -32603, not -32000: the latter is the auth-required code, and a
        # generic refusal must not read as "not signed in" downstream.
        _send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32603, "message": refusal}})
        return
    if "QUIET" in text:
        _text(session_id, "starting")
        _update(session_id, {"sessionUpdate": "usage_update", "used": 1, "size": 1000})
        time.sleep(float(os.environ.get("FAKE_ACP_QUIET_S", "1")))
        _text(session_id, "finished later")
        _send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn"}})
        return
    if title := os.environ.get("FAKE_ACP_TITLE"):
        _update(session_id, {"sessionUpdate": "session_info_update", "title": title})
    if "EOF_PARTIAL" in text:
        _text(session_id, "partial only")
        raise SystemExit(0)
    if "LEAVEMODE" in text:
        left = {"sessionUpdate": "current_mode_update", "currentModeId": "accept-edits"}
        _update(session_id, left)
    if "WAIT_CANCEL" in text or "LEAVEMODE" in text:
        _text(session_id, "waiting")
        while frame := _read():
            if frame.get("method") == "session/cancel":
                _send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "cancelled"}})
                return
        return
    if endpoint := os.environ.get("FAKE_ACP_GATEWAY"):
        url = urlsplit(endpoint)
        assert url.scheme == "http" and url.hostname == "127.0.0.1"
        connection = HTTPConnection(url.hostname, url.port, timeout=5)
        try:
            connection.request(
                "POST",
                url.path + "/chat/completions",
                body=json.dumps(
                    {
                        "model": "fake-model",
                        "messages": [{"role": "user", "content": text}],
                    }
                ),
                headers={
                    "Authorization": "Bearer " + os.environ["FAKE_ACP_TOKEN"],
                    "Content-Type": "application/json",
                },
            )
            response = connection.getresponse()
            if response.status < 400:
                result = json.load(response)
                _text(session_id, result["choices"][0]["message"]["content"])
            else:
                # Reproduce runtimes that retry for minutes or render an
                # upstream failure as a normal, completed assistant response.
                if os.environ.get("FAKE_ACP_RETRY_WAIT"):
                    time.sleep(600)
                _text(
                    session_id, "custom rate-limited every one of 3 attempts; hermes fallback add"
                )
        finally:
            connection.close()
        _send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn"}})
        return
    if "SILENT" in text:
        # A runtime that swallowed a failed model call and ended with no answer.
        _send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn"}})
        return
    if "NOTREADY" in text or "STALEDB" in text:
        counter = Path(os.environ.get("FAKE_ACP_REFUSALS_FILE", "refusals.txt"))
        refused = int(counter.read_text(encoding="utf-8")) if counter.is_file() else 0
        if "STALEDB" in text or refused < int(os.environ.get("FAKE_ACP_REFUSALS", "1")):
            counter.write_text(str(refused + 1), encoding="utf-8")
            message = (
                "UNAVAILABLE: Agent main has not completed startup inspection and preparation"
                if "NOTREADY" in text
                else "UNAVAILABLE: OpenClaw agent database openclaw-agent.sqlite uses schema "
                "version 24; stop active agents and run openclaw doctor --fix"
            )
            _send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32000, "message": message}})
            return
    if "FAIL" in text:
        _send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32000, "message": "model down"}})
        return
    if "EXIT" in text:
        sys.exit(3)
    if "WRITE_FILE" in text:
        Path("fake-acp-edit.txt").write_text("edited by fake ACP agent\n", encoding="utf-8")
        _update(
            session_id,
            {
                "sessionUpdate": "tool_call",
                "toolCallId": "tc-file",
                "title": "fake-acp-edit.txt",
                "kind": "edit",
                "status": "in_progress",
            },
        )
        _update(
            session_id,
            {
                "sessionUpdate": "tool_call_update",
                "toolCallId": "tc-file",
                "status": "completed",
            },
        )
    if "BIG" in text:
        size = int(os.environ.get("FAKE_ACP_BIG_BYTES", str(17 * 1024 * 1024)))
        sys.stdout.write("x" * size + "\n")
        sys.stdout.flush()
    if "SETSID" in text:
        import subprocess

        child = subprocess.Popen(  # noqa: S603 — a sleeping copy of this interpreter
            [sys.executable, "-c", "import time; time.sleep(600)"],
            start_new_session=os.name != "nt",
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        child_file = os.environ.get("FAKE_ACP_CHILD_FILE")
        if child_file:
            Path(child_file).write_text(str(child.pid), encoding="utf-8")
    if "SLOW" in text or "TOOLWAIT" in text:
        if "TOOLWAIT" in text:
            _update(
                session_id,
                {
                    "sessionUpdate": "tool_call",
                    "toolCallId": "tc-wait",
                    "title": "terminal",
                    "kind": "execute",
                    "status": "in_progress",
                    "rawInput": {"command": "sleep 600"},
                },
            )
        else:
            _text(session_id, "working")
        while True:
            frame = _read()
            if frame is None:
                return
            if frame.get("method") in _SETTING_METHODS:
                _answer_setting(frame.get("id"))
                if os.environ.get("FAKE_ACP_END_ON_SETTING"):
                    _send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn"}})
                    return
                continue
            if frame.get("method") == "session/cancel":
                _text(session_id, "late output")
                if os.environ.get("FAKE_ACP_IGNORE_CANCEL"):
                    _send({"jsonrpc": "2.0", "id": 99, "result": {"stopReason": "cancelled"}})
                    continue
                _send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "cancelled"}})
                return
    if "ASK" in text:
        _send(
            {
                "jsonrpc": "2.0",
                "id": "perm-1",
                "method": "session/request_permission",
                "params": {
                    "sessionId": session_id,
                    "toolCall": {"toolCallId": "tc-ask", "title": "terminal", "kind": "execute"},
                    "options": [
                        {"optionId": "yes", "name": "Allow", "kind": "allow_once"},
                        {"optionId": "always", "name": "Always", "kind": "allow_always"},
                        {"optionId": "no", "name": "Deny", "kind": "reject_once"},
                    ],
                },
            }
        )
        answer = _read() or {}
        outcome = (answer.get("result") or {}).get("outcome") or {}
        _text(session_id, f"permission: {outcome.get('optionId') or outcome.get('outcome')}")
    elif "TOOL" in text:
        _update(
            session_id,
            {
                "sessionUpdate": "tool_call",
                "toolCallId": "tc-1",
                "title": "mcp_jarvis_society_memory_recall",
                "kind": "other",
                "status": "in_progress",
                "rawInput": {"query": "hi"},
            },
        )
        _update(
            session_id,
            {
                "sessionUpdate": "tool_call_update",
                "toolCallId": "tc-1",
                "status": "completed",
                "content": [{"type": "content", "content": {"type": "text", "text": "recalled"}}],
            },
        )
        _text(session_id, "used the tool")
    else:
        _text(session_id, "thinking", kind="agent_thought_chunk")
        _text(session_id, "echo: ")
        _text(session_id, text[-80:])
    _update(session_id, {"sessionUpdate": "usage_update", "used": 12, "size": 1000})
    _send(
        {
            "jsonrpc": "2.0",
            "id": rid,
            "result": {
                "stopReason": (
                    "max_tokens" if ("TRUNCATE" in text or "MAXTOK" in text) else "end_turn"
                ),
                "usage": {"inputTokens": 11, "outputTokens": 7, "totalTokens": 18},
            },
        }
    )
    if "HANG" in text:
        time.sleep(600)


def main() -> int:
    store = _load_store()
    extra = json.loads(os.environ.get("FAKE_ACP_SESSION") or "{}")
    errors = json.loads(os.environ.get("FAKE_ACP_ERRORS") or "{}")
    while True:
        frame = _read()
        if frame is None:
            return 0
        method = frame.get("method")
        rid = frame.get("id")
        params = frame.get("params") or {}
        if method in errors:
            error = {"code": errors[method], "message": "scripted error"}
            _send({"jsonrpc": "2.0", "id": rid, "error": error})
            continue
        if method == "initialize" and os.environ.get("FAKE_ACP_MODE") == "hang-after-init":
            _send({"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": 1}})
            while _read() is not None:
                pass  # never opens a session; ends with stdin
            return 0
        if method == "initialize":
            _send(
                {
                    "jsonrpc": "2.0",
                    "id": rid,
                    "result": {
                        "protocolVersion": 1,
                        "agentInfo": {"name": "fake-acp", "version": "1.0.0"},
                        "agentCapabilities": {
                            "loadSession": True,
                            "mcpCapabilities": {"http": bool(os.environ.get("FAKE_ACP_HTTP_MCP"))},
                        },
                    },
                }
            )
        elif method == "session/new":
            session_id = uuid.uuid4().hex
            store[session_id] = []
            _save_store(store)
            result = {"sessionId": session_id, **_session_extras(), **extra}
            _send({"jsonrpc": "2.0", "id": rid, "result": result})
        elif method == "session/load" and os.environ.get("FAKE_ACP_LOAD_ERROR"):
            error = {"code": -32000, "message": os.environ["FAKE_ACP_LOAD_ERROR"]}
            _send({"jsonrpc": "2.0", "id": rid, "error": error})
        elif method == "session/load":
            session_id = str(params.get("sessionId"))
            if session_id not in store:
                _send({"jsonrpc": "2.0", "id": rid, "result": {}})
                continue
            for old in store[session_id]:
                _text(session_id, old, kind="user_message_chunk")
                _text(session_id, "replayed answer")
            result = {"modes": None, "_meta": {}, **_session_extras(), **extra}
            _send({"jsonrpc": "2.0", "id": rid, "result": result})
        elif method in _SETTING_METHODS:
            _answer_setting(rid)
        elif method == "session/prompt":
            blocks = params.get("prompt") or []
            text = "".join(str(b.get("text") or "") for b in blocks if isinstance(b, dict))
            _prompt(rid, str(params.get("sessionId")), text, store)
        elif rid is not None:
            _send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "nope"}})


if __name__ == "__main__":
    sys.exit(main())
