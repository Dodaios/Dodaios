"""Hand a local conversation to the official interactive Google client."""

from __future__ import annotations

import asyncio
import json
import os
import re
import tempfile
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from dodaios.agentic_ide.screen import ScreenBuffer
from dodaios.agentic_ide.terminal_input import TerminalQueryResponder
from dodaios.agentic_ide.transcript import strip_ansi
from dodaios.terminal.pty_manager import PtyManager

_START_TIMEOUT = 45.0
_TIER = re.compile(r"(?:google ai )?(?:plus|pro|ultra(?:\s*\(?\d+x\)?)?)", re.I)
_OS_ENV = frozenset(
    """
    path pathext home userprofile username user userdomain logname homedrive homepath
    appdata localappdata programdata public programfiles programfiles(x86) commonprogramfiles
    commonprogramfiles(x86) systemroot systemdrive windir comspec temp tmp tmpdir os
    processor_architecture number_of_processors allusersprofile lang lc_all lc_ctype shell
    display wayland_display xauthority xdg_runtime_dir xdg_config_home xdg_data_home
    xdg_cache_home dbus_session_bus_address pulse_server pulse_source pulse_sink pipewire_remote
""".split()
)


def _client_env() -> dict[str, str]:
    # Keep desktop audio and the OS login available without inheriting provider
    # keys, Cloud project selectors or alternate model endpoints.
    env = {k: v for k, v in os.environ.items() if k.lower() in _OS_ENV}
    env.update(TERM="xterm-256color", COLORTERM="truecolor")
    mic = os.environ.get("ANTIGRAVITY_MIC", "")
    if re.fullmatch(r"(?:127\.0\.0\.1|localhost|\[::1\]):\d{1,5}", mic):
        env["ANTIGRAVITY_MIC"] = mic
    return env


def _settings(root: Path, harness: Any | None = None) -> Path:
    # The documented statusLine receives account tier and quota on stdin.
    # Stop writing snapshots before opening the microphone.
    # Commands run in our empty conversation directory. Relative names keep
    # user paths out of the shell and work with the Windows CLI's quoting.
    if os.name == "nt":
        command = (
            r"if exist ..\account.json.checking (more > ..\account.json.tmp "
            r"&& move /Y ..\account.json.tmp ..\account.json >nul)"
        )
    else:
        command = (
            "if test -f ../account.json.checking; then cat > ../account.json.tmp "
            "&& mv -f ../account.json.tmp ../account.json; fi"
        )
    options = {
        "useG1Credits": False,
        "modelProvider": "",
        "agentMode": "plan",
        "toolPermission": "strict",
        "allowNonWorkspaceAccess": False,
        "statusLine": {"type": "command", "enabled": True, "command": command},
    }
    if harness is not None:
        harness.configure(root / "conversation", options)
    path = root / "session-settings.json"
    path.write_text(json.dumps(options), encoding="utf-8")
    return path


def _entitlement(path: Path) -> str:
    try:
        data = json.loads(path.read_bytes())
    except (FileNotFoundError, PermissionError, ValueError):
        # The first snapshot may not exist yet or may be getting replaced.
        return "checking"
    if not isinstance(data, dict) or data.get("agent_state") != "idle":
        return "checking"
    tier = data.get("plan_tier")
    if not tier:
        return "checking"
    if not isinstance(tier, str) or not _TIER.fullmatch(tier.strip()):
        return "plan_required"
    quotas = data.get("quota") or {}
    for key in ("gemini-weekly", "gemini-5h"):
        bucket = quotas.get(key, {}) if isinstance(quotas, dict) else {}
        value = bucket.get("remaining_fraction") if isinstance(bucket, dict) else None
        if isinstance(value, (float, int)) and value <= 0:
            return "quota_exhausted"
    return "eligible"


