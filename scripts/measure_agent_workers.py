#!/usr/bin/env python3
"""Measure the IDE chat service, its real turn host, and no-op coding workers.

Run from the checkout with the project's Python environment. The sampler runs
outside the measured process. No desktop, local model or provider login is used.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import platform
import queue
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO
from unittest.mock import patch

import psutil

ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / "tests" / "unit" / "rsi" / "fake_codex.py"
COUNTS = (0, 1, 3, 6)
START_TIMEOUT = 75
BUSY_MARGIN = 8.0
sys.path.insert(0, str(ROOT))


def isolated_env(directory: Path) -> dict[str, str]:
    # Keep only what the OS and interpreter need. The real user's config,
    # provider variables and conversation histories stay outside the trial.
    keep = {"SYSTEMROOT", "WINDIR", "COMSPEC", "PATH", "PATHEXT", "SYSTEMDRIVE", "LANG"}
    home = directory / "home"
    data = directory / "data"
    home.mkdir()
    data.mkdir()
    return {key: value for key, value in os.environ.items() if key.upper() in keep} | {
        "HOME": str(home),
        "USERPROFILE": str(home),
        "APPDATA": str(home),
        "LOCALAPPDATA": str(home),
        "XDG_CONFIG_HOME": str(home),
        "XDG_DATA_HOME": str(home),
        "CODEX_HOME": str(home / "fake-cli"),
        "JARVIS_DATA_DIR": str(data),
        "JARVIS_ISOLATION_ROOT": str(directory),
        "PYTHONIOENCODING": "utf-8",
        "PYTHON_KEYRING_BACKEND": "keyring.backends.fail.Keyring",
    }


async def run_service(count: int, seconds: float, directory: Path) -> None:
    from dodaios.agent_chat import runner_cli, service, turn_host_client
    from dodaios.agent_chat.store import AgentChatStore
    from dodaios.agentic_ide import host_mode

    def reject_provider(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("The benchmark only permits its fake coding worker")

    work_seconds = 0.0

    def fake_argv() -> list[str]:
        # The fake is stdlib-only. Bypass the Windows venv redirector for it.
        interpreter = getattr(sys, "_base_executable", sys.executable)
        return [interpreter, str(WORKER), "benchmark", str(work_seconds)]

    with (
        patch.object(runner_cli, "codex_argv_prefix", fake_argv),
        patch.object(runner_cli, "read_codex_models", return_value=[]),
        patch.object(service, "run_api_turn", reject_provider),
        patch.object(service, "run_brain_turn", reject_provider),
    ):
        host_mode.enable()
        store = AgentChatStore(directory / "chat.sqlite")
        chat = service.AgentChatService(store)
        sessions = [
            chat.create_session(provider="openai-codex", cwd=str(directory), surface="agent")
            for _ in range(count)
        ]
        first_output = {row.session_id: asyncio.Event() for row in sessions}

        def observe(session_id: str, event: dict[str, Any]) -> None:
            if event["kind"] == "assistant_text" and session_id in first_output:
                first_output[session_id].set()

        chat.add_event_listener(observe)

        async def submit() -> list[str]:
            return await asyncio.gather(
                *(chat.send(row.session_id, "Run the benchmark no-op.") for row in sessions)
            )

        async def confirm_done(turns: list[str]) -> None:
            await asyncio.gather(*(chat.wait_turn(row.session_id) for row in sessions))
            for row, turn in zip(sessions, turns, strict=True):
                terminal = store.turn_terminal(row.session_id, turn)
                if terminal is None or terminal["payload"]["status"] != "done":
                    raise RuntimeError(f"No-op turn failed: {terminal}")

        try:
            # Start each session once, so idle includes any lingering host or worker.
            await confirm_done(await submit())
            client = await turn_host_client.get_client(start=False)
            if count and client is None:
                raise RuntimeError("The production turn host did not start")
            host_pid = client.host_pid if client else None
            print(json.dumps({"app_pid": os.getpid(), "host_pid": host_pid}), flush=True)
            if await asyncio.to_thread(sys.stdin.readline) != "busy\n":
                raise RuntimeError("Expected the sampler to request the busy phase")

            work_seconds = seconds + BUSY_MARGIN
            for event in first_output.values():
                event.clear()
            turns = await submit()
            await asyncio.wait_for(
                asyncio.gather(*(event.wait() for event in first_output.values())),
                timeout=30,
            )
            active = sum(chat.is_running(s.session_id) for s in sessions)
            print(json.dumps({"active_sessions": active}), flush=True)
            if await asyncio.to_thread(sys.stdin.readline) != "done\n":
                raise RuntimeError("Expected the sampler to finish the busy phase")
            await confirm_done(turns)
        finally:
            await chat.cancel_all()
            store.close()


@dataclass(frozen=True)
class Reading:
    name: str
    role: str
    parent_pid: int
    cpu_seconds: float
    rss_bytes: int


def process_tree(launcher: psutil.Process, host: psutil.Process | None) -> set[psutil.Process]:
    # Windows may launch the host via WMI outside the app's ancestry. Keep
    # the identified Process objects so psutil can detect PID reuse on kill.
    tree = set()
    for root in (launcher, host):
        if root is None:
            continue
        with suppress(psutil.NoSuchProcess):
            tree.update((root, *root.children(recursive=True)))
    return tree


def trial_host(directory: Path) -> psutil.Process | None:
    """Recover our host for teardown if the service died before reporting its PID."""
    for state in (directory / "home").glob("*/agent_chat/turn_host*.json"):
        with suppress(OSError, ValueError, KeyError, psutil.NoSuchProcess):
            proc = psutil.Process(int(json.loads(state.read_text(encoding="utf-8"))["pid"]))
            args = proc.cmdline()
            if "dodaios.agent_chat.turn_host" in args and str(state) in args:
                return proc
    return None


def snapshot(
    launcher: psutil.Process,
    app_pid: int,
    host: psutil.Process | None,
) -> dict[tuple[int, float], Reading]:
    rows = {}
    for proc in process_tree(launcher, host):
        with suppress(psutil.NoSuchProcess):
            with proc.oneshot():
                if proc.pid == app_pid:
                    role = "dodaios"
                elif proc == host:
                    role = "turn host"
                elif str(WORKER) in proc.cmdline():
                    role = "fake worker"
                elif "dodaios.agent_chat.turn_host" in proc.cmdline():
                    role = "turn host launcher"
                else:
                    role = "other child" if proc.pid != launcher.pid else "python launcher"
                cpu = proc.cpu_times()
                rows[proc.pid, proc.create_time()] = Reading(
                    proc.name(),
                    role,
                    proc.ppid(),
                    cpu.user + cpu.system,
                    proc.memory_info().rss,
                )
    return rows


def summarize(samples: list[tuple[float, dict[tuple[int, float], Reading]]]) -> dict[str, Any]:
    first, last = samples[0][0], samples[-1][0]
    elapsed = last - first
    processes = []
    for identity in sorted(set().union(*(rows for _, rows in samples))):
        observations = [rows[identity] for _, rows in samples if identity in rows]
        end = observations[-1]
        cpu = end.cpu_seconds - observations[0].cpu_seconds
        sustained = len(observations) == len(samples)
        # Weight resident memory by the observed intervals. For an exiting
        # process its last unobserved CPU time is unknown, even if RSS was seen.
        rss = 0.0
        for (start, before), (finish, _) in zip(samples, samples[1:], strict=False):
            if identity in before:
                rss += before[identity].rss_bytes * (finish - start)
        processes.append(
            {
                "pid": identity[0],
                "parent_pid": end.parent_pid,
                "name": end.name,
                "role": end.role,
                "cpu_seconds": cpu,
                "cpu_percent": cpu * 100 / elapsed,
                "mean_rss_mb": rss / elapsed / 1e6,
                "sustained": sustained,
            }
        )
    return {"seconds": elapsed, "samples": len(samples), "processes": processes}


def measure(
    take: Callable[[], dict[tuple[int, float], Reading]],
    seconds: float,
) -> dict[str, Any]:
    samples = [(time.monotonic(), take())]
    deadline = samples[0][0] + seconds
    while True:
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(1.0, remaining))
        now = time.monotonic()
        samples.append((now, take()))
        if now >= deadline:
            return summarize(samples)


def read_signals(stream: TextIO, signals: queue.Queue[str]) -> None:
    for line in stream:
        signals.put(line)
    signals.put("")


def receive(signals: queue.Queue[str]) -> dict[str, Any]:
    while line := signals.get(timeout=START_TIMEOUT):
        if line.startswith("{"):
            return json.loads(line)
    raise RuntimeError("The benchmark service stopped before it was ready")


def check_workers(result: dict[str, Any], count: int, host_pid: int | None) -> None:
    sustained = [row for row in result["processes"] if row["sustained"]]
    workers = [row for row in sustained if row["role"] == "fake worker"]
    if len(workers) != count or any(row["parent_pid"] != host_pid for row in workers):
        raise RuntimeError(f"Expected {count} sustained hosted workers, observed {workers}")


def check_host(result: dict[str, Any], host_pid: int | None) -> None:
    pids = {row["pid"] for row in result["processes"] if row["sustained"]}
    if not any(row["role"] == "dodaios" and row["pid"] in pids for row in result["processes"]):
        raise RuntimeError("The Dodaios process did not survive the measurement window")
    if host_pid is not None and host_pid not in pids:
        raise RuntimeError("The turn host did not survive the measurement window")


def trial(count: int, seconds: float, directory: Path) -> dict[str, Any]:
    from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

    with subprocess.Popen(  # noqa: S603 - fixed entry point and interpreter
        [
            sys.executable,
            str(Path(__file__).resolve()),
            "--service",
            str(count),
            "--seconds",
            str(seconds),
            "--directory",
            str(directory),
        ],
        cwd=ROOT,
        env=isolated_env(directory),
        creationflags=NO_WINDOW_CREATIONFLAGS,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    ) as proc:
        assert proc.stdin is not None and proc.stdout is not None
        launcher = psutil.Process(proc.pid)
        host = None
        signals: queue.Queue[str] = queue.Queue()
        reader = threading.Thread(target=read_signals, args=(proc.stdout, signals), daemon=True)
        reader.start()
        try:
            ready = receive(signals)
            host_pid = ready["host_pid"]
            if host_pid is not None:
                host = psutil.Process(host_pid)

            def take() -> dict[tuple[int, float], Reading]:
                return snapshot(launcher, ready["app_pid"], host)

            time.sleep(2)  # let the completed priming turns release their workers
            idle = measure(take, seconds)
            check_host(idle, host_pid)
            proc.stdin.write("busy\n")
            proc.stdin.flush()
            if receive(signals)["active_sessions"] != count:
                raise RuntimeError("Some sessions never became active")
            busy = measure(take, seconds)
            check_host(busy, host_pid)
            check_workers(busy, count, host_pid)
            proc.stdin.write("done\n")
            proc.stdin.flush()
            if proc.wait(timeout=BUSY_MARGIN + 20) != 0:
                raise RuntimeError("The benchmark service failed before completing the turns")
            return {"sessions": count, "idle": idle, "busy": busy}
        finally:
            # The turn host is designed to survive app exit. Only reap the host
            # and descendants belonging to this disposable trial.
            processes = process_tree(launcher, host or trial_host(directory))
            for child in processes:
                with suppress(psutil.NoSuchProcess):
                    child.kill()
            _, survivors = psutil.wait_procs(processes, timeout=5)
            if survivors:
                raise RuntimeError(
                    f"Trial processes did not exit: {[child.pid for child in survivors]}"
                )
            reader.join(timeout=5)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--counts", type=int, nargs="+", default=COUNTS, choices=COUNTS)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--service", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--directory", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not math.isfinite(args.seconds) or args.seconds <= 0 or args.repeats < 1:
        parser.error("seconds must be finite and positive, and repeats must be positive")
    if args.service is not None:
        directory = args.directory
        if directory is None or os.environ.get("JARVIS_ISOLATION_ROOT") != str(directory):
            parser.error("the internal service requires a disposable benchmark environment")
        asyncio.run(run_service(args.service, args.seconds, directory))
        return

    report: dict[str, Any] = {
        "os": platform.platform(),
        "python": platform.python_version(),
        "logical_cpus": psutil.cpu_count(),
        "trials": [],
    }
    for repeat in range(1, args.repeats + 1):
        counts = args.counts if repeat % 2 else reversed(args.counts)
        for count in counts:
            print(f"Repeat {repeat}/{args.repeats}, {count} sessions", file=sys.stderr, flush=True)
            with tempfile.TemporaryDirectory(prefix="dodaios-agent-bench-") as temp:
                report["trials"].append(trial(count, args.seconds, Path(temp)) | {"repeat": repeat})
            if args.output is not None:
                args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if args.output is None:
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
