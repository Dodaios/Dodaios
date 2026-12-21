"""Cross-platform PTY runner for CLIs that require a TTY to start cloud sessions.

Claude Code's ``claude --cloud "<prompt>"`` refuses to start a new cloud
session when stdout/stdin are pipes (it only allows piped ``-p --cloud <id>``
for follow-ups). Running the one-shot creation command inside a wide PTY
(``cols=1000, rows=50``) lets the CLI create the cloud session and print its
``https://claude.ai/code/...`` URL on Windows (ConPTY via ``pywinpty``),
macOS and Linux (``ptyprocess`` or stdlib ``pty.openpty`` fallback).

When the CLI pauses on an interactive startup prompt (folder trust, cloud
environment selection, confirmation), an optional ``on_prompt`` callback lets
the caller render a native Dodaios card and send the chosen keystrokes back
to the PTY stdin.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

log = logging.getLogger("dodaios.agent_chat.runner_cli.cloud_pty")

_PTY_COLS: Final[int] = 1000
_PTY_ROWS: Final[int] = 50
_DSR_QUERY: Final[str] = "\x1b[6n"
_DSR_REPLY: Final[str] = "\x1b[1;1R"
_DEFAULT_PROMPT_IDLE_S: Final[float] = 1.0

_OSC_RE: Final[re.Pattern[str]] = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_CSI_RE: Final[re.Pattern[str]] = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_ESC_RE: Final[re.Pattern[str]] = re.compile(r"\x1b[@-Z\\-_]")


@dataclass(frozen=True)
class PtyPromptAction:
    """Reply returned by an ``on_prompt`` callback to answer a PTY prompt."""

    keys: str = ""
    abort: bool = False
    abort_error: str = ""


PtyPromptCallback = Callable[[str], Awaitable[PtyPromptAction | None]]


class _PtyBuffer:
    """Thread-safe accumulated PTY output with quiet-window tracking."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._chunks: list[str] = []
        self._version = 0
        self._last_output_at = 0.0

    def append(self, chunk: str) -> str:
        with self._lock:
            self._chunks.append(chunk)
            self._version += 1
            self._last_output_at = time.monotonic()
            return "".join(self._chunks)

    def snapshot(self) -> tuple[int, float, str]:
        with self._lock:
            return self._version, self._last_output_at, "".join(self._chunks)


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


def _write_pty_handle(handle: Any, keys: str) -> None:
    if not keys:
        return
    try:
        handle.write(keys)
    except (OSError, EOFError) as exc:
        log.debug("cloud PTY input write skipped: %s", exc)


def _write_posix_master(master: int, keys: str) -> None:
    if not keys:
        return
    try:
        os.write(master, keys.encode("utf-8"))
    except OSError as exc:
        log.debug("cloud POSIX PTY input write skipped: %s", exc)


def _read_pty_handle(
    handle: Any,
    buf: _PtyBuffer,
    url_pattern: re.Pattern[str],
    found_event: threading.Event,
    stop_event: threading.Event,
) -> tuple[int, str]:
    """Blocking read loop for a ``PtyHandle`` (run inside ``asyncio.to_thread``)."""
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
        combined = buf.append(chunk)
        if not found_event.is_set() and _has_complete_url(combined, url_pattern):
            found_event.set()
    _, _, raw = buf.snapshot()
    code = handle.exitstatus
    return (0 if code is None else int(code)), raw


async def _maybe_handle_prompt(
    on_prompt: PtyPromptCallback | None,
    *,
    version: int,
    last_output_at: float,
    raw_text: str,
    prompted_version: int,
    prompt_idle_s: float,
    write_fn: Callable[[str], None],
) -> tuple[int, PtyPromptAction | None]:
    """Invoke ``on_prompt`` once output settles; returns ``(next_prompted_version, action)``."""
    if on_prompt is None or last_output_at <= 0.0 or version == prompted_version:
        return prompted_version, None
    if time.monotonic() - last_output_at < prompt_idle_s:
        return prompted_version, None
    cleaned = strip_terminal_noise(raw_text)
    action = await on_prompt(cleaned)
    if action is None:
        return version, None
    if action.keys:
        write_fn(action.keys)
    return version, action