class _Screen:
    """Keep only enough text to recognize the client's own call controls."""

    def __init__(self, phase: Callable[[str], Awaitable[None]] | None = None) -> None:
        self.trust = False
        self.active = False
        self.ended = False
        self.signed_out = False
        self.error = ""
        self.ready = asyncio.Event()
        self.finished = asyncio.Event()
        self._tail = ""
        self._display = ScreenBuffer(cols=120, rows=40, scrollback=0)
        self._queries = TerminalQueryResponder()
        self._query_tail = ""
        self._phase_callback = phase
        self._last_phase = ""

    def reply(self, chunk: str) -> str:
        # ConPTY can wait for a cursor-position report before printing any UI.
        self._display.feed(chunk)
        reply = self._queries.feed(chunk)
        query = "\x1b[6n"
        combined = self._query_tail + chunk
        count = combined.count(query)
        self._query_tail = combined[-(len(query) - 1) :]
        if count:
            row, col = self._display.visible_cursor or (0, 0)
            reply += f"\x1b[{row + 1};{col + 1}R" * count
        return reply

    async def output(self, _terminal: str, chunk: str) -> None:
        text = self._tail + strip_ansi(chunk).lower()
        self._tail = text[-100:]
        self._observe(text)
        if self.active or self.ended or self.error:
            self.ready.set()
        if self.ended or self.error:
            self.finished.set()
        if self.active and self._phase_callback and not self.finished.is_set():
            matches = re.findall(r"live\s+\d+:\d+\s*[·,]\s*(listening|thinking|speaking)", text)
            if matches and matches[-1] != self._last_phase:
                self._last_phase = matches[-1]
                await self._phase_callback(self._last_phase)

    def _observe(self, text: str) -> None:
        self.trust |= "do you trust the contents of this project?" in text
        self.signed_out |= "not signed in" in text
        self.active |= "started voice chat" in text
        self.ended |= any(
            s in text for s in ("ended voice chat", "voice chat ended", "stopped voice chat")
        )
        # Once the call is open, user transcripts can contain arbitrary words.
        # Only treat an explicitly labelled client error as a refusal then.
        if self.active and not any(marker in text for marker in ("error:", "⚠", "disconnected:")):
            return
        if "session has expired" in text or "sign in again" in text:
            self.error = "sign_in"
        elif "usage limit reached" in text:
            self.error = "quota_exhausted"
        elif "live mode isn’t available" in text or "live mode isn't available" in text:
            self.error = "unavailable"
        elif "needs your workstation" in text or "no microphone" in text:
            self.error = "audio_unavailable"
        elif "unknown flag" in text or "flag provided but not defined" in text:
            self.error = "update_cli"

    async def closed(self, _terminal: str, _exit_code: int) -> None:
        self.ended = True
        self.ready.set()
        self.finished.set()


@asynccontextmanager
async def _temporary_workspace() -> AsyncIterator[Path]:
    directory = tempfile.TemporaryDirectory(prefix="dodaios-google-voice-")
    try:
        yield Path(directory.name)
    finally:
        # Windows can keep a just-terminated console's current directory open.
        for attempt in range(8):
            try:
                await asyncio.to_thread(directory.cleanup)
                break
            except PermissionError:
                if attempt == 7:
                    raise
                await asyncio.sleep(0.25)


async def _await_entitlement(manager: PtyManager, tid: str, screen: _Screen, status: Path) -> str:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + _START_TIMEOUT
    trusted = False
    while not screen.ended and not screen.error and loop.time() < deadline:
        if screen.trust and not trusted:
            # Only the new, app-owned call workspace is offered to this client.
            manager.write(tid, "\r")
            trusted = True
        else:
            result = _entitlement(status)
            if result != "checking":
                return result
        await asyncio.sleep(0.15)
    return screen.error or ("sign_in" if screen.signed_out else "unavailable")


class ClientControls:
    """Controls for one admitted official-client call, on its owning loop."""

    def __init__(self, manager: PtyManager, tid: str) -> None:
        self.manager = manager
        self.tid = tid
        self._muted = False

    def mic(self, muted: bool) -> None:
        if muted != self._muted and self.manager.write(self.tid, "\x1b[17;2~"):
            self._muted = muted

    def volume(self, value: float) -> None:
        percent = round(max(0.0, min(1.0, value)) * 100)
        self.manager.write(self.tid, f"/voice volume {percent}\r")


async def run_voice_client(
    manager: PtyManager | None,
    executable: str,
    report: Callable[[str], Awaitable[None]],
    *,
    harness: Any | None = None,
    check_only: bool = False,
    controls: Callable[[ClientControls | None], None] | None = None,
    phase: Callable[[str], Awaitable[None]] | None = None,
) -> None:
    """Start voice in the very process that proves its personal subscription."""
    if manager is None:
        manager = PtyManager()
    screen = _Screen(phase)
    async with _temporary_workspace() as root:
        workspace = root / "conversation"
        workspace.mkdir()
        status = root / "account.json"
        checking = root / "account.json.checking"
        checking.touch()
        argv = (executable, "--settings", str(_settings(root, harness)), "--sandbox")
        # Shield process creation so even a disconnect during spawn reaps its child.
        launch = asyncio.create_task(
            manager.spawn(
                argv,
                "google-voice",
                str(workspace),
                120,
                40,
                screen.output,
                screen.closed,
                env=_client_env(),
                on_probe=screen.reply,
            )
        )
        try:
            session = await asyncio.shield(launch)
        except asyncio.CancelledError:
            session = await launch
            manager.close(session.terminal_id)
            raise
        tid = session.terminal_id
        try:
            account = await _await_entitlement(manager, tid, screen, status)
            if account != "eligible" or check_only:
                await report(account)
                return
            checking.unlink()
            status.unlink(missing_ok=True)
            if harness is not None:
                await harness.admit(workspace)
            manager.write(tid, "/voice live")
            await asyncio.sleep(0.35)
            manager.write(tid, "\r")
            try:
                await asyncio.wait_for(screen.ready.wait(), _START_TIMEOUT)
            except TimeoutError:
                await report("unavailable")
                return
            if not screen.active or screen.error or screen.ended:
                await report(screen.error or "unavailable")
                return
            if controls is not None:
                controls(ClientControls(manager, tid))
            await report("active")
            await screen.finished.wait()
            await report(screen.error or "ended")
        finally:
            if controls is not None:
                controls(None)
            if harness is not None:
                harness.revoke()
            manager.close(tid)
