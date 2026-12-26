"""Detached SSH CLI execution for POSIX remote computers.

Runs a coding-agent CLI turn inside a detached session on a connected POSIX
computer (Linux, macOS, FreeBSD) so closing Dodaios, putting the laptop to
sleep, or rebooting never interrupts the remote agent. Output streams from
``stdout.log`` and ``stderr.log`` using race-free byte offsets; after a
restart, :func:`attach_detached` replays already-acknowledged lines silently
(matching :class:`~dodaios.agent_chat.turn_host_client.HostedCli`) and emits
every reasoning trace, tool call, sub-agent and answer produced while the
main computer was away.

Windows SSH computers lack POSIX FIFOs and ``setsid`` semantics, so
:func:`spawn_detached` returns ``None`` for them and the caller falls back to
direct :func:`dodaios.agent_chat.remote_cli.spawn`.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import logging
import re
import shlex
import uuid
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final

from dodaios.agent_chat.remote_cli import (
    RemoteCliUnavailable,
    placement_note,
    probe_remote_cli,
    remote_argv,
    remote_env,
)
from dodaios.agent_chat.turn_host_client import HOST_LOST_CODE, _LineStream

log = logging.getLogger(__name__)

#: Folder relative to the remote user's ``$HOME`` holding detached turn logs.
DETACHED_DIR: Final[str] = "jarvis-agents/.turns"
_EOF_SENTINEL: Final[str] = "__DODAIOS_EOF__"
_INLINE_WRITE_CAP: Final[int] = 16_384
_RECONNECT_INITIAL_S: Final[float] = 1.5
_RECONNECT_MAX_S: Final[float] = 15.0
_WRITE_TIMEOUT_S: Final[float] = 15.0
_CONTROL_TIMEOUT_S: Final[float] = 30.0
_FRAME_BYTES: Final[int] = 256 * 1024
# A live, quiet follower sends heartbeats. A wedged channel on an otherwise
# healthy SSH connection must not keep the client waiting forever.
_SILENT_STREAM_S: Final[float] = 75.0


def detached_turn_dir(turn_id: str) -> str:
    """Safe remote path (relative to ``$HOME``) for one detached turn."""
    safe = re.sub(r"[^A-Za-z0-9_.-]", "-", (turn_id or "").strip())[:64] or "turn"
    if safe in {".", ".."}:
        raise ValueError("Invalid detached turn id")
    return f"{DETACHED_DIR}/{safe}"


def worker_script(
    host: Any,
    *,
    turn_dir: str,
    remote_cwd: str,
    argv: Sequence[str],
    env: Mapping[str, str],
    has_initial_stdin: bool,
    keep_stdin: bool,
) -> str:
    """Build the POSIX ``worker.sh`` script executed in its own detached session."""
    from dodaios.computers import remote_os

    quoted_dir = shlex.quote(turn_dir)
    lines = [
        "#!/bin/sh",
        "trap '' HUP",
        "umask 077",
        remote_os.env_preamble(host).rstrip("\n"),
        remote_os._source_agent_env().rstrip("\n"),
        f'd="$HOME"/{quoted_dir}',
        'mkdir -p "$d" 2>/dev/null || exit 96',
        'touch "$d/stdout.log" "$d/stderr.log"',
        # Never record a parent shell's process group in the nohup fallback.
        'printf \'%s\\n\' "$$" > "$d/pid.tmp" && mv -f "$d/pid.tmp" "$d/pid"',
        f"cd -- {shlex.quote(remote_cwd)} || {{"
        ' printf \'97\\n\' > "$d/exit.code.tmp"'
        ' && mv -f "$d/exit.code.tmp" "$d/exit.code"; exit 97; }',
    ]
    for key, value in env.items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            raise ValueError(f"Invalid environment variable name: {key!r}")
        lines.append(f"export {key}={shlex.quote(value)}")
    cmd = shlex.join(argv)
    if keep_stdin:
        lines.extend(
            [
                'rm -f "$d/stdin.fifo" "$d/cli.in"',
                'mkfifo -m 600 "$d/stdin.fifo" "$d/cli.in"',
                "(",
                '  exec 3<>"$d/stdin.fifo"',
                '  exec 4>"$d/cli.in"',
                '  [ -f "$d/stdin.init" ] && cat "$d/stdin.init" >&4',
                "  while IFS= read -r _line <&3; do",
                f'    [ "$_line" = "{_EOF_SENTINEL}" ] && break',
                '    printf \'%s\\n\' "$_line" >&4 || break',
                "  done",
                "  exec 4>&-",
                ") &",
                "_feeder_pid=$!",
                f'{cmd} <"$d/cli.in" >>"$d/stdout.log" 2>>"$d/stderr.log"',
                "_rc=$?",
                'kill -TERM "$_feeder_pid" 2>/dev/null || true',
                'sleep 0.1 2>/dev/null || true',
                'kill -KILL "$_feeder_pid" 2>/dev/null || true',
                'wait "$_feeder_pid" 2>/dev/null || true',
                'rm -f "$d/stdin.fifo" "$d/cli.in"',
            ]
        )
    elif has_initial_stdin:
        lines.extend(
            [
                f'{cmd} <"$d/stdin.init" >>"$d/stdout.log" 2>>"$d/stderr.log"',
                "_rc=$?",
            ]
        )
    else:
        lines.extend(
            [
                f'{cmd} </dev/null >>"$d/stdout.log" 2>>"$d/stderr.log"',
                "_rc=$?",
            ]
        )
    lines.append(
        'printf \'%s\\n\' "$_rc" >"$d/exit.code.tmp" && mv -f "$d/exit.code.tmp" "$d/exit.code"'
    )
    lines.append('exit "$_rc"')
    return "\n".join(line for line in lines if line) + "\n"


def start_detached_script(turn_dir: str) -> str:
    """Launch ``worker.sh`` detached from the SSH session and wait for its PID."""
    quoted_dir = shlex.quote(turn_dir)
    py_setsid = (
        'python3 -c \'import os,sys; os.setsid(); '
        'os.execv("/bin/sh", ["/bin/sh", sys.argv[1]])\' '
        '"$w" </dev/null >/dev/null 2>&1 &\n'
    )
    return (
        f'd="$HOME"/{quoted_dir}\n'
        'w="$d/worker.sh"\n'
        "umask 077\n"
        'mkdir "$d/started" 2>/dev/null || exit 98\n'
        'chmod 700 "$w" 2>/dev/null || true\n'
        'touch "$d/stdout.log" "$d/stderr.log"\n'
        "if command -v setsid >/dev/null 2>&1; then\n"
        '  setsid /bin/sh "$w" </dev/null >/dev/null 2>&1 &\n'
        "elif command -v python3 >/dev/null 2>&1; then\n"
        f"  {py_setsid}"
        "else\n"
        '  nohup /bin/sh "$w" </dev/null >/dev/null 2>&1 &\n'
        "fi\n"
        "i=0\n"
        'while [ "$i" -lt 100 ]; do\n'
        '  if [ -s "$d/pid" ] || [ -f "$d/exit.code" ]; then break; fi\n'
        "  sleep 0.05 2>/dev/null || sleep 1\n"
        "  i=$((i + 1))\n"
        "done\n"
        'if [ -s "$d/pid" ]; then cat "$d/pid"; else echo 0; fi\n'
    )


def follow_script(turn_dir: str, *, stdout_offset: int = 0, stderr_offset: int = 0) -> str:
    """Stream length-framed ``stdout.log`` / ``stderr.log`` chunks until exit."""
    quoted_dir = shlex.quote(turn_dir)
    return (
        f'd="$HOME"/{quoted_dir}\n'
        f"so={max(0, int(stdout_offset))}\n"
        f"se={max(0, int(stderr_offset))}\n"
        "idle=0\n"
        "while :; do\n"
        '  finished=0; [ ! -f "$d/exit.code" ] || finished=1\n'
        "  did=0\n"
        '  if [ -f "$d/stdout.log" ]; then\n'
        '    sz=$(wc -c < "$d/stdout.log" | tr -d " \\t\\r\\n")\n'
        '    if [ -n "$sz" ] && [ "$sz" -gt "$so" ]; then\n'
        "      n=$((sz - so))\n"
        f'      [ "$n" -le {_FRAME_BYTES} ] || n={_FRAME_BYTES}\n'
        '      printf "O %s\\n" "$n"\n'
        '      tail -c "+$((so + 1))" "$d/stdout.log" | head -c "$n"\n'
        "      so=$((so + n))\n"
        "      did=1\n"
        "    fi\n"
        "  fi\n"
        '  if [ -f "$d/stderr.log" ]; then\n'
        '    ez=$(wc -c < "$d/stderr.log" | tr -d " \\t\\r\\n")\n'
        '    if [ -n "$ez" ] && [ "$ez" -gt "$se" ]; then\n'
        "      n=$((ez - se))\n"
        f'      [ "$n" -le {_FRAME_BYTES} ] || n={_FRAME_BYTES}\n'
        '      printf "E %s\\n" "$n"\n'
        '      tail -c "+$((se + 1))" "$d/stderr.log" | head -c "$n"\n'
        "      se=$((se + n))\n"
        "      did=1\n"
        "    fi\n"
        "  fi\n"
        '  if [ "$finished" -eq 1 ]; then\n'
        '    if [ "$did" -eq 0 ]; then\n'
        '      rc=$(cat "$d/exit.code" 2>/dev/null | tr -d " \\t\\r\\n")\n'
        '      printf "X %s\\n" "${rc:-1}"\n'
        "      exit 0\n"
        "    fi\n"
        '  elif [ "$did" -eq 0 ]; then\n'
        '    if [ -s "$d/pid" ]; then\n'
        '      p=$(cat "$d/pid" 2>/dev/null | tr -d " \\t\\r\\n")\n'
        '      if [ -n "$p" ] && ! kill -0 "$p" 2>/dev/null'
        ' && ! kill -0 -- "-$p" 2>/dev/null && [ ! -f "$d/exit.code" ]; then\n'
        '        printf "X -1\\n"\n'
        "        exit 0\n"
        "      fi\n"
        '    elif [ ! -d "$d" ]; then\n'
        '      printf "X -1\\n"\n'
        "      exit 0\n"
        "    fi\n"
        "    idle=$((idle + 1))\n"
        '    if [ "$idle" -ge 60 ]; then echo "H 0"; idle=0; fi\n'
        "    sleep 0.15 2>/dev/null || sleep 1\n"
        "  fi\n"
        "done\n"
    )


async def _read_exact(stream: Any, n: int) -> bytes:
    """Read exactly ``n`` bytes from an SSH or asyncio byte stream."""
    if n <= 0:
        return b""
    readexactly = getattr(stream, "readexactly", None)
    if callable(readexactly):
        data = await readexactly(n)
        return bytes(data)
    buf = bytearray()
    while len(buf) < n:
        chunk = await stream.read(n - len(buf))
        if not chunk:
            raise asyncio.IncompleteReadError(bytes(buf), n)
        buf.extend(chunk)
    return bytes(buf)


class _DetachedStdin:
    """``proc.stdin`` writing to the remote turn's ``stdin.fifo`` over SSH."""

    def __init__(self, proc: DetachedRemoteCliProcess) -> None:
        self._proc = proc
        self._closed = False
        self._pending = bytearray()
        self._lock = asyncio.Lock()
        self._close_task: asyncio.Task[None] | None = None

    def write(self, data: bytes) -> None:
        if not self._closed and data:
            self._pending.extend(data)

    async def drain(self) -> None:
        async with self._lock:
            if not self._pending:
                return
            payload = bytes(self._pending)
            self._pending.clear()
            await self._send_bytes(payload)

    def is_closing(self) -> bool:
        return self._closed or self._proc.returncode is not None

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._proc.detached or self._proc.returncode is not None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            log.debug("remote detached stdin: no running loop to send EOF")
            return
        self._close_task = loop.create_task(self._send_eof(), name="remote-detached-stdin-eof")

    async def _send_bytes(self, data: bytes) -> None:
        from dodaios.computers import remote_os
        from dodaios.computers.service import ComputerError, get_service
        from dodaios.computers.ssh import SshError

        quoted_dir = shlex.quote(self._proc.turn_dir)
        try:
            async with get_service().session(self._proc.computer_id) as opened:
                host = await remote_os.remote_host(self._proc.computer_id, opened)
                if len(data) <= _INLINE_WRITE_CAP:
                    b64 = base64.b64encode(data).decode("ascii")
                    script = (
                        f'd="$HOME"/{quoted_dir}\n'
                        '[ -p "$d/stdin.fifo" ] && [ ! -f "$d/exit.code" ] || exit 0\n'
                        f"printf '%s' {shlex.quote(b64)} | "
                        '(base64 -d 2>/dev/null || base64 -D 2>/dev/null) > "$d/stdin.fifo"\n'
                    )
                    await remote_os.run_script(opened, host, script, timeout_s=_WRITE_TIMEOUT_S)
                    return
                tmp_rel = f"{self._proc.turn_dir}/in-{uuid.uuid4().hex[:8]}.tmp"
                await remote_os.upload_text(
                    opened, host, tmp_rel, data.decode("utf-8", errors="replace"), private=True
                )
                script = (
                    f'd="$HOME"/{quoted_dir}\n'
                    f't="$HOME"/{shlex.quote(tmp_rel)}\n'
                    'if [ -p "$d/stdin.fifo" ] && [ ! -f "$d/exit.code" ]; then '
                    'cat "$t" > "$d/stdin.fifo"; fi\n'
                    'rm -f "$t"\n'
                )
                await remote_os.run_script(opened, host, script, timeout_s=_WRITE_TIMEOUT_S)
        except (ComputerError, SshError, OSError) as exc:
            raise BrokenPipeError(f"Could not write to remote CLI stdin: {exc}") from exc

    async def _send_eof(self) -> None:
        from dodaios.computers import remote_os
        from dodaios.computers.service import ComputerError, get_service
        from dodaios.computers.ssh import SshError

        async with self._lock:
            if self._pending:
                payload = bytes(self._pending)
                self._pending.clear()
                with contextlib.suppress(BrokenPipeError, OSError):
                    await self._send_bytes(payload)
            quoted_dir = shlex.quote(self._proc.turn_dir)
            script = (
                f'd="$HOME"/{quoted_dir}\n'
                '[ -p "$d/stdin.fifo" ] && [ ! -f "$d/exit.code" ] || exit 0\n'
                f"printf '{_EOF_SENTINEL}\\n' > \"$d/stdin.fifo\"\n"
            )
            try:
                async with get_service().session(self._proc.computer_id) as opened:
                    host = await remote_os.remote_host(self._proc.computer_id, opened)
                    await remote_os.run_script(opened, host, script, timeout_s=_WRITE_TIMEOUT_S)
            except (ComputerError, SshError, OSError) as exc:
                log.debug("remote detached stdin EOF skipped for %s: %s", self._proc.turn_dir, exc)


