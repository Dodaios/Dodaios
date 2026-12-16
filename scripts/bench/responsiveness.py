#!/usr/bin/env python
"""Twenty-agent responsiveness benchmark for the serving process (ADR-0049, item 17).

Builds a synthetic but realistic environment in a temp directory and measures
the background work and request paths that slow the desktop app down when
about twenty coding agents are at work:

* 20 coding-agent panes (Claude Code and Codex) whose JSONL transcripts are a
  few MB each and carry ``ai-title`` records, plus a Codex
  ``session_index.jsonl``;
* 200 chat threads in an ``AgentChatStore`` database with long event
  histories.

What it measures, through the same functions the app calls:

* the background tick (``task_state.refresh``, the notification watcher's
  ``poll``, the activity feed and the pane titles), as CPU seconds and
  transcript opens per tick, with 20 idle agents and with 20 agents that each
  append a few lines per tick;
* ``Terminal.to_dict`` for 20 panes (the ``/state`` rows);
* p50/p95 of ``get_session`` and ``list_sessions`` while 20 writer threads
  stream ``append_event`` calls;
* the ``GET /api/agent-chat/sessions`` thread list for 200 threads, cold and
  warm;
* a forced native-title read of every pane (``read_session_title_now``),
  first and again with nothing new.

Every internal entry point is checked before use (``require``). When one moves
or changes its parameters the run stops with a ``BenchmarkApiError`` naming it,
instead of quietly measuring nothing.

Usage:
    python scripts/bench/responsiveness.py
    python scripts/bench/responsiveness.py --json out.json --ticks 20
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import importlib
import inspect
import io
import json
import os
import random
import sys
import tempfile
import threading
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

AGENTS = 20
#: Of the AGENTS panes, this many run Codex; the rest run Claude Code.
CODEX_AGENTS = 5
THREADS = 200
TRANSCRIPT_BYTES = 3 * 1024 * 1024
EVENTS_PER_THREAD = 120
LINES_PER_BUSY_TICK = 3
WRITER_THREADS = 20
STREAM_SECONDS = 2.0
CLAUDE_PROVIDER = "claude-api"
CODEX_PROVIDER = "openai-codex"


def seeded(seed: int) -> random.Random:
    """A reproducible generator for synthetic text; nothing here is a secret."""
    return random.Random(seed)  # noqa: S311 - synthetic benchmark data


class BenchmarkApiError(RuntimeError):
    """An internal API the benchmark drives is gone or has a new shape."""


# --------------------------------------------------------------------- API guard


def require(module_name: str, attr: str, params: Iterable[str] = ()) -> Any:
    """``module_name.attr``, checked to exist and to accept ``params`` by name.

    Raises BenchmarkApiError with the missing piece named, so a refactor of an
    internal function breaks this benchmark loudly instead of silently.
    """
    try:
        module = importlib.import_module(module_name)
    except ImportError as exc:
        raise BenchmarkApiError(f"cannot import {module_name}: {exc}") from exc
    target = getattr(module, attr, None)
    if target is None:
        raise BenchmarkApiError(f"{module_name}.{attr} no longer exists")
    wanted = list(params)
    if wanted:
        try:
            signature = inspect.signature(target)
        except (TypeError, ValueError) as exc:
            raise BenchmarkApiError(f"{module_name}.{attr} has no signature: {exc}") from exc
        missing = [name for name in wanted if name not in signature.parameters]
        if missing:
            raise BenchmarkApiError(
                f"{module_name}.{attr}{signature} lost parameter(s) {missing}; "
                "update scripts/bench/responsiveness.py to the new API"
            )
    return target


def require_fields(cls: type, names: Iterable[str]) -> None:
    """Fail loudly when a dataclass the benchmark fills no longer has a field."""
    fields = getattr(cls, "__dataclass_fields__", {})
    missing = [name for name in names if name not in fields]
    if missing:
        raise BenchmarkApiError(f"{cls.__module__}.{cls.__name__} lost field(s) {missing}")


def expect(condition: bool, message: str) -> None:
    """A measurement that did not do the work it names is an error, not a number."""
    if not condition:
        raise BenchmarkApiError(message)


# --------------------------------------------------------------------- IO counter


class _CountingFileIO(io.FileIO):
    """A raw file that credits every byte it reads to the counters watching it."""

    def __init__(self, path: str, counters: list[IoCounter]) -> None:
        super().__init__(path, "r")
        self._counters = counters

    def readinto(self, buffer: Any) -> int | None:
        count = super().readinto(buffer)
        for counter in self._counters:
            counter.bytes_read += count or 0
        return count

    def readall(self) -> bytes:
        data = super().readall()
        for counter in self._counters:
            counter.bytes_read += len(data)
        return data


class IoCounter:
    """Counts opens, directory scans and bytes read of files under some roots.

    Opens and scans come from an audit hook, which sees every ``open``
    (``io.open``, ``Path.open``, ``os.open``) and ``os.scandir`` (``Path.glob``)
    of every thread. Bytes come from ``io.open`` (which ``Path.open`` calls),
    swapped while a counter is active for one that reads files under the roots
    through a counting raw file. Both are exact and independent of timing. A
    hook cannot be removed, so one process-wide hook forwards to whichever
    counters are active.
    """

    _hook_installed = False
    _active: list[IoCounter] = []
    _guard = threading.Lock()
    _saved_open: Any = None

    def __init__(self, roots: Iterable[Path]) -> None:
        self.roots = tuple(str(Path(root)) for root in roots)
        self.opens = 0
        self.scans = 0
        self.bytes_read = 0
        self.paths: list[str] = []

    @classmethod
    def _hook(cls, event: str, args: tuple[Any, ...]) -> None:
        if event not in ("open", "os.scandir", "os.listdir") or not cls._active:
            return
        raw = args[0] if args else None
        if not isinstance(raw, str | bytes | os.PathLike):
            return
        path = os.fsdecode(raw)
        for counter in list(cls._active):
            counter._see(event, path)

    def _see(self, event: str, path: str) -> None:
        if not path.startswith(self.roots):
            return
        if event == "open":
            self.opens += 1
            self.paths.append(path)
        else:
            self.scans += 1

    @classmethod
    def _open(cls, file: Any, mode: str = "r", buffering: int = -1, encoding: str | None = None,
              errors: str | None = None, newline: str | None = None, closefd: bool = True,
              opener: Any = None) -> Any:
        original = cls._saved_open
        plain_read = set(mode) <= set("rbt") and "r" in mode and opener is None and closefd
        if plain_read and isinstance(file, str | os.PathLike):
            path = os.fspath(file)
            watching = [c for c in list(cls._active)
                        if isinstance(path, str) and path.startswith(c.roots)]
            if watching:
                buffered = io.BufferedReader(_CountingFileIO(path, watching))
                if "b" in mode:
                    return buffered
                return io.TextIOWrapper(buffered, encoding=io.text_encoding(encoding),
                                        errors=errors, newline=newline)
        return original(file, mode, buffering, encoding, errors, newline, closefd, opener)

    def __enter__(self) -> IoCounter:
        with IoCounter._guard:
            if not IoCounter._hook_installed:
                sys.addaudithook(IoCounter._hook)
                IoCounter._hook_installed = True
            if not IoCounter._active:
                IoCounter._saved_open = io.open
                setattr(io, "open", IoCounter._open)  # noqa: B010 - swapped back in __exit__
            IoCounter._active.append(self)
        return self

    def __exit__(self, *_exc: object) -> None:
        with IoCounter._guard:
            IoCounter._active.remove(self)
            if not IoCounter._active:
                setattr(io, "open", IoCounter._saved_open)  # noqa: B010 - the original
                IoCounter._saved_open = None


# --------------------------------------------------------------------- environment


@dataclass
class AgentSpec:
    agent: str
    session_id: str
    path: Path
    title: str


@dataclass
class Environment:
    root: Path
    claude_home: Path
    codex_home: Path
    data_dir: Path
    db_path: Path
    agents: list[AgentSpec] = field(default_factory=list)
    thread_ids: list[str] = field(default_factory=list)

    @property
    def transcript_roots(self) -> tuple[Path, Path]:
        return (self.claude_home, self.codex_home)


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, UTC).isoformat().replace("+00:00", "Z")


def _filler(rng: random.Random, words: int) -> str:
    vocab = ("read", "edit", "test", "module", "fix", "route", "cache", "store", "pane",
             "thread", "title", "commit", "branch", "diff", "lint", "type", "loop")
    return " ".join(rng.choice(vocab) for _ in range(words))


def claude_rows(session_id: str, at: float, rng: random.Random) -> list[dict[str, Any]]:
    """One finished Claude Code turn: prompt, tool use, result, answer, timing."""
    base = {"sessionId": session_id, "isSidechain": False}
    return [
        {**base, "type": "user", "timestamp": _iso(at),
         "message": {"role": "user", "content": _filler(rng, 30)}},
        {**base, "type": "assistant", "timestamp": _iso(at + 1),
         "message": {"role": "assistant", "content": [
             {"type": "text", "text": _filler(rng, 120)},
             {"type": "tool_use", "id": f"tu{rng.random()}", "name": "Read",
              "input": {"file_path": "/src/app.py"}}]}},
        {**base, "type": "user", "timestamp": _iso(at + 2),
         "message": {"role": "user", "content": [
             {"type": "tool_result", "tool_use_id": "x", "content": _filler(rng, 400)}]}},
        {**base, "type": "assistant", "timestamp": _iso(at + 3),
         "message": {"role": "assistant", "stop_reason": "end_turn",
                     "content": [{"type": "text", "text": _filler(rng, 80)}]}},
        {**base, "type": "system", "subtype": "turn_duration", "timestamp": _iso(at + 4),
         "durationMs": 4000},
    ]


def codex_rows(at: float, rng: random.Random) -> list[dict[str, Any]]:
    """One finished Codex turn as rollout records."""
    def item(kind: str, payload: dict[str, Any], offset: float) -> dict[str, Any]:
        return {"timestamp": _iso(at + offset), "type": kind, "payload": payload}

    return [
        item("event_msg", {"type": "task_started"}, 0),
        item("response_item", {"type": "message", "role": "user",
                               "content": [{"type": "input_text", "text": _filler(rng, 30)}]}, 0.5),
        item("response_item", {"type": "function_call", "name": "shell",
                               "arguments": json.dumps({"command": ["ls"]})}, 1),
        item("response_item", {"type": "function_call_output", "output": _filler(rng, 400)}, 2),
        item("response_item", {"type": "message", "role": "assistant",
                               "content": [{"type": "output_text", "text": _filler(rng, 80)}]}, 3),
        item("event_msg", {"type": "task_complete"}, 4),
    ]


def _write_transcript(spec: AgentSpec, size: int, rng: random.Random) -> None:
    spec.path.parent.mkdir(parents=True, exist_ok=True)
    start = time.time() - 86_400
    written = 0
    turn = 0
    with spec.path.open("w", encoding="utf-8", newline="\n") as handle:
        while written < size:
            at = start + turn * 30
            rows = (claude_rows(spec.session_id, at, rng) if spec.agent == "claude"
                    else codex_rows(at, rng))
            if spec.agent == "claude" and turn % 40 == 0:
                rows.append({"type": "ai-title", "sessionId": spec.session_id,
                             "aiTitle": spec.title})
            for row in rows:
                line = json.dumps(row) + "\n"
                handle.write(line)
                written += len(line)
            turn += 1


def busy_lines(spec: AgentSpec, rng: random.Random, count: int) -> str:
    """``count`` lines of an agent mid-turn, as its CLI appends them."""
    at = time.time() - 1
    rows: list[dict[str, Any]]
    if spec.agent == "claude":
        rows = [{"type": "assistant", "sessionId": spec.session_id, "timestamp": _iso(at),
                 "message": {"role": "assistant",
                             "content": [{"type": "text", "text": _filler(rng, 60)}]}}
                for _ in range(count)]
    else:
        rows = [{"timestamp": _iso(at), "type": "response_item",
                 "payload": {"type": "reasoning", "summary": _filler(rng, 60)}}
                for _ in range(count)]
    return "".join(json.dumps(row) + "\n" for row in rows)


def build_files(root: Path, *, agents: int = AGENTS, transcript_bytes: int = TRANSCRIPT_BYTES,
                seed: int = 49) -> Environment:
    """The transcripts and Codex index; no dodaios import, so env can be set first."""
    rng = seeded(seed)
    env = Environment(
        root=root, claude_home=root / "claude", codex_home=root / "codex",
        data_dir=root / "data", db_path=root / "data" / "agent_chat.db",
    )
    env.data_dir.mkdir(parents=True, exist_ok=True)
    day = datetime.now(UTC)
    index_rows = []
    for number in range(agents):
        sid = f"{number:08d}-4bench-4000-8000-{rng.getrandbits(48):012x}"
        title = f"Bench task {number}: {_filler(rng, 3)}"
        if number < agents - CODEX_AGENTS:
            path = env.claude_home / "projects" / f"-work-repo{number % 4}" / f"{sid}.jsonl"
            spec = AgentSpec("claude", sid, path, title)
        else:
            folder = env.codex_home / "sessions" / f"{day:%Y}" / f"{day:%m}" / f"{day:%d}"
            spec = AgentSpec("codex", sid, folder / f"rollout-{day:%Y-%m-%dT%H-%M-%S}-{sid}.jsonl",
                             title)
            index_rows.append({"id": sid, "thread_name": title, "updated_at": _iso(time.time())})
        _write_transcript(spec, transcript_bytes, rng)
        env.agents.append(spec)
    for number in range(400):  # an index that has seen many more threads than are open
        index_rows.append({"id": f"old-{number}", "thread_name": f"Old thread {number}"})
    env.codex_home.mkdir(parents=True, exist_ok=True)
    (env.codex_home / "session_index.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in index_rows), encoding="utf-8")
    return env


def isolate_process(env: Environment) -> None:
    """Point this process's CLI homes and data dirs into ``env`` (before dodaios import)."""
    os.environ["CLAUDE_CONFIG_DIR"] = str(env.claude_home)
    os.environ["CODEX_HOME"] = str(env.codex_home)
    os.environ["JARVIS_DATA_DIR"] = str(env.data_dir)
    os.environ["HOME"] = str(env.root / "home")
    os.environ["USERPROFILE"] = str(env.root / "home")
    os.environ["LOCALAPPDATA"] = str(env.root / "home" / "AppData" / "Local")
    os.environ.setdefault("PYTHON_KEYRING_BACKEND", "keyring.backends.fail.Keyring")


