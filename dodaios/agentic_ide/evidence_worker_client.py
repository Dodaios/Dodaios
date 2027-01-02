"""The app's side of the evidence worker (see :mod:`dodaios.agentic_ide.evidence_worker`).

:func:`enable` makes :func:`dodaios.agentic_ide.session_branches._evidence` ask
the worker. Nothing starts then: the worker process starts on the first read,
which runs in a background thread, never on the boot path. The calling thread
waits on a pipe for the answer, which holds no interpreter lock, so the
serving loop keeps answering clicks while the worker reads.

For a thread's own record only the rows the worker has not seen are read
from the store and sent, so a record that grew costs this process its new rows.

Whenever the worker cannot answer (it would not start, it died, it took too
long, it reported an error) the read happens in this process as before: a
slow answer is better than a wrong one. A worker that died is started again on
a later read, at most once every :data:`RESTART_PAUSE_S`.
"""

from __future__ import annotations

import itertools
import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from pathlib import Path
from typing import IO, Any

from loguru import logger

from dodaios.agentic_ide import evidence_worker, session_branches
from dodaios.agentic_ide.session_branches import CreatedBranch, PaneBranchRecord, _Found
from dodaios.agentic_ide.session_pull_requests import Mention

#: The worker's ``python -m`` module.
MODULE = "dodaios.agentic_ide.evidence_worker"
#: A read that takes longer is read in this process instead, and the worker
#: is started again: a cold read of a large transcript takes seconds, not this.
ANSWER_TIMEOUT_S = 120.0
START_TIMEOUT_S = 30.0
#: The shortest time between two starts of the worker.
RESTART_PAUSE_S = 30.0
#: A worker that never came up this often in a row is not tried again until
#: the app restarts: every read happens in this process then, as before.
MAX_FAILED_STARTS = 3


def found_from_json(payload: dict[str, Any]) -> _Found:
    """The :class:`_Found` the worker sent, in the types the reader uses."""
    return _Found(
        candidates=[CreatedBranch(**made) for made in payload.get("candidates") or ()],
        worked=[(str(folder), float(at)) for folder, at in payload.get("worked") or ()],
        pull_requests=[
            Mention(
                repo=str(mention["repo"]),
                number=int(mention["number"]),
                spans=tuple((float(a), float(b)) for a, b in mention.get("spans") or ()),
                updates=tuple((str(head), float(at)) for head, at in mention.get("updates") or ()),
            )
            for mention in payload.get("pull_requests") or ()
        ],
        opening_times=tuple(float(at) for at in payload.get("opening_times") or ()),
        single_pr_calls=tuple(
            (str(repo), int(number), float(a), float(b))
            for repo, number, a, b in payload.get("single_pr_calls") or ()
        ),
    )


def worker_argv() -> list[str]:
    """How to start the worker: a frozen build re-enters its own executable."""
    from dodaios.core.frozen import is_frozen

    if is_frozen():
        return [sys.executable, evidence_worker.FROZEN_FLAG]
    return [sys.executable, "-m", MODULE]


def _log_path() -> Path:
    from dodaios.core.instance import current_instance
    from dodaios.core.paths import user_data_dir

    suffix = current_instance().state_file_suffix
    return user_data_dir() / "logs" / f"evidence_worker{suffix}.log"


def _log_file(path: Path | None) -> IO[bytes] | int:
    """Where the worker's own log goes: the app's log folder, else nowhere."""
    try:
        path = path or _log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > 5_000_000:
            path.unlink()
        return path.open("ab")
    except OSError as exc:
        logger.debug("Evidence worker: no log file ({})", exc)
        return subprocess.DEVNULL