class DetachedRemoteCliProcess:
    """Detached SSH CLI process matching ``HostedCli`` and ``asyncio.subprocess.Process``."""

    hosted = True

    def __init__(
        self,
        *,
        computer_id: str,
        turn_dir: str,
        pid: int,
        meta: dict[str, Any],
        keep_stdin: bool,
        replay_upto: int = 0,
        on_ack: Callable[[int], None] | None = None,
        wake: asyncio.Event | None = None,
    ) -> None:
        self.computer_id = computer_id
        self.turn_dir = turn_dir
        self.pid: int | None = pid or None
        self.meta = dict(meta)
        self.stdout = _LineStream(self._ack_previous)
        self.stdout.replay_upto = max(0, int(replay_upto))
        self.stderr = _LineStream()
        self.stdin: _DetachedStdin | None = _DetachedStdin(self) if keep_stdin else None
        self.stdin_after_result = bool(keep_stdin)
        self.detached = False
        self.handed_over = False
        self.host_lost = False
        self._acked = max(0, int(replay_upto))
        self._on_ack = on_ack
        self._wake = wake
        self._fed = 0
        self._stdout_offset = 0
        self._stderr_offset = 0
        self._out_buf = bytearray()
        self._err_buf = bytearray()
        self._killed = False
        self._exit: asyncio.Future[int] = asyncio.get_running_loop().create_future()
        self._stopping: asyncio.Task[None] | None = None
        self._cleanup_task: asyncio.Task[None] | None = None
        self._pump_task = asyncio.get_running_loop().create_task(
            self._pump(), name=f"remote-detached-{turn_dir.rsplit('/', 1)[-1][:12]}"
        )

    @property
    def returncode(self) -> int | None:
        return self._exit.result() if self._exit.done() else None

    async def wait(self) -> int:
        if self._stopping is not None:
            with contextlib.suppress(Exception):
                await asyncio.shield(self._stopping)
        return await asyncio.shield(self._exit)

    def kill(self) -> None:
        if self._killed or self.returncode is not None:
            return
        self._killed = True
        if self._stopping is None:
            self._stopping = asyncio.get_running_loop().create_task(
                self._stop_remote(), name="remote-detached-stop"
            )

    def detach(self) -> None:
        """Stop reading locally without disturbing the remote CLI process."""
        if self.detached or self.returncode is not None:
            return
        self.detached = True
        self._ack_previous()
        self._pump_task.cancel()
        self.stdout.feed_eof()
        self.stderr.feed_eof()

    def release(self) -> None:
        """Schedule remote turn-directory cleanup once the turn has finished."""
        if self.host_lost or self.detached or self._cleanup_task is not None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            log.debug("remote detached release: no running loop to schedule cleanup")
            return
        self._cleanup_task = loop.create_task(self.cleanup(), name="remote-detached-cleanup")

    async def cleanup(self) -> None:
        """Remove the remote detached turn directory after the turn has ended."""
        if self.detached or self.host_lost or self.returncode is None:
            return
        from dodaios.computers import remote_os
        from dodaios.computers.service import ComputerError, get_service
        from dodaios.computers.ssh import SshError

        script = f'rm -rf -- "$HOME"/{shlex.quote(self.turn_dir)}\n'
        try:
            async with get_service().session(self.computer_id) as opened:
                host = await remote_os.remote_host(self.computer_id, opened)
                await remote_os.run_script(opened, host, script, timeout_s=_CONTROL_TIMEOUT_S)
        except (ComputerError, SshError, OSError) as exc:
            log.debug("remote detached cleanup failed for %s: %s", self.turn_dir, exc)

    def _ack_previous(self) -> None:
        seq = self.stdout.last_seq
        if seq > self._acked:
            self._acked = seq
            if self._on_ack is not None:
                try:
                    self._on_ack(seq)
                except (OSError, RuntimeError, ValueError) as exc:
                    log.debug("remote detached ack callback failed: %s", exc)

    def _append_chunk(self, target: str, data: bytes) -> None:
        buf = self._out_buf if target == "O" else self._err_buf
        buf.extend(data)
        while True:
            idx = buf.find(b"\n")
            if idx < 0:
                break
            raw = bytes(buf[:idx])
            del buf[: idx + 1]
            self._emit_line(target, raw)

    def _emit_line(self, target: str, raw: bytes) -> None:
        text = raw.rstrip(b"\r").decode("utf-8", errors="replace")
        if target == "O":
            self._fed += 1
            self.stdout.feed(self._fed, text)
        else:
            self.stderr.feed(0, text)

    def _flush_buffers(self) -> None:
        if self._out_buf:
            self._emit_line("O", bytes(self._out_buf))
            self._out_buf.clear()
        if self._err_buf:
            self._emit_line("E", bytes(self._err_buf))
            self._err_buf.clear()

    def _on_exit(self, code: int) -> None:
        self._flush_buffers()
        self.stdout.feed_eof()
        self.stderr.feed_eof()
        if not self._exit.done():
            self._exit.set_result(int(code))

    async def _sleep_reconnect(self, delay: float) -> None:
        if self._wake is None:
            await asyncio.sleep(delay)
            return
        if self._wake.is_set():
            self._wake.clear()
            return
        try:
            await asyncio.wait_for(self._wake.wait(), timeout=delay)
            self._wake.clear()
        except TimeoutError:
            log.debug("remote detached reconnect wait elapsed (%.1fs)", delay)

    async def _stream_once(self) -> int | None:
        """Open one SSH follower stream; return exit code on completion else ``None``."""
        from dodaios.computers import remote_os
        from dodaios.computers.service import get_service

        async with get_service().session(self.computer_id) as opened:
            host = await remote_os.remote_host(self.computer_id, opened)
            script = remote_os.env_preamble(host) + follow_script(
                self.turn_dir,
                stdout_offset=self._stdout_offset,
                stderr_offset=self._stderr_offset,
            )
            channel = await asyncio.wait_for(
                opened.conn.create_process(host.script_command(), encoding=None),
                timeout=_CONTROL_TIMEOUT_S,
            )
            try:
                channel.stdin.write(script.encode("utf-8"))
                await asyncio.wait_for(channel.stdin.drain(), timeout=_CONTROL_TIMEOUT_S)
                channel.stdin.write_eof()
                return await self._read_frames(channel.stdout)
            finally:
                with contextlib.suppress(Exception):
                    channel.close()
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(channel.wait_closed(), timeout=5.0)

    async def _read_frames(self, stdout: Any) -> int | None:
        while not self.detached and not self._killed:
            header = await asyncio.wait_for(stdout.readline(), timeout=_SILENT_STREAM_S)
            if not header:
                return None
            parts = header.decode("ascii", errors="replace").strip().split()
            if len(parts) < 2:
                continue
            tag, arg = parts[0], parts[1]
            if tag in ("O", "E"):
                size = int(arg)
                if not 0 < size <= _FRAME_BYTES:
                    raise ValueError("Invalid remote output frame size")
                chunk = await asyncio.wait_for(_read_exact(stdout, size), timeout=_SILENT_STREAM_S)
                if tag == "O":
                    self._stdout_offset += len(chunk)
                else:
                    self._stderr_offset += len(chunk)
                self._append_chunk(tag, chunk)
            elif tag == "X":
                try:
                    return int(arg)
                except ValueError:
                    log.debug(
                        "remote detached turn %s: non-integer exit code %r", self.turn_dir, arg
                    )
                    return -1
        return None

    async def _pump(self) -> None:
        import asyncssh

        from dodaios.computers.service import ComputerError
        from dodaios.computers.ssh import SshError

        delay = _RECONNECT_INITIAL_S
        try:
            while not self.detached and not self._killed and not self._exit.done():
                try:
                    before = self._stdout_offset + self._stderr_offset
                    code = await self._stream_once()
                    if code is not None:
                        self._on_exit(code)
                        return
                    if self._stdout_offset + self._stderr_offset > before:
                        delay = _RECONNECT_INITIAL_S
                except asyncio.CancelledError:
                    raise
                except ComputerError as exc:
                    if exc.status == 404 or exc.kind in {"disabled", "auth", "host_key_changed"}:
                        log.warning(
                            "remote detached turn %s: computer %s unavailable (%s)",
                            self.turn_dir,
                            self.computer_id,
                            exc,
                        )
                        self.host_lost = True
                        self._on_exit(HOST_LOST_CODE)
                        return
                    log.debug(
                        "remote detached turn %s: reconnect in %.1fs (%s)",
                        self.turn_dir,
                        delay,
                        exc,
                    )
                except (
                    SshError, asyncssh.Error, OSError, asyncio.IncompleteReadError, ValueError
                ) as exc:
                    log.debug(
                        "remote detached turn %s: SSH stream dropped, retrying in %.1fs (%s)",
                        self.turn_dir,
                        delay,
                        exc,
                    )
                if self.detached or self._killed:
                    return
                await self._sleep_reconnect(delay)
                delay = min(delay * 1.5, _RECONNECT_MAX_S)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001  # broad-except: top-level follower owns both readers
            log.exception("remote detached follower failed for %s", self.turn_dir)
            self.host_lost = True
            self._on_exit(HOST_LOST_CODE)
        finally:
            if self._killed and not self._exit.done():
                self._on_exit(HOST_LOST_CODE)

    async def _stop_remote(self) -> None:
        from dodaios.computers import remote_os
        from dodaios.computers.service import ComputerError, get_service
        from dodaios.computers.ssh import SshError

        try:
            async with get_service().session(self.computer_id) as opened:
                host = await remote_os.remote_host(self.computer_id, opened)
                stop_cmd = remote_os.stop_script(host, f"{self.turn_dir}/pid")
                await remote_os.run_script(opened, host, stop_cmd, timeout_s=_CONTROL_TIMEOUT_S)
        except (ComputerError, SshError, OSError) as exc:
            log.warning("agent chat: stopping detached remote CLI failed: %s", exc)
        finally:
            if not self._pump_task.done():
                self._pump_task.cancel()
            self._on_exit(HOST_LOST_CODE)