def prepare_account_store(env: Environment) -> Path:
    """Write an empty agent-account store where the app reads it; it must be in ``env``."""
    path = Path(require("dodaios.agent_accounts", "_store_path")())
    if not path.is_relative_to(env.root):
        raise BenchmarkApiError(
            f"the agent-account store resolves to {path}, outside the benchmark folder "
            f"{env.root}; refusing to touch a real one")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": 1, "accounts": [], "active": {}}), encoding="utf-8")
    # A real store was written long ago. A file changed in the last moments is
    # never cached (its contents may still be settling), so age this one.
    hour_ago = time.time() - 3600
    os.utime(path, (hour_ago, hour_ago))
    return path


def build_store(env: Environment, *, threads: int = THREADS,
                events_per_thread: int = EVENTS_PER_THREAD, seed: int = 49,
                db_path: Path | None = None) -> Any:
    """A new chat database: ``threads`` coding threads with long histories."""
    path = db_path or env.db_path
    if path.exists():
        raise BenchmarkApiError(f"{path} already exists; each store is built once")
    store_cls = require("dodaios.agent_chat.store", "AgentChatStore", ("db_path",))
    make_event = require("dodaios.agent_chat.events", "make_event", ("kind", "payload"))
    create = require("dodaios.agent_chat.store", "AgentChatStore")
    for method, params in (("create_session", ("provider", "cwd", "surface", "title")),
                           ("update_session", ("session_id",)),
                           ("append_event", ("session_id", "event"))):
        if not callable(getattr(create, method, None)):
            raise BenchmarkApiError(f"AgentChatStore.{method} no longer exists")
        missing = [p for p in params
                   if p not in inspect.signature(getattr(create, method)).parameters]
        if missing:
            raise BenchmarkApiError(f"AgentChatStore.{method} lost parameter(s) {missing}")
    rng = seeded(seed)
    store = store_cls(path)
    env.thread_ids = []
    work = env.root / "work"
    work.mkdir(exist_ok=True)
    for number in range(threads):
        spec = env.agents[number] if number < len(env.agents) else None
        agent = spec.agent if spec else ("claude" if number % 4 else "codex")
        session = store.create_session(
            provider=CLAUDE_PROVIDER if agent == "claude" else CODEX_PROVIDER, model="m",
            effort="", cwd=str(work), surface="agent")
        # Threads past the open panes point at records that are gone: the
        # negative-lookup case a long-lived thread list is full of.
        vendor = spec.session_id if spec else f"{number:08d}-gone-4000-8000-000000000000"
        store.update_session(session.session_id, vendor_session=vendor)
        for turn in range(events_per_thread // 3):
            store.append_event(session.session_id, make_event("user_message",
                               {"text": _filler(rng, 20)}))
            store.append_event(session.session_id, make_event("assistant_text",
                               {"text": _filler(rng, 120)}))
            store.append_event(session.session_id, make_event(
                "tool_use", {"name": "Read", "input": {"path": f"/f{turn}.py"}}))
        env.thread_ids.append(session.session_id)
    return store


# --------------------------------------------------------------------- panes


def build_registry(env: Environment) -> tuple[Any, list[Any]]:
    """A registry with one workspace that holds a live pane per agent."""
    terminal_cls = require("dodaios.agentic_ide.session", "Terminal")
    handle_cls = require("dodaios.agentic_ide.agent_sessions", "ResumeHandle",
                         ("kind", "id", "captured_at"))
    require_fields(terminal_cls, ("key", "name", "agent", "display_name", "index", "status",
                                  "resume", "pty_id", "last_submit_at", "account"))
    now = time.time()
    terms = []
    for number, spec in enumerate(env.agents):
        term = terminal_cls(
            key=f"t{number + 1}", name=f"T{number + 1}", agent=spec.agent,
            display_name="Claude Code" if spec.agent == "claude" else "Codex",
            index=number, status="live",
        )
        term.resume = handle_cls(kind=spec.agent, id=spec.session_id, captured_at=now)
        term.pty_id = f"pty-{number + 1}"
        term.last_submit_at = now - 2 * 86_400  # before the first record
        terms.append(term)
    workspace = SimpleNamespace(id="ws_bench", name="Bench", folder=str(env.root / "work"),
                                terminals=terms)
    return SimpleNamespace(sessions=[workspace]), terms


class Tick:
    """One background sweep, as ``notifications._run`` does it, plus pane titles."""

    def __init__(self, registry: Any, terms: list[Any]) -> None:
        self.registry = registry
        self.terms = terms
        self.refresh = require("dodaios.agentic_ide.task_state", "refresh", ("registry",))
        self.evidence = require("dodaios.agentic_ide.task_state", "evidence", ("term",))
        watcher = require("dodaios.agentic_ide.notifications", "watcher")()
        if not callable(getattr(watcher, "poll", None)):
            raise BenchmarkApiError("notifications.watcher().poll no longer exists")
        self.poll = watcher.poll
        self.feed = require("dodaios.agentic_ide.notifications", "ActivityFeed")()
        self.title_for = require("dodaios.agentic_ide.cli_title", "title_for", ("term",))

    async def run(self) -> None:
        await self.refresh(self.registry)
        self.poll(self.registry, emit=False)
        self.feed.changes(self.registry)
        for term in self.terms:
            self.title_for(term)

    def known(self) -> int:
        """How many panes have lifecycle evidence that is not ``unknown``."""
        found = (self.evidence(term) for term in self.terms)
        return sum(1 for item in found if item is not None and item.state != "unknown")


def reset_module_caches() -> None:
    """Forget what earlier measurements cached, through the modules' own resets."""
    require("dodaios.agentic_ide.task_state", "reset")()
    require("dodaios.agentic_ide.notifications", "reset")()
    require("dodaios.agentic_ide.cli_title", "reset_for_tests")()


@dataclass
class TickStats:
    ticks: int
    cpu_s_per_tick: float
    wall_ms_per_tick: float
    transcript_opens_per_tick: float
    dir_scans_per_tick: float
    read_bytes_per_tick: float
    appended_bytes_per_tick: float = 0.0


async def measure_ticks(env: Environment, tick: Tick, ticks: int, *,
                        busy: bool, rng: random.Random) -> TickStats:
    """``ticks`` sweeps after a warm-up one; busy agents append before each sweep."""
    await tick.run()
    await asyncio.sleep(0.05)  # let the warm-up's title reads land
    cpu = wall = 0.0
    opens = scans = read = appended = 0
    for _ in range(ticks):
        if busy:
            for spec in env.agents:
                chunk = busy_lines(spec, rng, LINES_PER_BUSY_TICK)
                with spec.path.open("a", encoding="utf-8", newline="\n") as handle:
                    handle.write(chunk)
                appended += len(chunk.encode())
        with IoCounter(env.transcript_roots) as counter:
            cpu0, wall0 = time.process_time(), time.perf_counter()
            await tick.run()
            cpu += time.process_time() - cpu0
            wall += time.perf_counter() - wall0
        opens += counter.opens
        scans += counter.scans
        read += counter.bytes_read
    return TickStats(
        ticks=ticks, cpu_s_per_tick=cpu / ticks, wall_ms_per_tick=wall / ticks * 1000,
        transcript_opens_per_tick=opens / ticks, dir_scans_per_tick=scans / ticks,
        read_bytes_per_tick=read / ticks,
        appended_bytes_per_tick=appended / ticks,
    )


def measure_pane_rows(terms: list[Any], rounds: int = 10) -> dict[str, float]:
    """``Terminal.to_dict`` for every pane, as the ``/state`` route builds it."""
    for term in terms:
        if not callable(getattr(term, "to_dict", None)):
            raise BenchmarkApiError("Terminal.to_dict no longer exists")
    samples = []
    for _ in range(rounds):
        start = time.perf_counter()
        rows = [term.to_dict() for term in terms]
        samples.append((time.perf_counter() - start) * 1000)
        expect(len(rows) == len(terms), "Terminal.to_dict returned fewer rows than panes")
    return {"panes": len(terms), "p50_ms": percentile(samples, 50),
            "p95_ms": percentile(samples, 95)}


def measure_title_reads(env: Environment) -> dict[str, Any]:
    """A forced native-title read of every pane's record, then again with nothing new."""
    read_now = require("dodaios.agentic_ide.cli_title", "read_session_title_now",
                       ("agent", "session_id", "account_id"))
    reset_module_caches()
    out: dict[str, Any] = {}
    for label in ("first", "again"):
        with IoCounter(env.transcript_roots) as counter:
            start = time.perf_counter()
            titles = [read_now(spec.agent, spec.session_id, "") for spec in env.agents]
            elapsed = (time.perf_counter() - start) * 1000
        expect(sum(1 for title in titles if title) == len(env.agents),
               f"read_session_title_now found {sum(1 for t in titles if t)} of "
               f"{len(env.agents)} titles the transcripts carry")
        out[label] = {"ms": elapsed, "opens": counter.opens, "dir_scans": counter.scans}
    return out


# --------------------------------------------------------------------- store


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(pct / 100.0 * (len(ordered) - 1))))
    return ordered[index]


