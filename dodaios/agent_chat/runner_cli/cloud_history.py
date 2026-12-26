"""Read provider transcripts without attaching a controller or starting a turn."""

from __future__ import annotations

import asyncio
import json
import urllib.parse
from dataclasses import dataclass, field
from typing import Any

from dodaios.agent_chat.events import make_event

Event = dict[str, Any]


@dataclass
class RemotePrompt:
    key: str
    text: str
    events: list[Event] = field(default_factory=list)
    status: str = ""


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    return "\n".join(
        str(block.get("text") or "").strip()
        for block in content or []
        if isinstance(block, dict)
        and (block.get("type") or block.get("content_type")) in ("text", "input_text")
    ).strip()


def _is_prompt(data: Event) -> bool:
    # Provider replays of internal task notifications also have role user.
    return data.get("type") == "user" and not any(
        data.get(flag) for flag in ("parent_tool_use_id", "isMeta", "isReplay", "origin")
    )


def session_prompts(envelopes: list[Event]) -> list[RemotePrompt]:
    from dodaios.agent_chat.runner_cli.claude_stream import _ClaudeState, translate_claude_line

    prompts: list[RemotePrompt] = []
    state = None
    for envelope in envelopes:
        data = envelope.get("payload") or {}
        kind = data.get("type")
        if _is_prompt(data):
            text = _text((data.get("message") or {}).get("content"))
            key = str(data.get("uuid") or envelope.get("sequence_num") or "")
            if text and key:
                if prompts and not prompts[-1].status:
                    prompts[-1].status = "done"
                prompts.append(RemotePrompt(key, text))
                state = _ClaudeState(turn_id=key, vendor_session="")
        if state is None:
            continue
        if kind == "result":
            prompts[-1].status = "error" if data.get("is_error") else "done"
        elif kind in ("assistant", "user", "tool_use_summary"):
            for event in translate_claude_line(data, state):
                if event["kind"] in {
                    "assistant_text",
                    "reasoning",
                    "tool_call",
                    "tool_result",
                    "tool_summary",
                    "subagent_started",
                    "subagent_finished",
                }:
                    prompts[-1].events.append(event)
    return prompts


def task_prompts(data: Event) -> list[RemotePrompt]:
    """Follow parents so alternate attempts do not appear in the active conversation."""
    from dodaios.agent_chat.runner_cli.codex_cloud_wham import _extract_turn_texts

    mapping = data.get("turn_mapping") or {}
    current = data.get("current_turn_id")
    seen = set()
    path = []
    while current:
        if current in seen or current not in mapping:
            return []
        seen.add(current)
        node = mapping[current]
        path.append(node["turn"])
        current = node.get("parent")
    prompts: list[RemotePrompt] = []
    for turn in reversed(path):
        if turn.get("role") == "user":
            text = "\n".join(_text(part.get("content")) for part in turn.get("input_items") or [])
            prompts.append(RemotePrompt(turn["id"], text.strip()))
        elif prompts and turn.get("role") == "assistant":
            answers, steps = _extract_turn_texts([turn])
            prompt = prompts[-1]
            for kind, blocks in (("reasoning", steps), ("assistant_text", answers)):
                for index, block in enumerate(blocks):
                    prompt.events.append(
                        make_event(
                            kind, {"text": block, "message_id": f"{turn['id']}-{kind}-{index}"}
                        )
                    )
            prompt.status = _status(turn.get("turn_status"))
    return prompts


def _status(value: Any) -> str:
    return {
        "completed": "done",
        "failed": "error",
        "cancelled": "cancelled",
        "canceled": "cancelled",
        "interrupted": "cancelled",
    }.get(str(value), "")