async def _wait_for_pty_completion(
    reader_task: asyncio.Task[tuple[int, str]],
    handle: Any,
    buf: _PtyBuffer,
    found_event: threading.Event,
    stop_event: threading.Event,
    *,
    cancel: asyncio.Event | None,
    timeout_s: float,
    grace_s: float,
    on_prompt: PtyPromptCallback | None,
    prompt_idle_s: float,
) -> tuple[int, str, str, bool]:
    """Coordinate PTY reader with cancellation, interactive prompts, timeout and early exit."""
    remaining_s = timeout_s
    last_tick = time.monotonic()
    found_at: float | None = None
    prompted_version = -1

    while not reader_task.done():
        if cancel is not None and cancel.is_set():
            stop_event.set()
            _safe_terminate(handle)
            await asyncio.gather(reader_task, return_exceptions=True)
            return -1, "", "", True

        now = time.monotonic()
        remaining_s -= max(0.0, now - last_tick)
        last_tick = now

        if found_event.is_set():
            if found_at is None:
                found_at = now
            elif now - found_at >= grace_s:
                stop_event.set()
                _safe_terminate(handle)
                _, raw = await reader_task
                return 0, raw, "", False
        elif on_prompt is not None:
            version, last_out, raw_text = buf.snapshot()
            prompted_version, action = await _maybe_handle_prompt(
                on_prompt,
                version=version,
                last_output_at=last_out,
                raw_text=raw_text,
                prompted_version=prompted_version,
                prompt_idle_s=prompt_idle_s,
                write_fn=lambda keys: _write_pty_handle(handle, keys),
            )
            # Exclude human thinking time from the PTY startup timeout.
            last_tick = time.monotonic()
            if action is not None and action.abort:
                stop_event.set()
                _safe_terminate(handle)
                await asyncio.gather(reader_task, return_exceptions=True)
                _, _, latest_raw = buf.snapshot()
                if action.abort_error:
                    return -1, latest_raw, action.abort_error, False
                return -1, latest_raw, "", True

        if found_at is None and remaining_s <= 0.0:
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
    on_prompt: PtyPromptCallback | None,
    prompt_idle_s: float,
) -> tuple[int, str, str, bool]:
    """Zero-dependency POSIX ``pty.openpty()`` fallback for headless servers."""
    import sys

    if sys.platform == "win32":
        return -1, "", "POSIX PTY fallback is unavailable on Windows.", False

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
            master,
            proc,
            url_pattern,
            cancel=cancel,
            timeout_s=timeout_s,
            grace_s=grace_s,
            on_prompt=on_prompt,
            prompt_idle_s=prompt_idle_s,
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
    on_prompt: PtyPromptCallback | None,
    prompt_idle_s: float,
) -> tuple[int, str, str, bool]:
    buf = _PtyBuffer()
    tail = ""
    found_at: float | None = None
    remaining_s = timeout_s
    last_tick = time.monotonic()
    prompted_version = -1

    while True:
        if cancel is not None and cancel.is_set():
            proc.kill()
            await proc.wait()
            return -1, "", "", True
        chunk = _read_nonblocking_fd(master)
        if chunk:
            window = tail + chunk
            if _DSR_QUERY in window:
                _write_posix_master(master, _DSR_REPLY)
            tail = window[-3:]
            combined = buf.append(chunk)
            if found_at is None and _has_complete_url(combined, url_pattern):
                found_at = time.monotonic()
        if proc.returncode is not None:
            break

        now = time.monotonic()
        remaining_s -= max(0.0, now - last_tick)
        last_tick = now

        if found_at is not None and now - found_at >= grace_s:
            proc.kill()
            await proc.wait()
            _, _, raw = buf.snapshot()
            return 0, raw, "", False
        if found_at is None and on_prompt is not None:
            version, last_out, raw_text = buf.snapshot()
            prompted_version, action = await _maybe_handle_prompt(
                on_prompt,
                version=version,
                last_output_at=last_out,
                raw_text=raw_text,
                prompted_version=prompted_version,
                prompt_idle_s=prompt_idle_s,
                write_fn=lambda keys: _write_posix_master(master, keys),
            )
            last_tick = time.monotonic()
            if action is not None and action.abort:
                proc.kill()
                await proc.wait()
                _, _, latest_raw = buf.snapshot()
                if action.abort_error:
                    return -1, latest_raw, action.abort_error, False
                return -1, latest_raw, "", True
        if found_at is None and remaining_s <= 0.0:
            proc.kill()
            await proc.wait()
            return -1, "", f"Timed out after {int(timeout_s)}s.", False
        await asyncio.sleep(0.05)

    _, _, raw = buf.snapshot()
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
    on_prompt: PtyPromptCallback | None = None,
    prompt_idle_s: float = _DEFAULT_PROMPT_IDLE_S,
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
                on_prompt=on_prompt,
                prompt_idle_s=prompt_idle_s,
            )
        return (
            -1,
            "",
            "Starting a new Claude Cloud session on Windows requires pywinpty "
            "(included in the desktop install).",
            False,
        )

    buf = _PtyBuffer()
    found_event = threading.Event()
    stop_event = threading.Event()
    reader_task = asyncio.create_task(
        asyncio.to_thread(_read_pty_handle, handle, buf, url_pattern, found_event, stop_event)
    )
    return await _wait_for_pty_completion(
        reader_task,
        handle,
        buf,
        found_event,
        stop_event,
        cancel=cancel,
        timeout_s=timeout_s,
        grace_s=grace_s,
        on_prompt=on_prompt,
        prompt_idle_s=prompt_idle_s,
    )
