"""Read what coding sessions did, in a process of its own (see ADR-0049, item 19).

The status reader finds a thread's branches and pull requests in the session's
records: the coding CLI's transcript, the thread's own stored tool calls and
its sub-agents' records. Reading them is pure Python over thousands of command
lines. In the serving process that work holds the interpreter, so every click
waits behind it; with about twenty busy agents clicks took seconds
(2026-12-16). Here it runs beside the app instead, and the app only waits for
the small answer, without holding the interpreter.

The app starts this process and talks to it over its standard input and output,
one JSON object per line (:mod:`dodaios.agentic_ide.evidence_worker_client`).
The process ends when its input closes, so it never outlives the app.

A request names one record and sends only the thread's tool calls the worker
has not seen yet: the worker keeps each thread's calls, so a record that grew
costs the app only its new rows. A request whose ``after`` does not match what
the worker holds is answered with ``resend``, and the app sends the whole
record again.

The answer is computed by the same code the app ran before
(:func:`dodaios.agentic_ide.session_branches.local_evidence`), with its caches,
so it says exactly what an in-process read said.
"""

from __future__ import annotations

import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import IO, Any

#: How a frozen build re-enters its own executable as this worker.
FROZEN_FLAG = "--evidence-worker"
#: Bumped whenever a message changes shape; a mismatch ends the worker.
PROTOCOL = 1
#: The only stored event kinds evidence is read from; the rest never cross.
KINDS = frozenset({"tool_call", "tool_result"})
#: Starts a conversation again; every call before it is gone.
CLEARED_KIND = "conversation_cleared"
#: A thread not asked about for this long is forgotten (the app resends it).
IDLE_S = 1800.0
#: Records read side by side, as many as the app's board reads at once.
READERS = 4


@dataclass
class _Thread:
    """One thread's stored tool calls, as far as the app has sent them."""

    events: list[dict[str, Any]] = field(default_factory=list)
    # The app's cursor: the last stored sequence number it has sent.
    after: int = 0
    # Changes whenever ``events`` changes, so an unchanged record is not read again.
    version: int = 0
    used_at: float = field(default_factory=time.monotonic)


