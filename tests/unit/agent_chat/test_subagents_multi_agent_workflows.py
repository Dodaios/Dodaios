"""Multi-agent workflow and 9-CLI sub-agent tracking tests.

Covers all nine active coding-agent CLIs plus Cursor CLI, custom-cli, and ACP
runtimes, including high-scale workflows (Claude Code Ultra Code dynamic
workflows, Agent Teams, Antigravity /swarm & batch invoke_subagent, Codex
multi_agent_v2, Grok TaskOutput.MultiResult, Kimi per-agent wire.jsonl,
Devin ACP cognition.ai/subagent_context & Sidekick, and DeepSeek Harness limits).
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path
from typing import Any

from dodaios.agent_chat import subagent_discovery, subagent_discovery_extra, subagent_transcripts
from dodaios.agent_chat.runner_cli.agy import _AgyState, translate_agy_line
from dodaios.agent_chat.runner_cli.claude_stream import _ClaudeState, translate_claude_line
from dodaios.agent_chat.runner_cli.codex import _CodexState, translate_codex_line
from dodaios.agent_chat.runner_cli.kimi import _KimiState, translate_kimi_line
from dodaios.agent_chat.runner_cli.plans import CLI_RUNNERS
from dodaios.agent_chat.subagent_events import (
    SUBAGENT_CAPABILITIES,
    is_spawn_tool,
    subagent_capability_for_runner,
)
from dodaios.agent_runtimes.acp import AcpTurn, initialize_request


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


def test_subagent_capabilities_cover_all_runners_and_document_limits() -> None:
    expected = set(CLI_RUNNERS) | {"hermes-cli", "openclaw-cli", "api", "brain"}
    assert set(SUBAGENT_CAPABILITIES) == expected
    for runner in expected:
        cap = subagent_capability_for_runner(runner)
        assert cap["runner"] == runner
        assert isinstance(cap["workflows"], list)
        assert cap["limits"]
        if not cap["supported"]:
            assert cap["reason"]
    dsh_cap = subagent_capability_for_runner("dsh-cli")
    assert dsh_cap["supported"] is False
    assert "headless" in dsh_cap["reason"]
    assert subagent_transcripts.supports_subagent_discovery("claude-cli") is True
    assert subagent_transcripts.supports_subagent_discovery("glm-cli") is True
    assert subagent_transcripts.supports_subagent_discovery("kimi-cli") is True
    assert subagent_transcripts.supports_subagent_discovery("dsh-cli") is False


def test_camel_case_and_new_spawn_tool_names() -> None:
    for name in (
        "run_subagent",
        "runSubagent",
        "runSubagentToolCall",
        "spawnSubagent",
        "taskToolCall",
        "subagentToolCall",
        "swarm",
        "Workflow",
        "run_workflow",
        "spawn_teammate",
        "subtask",
    ):
        assert is_spawn_tool(name), f"expected {name} to match as spawn tool"


def test_claude_ultracode_workflow_and_agent_teams_stream_and_disk(tmp_path: Path) -> None:
    st = _ClaudeState(turn_id="t-ultra", runner="claude-cli")
    wf_start = translate_claude_line(
        {
            "type": "system",
            "subtype": "task_started",
            "task_id": "wf-root",
            "task_type": "workflow",
            "description": "Audit all 9 CLIs",
            "workflow_name": "CLI Audit Workflow",
            "is_backgrounded": True,
        },
        st,
    )
    started = [e for e in wf_start if e["kind"] == "subagent_started"]
    assert len(started) == 1
    assert started[0]["payload"]["agent_id"] == "wf-root"
    assert started[0]["payload"]["group"] == "CLI Audit Workflow"

    # Spawn 24 parallel Ultra Code workflow agents with no tool_use_id.
    for idx in range(1, 25):
        phase = "Phase 1: Discovery" if idx <= 12 else "Phase 2: Verification"
        evs = translate_claude_line(
            {
                "type": "system",
                "subtype": "task_started",
                "task_id": f"wf-step-{idx}",
                "task_type": "local_agent",
                "subagent_type": "Explore",
                "description": f"Inspect module {idx}",
                "workflow_id": "wf-root",
                "phase": phase,
                "model": "claude-haiku-5-5",
                "is_backgrounded": True,
            },
            st,
        )
        sub_ev = next(e for e in evs if e["kind"] == "subagent_started")
        assert sub_ev["payload"]["agent_id"] == f"wf-step-{idx}"
        assert sub_ev["payload"]["parent_agent_id"] == "wf-root"
        assert sub_ev["payload"]["group"] == phase
        assert sub_ev["payload"]["model"] == "claude-haiku-5-5"

    # Agent Teams teammate task_started without subagent_type.
    team_evs = translate_claude_line(
        {
            "type": "system",
            "subtype": "task_started",
            "task_id": "tm-1",
            "task_type": "in_process_teammate",
            "name": "security-reviewer",
            "team_name": "release-squad",
            "isolation": "worktree",
            "is_backgrounded": True,
        },
        st,
    )
    tm_started = next(e for e in team_evs if e["kind"] == "subagent_started")
    assert tm_started["payload"]["agent_id"] == "tm-1"
    assert tm_started["payload"]["group"] == "release-squad"
    assert tm_started["payload"]["isolation"] == "worktree"

    # Disk discovery for Claude Code + GLM subagents and Agent Teams config.
    claude_home = tmp_path / ".claude"
    sub_dir = claude_home / "projects" / "demo-proj" / "sess-claude-1" / "subagents"
    sub_dir.mkdir(parents=True)
    team_dir = claude_home / "teams" / "release-squad"
    team_dir.mkdir(parents=True)
    (team_dir / "config.json").write_text(
        json.dumps(
            {
                "name": "release-squad",
                "leadSessionId": "sess-claude-1",
                "members": [
                    {
                        "agentId": "a101",
                        "name": "security-reviewer",
                        "agentType": "in_process_teammate",
                        "model": "claude-sonnet-5-5",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (sub_dir / "agent-a101.jsonl").write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "type": "user",
                        "agentId": "a101",
                        "timestamp": "2026-12-27T10:00:00Z",
                        "message": {"role": "user", "content": "Audit auth endpoints"},
                    }
                ),
                json.dumps(
                    {
                        "type": "assistant",
                        "agentId": "a101",
                        "timestamp": "2026-12-27T10:00:03Z",
                        "message": {
                            "id": "m1",
                            "model": "claude-sonnet-5-5",
                            "usage": {"input_tokens": 1200, "output_tokens": 300},
                            "content": [
                                {
                                    "type": "tool_use",
                                    "id": "tu-1",
                                    "name": "Read",
                                    "input": {"path": "auth.py"},
                                },
                            ],
                        },
                    }
                ),
                json.dumps(
                    {
                        "type": "user",
                        "agentId": "a101",
                        "timestamp": "2026-12-27T10:00:04Z",
                        "message": {
                            "role": "user",
                            "content": [
                                {"type": "tool_result", "tool_use_id": "tu-1", "content": "ok"}
                            ],
                        },
                    }
                ),
                json.dumps(
                    {
                        "type": "assistant",
                        "agentId": "a101",
                        "timestamp": "2026-12-27T10:00:06Z",
                        "message": {
                            "id": "m2",
                            "model": "claude-sonnet-5-5",
                            "usage": {"input_tokens": 1500, "output_tokens": 200},
                            "content": [{"type": "text", "text": "No auth vulnerabilities found."}],
                        },
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    found_full = subagent_discovery_extra.claude_subagents(
        "sess-claude-1", homes=[claude_home], runner="claude-cli", include_events=True
    )
    found_brief = subagent_discovery_extra.claude_subagents(
        "sess-claude-1", homes=[claude_home], runner="claude-cli", include_events=False
    )
    assert len(found_full) == 1
    assert found_full[0].thread_id == "a101"
    assert found_full[0].group == "release-squad"
    assert found_full[0].nickname == "security-reviewer"
    assert found_full[0].tokens == 3200
    assert found_full[0].tool_uses == 1
    assert found_full[0].status == "done"
    assert found_brief[0].to_dict() == {**found_full[0].to_dict(), "events": []}

    # GLM uses the same Claude wire log reader under runner="glm-cli".
    glm_found = subagent_discovery_extra.claude_subagents(
        "sess-claude-1", homes=[claude_home], runner="glm-cli", include_events=False
    )
    assert len(glm_found) == 1
    assert glm_found[0].runner == "glm-cli"


def test_codex_multi_agent_v2_recovers_omitted_spawn_from_agents_states() -> None:
    st = _CodexState(turn_id="t-codex-v2")
    # In multi_agent_v2, spawn_agent stdout items are omitted; wait arrives with agents_states.
    events = translate_codex_line(
        {
            "type": "item.completed",
            "item": {
                "id": "wait-1",
                "type": "collab_tool_call",
                "tool": "wait",
                "status": "completed",
                "receiver_thread_ids": ["019d0000-0000-7000-8000-000000000001"],
                "agents_states": {
                    "019d0000-0000-7000-8000-000000000001": {
                        "status": "completed",
                        "nickname": "Curie",
                        "role": "research",
                        "message": "Found 2 edge cases in parser.",
                    }
                },
            },
        },
        st,
    )
    kinds = [e["kind"] for e in events]
    assert "subagent_started" in kinds
    assert "subagent_finished" in kinds
    started = next(e for e in events if e["kind"] == "subagent_started")
    finished = next(e for e in events if e["kind"] == "subagent_finished")
    assert started["payload"]["thread_id"] == "019d0000-0000-7000-8000-000000000001"
    assert started["payload"]["description"] == "Curie"
    assert finished["payload"]["agent_id"] == started["payload"]["agent_id"]
    assert finished["payload"]["status"] == "done"


def test_agy_batch_subagents_and_swarm_stream_acp_and_disk(tmp_path: Path) -> None:
    # 1. Stream-json: swarm title + sharded add + kill
    st = _AgyState(turn_id="t-swarm")
    translate_agy_line(
        {
            "event": "step_update",
            "step_update": {
                "step_index": 1,
                "state": "ACTIVE",
                "step_type": "tool",
                "tool_name": "swarm",
                "tool_info": {
                    "name": "swarm",
                    "parameters": {"action": "title", "title": "Auth Refactor"},
                },
            },
        },
        st,
    )
    spawned = translate_agy_line(
        {
            "event": "step_update",
            "step_update": {
                "step_index": 2,
                "state": "ACTIVE",
                "step_type": "tool",
                "tool_name": "swarm",
                "tool_info": {
                    "name": "swarm",
                    "parameters": {
                        "action": "add",
                        "name": "auditor",
                        "tasks": ["routes.py", "tokens.py", "session.py"],
                        "brief": "Audit security checks",
                        "workspace": "share",
                    },
                },
            },
        },
        st,
    )
    starts = [e for e in spawned if e["kind"] == "subagent_started"]
    assert [e["payload"]["description"] for e in starts] == ["auditor-1", "auditor-2", "auditor-3"]
    assert all(e["payload"]["group"] == "Auth Refactor" for e in starts)
    assert all(e["payload"]["isolation"] == "share" for e in starts)

    killed = translate_agy_line(
        {
            "event": "step_update",
            "step_update": {
                "step_index": 3,
                "state": "ACTIVE",
                "step_type": "tool",
                "tool_name": "swarm",
                "tool_info": {
                    "name": "swarm",
                    "parameters": {"action": "kill", "name": "auditor-2"},
                },
            },
        },
        st,
    )
    assert any(
        e["kind"] == "subagent_finished" and e["payload"]["status"] == "stopped" for e in killed
    )

    # 2. ACP: batch invoke_subagent + child <childConvId>:<callId> tool routing
    io = _FakeAcpIO()
    turn = AcpTurn(
        turn_id="t-acp-swarm", cwd=str(tmp_path), prompt_text="run swarm", runner="agy-cli"
    )

    async def _run_acp() -> None:
        await turn.on_message(
            {
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "update": {
                        "sessionUpdate": "tool_call",
                        "toolCallId": "batch-1",
                        "title": "invoke_subagent",
                        "rawInput": {
                            "Subagents": [
                                {
                                    "Role": "Frontend Reviewer",
                                    "TypeName": "research",
                                    "Prompt": "Check UI",
                                },
                                {
                                    "Role": "Backend Reviewer",
                                    "TypeName": "research",
                                    "Prompt": "Check API",
                                },
                            ]
                        },
                    }
                },
            },
            io,
        )
        await turn.on_message(
            {
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "update": {
                        "sessionUpdate": "tool_call_update",
                        "toolCallId": "batch-1",
                        "status": "completed",
                        "rawOutput": (
                            'Created the following subagent: {"conversationId": "conv-ui-1"}\n'
                            'Created the following subagent: {"conversationId": "conv-api-2"}'
                        ),
                    }
                },
            },
            io,
        )
        # Child tool call arrives prefixed with child conversationId
        await turn.on_message(
            {
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "update": {
                        "sessionUpdate": "tool_call",
                        "toolCallId": "conv-ui-1:call-read-1",
                        "title": "view_file",
                        "rawInput": {"AbsolutePath": "/src/App.tsx"},
                    }
                },
            },
            io,
        )

    asyncio.run(_run_acp())
    child_calls = [
        e for e in io.events if e["kind"] == "tool_call" and e["payload"].get("agent_id")
    ]
    assert len(child_calls) == 1
    assert child_calls[0]["payload"]["agent_id"] == "batch-1:1"
    assert child_calls[0]["payload"]["name"] == "view_file"

    # 3. Disk discovery: swarm.json roster in brain/<conv_id>/
    root = tmp_path / "antigravity-cli"
    brain = root / "brain" / "agy-swarm-parent"
    brain.mkdir(parents=True)
    (brain / "swarm.json").write_text(
        json.dumps(
            {
                "title": "Release Swarm",
                "members": [
                    {
                        "name": "worker-1",
                        "conversationId": "swarm-conv-1",
                        "model": "gemini-4-neon",
                        "brief": "Check tests",
                        "state": "waiting",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    discovered = subagent_discovery.agy_subagents(
        "agy-swarm-parent", roots=[root], include_events=False
    )
    assert len(discovered) == 1
    assert discovered[0].thread_id == "swarm-conv-1"
    assert discovered[0].group == "Release Swarm"
    assert discovered[0].status == "done"


def test_grok_multi_result_closes_parallel_subagents() -> None:
    st = _ClaudeState(turn_id="t-grok", grok=True, runner="grok-cli")
    for idx in (1, 2):
        translate_claude_line(
            {
                "type": "assistant",
                "message": {
                    "id": f"m-{idx}",
                    "content": [
                        {
                            "type": "tool_use",
                            "id": f"call-g-{idx}",
                            "name": "spawn_subagent",
                            "input": {"description": f"Worker {idx}", "prompt": f"Check {idx}"},
                        }
                    ],
                },
            },
            st,
        )
        translate_claude_line(
            {
                "type": "user",
                "message": {
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": f"call-g-{idx}",
                            "content": (
                                "Subagent started in background.\n"
                                f"subagent_id: call-abc-{idx}"
                            ),
                        }
                    ]
                },
            },
            st,
        )
    waited = translate_claude_line(
        {
            "type": "user",
            "message": {
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "wait-all-1",
                        "content": json.dumps(
                            {
                                "type": "TaskOutput",
                                "MultiResult": {
                                    "mode": "wait_all",
                                    "results": [
                                        {
                                            "task_id": "call-abc-1",
                                            "status": "completed",
                                            "duration_secs": 4.2,
                                            "output": "Worker 1 OK",
                                        },
                                        {
                                            "task_id": "call-abc-2",
                                            "status": "failed",
                                            "duration_secs": 2.5,
                                            "error": "Lint failed",
                                        },
                                    ],
                                },
                            }
                        ),
                    }
                ]
            },
        },
        st,
    )
    finished = [e for e in waited if e["kind"] == "subagent_finished"]
    assert [
        (e["payload"]["agent_id"], e["payload"]["status"], e["payload"]["duration_ms"])
        for e in finished
    ] == [
        ("call-g-1", "done", 4200),
        ("call-g-2", "failed", 2500),
    ]


def test_kimi_stream_and_per_agent_wire_discovery(tmp_path: Path) -> None:
    st = _KimiState(turn_id="t-kimi")
    translate_kimi_line(
        {
            "role": "assistant",
            "tool_calls": [
                {
                    "id": "k-call-1",
                    "function": {
                        "name": "Agent",
                        "arguments": json.dumps(
                            {"description": "Analyze SQL", "prompt": "Check queries"}
                        ),
                    },
                }
            ],
        },
        st,
    )
    res_evs = translate_kimi_line(
        {
            "role": "tool",
            "tool_call_id": "k-call-1",
            "content": "agent_id: sub-sql-7\nChecked 4 queries; all indexed.",
        },
        st,
    )
    started = [e for e in res_evs if e["kind"] == "subagent_started"]
    finished = [e for e in res_evs if e["kind"] == "subagent_finished"]
    assert len(started) == 1 and started[0]["payload"]["thread_id"] == "sub-sql-7"
    assert len(finished) == 1 and finished[0]["payload"]["status"] == "done"

    # Disk discovery: both flat v1.4 and wrapped v1.1 wire.jsonl, skipping main/
    kimi_home = tmp_path / ".kimi-code"
    agents_root = kimi_home / "sessions" / "proj-hash" / "kimi-sess-1" / "agents"
    (agents_root / "main").mkdir(parents=True)
    (agents_root / "main" / "wire.jsonl").write_text(
        '{"role": "assistant", "content": "main"}\n', encoding="utf-8"
    )

    flat_dir = agents_root / "sub-sql-7"
    flat_dir.mkdir()
    (flat_dir / "wire.jsonl").write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "type": "metadata",
                        "description": "Analyze SQL",
                        "agent_type": "coder",
                        "model": "kimi-k2.5",
                    }
                ),
                json.dumps(
                    {
                        "role": "user",
                        "content": "Check queries",
                        "timestamp": "2026-12-27T11:00:00Z",
                    }
                ),
                json.dumps(
                    {
                        "role": "assistant",
                        "content": "",
                        "timestamp": "2026-12-27T11:00:02Z",
                        "usage": {"input_tokens": 500, "output_tokens": 120},
                        "tool_calls": [
                            {
                                "id": "tc1",
                                "function": {"name": "Grep", "arguments": '{"pattern":"SELECT"}'},
                            }
                        ],
                    }
                ),
                json.dumps(
                    {
                        "role": "tool",
                        "tool_call_id": "tc1",
                        "content": "4 matches",
                        "timestamp": "2026-12-27T11:00:03Z",
                    }
                ),
                json.dumps(
                    {
                        "role": "assistant",
                        "content": "All 4 queries indexed.",
                        "timestamp": "2026-12-27T11:00:05Z",
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    wrapped_dir = agents_root / "sub-wrap-8"
    wrapped_dir.mkdir()
    (wrapped_dir / "wire.jsonl").write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "timestamp": 1766833200.0,
                        "message": {"type": "TurnBegin", "payload": {"user_input": "Verify cache"}},
                    }
                ),
                json.dumps(
                    {
                        "timestamp": 1766833201.0,
                        "message": {
                            "type": "StatusUpdate",
                            "payload": {
                                "model": "kimi-k2.5",
                                "token_usage": {"input_other": 800, "output": 90},
                            },
                        },
                    }
                ),
                json.dumps(
                    {
                        "timestamp": 1766833202.0,
                        "message": {
                            "type": "ContentPart",
                            "payload": {"type": "text", "text": "Cache TTL is 60s."},
                        },
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    full = subagent_discovery_extra.kimi_subagents(
        "kimi-sess-1", homes=[kimi_home], include_events=True
    )
    brief = subagent_discovery_extra.kimi_subagents(
        "kimi-sess-1", homes=[kimi_home], include_events=False
    )
    assert [a.thread_id for a in full] == ["sub-sql-7", "sub-wrap-8"]
    assert full[0].tokens == 620 and full[0].tool_uses == 1 and full[0].status == "done"
    assert full[1].prompt == "Verify cache" and full[1].tokens == 890 and full[1].status == "done"
    assert [a.to_dict() for a in brief] == [{**a.to_dict(), "events": []} for a in full]


def test_devin_acp_subagent_handshake_context_and_sidekick(tmp_path: Path) -> None:
    caps = initialize_request(1)["params"]["clientCapabilities"]
    assert caps["_meta"]["cognition.ai/subagentSupport"] is True

    io = _FakeAcpIO()
    turn = AcpTurn(turn_id="t-devin", cwd=str(tmp_path), prompt_text="audit", runner="devin-cli")

    async def _run() -> None:
        # 1. Devin run_subagent spawn call
        await turn.on_message(
            {
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "update": {
                        "sessionUpdate": "tool_call",
                        "toolCallId": "devin-spawn-1",
                        "title": "run_subagent",
                        "rawInput": {
                            "profile": "subagent_explore",
                            "description": "Map payment flows",
                            "prompt": "Find stripe webhooks",
                        },
                    }
                },
            },
            io,
        )
        # 2. Child stream events routed via _meta["cognition.ai/subagent_context"]
        await turn.on_message(
            {
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "update": {
                        "sessionUpdate": "tool_call",
                        "toolCallId": "child-tc-1",
                        "title": "grep",
                        "rawInput": {"pattern": "webhook"},
                        "_meta": {
                            "cognition.ai/subagent_context": {
                                "subagentId": "devin-sub-1",
                                "parentAgentId": "devin-spawn-1",
                                "profile": "subagent_explore",
                                "title": "Webhook finder",
                            }
                        },
                    }
                },
            },
            io,
        )
        await turn.on_message(
            {
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": "Found 2 webhook handlers."},
                        "_meta": {
                            "cognition.ai/subagent_context": {
                                "subagentId": "devin-sub-1",
                                "status": "completed",
                                "summary": "Found 2 webhook handlers.",
                            }
                        },
                    }
                },
            },
            io,
        )
        # 3. Fusion Sidekick sk:: call routed separately from coordinator
        await turn.on_message(
            {
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "update": {
                        "sessionUpdate": "tool_call",
                        "toolCallId": "sk::read-1",
                        "title": "read_file",
                        "rawInput": {"path": "README.md"},
                    }
                },
            },
            io,
        )

    asyncio.run(_run())
    started_types = [
        e["payload"]["agent_type"] for e in io.events if e["kind"] == "subagent_started"
    ]
    assert "subagent_explore" in started_types
    assert "sidekick" in started_types
    child_msg = [
        e
        for e in io.events
        if e["kind"] == "assistant_text" and e["payload"].get("agent_id") == "devin-sub-1"
    ]
    assert len(child_msg) == 1
    assert turn.emitted_text is False  # Child text never polluted coordinator timeline.
    finished = [
        e
        for e in io.events
        if e["kind"] == "subagent_finished" and e["payload"]["agent_id"] == "devin-sub-1"
    ]
    assert len(finished) == 1 and finished[0]["payload"]["status"] == "done"


def test_opencode_discovery_reports_consistent_tokens_and_tools(tmp_path: Path) -> None:
    db = tmp_path / "opencode.db"
    con = sqlite3.connect(db)
    con.executescript(
        """
        CREATE TABLE session (
            id TEXT, parent_id TEXT, title TEXT,
            time_created INTEGER, time_updated INTEGER, agent TEXT, model TEXT
        );
        CREATE TABLE message (id TEXT, session_id TEXT, time_created INTEGER, data TEXT);
        CREATE TABLE part (
            id TEXT, message_id TEXT, session_id TEXT, time_created INTEGER, data TEXT
        );
        """
    )
    base_ms = 1_766_833_200_000
    con.execute(
        "INSERT INTO session VALUES ('ses_p', NULL, 'Parent', ?, ?, '', '')",
        (base_ms, base_ms + 5000),
    )
    con.execute(
        "INSERT INTO session VALUES "
        "('ses_c', 'ses_p', 'Audit DB', ?, ?, 'explore', 'anthropic/claude-sonnet-5')",
        (base_ms + 2000, base_ms + 4500),
    )
    con.execute(
        "INSERT INTO message VALUES ('m1', 'ses_c', ?, ?)",
        (
            base_ms + 2100,
            json.dumps(
                {
                    "role": "assistant",
                    "finish": "stop",
                    "tokens": {"input": 900, "output": 250, "cache": {"read": 100}},
                }
            ),
        ),
    )
    con.execute(
        "INSERT INTO part VALUES ('p1', 'm1', 'ses_c', ?, ?)",
        (
            base_ms + 2200,
            json.dumps(
                {
                    "type": "tool",
                    "callID": "c1",
                    "tool": "grep",
                    "state": {"status": "completed", "output": "ok"},
                }
            ),
        ),
    )
    con.execute(
        "INSERT INTO part VALUES ('p2', 'm1', 'ses_c', ?, ?)",
        (base_ms + 2300, json.dumps({"type": "text", "text": "Schema clean."})),
    )
    con.commit()
    con.close()

    full = subagent_discovery.opencode_subagents("ses_p", db_path=db, include_events=True)
    brief = subagent_discovery.opencode_subagents("ses_p", db_path=db, include_events=False)
    assert len(full) == 1
    assert full[0].tokens == 1250
    assert full[0].tool_uses == 1
    assert full[0].duration_ms == 2500
    assert brief[0].to_dict() == {**full[0].to_dict(), "events": []}


def test_catalog_rows_expose_subagent_and_dual_cli_capabilities(
    monkeypatch: Any,
) -> None:
    from dodaios.ui.web import agent_chat_routes
    from dodaios.ui.web.agent_chat_routes import catalog as catalog_routes

    def _fake_resolve(provider: str, *, surface: str = "agent", **_kw: Any) -> str:
        if provider == "claude-api":
            return "api"
        return next(
            (r.runner for r in catalog_routes.rows_for(surface) if r.id == provider),
            "api",
        )

    monkeypatch.setattr(agent_chat_routes, "_cli_installed", lambda _runner: False)
    monkeypatch.setattr(agent_chat_routes, "resolve_runner", _fake_resolve)
    rows = catalog_routes._catalog_rows("agent", {})
    by_id = {row["id"]: row for row in rows}
    claude_row = by_id["claude-api"]
    assert claude_row["runner"] == "api"
    assert claude_row["cli_runner"] == "claude-cli"
    assert claude_row["cli_subagent_capability"]["mode"] == "stream_and_disk"
    assert "ultracode_workflows" in claude_row["cli_subagent_capability"]["workflows"]
    assert by_id["antigravity"]["subagent_capability"]["workflows"] == [
        "subagents",
        "batch_subagents",
        "swarm",
    ]
    assert by_id["deepseek-harness"]["subagent_capability"]["supported"] is False

