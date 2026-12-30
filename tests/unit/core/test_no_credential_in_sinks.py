"""No credential ends up readable in a log, a crash report or an event file.

A table: every service whose key the app can hold against every sink the app
writes about itself, plus the texts that have to stay as they are. All keys are
made up at run time by a seeded generator; none is written down here.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import random
import re
import string
import subprocess
import sys
import threading
import zlib
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

from dodaios.core import redact
from dodaios.core.control_key import turn_key
from dodaios.core.redact import hold_secret, redact_data, redact_secrets

_R = random.Random(20261226)  # noqa: S311 - made-up test data
_HEX = "0123456789abcdef"
_ALNUM = string.ascii_letters + string.digits
_URLSAFE = _ALNUM + "_-"


def _r(alphabet: str, count: int) -> str:
    return "".join(_R.choice(alphabet) for _ in range(count))


def _pem() -> str:
    first = "MIIEvAIBADANBgkqhkiG9w0BAQEFAASC" + _r(_ALNUM + "+/", 32)
    lines = "\n".join([first, *(_r(_ALNUM + "+/", 64) for _ in range(3)), _r(_ALNUM, 38) + "=="])
    begin = "-----BEGIN " + "PRIVATE KEY-----"  # the privacy gate reads the source
    return f"{begin}\n{lines}\n-----END PRIVATE KEY-----"


#: service -> (made-up secret, how it stands in an error text)
SERVICES: dict[str, tuple[str, str]] = {
    "anthropic": ("sk-ant-" + "api03-" + _r(_URLSAFE, 93) + "AA", "{}"),
    "anthropic_login": ("sk-ant-" + "oat01-" + _r(_URLSAFE, 95), "{}"),
    "openai": ("sk-" + "proj-" + _r(_URLSAFE, 74) + "T3Blbk" + "FJ" + _r(_URLSAFE, 74), "{}"),
    "openrouter": ("sk-" + "or-v1-" + _r(_HEX, 64), "{}"),
    "gemini": ("AIza" + "SyC" + _r(_URLSAFE, 32), "{}"),
    "gemini_new": ("AQ." + "Ab8RN6" + _r(_URLSAFE, 44), "{}"),
    "google_login": ("ya29." + "a0" + _r(_URLSAFE, 180), "{}"),
    "google_refresh": ("1/" + "/0" + _r(_URLSAFE, 99), "{}"),
    "google_client": ("GOC" + "SPX-" + _r(_URLSAFE, 28), "{}"),
    "groq": ("gsk" + "_" + _r(_ALNUM, 52), "{}"),
    "xai": ("xai" + "-" + _r(_ALNUM, 80), "{}"),
    "nvidia": ("nvapi" + "-" + _r(_URLSAFE, 64), "{}"),
    "cerebras": ("csk" + "-" + _r(string.ascii_lowercase + string.digits, 48), "{}"),
    "zai": (_r(_HEX, 32) + "." + _r(_ALNUM, 16), "{}"),
    "huggingface": ("hf" + "_" + _r(string.ascii_letters, 34), "{}"),
    "elevenlabs": ("sk" + "_" + _r(_HEX, 48), "{}"),
    "cartesia": ("sk" + "_car_" + _r(_ALNUM, 20), "{}"),
    "github": ("ghp" + "_" + _r(_ALNUM, 36), "{}"),
    "github_fine": ("github" + "_pat_" + _r(_ALNUM, 22) + "_" + _r(_ALNUM, 59), "{}"),
    "github_app": (
        "ghs" + "_1234567_eyJ" + _r(_ALNUM, 40) + ".eyJ" + _r(_ALNUM, 200) + "." + _r(_ALNUM, 86),
        "{}",
    ),
    "gitlab": ("glpat" + "-" + _r(_ALNUM, 20), "{}"),
    "aws": ("AKIA" + _r(string.ascii_uppercase + "234567", 16), "{}"),
    "digitalocean": ("dop" + "_v1_" + _r(_HEX, 64), "{}"),
    "vercel": ("vcp" + "_" + _r(_ALNUM, 56), "{}"),
    "supabase": ("sbp" + "_" + _r(_HEX, 40), "{}"),
    "stripe": ("rk" + "_live_" + _r(_ALNUM, 24), "{}"),
    "npm": ("npm" + "_" + _r(_ALNUM, 36), "{}"),
    "slack": ("xox" + "b-" + _r(string.digits, 12) + "-" + _r(_ALNUM, 24), "{}"),
    "slack_hook": (
        "T" + _r(string.ascii_uppercase, 10) + "/B" + _r(string.digits, 10) + "/" + _r(_ALNUM, 24),
        "https://hooks.slack.com/services/{}",
    ),
    "discord": ("MTIx" + _r(_ALNUM, 22) + "." + _r(_ALNUM, 6) + "." + _r(_ALNUM, 38), "{}"),
    "telegram": (
        "7" + _r(string.digits, 9) + ":AA" + _r(_URLSAFE, 32) + "z",
        "https://api.telegram.org/bot{}/getMe",
    ),
    "notion": ("ntn" + "_" + _r(string.digits, 11) + _r(_ALNUM, 35), "{}"),
    "linear": ("lin" + "_api_" + _r(_ALNUM, 40), "{}"),
    "jwt": ("eyJ" + _r(_ALNUM, 33) + ".eyJ" + _r(_URLSAFE, 200) + "." + _r(_ALNUM, 43), "{}"),
    "turn_key": (turn_key("made up", _r(_HEX, 32), _r(_HEX, 32)), "{}"),
    "database_url": (_r(_ALNUM, 20), "postgresql://app:{}@db.example.com:5432/x"),
    "private_key": (_pem(), "{}"),
    # No shape of its own: found because the app read it from the credential store.
    "deepgram_held": (_r(_HEX, 40), "{}"),
    "password_held": ("Tr0ub4dor" + "&3 " + _r(_ALNUM, 6), "{}"),
    # Found by the name in front of it, in logs and error texts.
    "labelled": (_r(_ALNUM, 40), "MISTRAL_API_KEY={}"),
    "bearer": (_r(_URLSAFE, 42) + "z", "Authorization: Bearer {}"),
    "query": (_r(_ALNUM, 40), "https://api.example.com/v1?access_token={}&page=2"),
}
_HELD_SERVICES = ("deepgram_held", "password_held")
#: Recognised by a label, which text that has to stay usable is not searched for.
_LABEL_ONLY = {"labelled", "bearer", "query"}
_TEXTS = [form.format(secret) for secret, form in SERVICES.values()]


def _readable(secret: str, haystack: str) -> bool:
    """Whether a stretch of the secret long enough to matter is in ``haystack``."""
    body = secret.split("\n")[1] if "\n" in secret else secret
    step = max(1, (len(body) - 12) // 6)
    pieces = [body[i : i + 12] for i in range(8 if len(body) > 24 else 0, len(body) - 11, step)]
    return any(piece in haystack for piece in pieces)


def _on_disk(folder: Path) -> str:
    """Every byte under ``folder``, compressed files unpacked."""
    out = []
    for path in folder.rglob("*"):
        if not path.is_file():
            continue
        raw = path.read_bytes()
        out.append(raw)
        for start in (m.start() for m in re.finditer(rb"\x78[\x01\x5e\x9c\xda]", raw)):
            try:
                out.append(zlib.decompressobj().decompress(raw[start:]))
            except zlib.error:  # two bytes that only looked like a header
                continue
    return b"\n".join(out).decode("utf-8", "replace")


# ------------------------------------------------------------------------ the sinks


def _fresh_desktop_log(tmp_path: Path, monkeypatch) -> Callable[[], None]:  # noqa: ANN001
    from loguru import logger

    from dodaios.desktop_shell import desktop_log

    logger.remove()
    monkeypatch.setattr(desktop_log, "_DESKTOP_LOG_SINK_INSTALLED", False)
    writers: list = []

    class Writer(desktop_log._AsyncLogWriter):
        def __init__(self, path: Path, **kwargs) -> None:  # noqa: ANN003
            super().__init__(path, **kwargs)
            writers.append(self)

    monkeypatch.setattr(desktop_log, "_AsyncLogWriter", Writer)
    monkeypatch.setattr(logging.getLogger(), "handlers", [])
    desktop_log.install_desktop_log_sink(tmp_path / "jarvis_desktop.log")

    def stop() -> None:
        writers[0].stop()
        logger.remove()

    return stop


def _raised(text: str) -> RuntimeError:
    try:
        try:
            raise ConnectionError(text)
        except ConnectionError as cause:
            raise RuntimeError("the call failed") from cause
    except RuntimeError as exc:
        return exc


def desktop_log_loguru(tmp_path, texts, monkeypatch):
    from loguru import logger

    stop = _fresh_desktop_log(tmp_path, monkeypatch)
    for text in texts:
        logger.warning("provider said {}", text)
    stop()


def desktop_log_loguru_exception(tmp_path, texts, monkeypatch):
    from loguru import logger

    stop = _fresh_desktop_log(tmp_path, monkeypatch)
    for text in texts:
        logger.opt(exception=_raised(text)).error("call failed")
    stop()


def desktop_log_stdlib(tmp_path, texts, monkeypatch):
    stop = _fresh_desktop_log(tmp_path, monkeypatch)
    for text in texts:
        logging.getLogger("jarvis.test").warning("provider said %s", text)
        logging.getLogger("jarvis.test").error("call failed", exc_info=_raised(text))
    stop()


def crash_hooks(tmp_path, texts, monkeypatch):
    from dodaios.ui.desktop_app import _build_crash_hooks

    stop = _fresh_desktop_log(tmp_path, monkeypatch)
    on_thread, on_main = _build_crash_hooks(lambda _args: None, lambda *_args: None)
    for text in texts:
        exc = _raised(text)
        on_main(type(exc), exc, exc.__traceback__)
        on_thread(threading.ExceptHookArgs((type(exc), exc, exc.__traceback__, None)))
    stop()


def helper_process_logs(tmp_path, texts, monkeypatch):
    from loguru import logger

    from dodaios.agent_chat import turn_host
    from dodaios.terminal import pty_host

    for module in (turn_host, pty_host):
        module._configure_logging(tmp_path / f"{module.__name__}.log")
        for text in texts:
            logger.opt(exception=_raised(text)).warning("start failed: {}", text)
        logger.remove()


def server_stderr(tmp_path, texts, monkeypatch):
    """What a headless server hands to the journal: loguru's and stdlib's own handlers."""
    from loguru import logger

    stream = io.StringIO()
    sink = logger.add(stream, level="INFO")
    handler = logging.StreamHandler(stream)
    log = logging.getLogger("jarvis.test.stderr")
    log.addHandler(handler)
    for text in texts:
        logger.opt(exception=_raised(text)).error("failed: {}", text)
        log.error("failed: %s", text, exc_info=_raised(text))
    log.removeHandler(handler)
    logger.remove(sink)
    (tmp_path / "journal").write_text(stream.getvalue(), encoding="utf-8")


def flight_recorder(tmp_path, texts, monkeypatch):
    from dodaios.core import events
    from dodaios.telemetry.recorder import FlightRecorder

    recorder = FlightRecorder(tmp_path / "fr", flush_interval_s=0.0)

    async def run() -> None:
        for text in texts:
            await recorder._on_event(events.ErrorOccurred(error_type="X", message=text))
            await recorder._on_event(events.ActionProposed(tool_name="t", args={"a": [text]}))
            await recorder._on_event(events.ActionExecuted(tool_name="t", error=text))
        await recorder.close()

    asyncio.run(run())


def latency_log(tmp_path, texts, monkeypatch):
    from dodaios.core.events import LatencyTurnComplete
    from dodaios.telemetry.latency_log import LatencyLogWriter

    writer = LatencyLogWriter(tmp_path / "latency.jsonl")
    asyncio.run(writer._on_event(LatencyTurnComplete(errors=tuple(texts))))
    writer.close()


def audit_log(tmp_path, texts, monkeypatch):
    from dodaios.trust.audit import AuditLog

    log = AuditLog(tmp_path / "audit.db")
    for text in texts:
        log.record(
            {
                "tool": "t",
                "error": text,
                "args_preview": text,
                "receipt": {
                    "state": "failed", "note": text, "summary": text,
                    "evidence": {"command": text, "error": text, "exit_code": 1},
                },
                "prediction": {"expect": text},
            }
        )


def voice_events(tmp_path, texts, monkeypatch):
    from dodaios.sessions.store import SessionStore

    store = SessionStore(tmp_path / "sessions.db")
    store.open()
    store._c.execute("PRAGMA foreign_keys=OFF")
    for text in texts:
        store.append_event(
            session_id="s", turn_id=None, ts_ms=1, kind="ActionExecuted", payload={"error": text}
        )
    store.close()


def self_mod_log(tmp_path, texts, monkeypatch):
    from dodaios.core.self_mod.audit import SelfModAudit
    from dodaios.core.self_mod.schema import AuditEvent

    audit = SelfModAudit(tmp_path / "self_mod.log")
    for text in texts:
        audit.record(
            AuditEvent.model_construct(
                ts=None, source="user", requested_by="user", path="mcp.servers.x.env", ok=False,
                old_value=None, new_value={"X": text}, error=text,
            )
        )


def cli_usage(tmp_path, texts, monkeypatch):
    from dodaios.clis.usage_log import UsageLog

    usage = UsageLog(db_path=tmp_path / "cli_usage.db")
    for text in texts:
        row = usage.record_start(
            cli_name="gh", full_command=f"gh api {text}", caller="brain", started_at_ms=1
        )
        usage.record_finish(row, exit_code=1, stdout="", stderr=text, finished_at_ms=2)


def _chat_events(text: str) -> list[tuple[str, dict]]:
    """Every stored event kind that tells what a tool, a command or a provider said."""
    call = {"input": {"command": f"echo {text}"}}
    return [
        ("tool_call", call),
        ("tool_result", {"output": text}),
        ("tool_result", {"output": text + "\n" + "words and words\n" * 9000}),  # a blob file
        ("tool_summary", {"summary": f"ran echo {text}", "call_ids": ["c"]}),
        ("approval_required", {**call, "approval_id": "a", "summary": f"echo {text}"}),
        ("approval_resolved", {"edited": {"command": {"before": text, "after": text}}}),
        ("background_tasks", {"tasks": [{"id": "1", "text": f"echo {text}", "kind": "shell"}]}),
        ("background_wait", {"tasks": [f"echo {text}"]}),
        ("subagent_started", {"agent_id": "g", "prompt": f"run echo {text}"}),
        ("subagent_finished", {"agent_id": "g", "status": "failed", "summary": text}),
        ("compaction", {"call_id": "q", "phase": "failed", "error": text}),
        ("notice", {"kind": "seat_trouble", "error": text}),
        ("turn_finished", {"turn_id": "t", "error": text}),
        ("error", {"message": text}),
    ]


def agent_chat_tools(tmp_path, texts, monkeypatch):
    from dodaios.agent_chat.store import AgentChatStore

    store = AgentChatStore(tmp_path / "agent_chat.db")
    chat = store.create_session(provider="p", model="m", effort="e", cwd=str(tmp_path)).session_id
    for text in texts:
        for kind, payload in _chat_events(text):
            store.append_event(chat, {"kind": kind, "ts_ms": 1, "payload": payload})
    store.close()


def background_jobs(tmp_path, texts, monkeypatch):
    from dodaios.orchestrator.jobs import KINDS, JobLedger
    from dodaios.orchestrator.traces import TraceStore
    from dodaios.orchestrator.watchdog.checks import Finding
    from dodaios.orchestrator.watchdog.store import WatchdogStore

    ledger, traces = JobLedger(tmp_path / "jobs.db"), TraceStore(tmp_path / "traces.db")
    watchdog = WatchdogStore(tmp_path / "watchdog.db")
    for number, text in enumerate(texts):
        ledger.create(sorted(KINDS)[0], job_id=str(number))
        ledger.update(str(number), state="failed", error=text, summary=text)
        traces.open_span(str(number))
        traces.close_span(str(number), status="failed", error=text)
        watchdog.log("x", detail=text)
        watchdog.upsert(
            Finding(key=str(number), kind="k", title="t", evidence={"why": RuntimeError(text)})
        )
    for store in (ledger, traces, watchdog):
        store.close()


def task_and_workflow_runs(tmp_path, texts, monkeypatch):
    from dodaios.workflows.store import WorkflowStore

    async def run() -> None:
        store = WorkflowStore(tmp_path / "workflows.db")
        await store.init()
        await store._require_conn().execute("PRAGMA foreign_keys=OFF")
        for text in texts:
            run_id = await store.create_run("w", trigger="manual")
            await store.start_step(run_id, 1, "shell", "l")
            await store.finish_step(run_id, 1, success=False, output="", error=text)
            await store.update_run_state(run_id, "failed", error=text)
        await store.close()

    asyncio.run(run())


def mission_files(tmp_path, texts, monkeypatch):
    from dodaios.missions import events
    from dodaios.missions.event_store import MissionEventStore
    from dodaios.missions.workers.process_utils import drain_stderr
    from dodaios.missions.workers.stream_consumer import read_ndjson_stream

    class Bus:
        async def publish(self, _envelope) -> None:
            return None

    async def run() -> None:
        lines = asyncio.StreamReader(limit=2**20)
        for text in texts:
            lines.feed_data(json.dumps({"o": f"\u201e{text}\u201c"}).encode() + b"\n")
        lines.feed_eof()
        async for _ in read_ndjson_stream(
            lines, parser=lambda _line: None, tee_path=tmp_path / "stream.jsonl"
        ):
            pass
        # 4096-byte chunks: some of these keys stand across a border.
        errors = asyncio.StreamReader(limit=2**20)
        for text in texts:
            errors.feed_data(f"{'.' * 997}\nerror: {text}\n".encode())
        errors.feed_eof()
        await drain_stderr(errors, tmp_path / "stderr.log")
        store = MissionEventStore(tmp_path / "missions.db", Bus())
        await store.open()
        await store.conn.execute("PRAGMA foreign_keys=OFF")
        for text in texts:
            failed = events.MissionFailed(reason=text, last_state="RUNNING", error_detail=text)
            await store.append_and_publish(
                events.EventEnvelope(
                    mission_id="m", source_actor="system", ts_ms=1, payload=failed
                )
            )
        await store.close()

    asyncio.run(run())
    for line in (tmp_path / "stream.jsonl").read_text("utf-8").splitlines():
        json.loads(line)  # the critic parses this file


def folio_and_self_change(tmp_path, texts, monkeypatch):
    from dodaios.folio.store import FolioStore
    from dodaios.self_build.ledger import BuildLedger, Kind, State
    from dodaios.self_change.registry import SelfChangeRegistry
    from dodaios.self_change.store import ChangeStore

    folio, changes = FolioStore(tmp_path / "folio.db"), ChangeStore(tmp_path / "changes.db")
    builds = BuildLedger(tmp_path / "builds.db")
    folio._conn.execute("PRAGMA foreign_keys=OFF")
    for number, text in enumerate(texts):
        folio.write("run", "error", text)
        evidence = SimpleNamespace(
            public=lambda text=text: {"why": text}, verdict=SimpleNamespace(value="reject")
        )
        SelfChangeRegistry._record(
            SimpleNamespace(store=changes), SimpleNamespace(id="x"), "settle", evidence
        )
        case = builds.open_case(list(Kind)[0], f"sig{number}", "t")
        builds.set_state(case.id, State.FAILED, text)
    for store in (folio, changes, builds):
        store.close()


def lead_turns(tmp_path, texts, monkeypatch):
    from dodaios.rsi.lead_turns import LeadTurn, LeadTurnStore

    turns = LeadTurnStore(tmp_path / "lead_turns.db")
    for number, text in enumerate(texts):
        turns.append(
            LeadTurn(
                session_id="s", turn_id=str(number), cli="c", model="m", effort="e", system="sys",
                message="hello", tools_digest="", first_kind="tool", first_tool="x",
                first_args={"command": text},
            )
        )
    turns.close()


def child_process_logs(tmp_path, texts, monkeypatch):
    from dodaios.desktop_shell import relauncher

    log_path = relauncher._start_update_log(tmp_path / "update-install.log")
    monkeypatch.setattr(relauncher, "_update_log_path", log_path)
    script = tmp_path.parent / f"{tmp_path.name}-child.py"
    script.write_text("import sys; print(sys.argv[1])", encoding="utf-8")
    text = "\n".join(f"error: {text}" for text in texts)
    command = [sys.executable, str(script), text]
    assert relauncher._run_update_command(command, root=tmp_path, timeout=30) == 0


#: sink -> whether its text has to stay usable, so that only shapes and held values go.
SINKS: dict[Callable, bool] = {
    desktop_log_loguru: False,
    desktop_log_loguru_exception: False,
    desktop_log_stdlib: False,
    crash_hooks: False,
    helper_process_logs: False,
    server_stderr: False,
    flight_recorder: False,
    latency_log: False,
    audit_log: False,
    voice_events: False,
    self_mod_log: False,
    cli_usage: False,
    agent_chat_tools: True,
    background_jobs: False,
    task_and_workflow_runs: False,
    mission_files: True,
    folio_and_self_change: True,
    lead_turns: True,
    child_process_logs: False,
}


@pytest.mark.parametrize("sink", SINKS, ids=lambda sink: sink.__name__)
def test_no_service_leaves_a_readable_key_in_the_sink(sink, tmp_path, monkeypatch) -> None:
    for name in _HELD_SERVICES:
        hold_secret(name, SERVICES[name][0])
    sink(tmp_path, _TEXTS, monkeypatch)
    written = _on_disk(tmp_path)
    leaked = {name for name, (secret, _) in SERVICES.items() if _readable(secret, written)}
    if SINKS[sink]:
        leaked -= _LABEL_ONLY
    assert leaked == set()
    assert "<redacted:" in written  # the texts did arrive


@pytest.mark.parametrize("service", SERVICES)
@pytest.mark.parametrize(
    "around",
    [
        '{{"v": "{}"}}', "line\\n{}\\nnext", "({}),", "\\u201e{}\\u201c", "\\xe4{}", "a%20{}",
        "\x1b[32m{}\x1b[0m", "\x1b[1;32m{}\x1b[0m", "\x1b[38;5;208m{}\x1b[m", "\x1b[m{}",
        "\x1b[38;2;255;100;0;48;2;255;255;255m{}", "\x1b[01;31m\x1b[K{}\x1b[m\x1b[K",
        "\\u001b[1;32m{}\\u001b[0m", "\\x1b[0;36m{}", "\\033[1m{}",
        "\x1b[2K\x1b[1G{}", "\x1b[?25h{}", "\x1b[H\x1b[2J{}", "\x1b[m\x1b(B{}", "\\e[1A{}",
        "q%253D{}", "key=3D{}", "\\0{}", "\\303\\244{}", "\\U0001F511{}",
    ],
    ids=ascii,
)
def test_a_key_is_found_whatever_stands_around_it(service: str, around: str) -> None:
    secret, form = SERVICES[service]
    if service in _HELD_SERVICES:
        hold_secret(service, secret)
    assert not _readable(secret, redact_secrets(around.format(form.format(secret))))


# ------------------------------------------------------------------ what has to stay


@pytest.mark.parametrize(
    "text",
    [
        "committed at 77c9e6838c1f0a5bb1c2d3e4f5a6b7c8d9e0f1a2",
        "session f28c105d-1fb1-7c23-90c1-92cfd3ac94af started in /home/jo/projects/dodaios/data",
        "model gemini-3.1-flash, provider xai-grok-4-fast-reasoning, max_tokens=4096",
        "tokens_in=12034567 tokens_out=9876543 cached=0",
        'class="sk-folding-cube-container sk-loading-spinner"',
        "task-0123456789abcdef0123456789abcdef finished, risk_0123456789abcdef0123456789abcdef",
        "GET /api/tasks?page=2&state=running&limit=50 200 OK in 13.4 ms",
        "https://example.com/a/very/long/path/without/any/dots/that/goes/on/and/on/for/a/while/x",
        "The password is on the sticky note, and the token expired yesterday.",
        "npm_config_registry and napi_extra and pat_on_the_back are names",
        "build 20261226112349-77c9e6838c1f0a5bb1c2d3e4f5a6b7c8d9e0f1a2",
        "git@github.com:Dodaios/Dodaios.git and https://github.com/Dodaios/Dodaios",
        "update failed (rc=2): " + "x" * 500, "/" + "a" * 90 + "/" + "b" * 90,
        "from " + "0" * 64 + " to 77c9e6838c, AAAA padding " + "A" * 200 + "==",
        "https://github.com/mustermannlabs/hausverwaltung/commit/"
        "a85a7cbc6c909f8121660ed1f7b487f99a1c2bf7",
        "manifest for ghcr.io/me/app@sha256:"
        "2c26b46b68ffc68ff99b453c1d30413413422d706483bfa0f98a5e886266e7ae not found",
        "",
    ],
)
def test_ordinary_text_is_left_alone(text: str) -> None:
    assert redact_secrets(text) == text


@pytest.mark.parametrize(
    "text",
    [
        "sha256:" + "2c26b46b68ffc68ff99b453c1d30413413422d706483bfa0f98a5e886266e7ae",
        '"integrity": "sha512-K1A6z8tS3XsmCMM86xoWdn7Fkdn9m6RSVtocUrJYIwZnFVkng/PvkEoWtOWm"',
        'api_key = get_secret("openai_api_key")',
        "Authorization: Bearer $GITHUB_TOKEN_FROM_ENV",
        "curl -H 'X-Api-Key: YOUR_KEY_GOES_HERE' https://example.com/?key=YOUR_KEY_HERE",
    ],
)
def test_code_and_hashes_stay_usable_in_tool_output(text: str) -> None:
    assert redact_secrets(text, labels=False) == text


def test_the_persons_own_words_are_stored_as_written(tmp_path) -> None:
    from dodaios.agent_chat.store import AgentChatStore
    from dodaios.rsi.lead_turns import LeadTurn, LeadTurnStore
    from dodaios.sessions.store import SessionStore

    key = SERVICES["github"][0]
    words = f"please rotate {key} for me, password: hunter2hunter2"
    chats = AgentChatStore(tmp_path / "agent_chat.db")
    chat = chats.create_session(provider="p", model="m", effort="e", cwd=str(tmp_path)).session_id
    chats.append_event(chat, {"kind": "user_message", "ts_ms": 1, "payload": {"text": words}})
    assert chats.list_events(chat)[0]["payload"]["text"] == words
    chats.close()

    turns = LeadTurnStore(tmp_path / "lead_turns.db")
    turns.append(
        LeadTurn(
            session_id="s", turn_id="t", cli="c", model="m", effort="e", system="sys",
            message=words, tools_digest="", first_kind="text",
        )
    )
    assert turns.turns()[0].message == words
    turns.close()

    voice = SessionStore(tmp_path / "sessions.db")
    voice.open()
    voice._c.execute("PRAGMA foreign_keys=OFF")
    voice.append_event(
        session_id="s", turn_id=None, ts_ms=1, kind="TranscriptFinal", payload={"text": words}
    )
    stored = voice._c.execute("SELECT payload_json FROM voice_events").fetchone()[0]
    assert json.loads(stored)["text"] == words
    voice.close()


def test_the_event_recorder_keeps_its_structure(tmp_path) -> None:
    from dodaios.core import events
    from dodaios.telemetry.recorder import FlightRecorder

    recorder = FlightRecorder(tmp_path, flush_interval_s=0.0)
    key = SERVICES["github_fine"][0]
    line = recorder._serialize_event(
        events.ActionProposed(
            tool_name="shell", args={"command": f"login {key}", "n": 3, "flags": [True, None]}
        )
    )
    record = json.loads(line)
    assert record["event"] == "ActionProposed"
    assert record["payload"]["tool_name"] == "shell"
    assert record["payload"]["args"] == {
        "command": "login <redacted:provider_key>", "n": 3, "flags": [True, None],
    }


def test_masking_the_shapes_in_a_json_text_leaves_valid_json() -> None:
    awkward = ['a"b\\', "x' y", "password='open", 'password="open', "tail\\", "}{][,:", "é→", ""]
    names = ["api_key", "password", "token", "Authorization", "cookie", "x-api-key", "note"]
    for _ in range(1500):
        document = {
            _R.choice(names): _R.choice(
                [_R.choice(awkward) + _r(_ALNUM + "\"'\\,}& ", 24), _R.randrange(10**14), None]
            )
            for _ in range(3)
        }
        document["nested"] = json.dumps(document)
        masked = redact_secrets(json.dumps(document), labels=False)
        assert json.loads(masked).keys() == document.keys()
        assert redact_secrets(masked, labels=False) == masked


# ------------------------------------------------------------------- the held values


@pytest.fixture
def _store(monkeypatch):  # noqa: ANN001, ANN202
    """The credential store as a dict, behind the real ``get_secret``/``set_secret``."""
    import keyring

    from dodaios.core import config

    values: dict[tuple[str, str], str] = {}
    monkeypatch.setattr(config, "_ensure_keyring_backend", lambda: None)
    monkeypatch.setattr(config, "_FILE_BACKEND_ACTIVE", False)
    monkeypatch.setattr(keyring, "get_password", lambda service, key: values.get((service, key)))
    monkeypatch.setattr(
        keyring, "set_password", lambda service, key, value: values.update({(service, key): value})
    )
    monkeypatch.setattr(
        keyring, "delete_password", lambda service, key: values.pop((service, key), None)
    )
    return values


def test_a_replaced_or_removed_key_stays_masked_for_ten_minutes(_store, monkeypatch) -> None:  # noqa: ANN001
    from dodaios.core import config

    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(redact, "time", SimpleNamespace(monotonic=lambda: clock.now))
    old, new = _r(_HEX, 32), _r(_HEX, 32)
    assert redact_secrets(f"x {old}") == f"x {old}"  # nobody read it yet: nothing to leak

    assert config.set_secret("mistral_api_key", old)
    assert redact_secrets(f"x {old}") == "x <redacted:stored_credential>"
    both = "<redacted:stored_credential> <redacted:stored_credential>"
    assert config.set_secret("mistral_api_key", new)
    clock.now += 300
    config.delete_secret("mistral_api_key")
    clock.now += 299  # a late 401 for either of them
    assert redact_secrets(f"{old} {new}") == both
    clock.now += 1
    assert redact_secrets(f"{old} {new}") == f"{old} <redacted:stored_credential>"
    clock.now += 300
    assert redact_secrets(f"{old} {new}") == f"{old} {new}"
    assert not redact._HELD and not redact._RETIRED


def test_the_clock_is_read_only_while_a_key_waits_to_be_forgotten(monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(redact, "time", None)  # a caller's test can supply a clock that ends
    assert redact_secrets("nothing to forget") == "nothing to forget"


def test_a_key_that_is_set_again_is_not_forgotten(monkeypatch) -> None:  # noqa: ANN001
    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(redact, "time", SimpleNamespace(monotonic=lambda: clock.now))
    key = _r(_HEX, 32)
    for value in (key, None, key):
        hold_secret("mistral_api_key", value)
    clock.now += 3600
    assert redact_secrets(key) == "<redacted:stored_credential>"


def test_a_key_from_an_earlier_run_is_masked_from_the_moment_it_is_read(_store) -> None:  # noqa: ANN001
    from dodaios.core import config

    key = _r(_HEX, 32)
    _store[(config.KEYRING_SERVICE, "deepgram_api_key")] = key
    assert redact._HELD == {}  # start-up reads nothing
    assert config.get_secret("deepgram_api_key") == key
    assert redact_secrets(f"401 for {key}") == "401 for <redacted:stored_credential>"


def test_the_parts_of_a_plugin_login_are_held_and_forgotten() -> None:
    from dodaios.core.plugin_token_store import InMemoryBackend, Tokens, TokenStore

    store = TokenStore(InMemoryBackend())
    access, refresh = _r(_ALNUM, 32), _r(_ALNUM, 40)
    store.save("spotify", Tokens(access=access, refresh=refresh, extra={"scope": "user-read-all"}))
    assert not any(part in redact_secrets(f"{access} {refresh}") for part in (access, refresh))
    assert redact_secrets("scope user-read-all") == "scope user-read-all"
    store.delete("spotify")
    assert not redact._HELD


@pytest.mark.parametrize("value", ["not-needed", "ollama", "12345678", "short", '{"access": "x"}'])
def test_a_value_that_is_a_plain_word_does_not_blank_the_log(value: str) -> None:
    hold_secret("local_openai_api_key", value)
    assert redact_secrets(f"provider {value} ready") == f"provider {value} ready"


def test_a_field_named_like_a_credential_is_masked_whatever_it_holds() -> None:
    nested = [{"client_secret": "x y"}]
    event = {
        "password": "abc", "user": "jo", "nested": nested, "token_count": 30000000,
        "pwd": 12345678, "Authorization": "Basic YTpi", "token": "gpt", "page_token": "a" * 20,
    }
    assert redact_data(event) == {
        **event,
        "password": "<redacted:labelled_secret>",
        "nested": [{"client_secret": "<redacted:labelled_secret>"}],
        "pwd": "<redacted:labelled_secret>",
        "Authorization": "<redacted:labelled_secret>",
    }
    assert redact_data(event, labels=False) is event


# ------------------------------------------------------------------------- the cost


def test_nothing_is_loaded_or_compiled_before_the_first_line() -> None:
    code = (
        "import sys, dodaios\n"
        "assert not {'logging', 'loguru', 'dodaios.core.redact'} & set(sys.modules)\n"
        "import dodaios.core.redact as r\n"
        "assert not r._COMPILED\n"
        "r.redact_secrets('Desktop log sink active: /home/jo/x.log')\n"
        "assert len(r._COMPILED) <= 3, list(r._COMPILED)\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True, timeout=60)