def thread_prompts(thread: Event) -> list[RemotePrompt]:
    from dodaios.agent_chat.runner_cli.codex_cloud_ws import (
        _TOOL_ITEMS,
        _CodexCloudWsClient,
        _tool_item_name,
        _tool_item_output,
    )

    prompts = []
    for turn in thread.get("turns") or []:
        prompt = RemotePrompt(turn["id"], "", status=_status(turn.get("status")))
        for item in turn.get("items") or []:
            kind = item.get("type")
            mid = item.get("id")
            if kind == "userMessage":
                prompt.text = (prompt.text + "\n" + _text(item.get("content"))).strip()
            elif kind == "agentMessage":
                prompt.events.append(
                    make_event(
                        "assistant_text",
                        {"text": item.get("text"), "message_id": mid, "phase": item.get("phase")},
                    )
                )
            elif kind == "reasoning":
                text = _CodexCloudWsClient._extract_reasoning_text(item)
                prompt.events.append(make_event("reasoning", {"text": text, "message_id": mid}))
            elif kind in _TOOL_ITEMS:
                prompt.events.append(
                    make_event(
                        "tool_call",
                        {"call_id": mid, "name": _tool_item_name(kind, item), "input": item},
                    )
                )
                if item.get("status") != "inProgress":
                    output, error = _tool_item_output(kind, item)
                    prompt.events.append(
                        make_event(
                            "tool_result", {"call_id": mid, "output": output, "is_error": error}
                        )
                    )
        prompts.append(prompt)
    return prompts


async def _read_thread(sid: str, token: str, account: str) -> list[RemotePrompt]:
    from websockets.asyncio.client import connect

    from dodaios.agent_chat.runner_cli import codex_cloud_ws as ws

    async with connect(
        ws.codex_cloud_ws_url(),
        additional_headers=ws._ws_headers(token, account),
        max_size=ws._WS_MAX_SIZE,
        open_timeout=10,
        close_timeout=2,
    ) as socket:

        async def read(request_id: int, method: str, params: Event) -> Event:
            await socket.send(
                json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
            )
            while True:
                frame = json.loads(await socket.recv())
                if frame.get("id") == request_id and "method" not in frame:
                    if "error" in frame:
                        raise RuntimeError("Cloud history read unavailable")
                    return dict(frame["result"])

        await read(
            1,
            "initialize",
            {
                "clientInfo": {"name": "dodaios", "version": "1.0.0"},
                "capabilities": {"experimentalApi": True},
            },
        )
        await socket.send(json.dumps({"jsonrpc": "2.0", "method": "initialized"}))
        result = await read(2, "thread/read", {"threadId": sid, "includeTurns": True})
        thread = result["thread"]
        return thread_prompts(thread) if thread.get("id") == sid else []


async def read_prompts(runner: str, sid: str, cursor: int) -> tuple[list[RemotePrompt], int]:
    from dodaios.agent_chat import runner_cli as cli

    if runner == "claude-cli":
        from dodaios.agent_chat.runner_cli import claude_cloud_stream as stream

        env = await asyncio.to_thread(cli._account_env, "claude")
        auth = await asyncio.to_thread(stream.load_claude_cloud_auth, env)
        if not auth or (cursor and await stream.fetch_latest_sequence_num(sid, auth) == cursor):
            return [], cursor
        items = await stream.fetch_all_claude_events(sid, auth)
        if not items:
            return [], cursor
        return await asyncio.to_thread(session_prompts, items), int(items[-1]["sequence_num"])
    if runner == "codex-cli":
        from dodaios.agent_chat.runner_cli import cloud, codex_cloud_ws

        env = await asyncio.to_thread(cli._account_env, "codex")
        token, account = await asyncio.to_thread(cloud._codex_auth_tokens, env)
        if token and codex_cloud_ws.is_durable_codex_thread_id(sid):
            from websockets.exceptions import WebSocketException

            try:
                return await asyncio.wait_for(_read_thread(sid, token, account), 25), 0
            except WebSocketException as exc:
                raise RuntimeError("Cloud history socket unavailable") from exc
        if token:
            url = f"{cloud._WHAM_BASE}/tasks/{urllib.parse.quote(sid, safe='')}/turns"
            data = await asyncio.to_thread(cloud._chatgpt_get_json, url, token, account)
            if isinstance(data, dict):
                return await asyncio.to_thread(task_prompts, data), 0
    return [], cursor