def _read_latencies(store: Any, thread_ids: list[str], seconds: float,
                    rng: random.Random) -> dict[str, list[float]]:
    out: dict[str, list[float]] = {"get_session": [], "list_sessions": []}
    deadline = time.perf_counter() + seconds
    while time.perf_counter() < deadline:
        start = time.perf_counter()
        expect(store.get_session(rng.choice(thread_ids)) is not None,
               "get_session returned nothing for a thread that exists")
        out["get_session"].append((time.perf_counter() - start) * 1000)
        start = time.perf_counter()
        rows = store.list_sessions(limit=THREADS, surface="agent")
        out["list_sessions"].append((time.perf_counter() - start) * 1000)
        expect(len(rows) == len(thread_ids), f"list_sessions listed {len(rows)} threads")
        time.sleep(0.002)
    return out


def measure_store(env: Environment, store: Any, seconds: float = STREAM_SECONDS) -> dict[str, Any]:
    """Read latency with no writers, then while WRITER_THREADS stream events."""
    make_event = require("dodaios.agent_chat.events", "make_event", ("kind", "payload"))
    rng = seeded(7)
    quiet = _read_latencies(store, env.thread_ids, seconds / 2, rng)
    stop = threading.Event()
    written = [0] * WRITER_THREADS
    errors: list[BaseException] = []

    def writer(slot: int) -> None:
        sid = env.thread_ids[slot]
        try:
            while not stop.is_set():
                store.append_event(sid, make_event("assistant_delta", {"text": "tok " * 8}))
                written[slot] += 1
                time.sleep(0.005)
        except BaseException as exc:  # handed to the main thread, which re-raises it
            errors.append(exc)

    workers = [threading.Thread(target=writer, args=(slot,), daemon=True)
               for slot in range(WRITER_THREADS)]
    for worker in workers:
        worker.start()
    try:
        busy = _read_latencies(store, env.thread_ids, seconds, rng)
    finally:
        stop.set()
        for worker in workers:
            worker.join(timeout=10)
    if errors:
        raise errors[0]
    expect(sum(written) > 0, "no writer thread appended an event")

    def summary(samples: dict[str, list[float]]) -> dict[str, Any]:
        return {name: {"n": len(values), "p50_ms": percentile(values, 50),
                       "p95_ms": percentile(values, 95)} for name, values in samples.items()}

    return {"quiet": summary(quiet), "streaming": summary(busy),
            "events_written": sum(written),
            "events_per_s": sum(written) / seconds}