def kept(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The events evidence reads, and the clear that drops the ones before it."""
    return [event for event in events if event.get("kind") in KINDS or _clears(event)]


def _clears(event: dict[str, Any]) -> bool:
    return event.get("kind") == CLEARED_KIND


def apply(thread: _Thread, message: dict[str, Any]) -> bool:
    """Add a request's new calls to ``thread``; False when its cursor is not ours."""
    events = message.get("events") or []
    if message.get("full"):
        thread.events = []
    elif int(message.get("after") or 0) != thread.after:
        return False
    if events:
        cleared = max(
            (index for index, event in enumerate(events) if _clears(event)), default=None
        )
        if cleared is not None:
            thread.events = []
            events = events[cleared + 1 :]
        thread.events.extend(event for event in events if event.get("kind") in KINDS)
        thread.version += 1
    elif message.get("full"):
        thread.version += 1
    thread.after = int(message.get("to") or 0)
    return True


def record_from(message: dict[str, Any], thread: _Thread | None) -> Any:
    """The :class:`PaneBranchRecord` a request describes."""
    from dodaios.agentic_ide.session_branches import PaneBranchRecord

    fields = message["record"]
    home = fields.get("home")
    snapshot = list(thread.events) if thread is not None else None
    version = thread.version if thread is not None else 0
    return PaneBranchRecord(
        pane=str(fields.get("pane") or ""),
        history_id=str(fields.get("history_id") or ""),
        folder=str(fields.get("folder") or ""),
        agent=str(fields.get("agent") or ""),
        session_id=str(fields.get("session_id") or ""),
        home=Path(home) if home else None,
        created_branch=str(fields.get("created_branch") or ""),
        started_at=float(fields.get("started_at") or 0),
        events=(lambda: snapshot) if snapshot is not None else None,
        events_stamp=(lambda: version) if snapshot is not None else None,
    )


def found_to_json(found: Any) -> dict[str, Any]:
    payload: dict[str, Any] = asdict(found)
    return payload


class _Worker:
    def __init__(self, out: IO[bytes]) -> None:
        self._out = out
        self._write_lock = threading.Lock()
        self._threads: dict[str, _Thread] = {}
        self._pool = ThreadPoolExecutor(max_workers=READERS, thread_name_prefix="evidence")

    def handle(self, message: dict[str, Any]) -> None:
        number = message.get("id")
        if message.get("op") != "evidence":
            self._send({"id": number, "error": f"unknown op {message.get('op')!r}"})
            return
        thread: _Thread | None = None
        if message.get("own"):
            key = str(message["record"].get("history_id") or "")
            thread = self._threads.get(key)
            if thread is None:
                if not message.get("full"):
                    self._send({"id": number, "resend": True})
                    return
                thread = self._threads[key] = _Thread()
            if not apply(thread, message):
                self._send({"id": number, "resend": True})
                return
            thread.used_at = time.monotonic()
        self._forget_idle()
        # Taken now, in arrival order, so a later request's calls never leak in.
        record = record_from(message, thread)
        self._pool.submit(self._answer, number, record)

    def _answer(self, number: Any, record: Any) -> None:
        from dodaios.agentic_ide import session_branches

        try:
            found = session_branches.local_evidence(record)
        except Exception as exc:  # noqa: BLE001  # broad-except: any reader failure is answered, the app reads it itself then
            self._send({"id": number, "error": f"{type(exc).__name__}: {exc}"})
            return
        self._send({"id": number, "found": found_to_json(found)})

    def _forget_idle(self) -> None:
        now = time.monotonic()
        for key in [key for key, held in self._threads.items() if now - held.used_at > IDLE_S]:
            del self._threads[key]

    def _send(self, reply: dict[str, Any]) -> None:
        line = json.dumps(reply, separators=(",", ":")).encode("utf-8") + b"\n"
        with self._write_lock:
            self._out.write(line)
            self._out.flush()

    def close(self) -> None:
        self._pool.shutdown(wait=True, cancel_futures=True)


def serve(source: IO[bytes], out: IO[bytes]) -> int:
    """Answer requests from ``source`` until it closes."""
    first = source.readline()
    try:
        hello = json.loads(first)
    except ValueError:  # not our app on the other end: exit code 2 says so
        return 2
    if not isinstance(hello, dict) or hello.get("protocol") != PROTOCOL:
        return 2
    worker = _Worker(out)
    worker._send({"ready": True, "protocol": PROTOCOL})
    try:
        for line in source:
            try:
                message = json.loads(line)
            except ValueError:  # a torn line is no request; its caller times out and reads itself
                continue
            if isinstance(message, dict):
                worker.handle(message)
    finally:
        worker.close()
    return 0


def _pipes() -> tuple[IO[bytes], IO[bytes]] | None:
    """The app's two pipes, also in a windowed build that started without streams.

    A windowed executable on Windows can get no ``sys.stdin``/``sys.stdout``
    objects although the app handed it both pipes: they are then taken from
    the process's standard handles directly.
    """
    source = getattr(sys.stdin, "buffer", None)
    out = getattr(sys.stdout, "buffer", None)
    if source is not None and out is not None:
        return source, out
    if sys.platform != "win32":
        return None
    import ctypes
    import msvcrt
    import os

    get = ctypes.windll.kernel32.GetStdHandle
    get.restype = ctypes.c_void_p
    handles = (get(-10), get(-11))  # STD_INPUT_HANDLE, STD_OUTPUT_HANDLE
    if any(handle in (None, 0, ctypes.c_void_p(-1).value) for handle in handles):
        return None
    try:
        return (
            os.fdopen(msvcrt.open_osfhandle(handles[0], os.O_RDONLY), "rb"),
            os.fdopen(msvcrt.open_osfhandle(handles[1], 0), "wb"),
        )
    except OSError:  # no pipes to answer on: main exits with 2, the app reads in process
        return None


def main(argv: list[str] | None = None) -> int:
    del argv  # no options: everything comes over standard input
    pipes = _pipes()
    if pipes is None:
        return 2
    # Only answers go to the app's pipe: a stray print would tear a line.
    if sys.stdout is not None and sys.stderr is not None:
        sys.stdout = sys.stderr
    return serve(*pipes)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
