"""Cross-platform PTY runner for CLIs that require a TTY to start cloud sessions.

Claude Code's ``claude --cloud "<prompt>"`` refuses to start a new cloud
session when stdout/stdin are pipes (it only allows piped ``-p --cloud <id>``
for follow-ups). Running the one-shot creation command inside a wide PTY
(``cols=1000, rows=50``) lets the CLI create the cloud session and print its
``https://claude.ai/code/...`` URL on Windows (ConPTY via ``pywinpty``),
macOS and Linux (``ptyprocess`` or stdlib ``pty.openpty`` fallback).
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Final

log = logging.getLogger("dodaios.agent_chat.runner_cli.cloud_pty")

_PTY_COLS: Final[int] = 1000
_PTY_ROWS: Final[int] = 50
_DSR_QUERY: Final[str] = "\x1b[6n"
_DSR_REPLY: Final[str] = "\x1b[1;1R"

_OSC_RE: Final[re.Pattern[str]] = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_CSI_RE: Final[re.Pattern[str]] = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_ESC_RE: Final[re.Pattern[str]] = re.compile(r"\x1b[@-Z\\-_]")


def strip_terminal_noise(text: str) -> str:
    """Strip OSC, CSI, lone ESC sequences and CR line-overwrites from PTY output."""
    if not text:
        return ""
    cleaned = _OSC_RE.sub("", text)
    cleaned = _CSI_RE.sub("", cleaned)
    cleaned = _ESC_RE.sub("", cleaned)
    cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")
    return cleaned


def _has_complete_url(raw_buf: str, url_pattern: re.Pattern[str]) -> bool:
    """True once ``url_pattern`` matches a URL terminated by whitespace/newline."""
    cleaned = strip_terminal_noise(raw_buf)
    m = url_pattern.search(cleaned)
    return bool(m and m.end() < len(cleaned))


def _windows_pty_argv(argv: list[str]) -> list[str]:
    """Wrap ``.cmd``/``.bat`` shims with ``cmd.exe /c`` for Windows ConPTY."""
    if os.name == "nt" and argv and argv[0].lower().endswith((".cmd", ".bat")):
        comspec = os.environ.get("COMSPEC") or "cmd.exe"
        return [comspec, "/c", *argv]
    return list(argv)


def _reply_dsr(handle: Any, tail: str, chunk: str) -> str:
    """Reply to ``ESC[6n`` cursor-position queries so Windows ConPTY never stalls."""
    window = tail + chunk
    if _DSR_QUERY in window:
        try:
            handle.write(_DSR_REPLY)
        except (OSError, EOFError) as exc:
            log.debug("cloud PTY DSR reply skipped: %s", exc)
    return window[-3:]


def _read_pty_handle(
    handle: Any,
    url_pattern: re.Pattern[str],
    found_event: threading.Event,
    stop_event: threading.Event,
) -> tuple[int, str]:
    """Blocking read loop for a ``PtyHandle`` (run inside ``asyncio.to_thread``)."""
    chunks: list[str] = []
    tail = ""
    while not stop_event.is_set():
        try:
            chunk = handle.read(4096)
        except EOFError:
            log.debug("cloud PTY reached EOF")
            break
        except OSError as exc:
            log.debug("cloud PTY read ended: %s", exc)
            break
        if not chunk:
            if not handle.isalive():
                break
            time.sleep(0.02)
            continue
        tail = _reply_dsr(handle, tail, chunk)
        chunks.append(chunk)
        if not found_event.is_set() and _has_complete_url("".join(chunks), url_pattern):
            found_event.set()
    raw = "".join(chunks)
    code = handle.exitstatus
    return (0 if code is None else int(code)), raw


async def _wait_for_pty_completion(
    reader_task: asyncio.Task[tuple[int, str]],
    handle: Any,
    found_event: threading.Event,
    stop_event: threading.Event,
    *,
    cancel: asyncio.Event | None,
    timeout_s: float,
    grace_s: float,
) -> tuple[int, str, str, bool]:
    """Coordinate PTY reader with cancellation, timeout and attached-TUI early exit."""
    deadline = asyncio.get_running_loop().time() + timeout_s
    found_at: float | None = None
    while not reader_task.done():
        if cancel is not None and cancel.is_set():
            stop_event.set()
            _safe_terminate(handle)
            await asyncio.gather(reader_task, return_exceptions=True)
            return -1, "", "", True
        now = asyncio.get_running_loop().time()
        if found_event.is_set():
            if found_at is None:
                found_at = now
            elif now - found_at >= grace_s:
                stop_event.set()
                _safe_terminate(handle)
                _, raw = await reader_task
                return 0, raw, "", False
        if now >= deadline:
            stop_event.set()
            _safe_terminate(handle)
            await asyncio.gather(reader_task, return_exceptions=True)
            return -1, "", f"Timed out after {int(timeout_s)}s.", False
        await asyncio.sleep(0.05)
    code, raw = reader_task.result()
    return (0 if found_event.is_set() else code), raw, "", False


def _safe_terminate(handle: Any) -> None:
    try:
        if handle.isalive():
            handle.terminate(force=True)
    except (OSError, RuntimeError) as exc:
        log.debug("cloud PTY terminate skipped: %s", exc)


async def _run_posix_openpty(
    argv: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    url_pattern: re.Pattern[str],
    cancel: asyncio.Event | None,
    timeout_s: float,
    grace_s: float,
) -> tuple[int, str, str, bool]:
    """Zero-dependency POSIX ``pty.openpty()`` fallback for headless servers."""
    import fcntl
    import pty
    import struct
    import termios

    master, slave = pty.openpty()
    try:
        fcntl.ioctl(
            slave,
            termios.TIOCSWINSZ,
            struct.pack("HHHH", _PTY_ROWS, _PTY_COLS, 0, 0),
        )
        os.set_blocking(master, False)
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(cwd),
            env=env,
            stdin=slave,
            stdout=slave,
            stderr=slave,
            start_new_session=True,
        )
    except OSError as exc:
        log.debug("cloud POSIX PTY spawn failed: %s", exc)
        os.close(master)
        os.close(slave)
        return -1, "", str(exc), False
    os.close(slave)
    try:
        return await _drain_posix_master(
            master, proc, url_pattern, cancel=cancel, timeout_s=timeout_s, grace_s=grace_s
        )
    finally:
        try:
            os.close(master)
        except OSError as exc:
            log.debug("cloud PTY master close skipped: %s", exc)


async def _drain_posix_master(
    master: int,
    proc: asyncio.subprocess.Process,
    url_pattern: re.Pattern[str],
    *,
    cancel: asyncio.Event | None,
    timeout_s: float,
    grace_s: float,
) -> tuple[int, str, str, bool]:
    chunks: list[str] = []
    tail = ""
    found_at: float | None = None
    deadline = asyncio.get_running_loop().time() + timeout_s
    while True:
        if cancel is not None and cancel.is_set():
            proc.kill()
            await proc.wait()
            return -1, "", "", True
        chunk = _read_nonblocking_fd(master)
        if chunk:
            window = tail + chunk
            if _DSR_QUERY in window:
                try:
                    os.write(master, _DSR_REPLY.encode("utf-8"))
                except OSError as exc:
                    log.debug("cloud POSIX PTY DSR reply skipped: %s", exc)
            tail = window[-3:]
            chunks.append(chunk)
            if found_at is None and _has_complete_url("".join(chunks), url_pattern):
                found_at = asyncio.get_running_loop().time()
        if proc.returncode is not None:
            break
        now = asyncio.get_running_loop().time()
        if found_at is not None and now - found_at >= grace_s:
            proc.kill()
            await proc.wait()
            return 0, "".join(chunks), "", False
        if now >= deadline:
            proc.kill()
            await proc.wait()
            return -1, "", f"Timed out after {int(timeout_s)}s.", False
        await asyncio.sleep(0.05)
    raw = "".join(chunks)
    code = 0 if found_at is not None else (proc.returncode or 0)
    return code, raw, "", False


def _read_nonblocking_fd(fd: int) -> str:
    try:
        data = os.read(fd, 4096)
    except OSError as exc:
        log.debug("cloud POSIX PTY read idle/ended: %s", exc)
        return ""
    return data.decode("utf-8", errors="replace") if data else ""


async def run_pty_for_url(
    argv: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    url_pattern: re.Pattern[str],
    cancel: asyncio.Event | None = None,
    timeout_s: float = 120.0,
    grace_s: float = 0.8,
) -> tuple[int, str, str, bool]:
    """Run ``argv`` inside a wide cross-platform PTY until exit or URL capture."""
    from dodaios.terminal.backend import make_pty_backend

    pty_env = dict(env)
    pty_env.setdefault("TERM", "xterm-256color")
    pty_argv = _windows_pty_argv(argv)
    try:
        handle = make_pty_backend().spawn(
            argv=tuple(pty_argv),
            cwd=str(cwd),
            cols=_PTY_COLS,
            rows=_PTY_ROWS,
            env=pty_env,
        )
    except RuntimeError as exc:
        if os.name != "nt":
            log.debug("make_pty_backend unavailable (%s); falling back to pty.openpty", exc)
            return await _run_posix_openpty(
                pty_argv,
                cwd=cwd,
                env=pty_env,
                url_pattern=url_pattern,
                cancel=cancel,
                timeout_s=timeout_s,
                grace_s=grace_s,
            )
        return (
            -1,
            "",
            "Starting a new Claude Cloud session on Windows requires pywinpty "
            "(included in the desktop install).",
            False,
        )

    found_event = threading.Event()
    stop_event = threading.Event()
    reader_task = asyncio.create_task(
        asyncio.to_thread(_read_pty_handle, handle, url_pattern, found_event, stop_event)
    )
    return await _wait_for_pty_completion(
        reader_task,
        handle,
        found_event,
        stop_event,
        cancel=cancel,
        timeout_s=timeout_s,
        grace_s=grace_s,
    )