async def spawn_detached(
    computer_id: str,
    *,
    turn_id: str,
    agent_id: str,
    runner: str,
    binary: str,
    argv: Sequence[str],
    local_cwd: str,
    env: dict[str, str],
    stdin_text: str | None,
    keep_stdin: bool,
    meta: dict[str, Any],
    system_prompt_files: dict[str, str] | None = None,
    remote_cwd_override: str = "",
    on_ack: Callable[[int], None] | None = None,
    wake: asyncio.Event | None = None,
) -> tuple[DetachedRemoteCliProcess, dict[str, Any]] | None:
    """Start a detached CLI turn on a POSIX remote computer.

    Returns ``(proc, persisted_state)`` on POSIX hosts, or ``None`` on Windows
    hosts so the caller falls back to direct :func:`remote_cli.spawn`.
    """
    from dodaios.computers import remote_os
    from dodaios.computers.service import ComputerError, get_service
    from dodaios.computers.ssh import SshError

    turn_dir = detached_turn_dir(turn_id)
    try:
        async with get_service().session(computer_id) as opened:
            computer = get_service().get(computer_id)
            host = await remote_os.remote_host(computer_id, opened)
            if host.windows:
                return None
            remote_cwd = await probe_remote_cli(
                opened,
                host,
                computer,
                binary=binary,
                agent_id=agent_id,
                remote_cwd_override=remote_cwd_override,
                timeout_s=_CONTROL_TIMEOUT_S,
            )
            note = placement_note(computer, remote_cwd, tools_connected=False)
            uploaded: dict[str, str] = {}
            for index, (local_path, text) in enumerate((system_prompt_files or {}).items()):
                rel = f"{turn_dir}/prompt-{index}.md"
                await remote_os.upload_text(opened, host, rel, text + note, private=True)
                uploaded[local_path] = f"{host.home}/{rel}"
            command_argv = remote_argv(
                argv,
                binary=binary,
                local_cwd=local_cwd,
                remote_cwd=remote_cwd,
                uploaded_prompt_files=uploaded,
            )
            command_env = remote_env(env)
            if stdin_text is not None:
                await remote_os.upload_text(
                    opened, host, f"{turn_dir}/stdin.init", stdin_text, private=True
                )
            script = worker_script(
                host,
                turn_dir=turn_dir,
                remote_cwd=remote_cwd,
                argv=command_argv,
                env=command_env,
                has_initial_stdin=stdin_text is not None,
                keep_stdin=keep_stdin,
            )
            await remote_os.upload_text(opened, host, f"{turn_dir}/worker.sh", script, private=True)
            started = await remote_os.run_script(
                opened, host, start_detached_script(turn_dir), timeout_s=_CONTROL_TIMEOUT_S
            )
            raw_pid = (started.stdout or "").strip().splitlines()
            pid = int(raw_pid[-1]) if raw_pid and raw_pid[-1].isdigit() else 0
            if started.exit_status != 0 or pid <= 1:
                raise RemoteCliUnavailable(
                    "The computer did not confirm the background agent started. "
                    "Check its connection."
                )
            log.info(
                "agent chat: %s turn %s started detached on %s (pid=%s)",
                runner,
                turn_id,
                computer.name,
                pid or "unknown",
            )
    except (ComputerError, SshError) as exc:
        raise RemoteCliUnavailable(
            f"Could not reach the agent's computer: {exc.message}"
        ) from exc

    persisted: dict[str, Any] = {
        **meta,
        "computer_id": computer_id,
        "turn_dir": turn_dir,
        "remote_cwd": remote_cwd,
        "pid": pid,
        "acked_lines": 0,
    }
    proc = DetachedRemoteCliProcess(
        computer_id=computer_id,
        turn_dir=turn_dir,
        pid=pid,
        meta=persisted,
        keep_stdin=keep_stdin,
        replay_upto=0,
        on_ack=on_ack,
        wake=wake,
    )
    return proc, persisted