# --------------------------------------------------------------------- thread list


def thread_list_client(store: Any) -> Any:
    """A test client serving the real agent-chat routes over ``store``."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    service_cls = require("dodaios.agent_chat.service", "AgentChatService", ("store",))
    router = require("dodaios.ui.web.agent_chat_routes", "router")
    require("dodaios.ui.web.agent_chat_routes.sessions", "list_sessions",
            ("request", "limit", "surface"))
    app = FastAPI()
    app.include_router(router)
    app.state.agent_chat = service_cls(store)
    return TestClient(app)


def fetch_thread_list(client: Any, expected: int) -> list[dict[str, Any]]:
    response = client.get("/api/agent-chat/sessions",
                          params={"surface": "agent", "limit": expected})
    expect(response.status_code == 200,
           f"thread list answered {response.status_code}: {response.text[:200]}")
    rows = response.json().get("sessions")
    expect(isinstance(rows, list) and len(rows) == expected,
           f"thread list returned {len(rows) if isinstance(rows, list) else rows!r} rows, "
           f"expected {expected}")
    return rows


def measure_thread_list(env: Environment, store: Any, warm_rounds: int = 10) -> dict[str, Any]:
    """Cold (fresh title caches) and warm builds of the 200-thread list."""
    reset_module_caches()
    account_store = Path(require("dodaios.agent_accounts", "_store_path")())
    watched = (*env.transcript_roots, account_store.parent)
    with thread_list_client(store) as client:
        with IoCounter(watched) as cold_io:
            start = time.perf_counter()
            fetch_thread_list(client, len(env.thread_ids))
            cold_ms = (time.perf_counter() - start) * 1000
        time.sleep(0.5)  # the background title reads the cold list queued
        fetch_thread_list(client, len(env.thread_ids))
        samples = []
        with IoCounter(watched) as warm_io:
            for _ in range(warm_rounds):
                start = time.perf_counter()
                rows = fetch_thread_list(client, len(env.thread_ids))
                samples.append((time.perf_counter() - start) * 1000)
    titled = sum(1 for row in rows if row.get("cli_title"))
    transcripts = tuple(str(root) for root in env.transcript_roots)
    expect(titled >= len(env.agents),
           f"only {titled} of {len(env.agents)} threads with a titled record show its title; "
           "the thread list no longer reads native titles the way this benchmark expects")
    return {
        "threads": len(env.thread_ids), "cold_ms": cold_ms,
        "warm_p50_ms": percentile(samples, 50), "warm_p95_ms": percentile(samples, 95),
        "cold_opens": cold_io.opens, "warm_opens_per_list": warm_io.opens / warm_rounds,
        "warm_transcript_opens_per_list": sum(
            1 for path in warm_io.paths if path.startswith(transcripts)) / warm_rounds,
        "warm_account_store_opens_per_list": sum(
            1 for path in warm_io.paths if Path(path) == account_store) / warm_rounds,
        "threads_with_cli_title": titled,
    }


# --------------------------------------------------------------------- driver


@contextlib.contextmanager
def quiet_logs() -> Iterator[None]:
    """Keep debug chatter of the measured code off the table."""
    try:
        from loguru import logger
    except ImportError:
        yield
        return
    logger.remove()
    handler = logger.add(sys.stderr, level="WARNING")
    try:
        yield
    finally:
        logger.remove(handler)


def run(env: Environment, *, ticks: int, stream_seconds: float) -> dict[str, Any]:
    prepare_account_store(env)
    store = build_store(env)
    registry, terms = build_registry(env)
    rng = seeded(11)

    async def background() -> dict[str, Any]:
        reset_module_caches()
        tick = Tick(registry, terms)
        idle = await measure_ticks(env, tick, ticks, busy=False, rng=rng)
        expect(tick.known() == len(terms),
               f"task_state knows the lifecycle of {tick.known()} of {len(terms)} panes; "
               "the tick measured no transcript work")
        busy = await measure_ticks(env, tick, ticks, busy=True, rng=rng)
        rows = measure_pane_rows(terms)
        return {"idle": idle.__dict__, "busy": busy.__dict__, "pane_rows": rows}

    result: dict[str, Any] = {
        "config": {"agents": len(env.agents), "codex_agents": CODEX_AGENTS,
                   "threads": len(env.thread_ids), "transcript_bytes": TRANSCRIPT_BYTES,
                   "events_per_thread": EVENTS_PER_THREAD, "ticks": ticks,
                   "writer_threads": WRITER_THREADS, "python": sys.version.split()[0],
                   "platform": sys.platform},
    }
    result["tick"] = asyncio.run(background())
    result["titles"] = measure_title_reads(env)
    result["thread_list"] = measure_thread_list(env, store)
    result["store"] = measure_store(env, store, stream_seconds)
    return result


def _fmt_bytes(value: float) -> str:
    return f"{value / 1024:.0f} KiB" if value >= 1024 else f"{value:.0f} B"


def render(result: dict[str, Any]) -> str:
    tick = result["tick"]
    lines = [f"{'measurement':44} value"]
    for label in ("idle", "busy"):
        stats = tick[label]
        appended = stats["appended_bytes_per_tick"]
        lines.append(
            f"{'tick, 20 ' + label + ' agents':44} {stats['cpu_s_per_tick'] * 1000:.1f} ms CPU, "
            f"{stats['wall_ms_per_tick']:.1f} ms wall, "
            f"{stats['transcript_opens_per_tick']:.1f} opens, "
            f"{stats['dir_scans_per_tick']:.1f} scans, "
            f"read {_fmt_bytes(stats['read_bytes_per_tick'])}"
            + (f" (appended {_fmt_bytes(appended)})" if appended else "")
        )
    rows = tick["pane_rows"]
    lines.append(f"{'Terminal.to_dict x' + str(rows['panes']):44} "
                 f"p50 {rows['p50_ms']:.2f} ms, p95 {rows['p95_ms']:.2f} ms")
    for label, item in result["titles"].items():
        lines.append(f"{'read_session_title_now x20, ' + label:44} {item['ms']:.1f} ms, "
                     f"{item['opens']} opens, {item['dir_scans']} scans")
    tl = result["thread_list"]
    lines.append(f"{'thread list x' + str(tl['threads']) + ', cold':44} {tl['cold_ms']:.0f} ms, "
                 f"{tl['cold_opens']} opens")
    lines.append(f"{'thread list x' + str(tl['threads']) + ', warm':44} "
                 f"p50 {tl['warm_p50_ms']:.0f} ms,"
                 f" p95 {tl['warm_p95_ms']:.0f} ms, {tl['warm_opens_per_list']:.0f} opens/list "
                 f"({tl['warm_account_store_opens_per_list']:.0f} of the account store)")
    store = result["store"]
    for phase in ("quiet", "streaming"):
        for name, stats in store[phase].items():
            lines.append(f"{name + ', ' + phase:44} p50 {stats['p50_ms']:.2f} ms, "
                         f"p95 {stats['p95_ms']:.2f} ms (n={stats['n']})")
    lines.append(f"{'append_event, 20 writers':44} {store['events_per_s']:.0f} events/s")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--json", type=Path, help="also write the results here")
    parser.add_argument("--ticks", type=int, default=10, help="sweeps per tick measurement")
    parser.add_argument("--stream-seconds", type=float, default=STREAM_SECONDS)
    parser.add_argument("--keep", action="store_true", help="keep the temp environment")
    args = parser.parse_args(argv)
    root = Path(tempfile.mkdtemp(prefix="dodaios-responsiveness-"))
    try:
        print(f"building {AGENTS} transcripts and {THREADS} threads in {root} ...", flush=True)
        env = build_files(root)
        isolate_process(env)
        with quiet_logs():
            result = run(env, ticks=max(1, args.ticks), stream_seconds=args.stream_seconds)
    finally:
        if not args.keep:
            import shutil

            shutil.rmtree(root, ignore_errors=True)
    print(render(result))
    if args.json:
        args.json.write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(f"wrote {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
