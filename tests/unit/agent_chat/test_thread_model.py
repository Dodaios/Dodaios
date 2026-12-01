"""A thread nobody picked a model for names the model its CLI runs on.

Dodaios opens coding threads without a model unless the person named one; the
CLI then runs on its own default and the composer read "Choose an agent".
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from dodaios.agent_chat import runner_cli, thread_model
from dodaios.agent_chat.runner_api import TurnHandle
from dodaios.agent_chat.service import AgentChatService
from dodaios.agent_chat.store import AgentChatStore
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

CONVERSATION = "01a22d2b-9b54-7ca1-b7ce-ff14c0265ea0"


def _rollout(home: Path, *models: str, day: str = "", padding: int = 0) -> Path:
    folder = home / "sessions" / Path(day or f"{datetime.now():%Y/%m/%d}")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"rollout-2026-11-30T16-56-02-{CONVERSATION}.jsonl"
    rows: list[dict] = [{"type": "session_meta", "payload": {"id": CONVERSATION}}]
    for model in models:
        rows.append({"type": "turn_context", "payload": {"model": model, "effort": "high"}})
        rows.append({"type": "response_item", "payload": {"text": "x" * padding}})
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return path


def _read_codex(home: Path, **kwargs) -> str:
    return thread_model.read_model(
        "codex-cli", CONVERSATION, env={"CODEX_HOME": str(home)}, **kwargs
    )


# ------------------------------------------------------------- the CLIs' records


def test_codex_names_the_model_of_its_newest_turn(tmp_path: Path):
    _rollout(tmp_path, "gpt-6.2-sol", "gpt-6.2-astra")
    assert _read_codex(tmp_path) == "gpt-6.2-astra"


def test_codex_reads_both_ends_of_a_long_rollout(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(thread_model, "_ROLLOUT_BYTES", 2000)
    _rollout(tmp_path, "gpt-6.2-sol", padding=9000)
    assert _read_codex(tmp_path) == "gpt-6.2-sol"


def test_codex_skips_a_line_still_being_written(tmp_path: Path):
    path = _rollout(tmp_path, "gpt-6.2-sol")
    with path.open("a", encoding="utf-8") as handle:
        handle.write('{"type": "turn_context", "payload": {"model": "gpt-')
    assert _read_codex(tmp_path) == "gpt-6.2-sol"


def test_an_old_rollout_is_found_only_by_a_sweep(tmp_path: Path):
    _rollout(tmp_path, "gpt-6.2-sol", day="2025/01/02")
    assert _read_codex(tmp_path, sweep=False) == ""
    assert _read_codex(tmp_path) == "gpt-6.2-sol"


def test_opencode_names_provider_and_model(tmp_path: Path, monkeypatch):
    data = tmp_path / "opencode"
    data.mkdir()
    con = sqlite3.connect(data / "opencode.db")
    con.execute("CREATE TABLE message (session_id TEXT, time_created INTEGER, data TEXT)")
    pair = {"providerID": "opencode", "modelID": "deepseek-v4.1-flash-free"}
    con.execute("INSERT INTO message VALUES ('ses_1', 1, ?)", (json.dumps({"model": pair}),))
    con.commit()
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    try:
        # The person's own message names it, before any answer does.
        read = thread_model.read_model("opencode-cli", "ses_1")
        assert read == "opencode/deepseek-v4.1-flash-free"
        answer = {"role": "assistant", "providerID": "anthropic", "modelID": "claude-opus-5-5"}
        con.execute("INSERT INTO message VALUES ('ses_1', 2, ?)", (json.dumps(answer),))
        con.commit()
        assert thread_model.read_model("opencode-cli", "ses_1") == "anthropic/claude-opus-5-5"
    finally:
        con.close()


def _string_field(number: int, text: str) -> bytes:
    raw = text.encode()
    return bytes([(number << 3) | 2, len(raw)]) + raw


def test_antigravity_names_the_newest_model_that_can_be_picked(tmp_path: Path, monkeypatch):
    folder = tmp_path / "antigravity-cli" / "conversations"
    folder.mkdir(parents=True)
    con = sqlite3.connect(folder / "conv.db")
    con.execute("CREATE TABLE gen_metadata (idx INTEGER, data BLOB)")
    for idx, model in enumerate(["gemini-4-hydrogen", "gemini-4-argon-trial"]):
        con.execute("INSERT INTO gen_metadata VALUES (?, ?)", (idx, _string_field(1, model)))
    con.commit()
    con.close()
    monkeypatch.setenv("GEMINI_HOME", str(tmp_path))
    monkeypatch.setattr(runner_cli, "_agy_catalog_cached", lambda: [{"id": "gemini-4-hydrogen"}])
    # Listing the models starts a process that can take minutes.
    monkeypatch.setattr(
        runner_cli, "read_agy_models", lambda *_a, **_k: pytest.fail("asked the CLI")
    )
    assert thread_model.read_model("agy-cli", "conv") == "gemini-4-hydrogen"


@pytest.mark.parametrize("conversation", ["", "../x", "a*", "a[b]", "a\\b"])
def test_an_id_that_is_no_file_name_reads_nothing(tmp_path: Path, conversation: str):
    _rollout(tmp_path, "gpt-6.2-sol")
    env = {"CODEX_HOME": str(tmp_path)}
    assert thread_model.read_model("codex-cli", conversation, env=env) == ""


def test_a_cli_without_a_readable_record_names_nothing():
    assert thread_model.read_model("cursor-cli", CONVERSATION) == ""


# ------------------------------------------------------------------- the store


def test_a_pick_made_meanwhile_is_kept():
    store = AgentChatStore(":memory:")
    try:
        sid = store.create_session(
            provider="openai-codex", model="", effort="", cwd="."
        ).session_id
        before = store.get_session(sid).updated_ms
        assert store.adopt_model(sid, "openai-codex", "gpt-6.2-sol")
        assert store.get_session(sid).updated_ms == before
        # The same model again is true (another window may not know it yet).
        assert store.adopt_model(sid, "openai-codex", "gpt-6.2-sol")
        assert not store.adopt_model(sid, "openai-codex", "gpt-6.2-astra")
        assert not store.adopt_model(sid, "claude-api", "gpt-6.2-sol")
        assert store.get_session(sid).model == "gpt-6.2-sol"
    finally:
        store.close()


# ------------------------------------------------------------- a running turn


async def _no_approval(*_args):
    pytest.fail("No approval should be requested")


async def _run_turn(
    service: AgentChatService,
    session,
    tmp_path: Path,
    runner: str,
    lines: list[dict],
    *,
    env: dict[str, str] | None = None,
    until: str = "",
) -> list[dict]:
    """One turn of a CLI that prints ``lines``.

    With ``until`` it prints the last one only once that event was told.
    """
    seen: list[dict] = []
    gate = tmp_path / "go"
    missed = tmp_path / "missed"

    async def emit(event):
        seen.append(event)
        if until and event["kind"] == until:
            gate.touch()

    source = "import os, time\n" + "\n".join(
        f"print({json.dumps(line)!r}, flush=True)" for line in lines[:-1]
    )
    if until:
        source += (
            "\nend = time.time() + 20\n"
            f"while not os.path.exists({str(gate)!r}) and time.time() < end: time.sleep(0.05)\n"
            f"if not os.path.exists({str(gate)!r}): open({str(missed)!r}, 'w').close()"
        )
    source += f"\nprint({json.dumps(lines[-1])!r}, flush=True)\n"
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-u",
        "-c",
        source,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    handle = TurnHandle(
        session,
        "turn",
        emit,
        _no_approval,
        asyncio.Event(),
        control_service=SimpleNamespace(store=service.store),
    )
    outcome = await runner_cli._drive_cli(
        handle,
        proc,
        runner_cli.CliPlan(
            argv=[],
            env=env or {},
            stdin_text=None,
            shape="claude" if runner == "claude-cli" else "codex",
            vendor_session=session.vendor_session,
        ),
        runner,
        cwd=tmp_path,
        started_at=time.time(),
        placement=None,
        tree=None,
        bridge=None,
        timeout_s=60.0,
    )
    assert outcome.status == "done", outcome
    # Told while the CLI still worked, not at the turn's end.
    assert not missed.exists()
    return seen


def _told(seen: list[dict]) -> list[dict]:
    return [event["payload"] for event in seen if event["kind"] == "session_updated"]


CLAUDE: list[dict] = [
    {"type": "system", "subtype": "init", "session_id": "c", "model": "claude-opus-5-5"},
    {"type": "result", "subtype": "success", "session_id": "c", "result": "Done."},
]
CODEX: list[dict] = [
    {"type": "thread.started", "thread_id": CONVERSATION},
    {"type": "item.completed", "item": {"id": "i", "type": "agent_message", "text": "Hi"}},
    {"type": "turn.completed", "usage": {}},
]


@pytest.fixture
def service():
    made = AgentChatService(AgentChatStore(":memory:"))
    yield made
    made.store.close()


def _thread(service: AgentChatService, tmp_path: Path, provider: str, model: str = ""):
    return service.store.create_session(
        provider=provider, model=model, effort="", cwd=str(tmp_path), surface="agent"
    )


async def test_claude_code_names_its_model_in_the_first_line(service, tmp_path: Path):
    session = _thread(service, tmp_path, "claude-api")
    seen = await _run_turn(
        service, session, tmp_path, "claude-cli", CLAUDE, until="session_updated"
    )
    assert service.store.get_session(session.session_id).model == "claude-opus-5-5"
    assert _told(seen) == [{"model": "claude-opus-5-5", "reported": True}]


async def test_codex_names_its_model_while_the_turn_still_runs(
    service, tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(thread_model, "_POLL_S", 0.02)
    _rollout(tmp_path, "gpt-6.2-sol")
    session = _thread(service, tmp_path, "openai-codex")
    seen = await _run_turn(
        service,
        session,
        tmp_path,
        "codex-cli",
        CODEX,
        env={"CODEX_HOME": str(tmp_path)},
        until="session_updated",
    )
    assert service.store.get_session(session.session_id).model == "gpt-6.2-sol"
    assert _told(seen) == [{"model": "gpt-6.2-sol", "reported": True}]


async def test_a_picked_model_is_never_replaced(service, tmp_path: Path):
    session = _thread(service, tmp_path, "claude-api", "claude-fable-5-2")
    seen = await _run_turn(service, session, tmp_path, "claude-cli", CLAUDE)
    assert service.store.get_session(session.session_id).model == "claude-fable-5-2"
    assert _told(seen) == []


async def test_a_resumed_conversation_is_read_after_its_turn(
    service, tmp_path: Path, monkeypatch
):
    """Until the turn wrote its own, the record still names the last turn's model."""
    monkeypatch.setattr(thread_model, "_POLL_S", 0.01)
    session = _thread(service, tmp_path, "openai-codex")
    session = service.store.update_session(session.session_id, vendor_session=CONVERSATION)
    sweeps: list[bool] = []

    def read(*_args, sweep, **_kwargs):
        sweeps.append(sweep)
        return "gpt-6.2-sol"

    monkeypatch.setattr(thread_model, "read_model", read)
    await _run_turn(service, session, tmp_path, "codex-cli", CODEX)
    assert sweeps == [True]  # only the last look, which may search every folder
    assert service.store.get_session(session.session_id).model == "gpt-6.2-sol"


# ------------------------------------------------------------ an older thread


async def test_an_opened_thread_from_before_names_its_model(
    service, tmp_path: Path, monkeypatch
):
    _rollout(tmp_path, "gpt-6.2-sol", day="2025/01/02")
    monkeypatch.setattr(
        "dodaios.agent_chat.subagent_transcripts.codex_homes", lambda _account: [tmp_path]
    )
    sid = _thread(service, tmp_path, "openai-codex").session_id
    queue = service.subscribe(sid)
    try:
        await thread_model.fill_in(service, sid)
        assert queue.empty()  # it has not run yet: there is nothing to read
        service.store.update_session(sid, vendor_session=CONVERSATION)
        await thread_model.fill_in(service, sid)
        assert queue.get_nowait()["payload"] == {"model": "gpt-6.2-sol", "reported": True}
        assert service.store.get_session(sid).model == "gpt-6.2-sol"
        assert service.store.list_events(sid) == []
        await thread_model.fill_in(service, sid)
        assert queue.empty()
    finally:
        service.unsubscribe(sid, queue)