class EvidenceWorker:
    """One worker process, started when first needed and again after it died."""

    def __init__(self, argv: list[str] | None = None, *, log_path: Path | None = None) -> None:
        self._argv = argv
        self._log_path = log_path
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._pending: dict[int, Future[dict[str, Any]]] = {}
        self._ids = itertools.count(1)
        # The last stored sequence number sent per thread, for the running worker.
        self._sent: dict[str, int] = {}
        self._started_at = float("-inf")
        self._failed_starts = 0
        self._closed = False

    # ------------------------------------------------------------ lifecycle
    def _running(self) -> subprocess.Popen[bytes] | None:
        """The live worker, started if needed; holds ``self._lock``."""
        proc = self._proc
        if proc is not None and proc.poll() is None:
            return proc
        if self._closed or self._failed_starts >= MAX_FAILED_STARTS:
            return None
        if time.monotonic() - self._started_at < RESTART_PAUSE_S:
            return None
        self._started_at = time.monotonic()
        self._proc = None
        self._sent.clear()
        started = self._start()
        if started is None:
            self._failed_starts += 1
            if self._failed_starts >= MAX_FAILED_STARTS:
                logger.warning(
                    "Evidence worker failed to start {} times; reading in this process "
                    "until the app restarts",
                    self._failed_starts,
                )
        else:
            self._failed_starts = 0
        return started

    def _start(self) -> subprocess.Popen[bytes] | None:
        import dodaios
        from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

        env = dict(os.environ)
        package_root = str(Path(dodaios.__file__).resolve().parent.parent)
        env["PYTHONPATH"] = os.pathsep.join(
            part for part in (package_root, env.get("PYTHONPATH", "")) if part
        )
        env["PYTHONIOENCODING"] = "utf-8"
        log = _log_file(self._log_path)
        try:
            proc = subprocess.Popen(  # noqa: S603 - our own interpreter and module
                self._argv or worker_argv(),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=log,
                env=env,
                cwd=package_root,
                creationflags=NO_WINDOW_CREATIONFLAGS,
            )
        except OSError as exc:
            logger.warning("Evidence worker could not start, reading in this process: {}", exc)
            return None
        finally:
            if not isinstance(log, int):
                log.close()
        assert proc.stdin is not None and proc.stdout is not None
        try:
            hello = json.dumps({"protocol": evidence_worker.PROTOCOL}).encode("utf-8")
            proc.stdin.write(hello + b"\n")
            proc.stdin.flush()
        except OSError as exc:
            logger.warning("Evidence worker did not take its first message: {}", exc)
            proc.kill()
            return None
        ready: Future[dict[str, Any]] = Future()
        threading.Thread(
            target=self._read_replies, args=(proc, ready), name="evidence-worker-replies",
            daemon=True,
        ).start()
        try:
            ready.result(timeout=START_TIMEOUT_S)
        except (FutureTimeout, RuntimeError) as exc:
            logger.warning("Evidence worker did not come up, reading in this process: {}", exc)
            proc.kill()
            return None
        self._proc = proc
        logger.info("Evidence worker started (pid {})", proc.pid)
        return proc

    def _read_replies(self, proc: subprocess.Popen[bytes], ready: Future[dict[str, Any]]) -> None:
        """Hand each answer to the read waiting for it, until the worker ends."""
        assert proc.stdout is not None
        for line in proc.stdout:
            try:
                reply = json.loads(line)
            except ValueError:
                logger.debug("Evidence worker: a torn answer line was dropped")
                continue
            if not isinstance(reply, dict):
                continue
            if reply.get("ready"):
                ready.set_result(reply)
                continue
            with self._lock:
                waiting = self._pending.pop(reply.get("id"), None)  # type: ignore[arg-type]
            if waiting is not None:
                waiting.set_result(reply)
        if not ready.done():
            ready.set_exception(RuntimeError("the worker ended before it was ready"))
        with self._lock:
            if self._proc is proc:
                self._proc = None
            orphans, self._pending = self._pending, {}
        for waiting in orphans.values():
            waiting.set_result({"error": "the worker ended"})
        if not self._closed:
            logger.warning(
                "Evidence worker ended (exit {}); reads happen here until it is back",
                proc.poll(),
            )

    def close(self) -> None:
        with self._lock:
            self._closed = True
            proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            assert proc.stdin is not None
            proc.stdin.close()  # the worker ends when its input does
            proc.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):  # it would not end on its own: ended here
            proc.kill()

    # ----------------------------------------------------------------- reads
    def evidence(self, record: PaneBranchRecord) -> _Found | None:
        """The record's evidence as the worker read it; None to read it here."""
        reply = self._ask(record, full=False)
        if reply is not None and reply.get("resend"):
            reply = self._ask(record, full=True)
        if reply is None:
            return None
        if "found" not in reply:
            logger.debug("Evidence worker could not read {}: {}", record.history_id, reply)
            return None
        try:
            return found_from_json(reply["found"])
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("Evidence worker sent an answer of the wrong shape: {}", exc)
            return None

    def _ask(self, record: PaneBranchRecord, *, full: bool) -> dict[str, Any] | None:
        waiting: Future[dict[str, Any]] = Future()
        with self._lock:
            proc = self._running()
            if proc is None or proc.stdin is None:
                return None
            number = next(self._ids)
            message = self._message(record, number, full=full)
            if message is None:
                return None
            self._pending[number] = waiting
            try:
                proc.stdin.write(message)
                proc.stdin.flush()
            except OSError:  # the worker is gone; the reply thread logs it, this read is local
                self._pending.pop(number, None)
                return None
        try:
            return waiting.result(timeout=ANSWER_TIMEOUT_S)
        except FutureTimeout:
            logger.warning(
                "Evidence worker took over {:.0f} s for {}; it is started again",
                ANSWER_TIMEOUT_S,
                record.history_id,
            )
            with self._lock:
                self._pending.pop(number, None)
                if self._proc is proc:
                    proc.kill()
            return None

    def _message(self, record: PaneBranchRecord, number: int, *, full: bool) -> bytes | None:
        """The request line, with the thread's calls the worker lacks; holds ``self._lock``."""
        message: dict[str, Any] = {
            "id": number,
            "op": "evidence",
            "record": {
                "pane": record.pane,
                "history_id": record.history_id,
                "folder": record.folder,
                "agent": record.agent,
                "session_id": record.session_id,
                "home": str(record.home) if record.home is not None else None,
                "created_branch": record.created_branch,
                "started_at": record.started_at,
            },
            "own": record.events is not None,
        }
        if record.events is not None:
            key = record.history_id
            follow = record.events_after
            full = full or follow is None or key not in self._sent
            after = 0 if full else self._sent[key]
            try:
                events = follow(after) if follow is not None else record.events()
                seqs = [event["seq"] for event in events if isinstance(event.get("seq"), int)]
                if follow is not None and len(seqs) != len(events):
                    # Rows without their number cannot be followed: send all of them.
                    follow, full = None, True
                    events = record.events() if after else events
            except Exception as exc:  # noqa: BLE001  # broad-except: a store read of any kind failing leaves the read local
                logger.debug("Evidence worker: record of {} unreadable: {}", key, exc)
                return None
            to = max(seqs, default=after) if follow is not None else 0
            message.update(
                {"full": full, "after": after, "to": to, "events": evidence_worker.kept(events)}
            )
            if follow is not None:
                self._sent[key] = to
            else:
                self._sent.pop(key, None)
        try:
            return json.dumps(message, separators=(",", ":")).encode("utf-8") + b"\n"
        except (TypeError, ValueError) as exc:
            logger.debug("Evidence worker: record of {} cannot be sent: {}", record.history_id, exc)
            return None


_shared: EvidenceWorker | None = None
_shared_lock = threading.Lock()


def enable(argv: list[str] | None = None, *, log_path: Path | None = None) -> None:
    """Read evidence in a worker process from now on. Starts nothing yet."""
    global _shared
    with _shared_lock:
        if _shared is None:
            _shared = EvidenceWorker(argv, log_path=log_path)
        session_branches.offload = _shared.evidence


def disable() -> None:
    """Read in this process again and end the worker."""
    global _shared
    with _shared_lock:
        worker, _shared = _shared, None
        session_branches.offload = None
    if worker is not None:
        worker.close()


__all__ = ["EvidenceWorker", "disable", "enable", "found_from_json", "worker_argv"]