def attach_detached(
    state: dict[str, Any],
    *,
    on_ack: Callable[[int], None] | None = None,
    wake: asyncio.Event | None = None,
) -> DetachedRemoteCliProcess:
    """Reattach to a previously spawned detached SSH CLI turn."""
    computer_id = str(state.get("computer_id") or "")
    turn_dir = str(state.get("turn_dir") or "")
    if (
        not computer_id
        or not re.fullmatch(re.escape(DETACHED_DIR) + r"/[A-Za-z0-9._-]{1,64}", turn_dir)
        or turn_dir.rsplit("/", 1)[1] in {".", ".."}
    ):
        raise ValueError("Detached remote turn state is missing computer_id or turn_dir.")
    return DetachedRemoteCliProcess(
        computer_id=computer_id,
        turn_dir=turn_dir,
        pid=int(state.get("pid") or 0),
        meta=dict(state),
        keep_stdin=bool(state.get("keep_stdin")),
        replay_upto=max(0, int(state.get("acked_lines") or 0)),
        on_ack=on_ack,
        wake=wake,
    )


def _persist_detached_state(handle: Any, state: dict[str, Any]) -> None:
    hook = getattr(handle, "on_remote_turn", None)
    if callable(hook):
        try:
            hook("ssh_detached", dict(state))
        except (OSError, RuntimeError, ValueError) as exc:
            log.debug("remote detached on_remote_turn hook failed: %s", exc)


