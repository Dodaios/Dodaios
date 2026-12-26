"""Token-usage and context-window parity tests across every coding-agent runner.

Verifies that live token reporting (``usage_delta``), persisted context readings
(``context_usage``), on-disk session readers, catalog capability declarations,
and ``GET /api/agent-chat/sessions/{id}/context`` work across all 10 coding CLIs,
user-defined CLIs, external ACP runtimes (Hermes, OpenClaw), and API seats.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat import catalog, context_window, context_window_readers, runner_api
from dodaios.agent_chat.runner_cli import (
    _AgyState,
    _ClaudeState,
    _CodexState,
    _CursorState,
    _KimiState,
    _OpenCodeState,
    translate_agy_line,
    translate_claude_line,
    translate_codex_line,
    translate_cursor_line,
    translate_kimi_line,
    translate_opencode_line,
)
from dodaios.agent_chat.runner_cli.plans import CLI_RUNNERS
from dodaios.agent_chat.store import AgentChatStore
from dodaios.agent_chat.usage_watch import TurnTelemetry, UsageWatch
from dodaios.agent_runtimes import gateway
from dodaios.agent_runtimes.acp import AcpTurn
from dodaios.core.protocols import BrainDelta, BrainRequest
from dodaios.costs.agy_protobuf import parse_agy_gen_metadata
from dodaios.costs.cli_usage_index import AGENT_AGY, _agy_collect_usage, refresh


def _pb_varint(n: int) -> bytes:
    out = bytearray()
    while True:
        byte = n & 0x7F
        n >>= 7
        if n:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _pb_var(field_no: int, n: int) -> bytes:
    return _pb_varint((field_no << 3) | 0) + _pb_varint(n)


def _pb_len(field_no: int, blob: bytes) -> bytes:
    return _pb_varint((field_no << 3) | 2) + _pb_varint(len(blob)) + blob


def _pb_str(field_no: int, text: str) -> bytes:
    return _pb_len(field_no, text.encode("utf-8"))


def _make_agy_gen_blob(
    *,
    tokens_in: int,
    tokens_out: int,
    cached: int,
    thinking: int = 0,
    ctx_used: int = 0,
    ctx_window: int = 0,
    model: str = "gemini-4-neon",
    response_id: str = "6mQaa-3uA4aZkdUP6auBoQo",
    duplicate_at_17: bool = True,
) -> bytes:
    usage = (
        _pb_var(2, tokens_in)
        + _pb_var(3, tokens_out)
        + (_pb_var(5, cached) if cached else b"")
        + _pb_str(7, response_id)
        + (_pb_var(10, thinking) if thinking else b"")
    )
    inner = _pb_len(4, usage)
    if ctx_used or ctx_window:
        ctx_msg = (_pb_var(1, ctx_used) if ctx_used else b"") + (
            _pb_var(4, ctx_window) if ctx_window else b""
        )
        inner += _pb_len(9, _pb_len(10, ctx_msg))
    if duplicate_at_17:
        inner += _pb_len(17, _pb_len(2, usage))
    if model:
        inner += _pb_str(19, model)
    return _pb_len(1, inner)


def _make_agy_db(home: Path, sid: str, blobs: list[bytes]) -> Path:
    db = home / ".gemini" / "antigravity-cli" / "conversations" / f"{sid}.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE gen_metadata (idx INTEGER PRIMARY KEY, data BLOB)")
    con.execute("CREATE TABLE trajectory_metadata_blob (id TEXT PRIMARY KEY, data BLOB)")
    for idx, blob in enumerate(blobs):
        con.execute("INSERT INTO gen_metadata (idx, data) VALUES (?, ?)", (idx, blob))
    con.execute(
        "INSERT INTO trajectory_metadata_blob (id, data) VALUES ('main', ?)",
        (b"file:///C:/work/proj",),
    )
    con.commit()
    con.close()
    return db


@pytest.fixture(autouse=True)
def _reset_window_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(context_window, "_WINDOWS", {})
    monkeypatch.setattr(context_window_readers, "_OPENCODE_MODELS_CACHE", {})


# ------------------------------------------------ 1. Capability table parity


def test_every_cli_and_runtime_runner_has_explicit_context_window_capability() -> None:
    expected = set(CLI_RUNNERS) | {"hermes-cli", "openclaw-cli", "api", "brain"}
    assert expected <= set(context_window.CONTEXT_WINDOW_CAPABILITIES)
    for runner in expected:
        spec = context_window.CONTEXT_WINDOW_CAPABILITIES[runner]
        cap = context_window.capability_for_runner(runner)
        assert set(cap) == {"supported", "breakdown", "source"}
        if not spec["supported"]:
            assert str(spec.get("reason") or "").strip(), f"{runner} missing limit reason"


def test_catalog_exposes_context_window_capability_for_all_coding_cli_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dodaios.ui.web.agent_chat_routes import catalog as catalog_route

    monkeypatch.setattr("dodaios.ui.web.agent_chat_routes._cli_installed", lambda _r: True)
    rows = catalog_route._catalog_rows("agent", {})
    by_id = {row["id"]: row for row in rows}
    for cli_row in catalog.cli_rows():
        assert cli_row.id in by_id
        cw = by_id[cli_row.id]["context_window"]
        assert cw == context_window.capability_for_runner(by_id[cli_row.id]["runner"])


# ----------------------------------------- 2. Antigravity protobuf + watcher


def test_agy_protobuf_parses_gemini_4_vertex_claude_and_avoids_bot_double_count(
    tmp_path: Path,
) -> None:
    # Gemini 4 Neon with duplicate 1.17.2 block + context window 512k
    neon = _make_agy_gen_blob(
        tokens_in=8935,
        tokens_out=1856,
        cached=241659,
        thinking=1485,
        ctx_used=261185,
        ctx_window=512000,
        model="gemini-4-neon",
        response_id="6mQaa-3uA4aZkdUP6auBoQo",
        duplicate_at_17=True,
    )
    usage, ctx, model = parse_agy_gen_metadata(neon)
    assert usage == {
        "input_tokens": 8935,
        "output_tokens": 1856,
        "cache_read_input_tokens": 241659,
        "thinking_tokens": 1485,
    }
    assert ctx == (261185, 512000)
    assert model == "gemini-4-neon"

    # Legacy bot-* blob with duplicate 1.17.2 must be counted ONCE, not twice.
    legacy = _make_agy_gen_blob(
        tokens_in=2677,
        tokens_out=2440,
        cached=224991,
        ctx_used=204140,
        ctx_window=256000,
        model="gemini-4-argon",
        response_id="bot-80af8dc3-1e7d-4624-b",
        duplicate_at_17=True,
    )
    found: list[tuple[int, int, int]] = []
    _agy_collect_usage(legacy, found)
    assert found == [(2677, 2440, 224991)]

    # End-to-end cli_usage_index refresh indexes Gemini 4 + Vertex Claude without dropping them.
    vertex = _make_agy_gen_blob(
        tokens_in=1760,
        tokens_out=26,
        cached=36416,
        ctx_used=33942,
        ctx_window=840000,
        model="claude-opus-5-5",
        response_id="req_vrtx_011Chbdtbf95b2y",
    )
    _make_agy_db(tmp_path, "sess-agy-4", [neon, vertex])
    data = tmp_path / "data"
    res = refresh(data_dir=data, home=tmp_path)
    assert res.turns_added == 2
    con = sqlite3.connect(data / "cli_usage_index.db")
    rows = con.execute(
        "SELECT agent, model, tokens_in, tokens_out, tokens_cached "
        "FROM cli_turns ORDER BY dedup_key"
    ).fetchall()
    con.close()
    assert rows == [
        (AGENT_AGY, "gemini-4-neon", 8935, 1856, 241659),
        (AGENT_AGY, "gemini-4-neon", 1760, 26, 36416),
    ]


async def test_agy_usage_watch_emits_turn_delta_and_context_usage_for_resumed_session(
    tmp_path: Path,
) -> None:
    prior = _make_agy_gen_blob(
        tokens_in=10_000,
        tokens_out=500,
        cached=0,
        ctx_used=12_000,
        ctx_window=512_000,
        model="gemini-4-neon",
    )
    db = _make_agy_db(tmp_path, "conv-1", [prior])
    env = {"GEMINI_HOME": str(tmp_path / ".gemini")}

    emitted: list[dict[str, Any]] = []

    async def emit(ev: dict[str, Any]) -> None:
        emitted.append(ev)

    handle = SimpleNamespace(
        turn_id="t-agy",
        session=SimpleNamespace(account_id="", model="gemini-4-neon"),
        emit=emit,
    )
    state = AcpTurn(turn_id="t-agy", cwd=str(tmp_path), prompt_text="hi", runner="agy-cli")
    state.vendor_session = "conv-1"
    watch = UsageWatch(handle, "agy-cli", env, state, resume="conv-1", local=True)
    await watch.prepare()

    # Append one new model call for THIS turn.
    new_blob = _make_agy_gen_blob(
        tokens_in=4_200,
        tokens_out=900,
        cached=11_000,
        thinking=300,
        ctx_used=16_100,
        ctx_window=512_000,
        model="gemini-4-neon",
    )
    con = sqlite3.connect(db)
    con.execute("INSERT INTO gen_metadata (idx, data) VALUES (1, ?)", (new_blob,))
    con.commit()
    con.close()

    await watch.finish("conv-1")

    deltas = [ev for ev in emitted if ev["kind"] == "usage_delta"]
    assert deltas
    assert deltas[-1]["payload"]["usage"]["input_tokens"] == 4_200
    assert deltas[-1]["payload"]["usage"]["output_tokens"] == 900
    assert deltas[-1]["payload"]["usage"]["cache_read_input_tokens"] == 11_000
    assert deltas[-1]["payload"]["context"] == {
        "used": 16_100,
        "window": 512_000,
        "model": "gemini-4-neon",
    }
    ctx_events = [ev for ev in emitted if ev["kind"] == "context_usage"]
    assert len(ctx_events) == 1
    assert ctx_events[0]["payload"]["used"] == 16_100
    assert ctx_events[0]["payload"]["window"] == 512_000
    # Final state.usage receives only THIS turn's delta (never prior turn's 10_000).
    assert state.usage["input_tokens"] == 4_200
    assert state.usage["output_tokens"] == 900

    # Recorded reader works on reopen too.
    recorded = context_window.read_recorded_for_runner("agy-cli", "conv-1", env=env)
    assert recorded == {"used": 16_100, "window": 512_000, "model": "gemini-4-neon"}


def test_agy_stream_json_emits_live_usage_delta_and_context_usage() -> None:
    st = _AgyState(turn_id="t-agy-stream", model="gemini-4-neon")
    ev1 = translate_agy_line(
        {
            "event": "step_update",
            "step_update": {
                "step_index": 1,
                "state": "DONE",
                "step_type": "agent_response",
                "text_delta": "Hello world",
                "usage": {
                    "input_tokens": 1200,
                    "output_tokens": 150,
                    "cache_read_tokens": 8000,
                    "context_window": 512000,
                },
            },
        },
        st,
    )
    deltas = [ev for ev in ev1 if ev["kind"] == "usage_delta"]
    assert deltas
    assert deltas[-1]["payload"]["usage"]["input_tokens"] == 1200
    assert deltas[-1]["payload"]["usage"]["cache_read_input_tokens"] == 8000
    assert deltas[-1]["payload"]["context"] == {
        "used": 9350,
        "window": 512000,
        "model": "gemini-4-neon",
    }
    ev2 = translate_agy_line(
        {
            "event": "result",
            "result": {
                "status": "SUCCESS",
                "response": "Hello world",
                "usage": {"input_tokens": 1200, "output_tokens": 150, "cache_read_tokens": 8000},
            },
        },
        st,
    )
    assert [ev for ev in ev2 if ev["kind"] == "context_usage"]


# --------------------------- 3. Codex, OpenCode, Grok, Kimi, Cursor streams


def test_codex_stream_and_rollout_reader_emit_usage_delta_and_context(tmp_path: Path) -> None:
    codex_home = tmp_path / ".codex"
    (codex_home / "sessions" / "2026" / "12" / "10").mkdir(parents=True)
    (codex_home / "models_cache.json").write_text(
        json.dumps(
            {
                "models": [
                    {
                        "slug": "gpt-6.2-sol",
                        "context_window": 500_000,
                        "effective_context_window_percent": 95,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    rollout = (
        codex_home
        / "sessions"
        / "2026"
        / "12"
        / "10"
        / "rollout-2026-12-10T10-00-00-th-codex-1.jsonl"
    )
    rollout.write_text(
        "\n".join(
            [
                json.dumps({"type": "turn_context", "payload": {"model": "gpt-6.2-sol"}}),
                json.dumps(
                    {
                        "type": "event_msg",
                        "payload": {
                            "type": "token_count",
                            "info": {
                                "model_context_window": 475_000,
                                "last_token_usage": {
                                    "input_tokens": 44_964,
                                    "cached_input_tokens": 42_624,
                                    "output_tokens": 168,
                                    "total_tokens": 45_132,
                                },
                                "total_token_usage": {
                                    "input_tokens": 44_964,
                                    "cached_input_tokens": 42_624,
                                    "output_tokens": 168,
                                },
                            },
                        },
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    env = {"CODEX_HOME": str(codex_home)}
    assert context_window_readers.codex_model_window("gpt-6.2-sol", env) == 475_000
    assert context_window.read_recorded_for_runner("codex-cli", "th-codex-1", env=env) == {
        "used": 45_132,
        "window": 475_000,
        "model": "gpt-6.2-sol",
    }

    st = _CodexState(turn_id="t-codex", model="gpt-6.2-sol")
    context_window.learn_window("gpt-6.2-sol", 475_000)
    stream_evs = translate_codex_line(
        {
            "type": "item.completed",
            "item": {"id": "m1", "type": "agent_message", "text": "x" * 200},
        },
        st,
    )
    assert any(ev["kind"] == "usage_delta" for ev in stream_evs)
    # Cumulative ``turn.completed.usage`` (39.6M across tool calls) must update
    # live turn totals without fabricating a bogus context_usage reading.
    end_evs = translate_codex_line(
        {
            "type": "turn.completed",
            "usage": {
                "input_tokens": 39_652_337,
                "cached_input_tokens": 39_306_624,
                "output_tokens": 35_373,
            },
        },
        st,
    )
    assert any(ev["kind"] == "usage_delta" for ev in end_evs)
    assert not [ev for ev in end_evs if ev["kind"] == "context_usage"]


def test_opencode_stream_and_db_reader_emit_uncached_cache_and_context(tmp_path: Path) -> None:
    cache_dir = tmp_path / "cache" / "opencode"
    cache_dir.mkdir(parents=True)
    (cache_dir / "models.json").write_text(
        json.dumps(
            {
                "opencode": {
                    "models": {"big-pickle": {"limit": {"context": 262_144, "output": 32_768}}}
                }
            }
        ),
        encoding="utf-8",
    )
    data_dir = tmp_path / "share" / "opencode"
    data_dir.mkdir(parents=True)
    con = sqlite3.connect(data_dir / "opencode.db")
    con.execute("CREATE TABLE message (id TEXT, session_id TEXT, time_created INT, data TEXT)")
    con.execute(
        "INSERT INTO message VALUES (?, ?, ?, ?)",
        (
            "m1",
            "ses-oc",
            1000,
            json.dumps(
                {
                    "role": "assistant",
                    "providerID": "opencode",
                    "modelID": "big-pickle",
                    "tokens": {
                        "total": 27378,
                        "input": 21347,
                        "output": 208,
                        "reasoning": 1727,
                        "cache": {"read": 4096, "write": 0},
                    },
                }
            ),
        ),
    )
    con.commit()
    con.close()
    env = {
        "XDG_CACHE_HOME": str(tmp_path / "cache"),
        "XDG_DATA_HOME": str(tmp_path / "share"),
    }
    assert context_window.read_recorded_for_runner("opencode-cli", "ses-oc", env=env) == {
        "used": 27378,
        "window": 262_144,
        "model": "opencode/big-pickle",
    }

    st = _OpenCodeState(turn_id="t-oc", model="opencode/big-pickle")
    context_window.learn_window("opencode/big-pickle", 262_144)
    evs = translate_opencode_line(
        {
            "type": "step_finish",
            "sessionID": "ses-oc",
            "part": {
                "id": "p1",
                "reason": "stop",
                "cost": 0.01,
                "tokens": {
                    "total": 27378,
                    "input": 21347,
                    "output": 208,
                    "reasoning": 1727,
                    "cache": {"read": 4096, "write": 120},
                },
            },
        },
        st,
    )
    # Cache read is separate (cache_read_input_tokens), NOT subtracted from input_tokens.
    assert st.usage["cache_read_input_tokens"] == 4096
    assert st.usage["cache_creation_input_tokens"] == 120
    assert "cached_input_tokens" not in st.usage
    deltas = [ev for ev in evs if ev["kind"] == "usage_delta"]
    assert deltas and deltas[0]["payload"]["context"] == {
        "used": 27378,
        "window": 262_144,
        "model": "opencode/big-pickle",
    }
    ctx_evs = [ev for ev in evs if ev["kind"] == "context_usage"]
    assert ctx_evs and ctx_evs[0]["payload"]["used"] == 27378


def test_grok_stream_resolves_context_window_from_models_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    grok_home = tmp_path / ".grok"
    grok_home.mkdir()
    (grok_home / "models_cache.json").write_text(
        json.dumps(
            {"models": {"grok-4.7": {"info": {"id": "grok-4.7", "context_window": 256_000}}}}
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("GROK_HOME", str(grok_home))

    st = _ClaudeState(turn_id="t-grok", grok=True, runner="grok-cli")
    translate_claude_line(
        {
            "type": "assistant",
            "message": {
                "id": "g1",
                "model": "grok-4.7",
                "usage": {"input_tokens": 12_000, "output_tokens": 300},
                "content": [],
            },
        },
        st,
    )
    res_evs = translate_claude_line(
        {
            "type": "result",
            "subtype": "success",
            "result": "done",
            "usage": {"input_tokens": 12_000, "output_tokens": 300},
        },
        st,
    )
    ctx_evs = [ev for ev in res_evs if ev["kind"] == "context_usage"]
    assert ctx_evs and ctx_evs[0]["payload"] == {
        "turn_id": "t-grok",
        "used": 12_300,
        "window": 256_000,
        "model": "grok-4.7",
    }


def test_kimi_and_cursor_emit_usage_delta_and_context_usage() -> None:
    # Kimi: inline StatusUpdate + assistant streamed output floor
    kst = _KimiState(turn_id="t-kimi")
    kevs = translate_kimi_line(
        {
            "message": {
                "type": "StatusUpdate",
                "payload": {
                    "context_usage": 0.25,
                    "token_usage": {
                        "input_other": 2000,
                        "input_cache_read": 63536,
                        "output": 400,
                    },
                },
            }
        },
        kst,
    )
    kdeltas = [ev for ev in kevs if ev["kind"] == "usage_delta"]
    assert kdeltas
    assert kdeltas[0]["payload"]["usage"]["input_tokens"] == 2000
    assert kdeltas[0]["payload"]["usage"]["cache_read_input_tokens"] == 63536
    assert kdeltas[0]["payload"]["context"]["used"] == 65936
    assert kdeltas[0]["payload"]["context"]["window"] == 262144

    # Cursor: assistant usage + result modelUsage
    cst = _CursorState(turn_id="t-cursor")
    cevs1 = translate_cursor_line(
        {
            "type": "assistant",
            "session_id": "cur-1",
            "message": {
                "model": "cursor-composer",
                "usage": {"input_tokens": 5000, "output_tokens": 250},
                "content": [{"type": "text", "text": "hello " * 30}],
            },
        },
        cst,
    )
    assert any(ev["kind"] == "usage_delta" for ev in cevs1)
    cevs2 = translate_cursor_line(
        {
            "type": "result",
            "subtype": "success",
            "session_id": "cur-1",
            "result": "ok",
            "usage": {"input_tokens": 5000, "output_tokens": 250},
            "modelUsage": {"cursor-composer": {"contextWindow": 200_000}},
        },
        cst,
    )
    cctx = [ev for ev in cevs2 if ev["kind"] == "context_usage"]
    assert cctx and cctx[0]["payload"]["window"] == 200_000


# ----------------------------- 4. ACP (Devin, Hermes, OpenClaw) + Plain + API


async def test_acp_usage_update_context_and_gateway_snapshot(tmp_path: Path) -> None:
    emitted: list[dict[str, Any]] = []

    class _FakeIO:
        async def write(self, _frame: dict[str, Any]) -> None:
            return None

        async def emit(self, event: dict[str, Any]) -> None:
            emitted.append(event)

        async def ask(self, *_args: Any) -> str:
            return "allow"

    io = _FakeIO()
    # 1. Devin-style ACP usage_update with standard used/size
    devin = AcpTurn(
        turn_id="t-devin",
        cwd=str(tmp_path),
        prompt_text="hi",
        runner="devin-cli",
        model="swe",
    )
    await devin.on_message(
        {
            "method": "session/update",
            "params": {
                "update": {
                    "sessionUpdate": "usage_update",
                    "used": 32_000,
                    "size": 200_000,
                    "inputTokens": 31_500,
                    "outputTokens": 500,
                }
            },
        },
        io,
    )
    await devin.on_message(
        {"id": 3, "result": {"stopReason": "end_turn"}},
        io,
    )
    deltas = [ev for ev in emitted if ev["kind"] == "usage_delta"]
    assert deltas and deltas[0]["payload"]["context"] == {
        "used": 32_000,
        "window": 200_000,
        "model": "swe",
    }
    ctx_evs = [ev for ev in emitted if ev["kind"] == "context_usage"]
    assert ctx_evs and ctx_evs[0]["payload"]["window"] == 200_000

    # 2. Hermes/OpenClaw ACP backed by runtime gateway usage snapshot
    emitted.clear()
    from concurrent.futures import Future

    sig: Future[str] = Future()
    gateway._record_usage(
        sig,
        {"input_tokens": 14_000, "output_tokens": 420},
        context_window=128_000,
        model="gpt-5",
    )
    hermes = AcpTurn(
        turn_id="t-hermes",
        cwd=str(tmp_path),
        prompt_text="hi",
        runner="hermes-cli",
        context_model="gpt-5",
        context_window=128_000,
        usage_snapshot=lambda: gateway.turn_usage(sig),
    )
    await hermes.on_message({"id": 3, "result": {"stopReason": "end_turn"}}, io)
    assert hermes.usage["input_tokens"] == 14_000
    assert hermes.usage["output_tokens"] == 420
    hctx = [ev for ev in emitted if ev["kind"] == "context_usage"]
    assert hctx and hctx[0]["payload"] == {
        "turn_id": "t-hermes",
        "used": 14_420,
        "window": 128_000,
        "model": "gpt-5",
    }


async def test_plain_text_runner_emits_live_usage_without_polluting_stored_usage(
    tmp_path: Path,
) -> None:
    emitted: list[dict[str, Any]] = []

    async def emit(ev: dict[str, Any]) -> None:
        emitted.append(ev)

    handle = SimpleNamespace(
        turn_id="t-dsh",
        session=SimpleNamespace(account_id="", model="", surface="agent"),
        control_service=None,
        emit=emit,
    )
    state = SimpleNamespace(usage={}, vendor_session=None)
    telemetry = TurnTelemetry(handle, "dsh-cli", {}, state, resume=None, local=True)
    await telemetry.note_plain("A" * 200)
    deltas = [ev for ev in emitted if ev["kind"] == "usage_delta"]
    assert deltas and deltas[0]["payload"]["usage"]["output_tokens"] == 50
    # Stored usage stays empty for cost accounting because dsh reported no real counts.
    assert state.usage == {}


async def test_api_runner_emits_usage_delta_context_and_persisted_context_usage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _UsageBrain:
        context_window = 200_000

        def __init__(self, model: str | None = None) -> None:
            self.model = model or "fake-model"

        async def complete(self, _req: BrainRequest):
            yield BrainDelta(
                content="Answer",
                usage={"input_tokens": 9_000, "output_tokens": 120},
                finish_reason="stop",
            )

    monkeypatch.setitem(
        runner_api.BRAIN_BY_PROVIDER,
        "fake_usage_provider",
        ("tests.unit.agent_chat.test_coding_agent_telemetry_parity", "_UsageBrain"),
    )
    # Expose _UsageBrain at module level for import_module lookup.
    globals()["_UsageBrain"] = _UsageBrain
    emitted: list[dict[str, Any]] = []

    async def emit(ev: dict[str, Any]) -> None:
        emitted.append(ev)

    async def deny(*_args: Any) -> str:
        return "deny"

    store = AgentChatStore(":memory:")
    try:
        session = store.create_session(
            provider="fake_usage_provider",
            model="fake-model",
            effort="",
            cwd=str(tmp_path),
            surface="agent",
        )
        handle = runner_api.TurnHandle(
            session=session,
            turn_id="t-api",
            emit=emit,
            request_approval=deny,
            cancel=asyncio.Event(),
        )
        await runner_api.run_api_turn(handle, "hello")
    finally:
        store.close()
        globals().pop("_UsageBrain", None)

    deltas = [ev for ev in emitted if ev["kind"] == "usage_delta"]
    assert deltas and deltas[0]["payload"]["context"] == {
        "used": 9_120,
        "window": 200_000,
        "model": "fake-model",
    }
    ctx_evs = [ev for ev in emitted if ev["kind"] == "context_usage"]
    assert ctx_evs and ctx_evs[0]["payload"] == {
        "turn_id": "t-api",
        "used": 9_120,
        "window": 200_000,
        "model": "fake-model",
    }


async def test_context_route_serves_all_supported_runners_without_hardcoding_claude(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dodaios.agent_chat.service import AgentChatService
    from dodaios.ui.web.agent_chat_routes import threads as threads_route

    blob = _make_agy_gen_blob(
        tokens_in=5_000,
        tokens_out=400,
        cached=40_000,
        ctx_used=45_400,
        ctx_window=512_000,
        model="gemini-4-neon",
    )
    _make_agy_db(tmp_path, "agy-route-sid", [blob])
    monkeypatch.setenv("GEMINI_HOME", str(tmp_path / ".gemini"))

    svc = AgentChatService(AgentChatStore(":memory:"), assistant_name=lambda: "Testo")
    try:
        agy_sess = svc.create_session(
            provider="antigravity",
            model="gemini-4-neon",
            effort="high",
            cwd=str(tmp_path),
            surface="agent",
        )
        svc.store.update_session(agy_sess.session_id, vendor_session="agy-route-sid")

        dsh_sess = svc.create_session(
            provider="deepseek-harness",
            model="",
            effort="",
            cwd=str(tmp_path),
            surface="agent",
        )

        async def fake_async_service(_req: Any) -> Any:
            return svc

        monkeypatch.setattr("dodaios.ui.web.agent_chat_routes._async_service", fake_async_service)
        req = SimpleNamespace()

        agy_ans = await threads_route.get_context_window(agy_sess.session_id, req, detail=False)
        assert agy_ans == {
            "supported": True,
            "breakdown_supported": False,
            "reading": {"used": 45_400, "window": 512_000, "model": "gemini-4-neon"},
            "breakdown": None,
        }

        dsh_ans = await threads_route.get_context_window(dsh_sess.session_id, req, detail=False)
        assert dsh_ans == {
            "supported": False,
            "breakdown_supported": False,
            "reading": None,
            "breakdown": None,
        }
    finally:
        svc.store.close()


# --------- 5. Cumulative vs single-step accuracy regressions across runners


async def test_agy_acp_cumulative_prompt_usage_never_clobbers_gen_metadata_context(
    tmp_path: Path,
) -> None:
    """Reproduce the real 2.3M / 1.05M bug: UsageWatch owns single-step context."""
    step_blob = _make_agy_gen_blob(
        tokens_in=9_679,
        tokens_out=1_013,
        cached=318_742,
        ctx_used=332_152,
        ctx_window=512_000,
        model="gemini-4-neon",
    )
    _make_agy_db(tmp_path, "conv-real-agy", [step_blob])
    env = {"USERPROFILE": str(tmp_path)}
    emitted: list[dict[str, Any]] = []

    class _FakeIO:
        async def write(self, _frame: dict[str, Any]) -> None:
            return None

        async def emit(self, event: dict[str, Any]) -> None:
            emitted.append(event)

        async def ask(self, *_args: Any) -> str:
            return "allow"

    acp = AcpTurn(
        turn_id="t-agy-acp",
        cwd=str(tmp_path),
        prompt_text="hi",
        runner="agy-cli",
        model="gemini-4-neon",
        resume="conv-real-agy",
    )
    acp.vendor_session = "conv-real-agy"
    session = SimpleNamespace(account_id="", model="gemini-4-neon")
    handle = SimpleNamespace(session=session, turn_id="t-agy-acp", emit=_FakeIO().emit)
    watch = UsageWatch(handle, "agy-cli", env, acp, resume=None, local=True)
    await watch.prepare()
    await watch._poll_once(sweep=False)

    io = _FakeIO()
    # ACP sends raw 1.05M window + cumulative used, then cumulative prompt result.
    await acp.on_message(
        {
            "method": "session/update",
            "params": {
                "update": {
                    "sessionUpdate": "usage_update",
                    "used": 2_302_535,
                    "size": 1_048_576,
                }
            },
        },
        io,
    )
    await acp.on_message(
        {
            "id": 3,
            "result": {
                "stopReason": "end_turn",
                "usage": {
                    "inputTokens": 30_764,
                    "outputTokens": 8_847,
                    "cachedReadTokens": 2_262_924,
                    "cachedWriteTokens": 0,
                    "thoughtTokens": 3_656,
                },
            },
        },
        io,
    )
    await watch.finish("conv-real-agy")

    # Separate cache_read_input_tokens keeps uncached input_tokens intact.
    assert acp.usage["input_tokens"] == 30_764
    assert acp.usage["cache_read_input_tokens"] == 2_262_924
    assert "cached_input_tokens" not in acp.usage

    # Persisted context_usage reflects gen_metadata (332k / 512k), never 2.3M / 1.05M.
    ctx_evs = [ev for ev in emitted if ev["kind"] == "context_usage"]
    assert len(ctx_evs) == 1
    assert ctx_evs[0]["payload"] == {
        "turn_id": "t-agy-acp",
        "used": 332_152,
        "window": 512_000,
        "model": "gemini-4-neon",
    }


async def test_acp_without_watcher_keeps_usage_update_context_over_prompt_result(
    tmp_path: Path,
) -> None:
    emitted: list[dict[str, Any]] = []

    class _FakeIO:
        async def write(self, _frame: dict[str, Any]) -> None:
            return None

        async def emit(self, event: dict[str, Any]) -> None:
            emitted.append(event)

        async def ask(self, *_args: Any) -> str:
            return "allow"

    acp = AcpTurn(
        turn_id="t-devin-multi",
        cwd=str(tmp_path),
        prompt_text="hi",
        runner="devin-cli",
        model="swe",
    )
    io = _FakeIO()
    await acp.on_message(
        {
            "method": "session/update",
            "params": {
                "update": {
                    "sessionUpdate": "usage_update",
                    "used": 42_000,
                    "size": 200_000,
                }
            },
        },
        io,
    )
    await acp.on_message(
        {
            "id": 3,
            "result": {
                "stopReason": "end_turn",
                "usage": {
                    "inputTokens": 50_000,
                    "outputTokens": 4_000,
                    "cachedReadTokens": 1_800_000,
                },
            },
        },
        io,
    )
    ctx_evs = [ev for ev in emitted if ev["kind"] == "context_usage"]
    assert len(ctx_evs) == 1
    assert ctx_evs[0]["payload"]["used"] == 42_000
    assert ctx_evs[0]["payload"]["window"] == 200_000


def test_grok_build_suffix_and_cursor_multistep_and_gemini_api_context(tmp_path: Path) -> None:
    # 1. Grok Build strips -build suffix against models_cache.json
    grok_home = tmp_path / ".grok"
    grok_home.mkdir()
    (grok_home / "models_cache.json").write_text(
        json.dumps(
            {"models": {"grok-4.7": {"info": {"id": "grok-4.7", "context_window": 256_000}}}}
        ),
        encoding="utf-8",
    )
    assert context_window_readers.grok_model_window(
        "grok-4.7-build", {"GROK_HOME": str(grok_home)}
    ) == 256_000

    # 2. Cursor multi-step turn ignores cumulative result.usage for context_used
    cst = _CursorState(turn_id="t-cur-multi", model="cursor-composer")
    for idx in (1, 2):
        translate_cursor_line(
            {
                "type": "assistant",
                "session_id": f"cur-m-{idx}",
                "message": {"content": [{"type": "text", "text": f"step {idx}"}]},
            },
            cst,
        )
    res_evs = translate_cursor_line(
        {
            "type": "result",
            "subtype": "success",
            "session_id": "cur-m-2",
            "result": "done",
            "usage": {"input_tokens": 1_500_000, "output_tokens": 5_000},
            "modelUsage": {"cursor-composer": {"contextWindow": 200_000}},
        },
        cst,
    )
    assert not [ev for ev in res_evs if ev["kind"] == "context_usage"]

    # 3. Gemini API round merges chunks and uses total_tokens without double-counting cache
    from dodaios.agent_chat.runner_api import _merge_api_delta_usage

    total: dict[str, int] = {}
    rnd: dict[str, int] = {}
    ctx1, _ = _merge_api_delta_usage(
        "t-gem",
        total,
        rnd,
        {"input_tokens": 76_544, "cache_read_tokens": 36_735},
        0,
        brain_window=1_000_000,
        active_model="gemini-3.5-pro",
    )
    ctx2, _ = _merge_api_delta_usage(
        "t-gem",
        total,
        rnd,
        {"output_tokens": 3_367, "total_tokens": 79_911},
        ctx1,
        brain_window=1_000_000,
        active_model="gemini-3.5-pro",
    )
    assert ctx2 == 79_911

    # 4. Codex Cloud WS ignores cumulative total when per-step last is absent
    from dodaios.agent_chat.runner_cli.codex_cloud_ws import _CodexCloudWsClient

    emitted_ws: list[dict[str, Any]] = []

    async def _ws_emit(ev: dict[str, Any]) -> None:
        emitted_ws.append(ev)

    ws = _CodexCloudWsClient(
        ws=SimpleNamespace(),
        handle=SimpleNamespace(
            turn_id="t-cloud",
            emit=_ws_emit,
            session=SimpleNamespace(model="gpt-6.2-sol"),
        ),
        new_thread=True,
    )
    asyncio.run(
        ws._handle_token_usage_updated(
            {
                "tokenUsage": {
                    "last": {
                        "input_tokens": 78_000,
                        "cached_input_tokens": 70_000,
                        "output_tokens": 400,
                    },
                    "total": {
                        "input_tokens": 5_000_000,
                        "cached_input_tokens": 4_900_000,
                        "output_tokens": 8_000,
                    },
                    "modelContextWindow": 500_000,
                }
            }
        )
    )
    asyncio.run(
        ws._handle_token_usage_updated(
            {
                "usage": {
                    "input_tokens": 12_000_000,
                    "cached_input_tokens": 11_800_000,
                    "output_tokens": 15_000,
                }
            }
        )
    )
    assert ws._usage_tracker.context_used == 78_400
    assert ws._usage_tracker.context_window == 500_000
