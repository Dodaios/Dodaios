"""Sub-agent tracking and disk discovery across every coding-agent runner."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat import subagent_discovery, subagent_transcripts
from dodaios.agent_chat.runner_cli.agy import _AgyState, translate_agy_line
from dodaios.agent_chat.runner_cli.claude_stream import _ClaudeState, translate_claude_line
from dodaios.agent_chat.runner_cli.codex import _CodexState, translate_codex_line
from dodaios.agent_chat.runner_cli.cursor import _CursorState, translate_cursor_line
from dodaios.agent_chat.runner_cli.kimi import _KimiState, translate_kimi_line
from dodaios.agent_chat.runner_cli.opencode import _OpenCodeState, translate_opencode_line
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agent_chat.subagent_events import (
    extract_spawn_meta,
    is_spawn_tool,
    parse_launch_receipt,
)
from dodaios.agent_runtimes.acp import AcpTurn
from dodaios.ui.web.agent_chat_routes import router


class _FakeAcpIO:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self.written: list[dict[str, Any]] = []

    async def write(self, frame: dict[str, Any]) -> None:
        self.written.append(frame)

    async def emit(self, event: dict[str, Any]) -> None:
        self.events.append(event)

    async def ask(self, call_id: str, name: str, args: dict[str, Any], summary: str) -> str:
        return "allow"


def test_spawn_tool_and_receipt_helpers_cover_all_cli_conventions() -> None:
    for name in (
        "Agent",
        "Task",
        "task",
        "spawn_agent",
        "spawn_subagent",
        "invoke_subagent",
        "default_api:invoke_subagent",
        "mcp__custom__delegate_task",
        "sessions_spawn",
    ):
        assert is_spawn_tool(name), f"expected {name} to be a spawn tool"
    for non_spawn in ("Bash", "TaskCreate", "read_file", "run_command", ""):
        assert not is_spawn_tool(non_spawn)

    meta = extract_spawn_meta(
        {
            "Role": "Codebase Researcher",
            "TypeName": "research",
            "Prompt": "Audit routes",
            "Model": "gemini-4-neon",
        }
    )
    assert meta == {
        "description": "Codebase Researcher",
        "agent_type": "research",
        "prompt": "Audit routes",
        "model": "gemini-4-neon",
        "background": False,
    }

    agy_receipt = 'Created the following subagent:\n{\n  "conversationId": "conv-123"\n}'
    assert parse_launch_receipt(agy_receipt) == (True, "conv-123")

    grok_promoted = json.dumps(
        {
            "type": "Text",
            "text": "Subagent took longer than the foreground budget and was moved to the "
            "background.\nsubagent_id: sub-456\ndescription: review PR",
        }
    )
    assert parse_launch_receipt(grok_promoted) == (True, "sub-456")
    assert parse_launch_receipt("Async agent launched successfully.\nagentId: a1") == (True, "a1")
    assert parse_launch_receipt("All done, found 3 issues.") == (False, "")


def test_agy_stream_emits_subagent_started_and_links_conversation_id() -> None:
    st = _AgyState(turn_id="t1")
    started = translate_agy_line(
        {
            "event": "step_update",
            "step_update": {
                "step_index": 10,
                "state": "ACTIVE",
                "step_type": "tool",
                "tool_name": "invoke_subagent",
                "tool_info": {
                    "name": "invoke_subagent",
                    "parameters": {
                        "Role": "DeepDive Auditor",
                        "TypeName": "research",
                        "Prompt": "Inspect all runners",
                    },
                },
            },
        },
        st,
    )
    assert [e["kind"] for e in started] == ["tool_call", "subagent_started"]
    assert started[1]["payload"]["description"] == "DeepDive Auditor"
    assert started[1]["payload"]["agent_type"] == "research"
    assert started[1]["payload"]["background"] is True

    done = translate_agy_line(
        {
            "event": "step_update",
            "step_update": {
                "step_index": 10,
                "state": "DONE",
                "step_type": "tool",
                "tool_name": "invoke_subagent",
                "tool_info": {
                    "name": "invoke_subagent",
                    "parameters": {"Role": "DeepDive Auditor", "TypeName": "research"},
                    "output": 'Created the following subagent:\n{"conversationId": "child-agy-1"}',
                },
            },
        },
        st,
    )
    assert [e["kind"] for e in done] == ["tool_result", "subagent_started"]
    assert done[1]["payload"]["thread_id"] == "child-agy-1"
    assert st.agents["child-agy-1"] == "agy-step-10"


def test_opencode_stream_emits_subagent_lifecycle_with_child_session_and_model() -> None:
    st = _OpenCodeState(turn_id="t1")
    running = translate_opencode_line(
        {
            "type": "tool_use",
            "sessionID": "ses_parent",
            "part": {
                "tool": "task",
                "callID": "call-1",
                "state": {
                    "status": "running",
                    "title": "Explore export code",
                    "input": {
                        "description": "Explore export code",
                        "prompt": "Find markdown export",
                        "subagent_type": "explore",
                    },
                    "metadata": {
                        "sessionId": "ses_child_1",
                        "model": {"modelID": "big-pickle", "providerID": "opencode"},
                    },
                },
            },
        },
        st,
    )
    assert [e["kind"] for e in running] == ["tool_call", "subagent_started"]
    assert running[1]["payload"]["thread_id"] == "ses_child_1"
    assert running[1]["payload"]["model"] == "big-pickle"
    assert running[1]["payload"]["agent_type"] == "explore"

    done = translate_opencode_line(
        {
            "type": "tool_use",
            "sessionID": "ses_parent",
            "part": {
                "tool": "task",
                "callID": "call-1",
                "state": {
                    "status": "completed",
                    "output": '<task id="ses_child_1" state="completed">'
                    "<task_result>Found markdown.py</task_result></task>",
                    "time": {"start": 1000, "end": 2500},
                },
            },
        },
        st,
    )
    finished = [e for e in done if e["kind"] == "subagent_finished"]
    assert len(finished) == 1
    assert finished[0]["payload"]["summary"] == "Found markdown.py"
    assert finished[0]["payload"]["duration_ms"] == 1500


def test_grok_stream_tracks_background_promoted_subagent_to_completion() -> None:
    st = _ClaudeState(turn_id="t1", grok=True)
    called = translate_claude_line(
        {
            "type": "assistant",
            "message": {
                "id": "m1",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "call-sub-1",
                        "name": "spawn_subagent",
                        "input": {
                            "description": "[reviewer] PR check",
                            "prompt": "Review diff",
                            "subagent_type": "general-purpose",
                        },
                    }
                ],
            },
        },
        st,
    )
    assert [e["kind"] for e in called] == ["tool_call", "subagent_started"]

    promoted = translate_claude_line(
        {
            "type": "user",
            "message": {
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "call-sub-1",
                        "content": json.dumps(
                            {
                                "type": "Text",
                                "text": "Subagent took longer than the foreground budget and was "
                                "moved to the background.\nsubagent_id: sub-uuid-1\n"
                                "description: [reviewer] PR check",
                            }
                        ),
                    }
                ]
            },
        },
        st,
    )
    # subagent_started(background=True) MUST precede tool_result so reducer keeps it running.
    # The agent now runs beside the main one, so the list of background work follows.
    assert [e["kind"] for e in promoted] == ["subagent_started", "tool_result", "background_tasks"]
    assert promoted[-1]["payload"]["tasks"] == [
        {
            "id": "sub-uuid-1",
            "text": "[reviewer] PR check",
            "kind": "agent",
            "agent_id": "call-sub-1",
        }
    ]
    assert promoted[0]["payload"]["background"] is True
    assert promoted[0]["payload"]["thread_id"] == "sub-uuid-1"
    assert "sub-uuid-1" in st.open_tasks

    done = translate_claude_line(
        {
            "type": "user",
            "message": {
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "call-poll-1",
                        "content": json.dumps(
                            {
                                "type": "TaskOutput",
                                "Result": {
                                    "task_id": "sub-uuid-1",
                                    "status": "completed",
                                    "duration_secs": 12.5,
                                    "output": "Looks good.",
                                },
                            }
                        ),
                    }
                ]
            },
        },
        st,
    )
    finished = [e for e in done if e["kind"] == "subagent_finished"]
    assert len(finished) == 1
    assert finished[0]["payload"]["agent_id"] == "call-sub-1"
    assert finished[0]["payload"]["status"] == "done"
    assert finished[0]["payload"]["summary"] == "Looks good."
    assert finished[0]["payload"]["duration_ms"] == 12500


def test_codex_kimi_cursor_and_acp_runners_emit_subagent_events() -> None:
    # Codex: Rust-enum agents_states shape
    cst = _CodexState(turn_id="t1")
    c_start = translate_codex_line(
        {
            "type": "item.completed",
            "item": {
                "id": "item_1",
                "type": "collab_tool_call",
                "tool": "spawn_agent",
                "prompt": "Check tests",
                "agent_role": "explorer",
                "receiver_thread_ids": ["child-1"],
            },
        },
        cst,
    )
    assert any(
        e["kind"] == "subagent_started" and e["payload"]["agent_type"] == "explorer"
        for e in c_start
    )
    c_end = translate_codex_line(
        {
            "type": "item.completed",
            "item": {
                "id": "item_2",
                "type": "collab_tool_call",
                "tool": "wait_agent",
                "receiver_thread_ids": ["child-1"],
                "agents_states": {"child-1": {"completed": "All green"}},
            },
        },
        cst,
    )
    assert any(
        e["kind"] == "subagent_finished" and e["payload"]["summary"] == "All green" for e in c_end
    )

    # Kimi
    kst = _KimiState(turn_id="t1")
    k_start = translate_kimi_line(
        {
            "role": "assistant",
            "tool_calls": [
                {
                    "id": "k1",
                    "function": {
                        "name": "Task",
                        "arguments": json.dumps({"description": "Scan code", "prompt": "Scan"}),
                    },
                }
            ],
        },
        kst,
    )
    assert [e["kind"] for e in k_start] == ["tool_call", "subagent_started"]
    k_done = translate_kimi_line({"role": "tool", "tool_call_id": "k1", "content": "Scanned."}, kst)
    assert [e["kind"] for e in k_done] == ["tool_result", "subagent_finished"]

    # Cursor
    cur = _CursorState(turn_id="t1")
    cur_start = translate_cursor_line(
        {
            "type": "tool_call",
            "subtype": "started",
            "call_id": "cu1",
            "tool_call": {"taskToolCall": {"args": {"description": "Audit", "prompt": "Check"}}},
        },
        cur,
    )
    assert [e["kind"] for e in cur_start] == ["tool_call", "subagent_started"]
    cur_done = translate_cursor_line(
        {
            "type": "tool_call",
            "subtype": "completed",
            "call_id": "cu1",
            "tool_call": {"taskToolCall": {"args": {}, "result": {"success": "Clean"}}},
        },
        cur,
    )
    assert [e["kind"] for e in cur_done] == ["tool_result", "subagent_finished"]

    # ACP (Devin, Hermes, OpenClaw)
    acp = AcpTurn(turn_id="t1", cwd="/repo", prompt_text="go")
    io = _FakeAcpIO()
    asyncio.run(
        acp.on_message(
            {
                "method": "session/update",
                "params": {
                    "update": {
                        "sessionUpdate": "tool_call",
                        "toolCallId": "acp-1",
                        "title": "Research auth",
                        "_meta": {"toolName": "delegate_task"},
                        "rawInput": {"prompt": "Inspect auth flow"},
                    }
                },
            },
            io,
        )
    )
    asyncio.run(
        acp.on_message(
            {
                "method": "session/update",
                "params": {
                    "update": {
                        "sessionUpdate": "tool_call_update",
                        "toolCallId": "acp-1",
                        "status": "completed",
                        "rawOutput": "Auth OK",
                    }
                },
            },
            io,
        )
    )
    assert [e["kind"] for e in io.events] == [
        "tool_call",
        "subagent_started",
        "tool_result",
        "subagent_finished",
    ]


def test_agy_disk_discovery_reads_parallel_and_nested_subagents(tmp_path: Path) -> None:
    root = tmp_path / "antigravity-cli"
    parent_id = "parent-conv-1"
    child_done = "child-conv-done"
    child_running = "child-conv-run"

    def write_tr(conv_id: str, rows: list[dict[str, Any]]) -> None:
        path = root / "brain" / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    write_tr(
        parent_id,
        [
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-12-01T13:20:01Z",
                "tool_calls": [
                    {
                        "name": "invoke_subagent",
                        "args": {
                            "Role": '"Codebase Researcher"',
                            "TypeName": '"research"',
                            "Prompt": '"Inspect backend"',
                        },
                    },
                    {
                        "name": "invoke_subagent",
                        "args": {
                            "Role": '"Frontend Researcher"',
                            "TypeName": '"self"',
                            "Prompt": '"Inspect UI"',
                        },
                    },
                ],
            },
            {
                "step_index": 2,
                "type": "GENERIC",
                "status": "DONE",
                "created_at": "2026-12-01T13:20:02Z",
                "content": f'Created the following subagent:\n{{"conversationId": "{child_done}"}}',
            },
            {
                "step_index": 3,
                "type": "GENERIC",
                "status": "DONE",
                "created_at": "2026-12-01T13:20:03Z",
                "content": (
                    f'Created the following subagent:\n{{"conversationId": "{child_running}"}}'
                ),
            },
            {
                "step_index": 4,
                "type": "SYSTEM_MESSAGE",
                "status": "DONE",
                "created_at": "2026-12-01T13:25:00Z",
                "content": f"<SYSTEM_MESSAGE>\n[Message] timestamp=2026-12-01T13:25:00Z "
                f"sender={child_done} priority=HIGH content=Backend audit done.\n</SYSTEM_MESSAGE>",
            },
        ],
    )
    write_tr(
        child_done,
        [
            {
                "step_index": 0,
                "type": "SYSTEM_MESSAGE",
                "status": "DONE",
                "content": "Inspect backend",
            },
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "model": "gemini-4-neon-medium",
                "created_at": "2026-12-01T13:20:10Z",
                "thinking": "Reading routes",
                "tool_calls": [{"name": "read_file", "args": {"Path": '"a.py"'}}],
            },
            {
                "step_index": 2,
                "type": "GENERIC",
                "status": "DONE",
                "created_at": "2026-12-01T13:20:11Z",
                "content": "file contents",
            },
        ],
    )
    write_tr(
        child_running,
        [
            {"step_index": 0, "type": "SYSTEM_MESSAGE", "status": "DONE", "content": "Inspect UI"},
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "model": "gemini-4-neon-medium",
                "created_at": "2026-12-01T13:20:15Z",
                "tool_calls": [{"name": "run_command", "args": {"CommandLine": '"rg foo"'}}],
            },
        ],
    )

    agents = subagent_discovery.agy_subagents(parent_id, roots=[root])
    assert [(a.thread_id, a.nickname, a.role, a.model, a.status) for a in agents] == [
        (child_done, "Codebase Researcher", "research", "gemini-4-neon-medium", "done"),
        (child_running, "Frontend Researcher", "self", "gemini-4-neon-medium", "running"),
    ]
    assert agents[0].summary == "Backend audit done."
    summaries = subagent_discovery.agy_subagents(parent_id, roots=[root], include_events=False)
    assert [(a.prompt, a.status, a.events) for a in summaries] == [
        ("Inspect backend", "done", []),
        ("Inspect UI", "running", []),
    ]
    assert subagent_discovery.agy_subagents(parent_id, roots=[root], thread_id=child_running) == [
        agents[1]
    ]
    assert agents[0].prompt == "Inspect backend"
    assert [e["kind"] for e in agents[0].events] == ["reasoning", "tool_call", "tool_result"]


def test_opencode_and_grok_and_nested_codex_disk_discovery(tmp_path: Path) -> None:
    # 1. OpenCode SQLite DB
    oc_db = tmp_path / "opencode.db"
    con = sqlite3.connect(str(oc_db))
    con.execute(
        "CREATE TABLE session (id TEXT, parent_id TEXT, title TEXT, time_created INTEGER, "
        "time_updated INTEGER, agent TEXT, model TEXT)"
    )
    con.execute("CREATE TABLE message (id TEXT, session_id TEXT, time_created INTEGER, data TEXT)")
    con.execute(
        "CREATE TABLE part ("
        "id TEXT, message_id TEXT, session_id TEXT, time_created INTEGER, data TEXT)"
    )
    con.execute(
        "INSERT INTO session VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            "ses_child",
            "ses_parent",
            "Explore export (@explore subagent)",
            1700000000000,
            1700000010000,
            "explore",
            json.dumps({"id": "big-pickle", "providerID": "opencode"}),
        ),
    )
    con.execute(
        "INSERT INTO message VALUES (?, ?, ?, ?)",
        ("m1", "ses_child", 1700000000100, json.dumps({"role": "user"})),
    )
    con.execute(
        "INSERT INTO message VALUES (?, ?, ?, ?)",
        (
            "m2",
            "ses_child",
            1700000005000,
            json.dumps({"role": "assistant", "time": {"completed": 1700000010000}}),
        ),
    )
    con.execute(
        "INSERT INTO part VALUES (?, ?, ?, ?, ?)",
        (
            "p1",
            "m1",
            "ses_child",
            1700000000100,
            json.dumps({"type": "text", "text": "Find export"}),
        ),
    )
    con.execute(
        "INSERT INTO part VALUES (?, ?, ?, ?, ?)",
        (
            "p2",
            "m2",
            "ses_child",
            1700000006000,
            json.dumps(
                {
                    "type": "tool",
                    "tool": "grep",
                    "callID": "c1",
                    "state": {
                        "status": "completed",
                        "input": {"pattern": "export"},
                        "output": "a.py",
                    },
                }
            ),
        ),
    )
    con.execute(
        "INSERT INTO part VALUES (?, ?, ?, ?, ?)",
        (
            "p3",
            "m2",
            "ses_child",
            1700000009000,
            json.dumps({"type": "text", "text": "Found a.py"}),
        ),
    )
    con.commit()
    thin = list(subagent_discovery._opencode_parts(con, "ses_child", False))
    assert "a.py" not in thin[1][3]
    assert "Found a.py" in thin[-1][3]
    assert json.loads(thin[1][3]) == {
        "type": "tool",
        "text": None,
        "state": {"status": "completed"},
    }
    con.close()

    oc_agents = subagent_discovery.opencode_subagents("ses_parent", db_path=oc_db)
    (brief,) = subagent_discovery.opencode_subagents(
        "ses_parent",
        db_path=oc_db,
        include_events=False,
    )
    assert brief.to_dict() == {**oc_agents[0].to_dict(), "events": []}
    assert not subagent_discovery.opencode_subagents(
        "ses_parent",
        db_path=oc_db,
        thread_id="missing",
    )
    assert oc_agents == subagent_discovery.opencode_subagents(
        "ses_parent",
        db_path=oc_db,
        thread_id="ses_child",
    )
    assert len(oc_agents) == 1
    assert oc_agents[0].model == "big-pickle"
    assert oc_agents[0].role == "explore"
    assert oc_agents[0].prompt == "Find export"
    assert oc_agents[0].status == "done"
    assert oc_agents[0].summary == "Found a.py"
    assert [e["kind"] for e in oc_agents[0].events] == [
        "tool_call",
        "tool_result",
        "assistant_text",
    ]

    # 2. Grok Build session folder
    grok_home = tmp_path / "grok_home"
    proj = grok_home / "sessions" / "proj"
    sub_meta_dir = proj / "grok-parent" / "subagents" / "grok-child"
    sub_meta_dir.mkdir(parents=True)
    (sub_meta_dir / "meta.json").write_text(
        json.dumps(
            {
                "subagent_id": "grok-child",
                "parent_session_id": "grok-parent",
                "child_session_id": "grok-child",
                "subagent_type": "general-purpose",
                "description": "Review PR",
                "prompt": "Audit diff",
            }
        ),
        encoding="utf-8",
    )
    (sub_meta_dir / "output.json").write_text(
        json.dumps({"schema_version": 1, "output": "All good."}),
        encoding="utf-8",
    )
    child_dir = proj / "grok-child"
    child_dir.mkdir(parents=True)
    (child_dir / "summary.json").write_text(
        json.dumps({"current_model_id": "grok-4.7", "created_at": "2026-12-01T10:00:00Z"}),
        encoding="utf-8",
    )
    (child_dir / "chat_history.jsonl").write_text(
        json.dumps({"type": "assistant", "content": "All good."}) + "\n",
        encoding="utf-8",
    )
    grok_agents = subagent_discovery.grok_subagents("grok-parent", homes=[grok_home])
    (brief,) = subagent_discovery.grok_subagents(
        "grok-parent",
        homes=[grok_home],
        include_events=False,
    )
    assert brief.to_dict() == {**grok_agents[0].to_dict(), "events": []}
    assert not subagent_discovery.grok_subagents(
        "grok-parent",
        homes=[grok_home],
        thread_id="missing",
    )
    assert grok_agents == subagent_discovery.grok_subagents(
        "grok-parent",
        homes=[grok_home],
        thread_id="grok-child",
    )
    assert len(grok_agents) == 1
    assert (grok_agents[0].nickname, grok_agents[0].model, grok_agents[0].status) == (
        "Review PR",
        "grok-4.7",
        "done",
    )

    # 3. Codex nested source.subagent.thread_spawn format
    codex_home = tmp_path / "codex_home"
    day = datetime.now(UTC).strftime("%Y/%m/%d")
    folder = codex_home / "sessions" / Path(day)
    folder.mkdir(parents=True)
    parent_tid = "01a0debc-8389-7101-baa5-462e6e90a3c4"
    child_tid = "01a0debd-5013-7810-9557-0fe75ec805fc"
    rollout = folder / f"rollout-2026-12-01T10-00-00-{child_tid}.jsonl"
    rollout.write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "timestamp": "2026-12-01T10:00:00Z",
                        "type": "session_meta",
                        "payload": {
                            "id": child_tid,
                            "source": {
                                "subagent": {
                                    "thread_spawn": {
                                        "parent_thread_id": parent_tid,
                                        "agent_nickname": "Curie",
                                        "agent_role": "research",
                                        "agent_path": "/root/audit",
                                    }
                                }
                            },
                        },
                    }
                ),
                json.dumps(
                    {
                        "timestamp": "2026-12-01T10:00:05Z",
                        "type": "event_msg",
                        "payload": {"type": "task_complete", "last_agent_message": "Done."},
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    codex_agents = subagent_transcripts.codex_subagents(
        parent_tid,
        since_ms=int(datetime.now(UTC).timestamp() * 1000) - 3600_000,
        homes=[codex_home],
    )
    assert [(a.thread_id, a.nickname, a.role, a.status) for a in codex_agents] == [
        (child_tid, "Curie", "research", "done")
    ]


def test_subagents_route_serves_antigravity_opencode_and_grok(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "antigravity-cli"
    tr = root / "brain" / "agy-parent-1" / ".system_generated" / "logs" / "transcript.jsonl"
    tr.parent.mkdir(parents=True)
    tr.write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "step_index": 1,
                        "type": "PLANNER_RESPONSE",
                        "status": "DONE",
                        "tool_calls": [
                            {
                                "name": "invoke_subagent",
                                "args": {"Role": '"API Auditor"', "TypeName": '"research"'},
                            }
                        ],
                    }
                ),
                json.dumps(
                    {
                        "step_index": 2,
                        "type": "GENERIC",
                        "status": "DONE",
                        "content": (
                            'Created the following subagent:\n{"conversationId": "agy-child-1"}'
                        ),
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(subagent_discovery, "agy_roots", lambda account_id=None: [root])

    svc = AgentChatService(AgentChatStore(":memory:"))
    agy_session = svc.create_session(provider="antigravity", cwd=str(tmp_path), surface="agent")
    svc.store.update_session(agy_session.session_id, vendor_session="agy-parent-1")
    app = FastAPI()
    app.include_router(router)
    app.state.agent_chat = svc
    with TestClient(app) as client:
        body = client.get(f"/api/agent-chat/sessions/{agy_session.session_id}/subagents").json()
        assert [a["thread_id"] for a in body["agents"]] == ["agy-child-1"]
        assert body["agents"][0]["nickname"] == "API Auditor"
        assert body["agents"][0]["runner"] == "agy-cli"


def test_receipts_match_spawn_calls_even_if_siblings_reply_in_reverse_order(tmp_path):
    root = tmp_path / "workspace"
    path = root / "brain" / "parent-1" / ".system_generated" / "logs" / "transcript.jsonl"
    path.parent.mkdir(parents=True)

    def receipt(call, child):
        return {
            "type": "GENERIC",
            "tool_call_id": call,
            "content": "Created the following subagent:\n" + json.dumps({"conversationId": child}),
        }

    rows = [
        receipt("missing", "unknown"),
        {
            "type": "PLANNER_RESPONSE",
            "tool_calls": [
                {"id": "a", "name": "invoke_subagent", "args": {"prompt": "First"}},
                {"id": "cmd", "name": "read_file", "args": {}},
                {"id": "b", "name": "invoke_subagent", "args": {"prompt": "Second"}},
            ],
        },
        receipt("cmd", "unrelated"),
        receipt("b", "second"),
        receipt("a", "first"),
        receipt("b", "repeated"),
    ]
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), "utf-8")
    agents = subagent_discovery.agy_subagents("parent-1", roots=[root], include_events=False)
    assert [(a.thread_id, a.prompt) for a in agents] == [("second", "Second"), ("first", "First")]
    assert not subagent_discovery.agy_subagents("parent-1", roots=[root], thread_id="unrelated")


def test_agy_falls_back_to_child_user_input_when_spawn_has_no_prompt(tmp_path: Path) -> None:
    root = tmp_path / "workspace"
    parent_path = (
        root / "brain" / "parent-fallback" / ".system_generated" / "logs" / "transcript.jsonl"
    )
    child_path = (
        root / "brain" / "child-fallback" / ".system_generated" / "logs" / "transcript.jsonl"
    )
    parent_path.parent.mkdir(parents=True)
    child_path.parent.mkdir(parents=True)
    parent_path.write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "type": "PLANNER_RESPONSE",
                        "tool_calls": [
                            {"id": "c1", "name": "invoke_subagent", "args": {"Role": "Auditor"}}
                        ],
                    }
                ),
                json.dumps(
                    {
                        "type": "GENERIC",
                        "tool_call_id": "c1",
                        "content": (
                            'Created the following subagent:\n{"conversationId": "child-fallback"}'
                        ),
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    child_path.write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "step_index": 0,
                        "type": "USER_INPUT",
                        "content": "Inspect the auth middleware for race conditions.",
                    }
                ),
                json.dumps(
                    {
                        "step_index": 1,
                        "type": "PLANNER_RESPONSE",
                        "status": "DONE",
                        "content": "No races found.",
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    for include in (False, True):
        (agent,) = subagent_discovery.agy_subagents(
            "parent-fallback", roots=[root], include_events=include
        )
        assert agent.prompt == "Inspect the auth middleware for race conditions."
        assert agent.status == "done"