async def spawn_remote_turn(
    handle: Any,
    *,
    placement: tuple[str, str],
    runner: str,
    binary: str,
    plan: Any,
    cwd: Any,
    meta: dict[str, Any],
    is_thread: bool,
    identity: Any = None,
) -> tuple[Any | None, Any | None, str | None]:
    """Sync folder (for threads) and spawn a remote CLI turn over SSH.

    Coding threads on POSIX remote computers run detached via
    :func:`spawn_detached` so closing Dodaios or rebooting does not interrupt
    the remote CLI. Windows remote computers and society agents with MCP tools
    use direct :func:`dodaios.agent_chat.remote_cli.spawn`.
    Returns ``(proc, moved_placement, error_text)``.
    """
    from pathlib import Path

    from dodaios.agent_chat import remote_cli, remote_thread_sync
    from dodaios.agent_chat.runner_cli.plans import _release_plan, remote_binary

    binary = binary or remote_binary(runner, plan)
    if not binary:
        _release_plan(plan)
        return None, None, "This agent has no remote command."
    prompt_files: dict[str, str] = {}
    moved: Any = None
    thread_folder = ""
    if is_thread:
        from dodaios.agentic_ide import remote as ide_remote

        try:
            moved = await remote_thread_sync.send_folder(handle, placement[0], cwd)
        except ide_remote.MoveError as exc:
            log.warning("agent chat: syncing folder to %s failed: %s", placement[0], exc)
            _release_plan(plan)
            return None, None, str(exc)
        thread_folder = moved.remote_folder
        await remote_thread_sync.emit_step(handle, "start", cli=binary)
    if identity is not None and identity.path is not None:
        try:
            prompt_files[str(identity.path)] = await asyncio.to_thread(
                Path(identity.path).read_text, encoding="utf-8"
            )
        except OSError:
            log.warning("agent chat: identity file unreadable for a remote turn")

    tools_disabled = bool(getattr(handle, "tools_disabled", False))
    try:
        if is_thread and not tools_disabled and plan.acp is None:
            initial_stdin = (
                (plan.control_init or "") + plan.stdin_text
                if plan.stdin_text is not None
                else plan.control_init
            )
            full_meta = {
                **meta,
                "placement_agent_id": placement[1],
                "remote_folder": thread_folder,
                "offload_snapshot": getattr(moved, "offload_snapshot", None) if moved else None,
            }
            state_box: dict[str, Any] = {}

            def _on_ack(seq: int) -> None:
                if state_box and seq > int(state_box.get("acked_lines") or 0):
                    state_box["acked_lines"] = seq
                    _persist_detached_state(handle, state_box)

            started = await spawn_detached(
                placement[0],
                turn_id=handle.turn_id,
                agent_id=placement[1],
                runner=runner,
                binary=binary,
                argv=plan.argv,
                local_cwd=str(cwd),
                env=plan.env,
                stdin_text=initial_stdin,
                keep_stdin=plan.keep_stdin,
                meta=full_meta,
                system_prompt_files=prompt_files,
                remote_cwd_override=thread_folder,
                on_ack=_on_ack,
            )
            if started is not None:
                proc, persisted = started
                state_box.update(persisted)
                _persist_detached_state(handle, state_box)
                return proc, remote_thread_sync.DetachedCopy(moved, proc), None
        direct_proc = await remote_cli.spawn(
            placement[0],
            agent_id=placement[1],
            runner=runner,
            binary=binary,
            argv=plan.argv,
            local_cwd=str(cwd),
            env=plan.env,
            system_prompt_files=prompt_files,
            session_id=handle.session.session_id,
            tools_enabled=not is_thread and not tools_disabled,
            remote_cwd_override=thread_folder,
        )
        if plan.acp is not None:
            plan.acp.place_remote(direct_proc.remote_cwd)
        return direct_proc, moved, None
    except RemoteCliUnavailable as exc:
        log.warning("agent chat: remote CLI unavailable on %s: %s", placement[0], exc)
        _release_plan(plan)
        return None, moved, str(exc)

