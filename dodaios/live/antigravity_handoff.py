"""Hand a local conversation to the official interactive Google client."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import tempfile
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import Any

from dodaios.agentic_ide.scrollback import ScrollbackMirror
from dodaios.agentic_ide.terminal_input import TerminalQueryResponder
from dodaios.agentic_ide.transcript import strip_ansi
from dodaios.terminal.pty_manager import PtyManager

log = logging.getLogger(__name__)

_START_TIMEOUT = 45.0
#: The client prints "Started voice chat" at once but hears the person only
#: seconds later (about 4 s, measured). Its status row says when; a call that
#: was reported open before lost the person's first words.
_LINE_TIMEOUT = 30.0
#: A client whose status row cannot be read still gets its usual start time.
_UNREAD_LINE_GRACE = 8.0
#: The agent's spinner moves about ten times a second while it works.
_BUSY_HOLD = 0.6
#: How long after the thinking model's answer the voice may still start reading it.
_GREETING_SETTLE = 1.5
#: The voice starts to read the answer to the opening about one second after the
#: voice chat is up (measured). A call that sent an opening waits this long for
#: it: opened earlier, the greeting came into the open line a moment later.
_GREETING_START = 1.5
#: Voice that arrived this recently is still being sent.
_VOICE_FLOWS = 0.6
#: A client held ready confirms its voice chat in a tenth of a second; one that
#: takes longer than this is given up and the call starts a fresh client.
_READY_START = 6.0
#: The answer to the opening is complete once the thinking model's spinner has
#: stood still this long after it moved.
_ANSWERED_QUIET = 2.0
#: The client sends its voice in pieces of a fifth of a second, half a second
#: ahead of the clock. A status row that still says "speaking" this long after
#: the last piece is not true any more: nothing is being said.
_SILENT_SPEAKING = 3.0
#: F7, the client's own key for hanging up: it stops the audio at once.
_HANG_UP = "\x1b[18~"
_HANG_UP_WAIT = 3.0
#: The client's own command for leaving; it then ends by itself within a moment.
_LEAVE = "/exit\r"
_LEAVE_WAIT = 1.5
#: Esc: the client's key for "not this". A lone Esc needs a moment of its own,
#: or the client reads it as the start of the keys that follow.
_DISMISS = "\x1b"
_DISMISS_WAIT = 0.3
#: The client's own settings file, at the place its documentation names.
_CLIENT_SETTINGS = Path(".gemini") / "antigravity-cli" / "settings.json"
#: The client had a typed volume on disk within 0.2 s (measured).
_VOLUME_SAVE_WAIT = 0.5
#: ``● Live 00:07 · listening · f6 mute · esc hang up``; the middle part is the
#: state, or ``You: ...`` while the person talks.
_STATUS_ROW = re.compile(r"live\s+\d+:\d+\s*·\s*(.+?)\s*·\s*f6\b", re.I)
_STATES = frozenset({"starting", "listening", "thinking", "speaking", "stopping"})
#: A row of the answer as the client draws it: indented by two, then words.
#: Its own marks (tools, spinner, tips, frames, the status row) are not words.
_ANSWER_ROW = re.compile(r"  [^\s\u2500-\u257f\u2800-\u28ff●⎿└│]")
#: Interactive client TUI permission prompt lines (e.g. non-workspace file access)
#: that must never be scraped as user/assistant speech and must be dismissed so
#: the hidden PTY cannot deadlock waiting for a keypress.
_PERMISSION_PROMPT_LINE = re.compile(
    r"(?:"
    r"^\s*(?:>\s*)?\d+\.\s+(?:yes,\s+allow\s+access|yes,\s+and\s+always\s+allow|no,\s+deny\s+access)\b"
    r"|allow\s+non-workspace\s+access"
    r"|↑/↓\s*navigate\s*·\s*ctrl\+r\s*review"
    r")",
    re.I,
)
_PERMISSION_DISMISS_COOLDOWN_S = 1.5
_DEDUP_WORD_RE = re.compile(r"[^\W_]{3,}", re.U)
_TIER = re.compile(r"(?:google ai )?(?:plus|pro|ultra(?:\s*\(?\d+x\)?)?)", re.I)
_LOOPBACK = re.compile(r"(?:127\.0\.0\.1|localhost|\[::1\]):\d{1,5}")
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


def environment_bridge() -> str:
    """A microphone server the app itself was started with, on this computer only.

    The client then takes its audio from there, as its own documentation
    describes, and the app keeps its devices out of the call.
    """
    mic = os.environ.get("ANTIGRAVITY_MIC", "")
    return mic if _LOOPBACK.fullmatch(mic) else ""


def _client_env(audio: str = "") -> dict[str, str]:
    # Keep desktop audio and the OS login available without inheriting provider
    # keys, Cloud project selectors or alternate model endpoints.
    env = {k: v for k, v in os.environ.items() if k.lower() in _OS_ENV}
    env.update(TERM="xterm-256color", COLORTERM="truecolor")
    # ``audio`` is the app's own microphone and speaker for this call
    # (``live.client_audio``): the client connects there and opens no device.
    mic = environment_bridge() or audio
    if _LOOPBACK.fullmatch(mic):
        env["ANTIGRAVITY_MIC"] = mic
    return env


def _percent(volume: float) -> int:
    return round(max(0.0, min(1.0, volume)) * 100)


def _client_volume() -> int:
    """The voice volume the person's own client is set to, in percent."""
    try:
        saved = json.loads((Path.home() / _CLIENT_SETTINGS).read_bytes())["voice"]["volume"]
    except (OSError, RuntimeError, ValueError, LookupError, TypeError):
        # Nothing saved there, or not readable: the client's own default.
        return 100
    usable = isinstance(saved, int | float) and not isinstance(saved, bool) and 0 <= saved <= 100
    return round(saved) if usable else 100


def _settings(
    root: Path, harness: Any | None = None, call: Any | None = None,
    volume: float | None = None,
) -> Path:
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
        # Trusted for this session only. Answering the client's question
        # instead made it save the folder for good: one dead entry in the
        # person's own client settings per call.
        "trustedWorkspaces": [str((root / "conversation").resolve())],
    }
    # Session-only: the person's own choices in the client stay as they are.
    voice: dict[str, Any] = {}
    if call is not None:
        voice.update(fullDuplex=call.interruptions, playbackSpeed=call.speed)
        if call.voice:
            voice["voice"] = call.voice
    if volume is not None:
        # The client keeps a typed volume for every later conversation: a call
        # after one with the speaker off stayed silent. Each call starts at the
        # app's own volume instead, whatever the client has saved.
        voice["volume"] = _percent(volume)
    if voice:
        options["voice"] = voice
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


def _account_facts(path: Path) -> tuple[str, str]:
    """The plan and the thinking model the client reported, for the log."""
    try:
        data = json.loads(path.read_bytes())
    except (OSError, ValueError):
        # The log line is optional; the plan check itself already passed.
        return "", ""
    if not isinstance(data, dict):
        return "", ""
    model = data.get("model")
    name = model.get("display_name") if isinstance(model, dict) else ""
    return str(data.get("plan_tier") or ""), str(name or "")


def is_permission_prompt_line(row: str) -> bool:
    return bool(_PERMISSION_PROMPT_LINE.search(row))


def is_duplicate_paragraph(previous: str, current: str) -> bool:
    """True when ``current`` repeats, streams, or closely paraphrases ``previous``.

    Google's client prints a thinking-model reply in the scrollback and then
    streams the same text (or a lightly reworded voice summary of it) a second
    time while the voice reads it aloud.
    """
    prev = previous.casefold()
    curr = current.casefold()
    if prev == curr:
        return True
    if not curr:
        return False
    if prev.startswith(curr):
        return len(curr) >= 12 or len(curr.split()) >= 2
    prev_words = set(_DEDUP_WORD_RE.findall(prev))
    curr_words = set(_DEDUP_WORD_RE.findall(curr))
    if len(prev_words) >= 8 and len(curr_words) >= 8:
        overlap = len(prev_words & curr_words) / min(len(prev_words), len(curr_words))
        if overlap >= 0.72:
            return True
    return False


class _Screen:
    """Keep only enough text to recognize the client's own call controls."""

    def __init__(self) -> None:
        self.trust = False
        self.active = False
        self.ended = False
        self.signed_out = False
        self.permission_prompt = False
        self.error = ""
        #: The status row's own word; "" until the row was read once.
        self.state = ""
        #: The person's words while they talk, as the status row shows them.
        self.heard = ""
        self.ready = asyncio.Event()
        self.finished = asyncio.Event()
        # Signalled on the event loop, never by the terminal reader thread.
        self.repainted = asyncio.Event()
        #: The client's process is gone.
        self.exited = asyncio.Event()
        #: The line opened while the voice still read a greeting nobody hears.
        self.unheard = False
        self._tail = ""
        self._display = ScrollbackMirror(cols=120, rows=40, limit_rows=240, limit_chars=48_000)
        self._queries = TerminalQueryResponder()
        self._query_tail = ""
        self._busy_at = float("-inf")
        self._status_rows: dict[int, tuple[str, int]] = {}
        self._reads = 0

    def reply(self, chunk: str) -> str:
        # ConPTY can wait for a cursor-position report before printing any UI.
        self._display.feed(chunk)
        reply = self._queries.feed(chunk)
        query = "\x1b[6n"
        combined = self._query_tail + chunk
        count = combined.count(query)
        self._query_tail = combined[-(len(query) - 1) :]
        if count:
            row, col = self._display.cursor_position
            reply += f"\x1b[{row + 1};{col + 1}R" * count
        return reply

    async def output(self, _terminal: str, chunk: str) -> None:
        plain = strip_ansi(chunk)
        text = self._tail + plain.lower()
        self._tail = text[-100:]
        self._observe(text)
        if any("\u2800" <= char <= "\u28ff" for char in plain):
            self._busy_at = time.monotonic()
        if self.active:
            self._read_status()
            self.repainted.set()
        if self.active or self.ended or self.error:
            self.ready.set()
        if self.ended or self.error:
            self.finished.set()

    def _read_status(self) -> None:
        """Read the call's state from the drawn screen, never from one chunk.

        The client repaints only the cells that changed: going from "thinking"
        to "speaking" sends four letters. An emulator fault can leave an old
        copy of the row behind; the copy that changed last is the live one,
        because its clock ticks every second.
        """
        self._reads += 1
        seen: dict[int, tuple[str, int]] = {}
        live: tuple[int, str] | None = None
        prompt_visible = False
        for index, row in enumerate(self._display.display()):
            if is_permission_prompt_line(row):
                prompt_visible = True
            match = _STATUS_ROW.search(row)
            if match is None:
                continue
            before = self._status_rows.get(index)
            changed = before[1] if before is not None and before[0] == row else self._reads
            seen[index] = (row, changed)
            if live is None or changed >= live[0]:
                live = (changed, match.group(1).strip())
        self.permission_prompt = prompt_visible
        self._status_rows = seen
        if live is None:
            return
        word = live[1]
        heard = re.match(r"^(?:listening\s*·\s*)?you:\s*(.*)$", word, re.I)
        if heard:
            self.state = "listening"
            self.heard = _status_words(self.heard, heard.group(1).strip())
        elif word.lower() in _STATES:
            self.state, self.heard = word.lower(), ""

    def exchange(self) -> tuple[str, str]:
        """The person's last understood line and the answer to it so far, as drawn."""
        said = ""
        paragraphs: list[str] = []
        current: list[str] = []

        def flush() -> None:
            if not current:
                return
            para = " ".join(current)
            current.clear()
            if paragraphs and is_duplicate_paragraph(paragraphs[-1], para):
                if len(para) > len(paragraphs[-1]):
                    paragraphs[-1] = para
                return
            paragraphs.append(para)

        for styled in self._display.rows_text().split("\r\n"):
            row = strip_ansi(styled)
            if is_permission_prompt_line(row):
                flush()
                continue
            if "started voice chat" in row.lower():
                said = ""
                paragraphs.clear()
                current.clear()
            elif row.startswith("> ") and row[2:].strip():
                said = " ".join(row[2:].split())
                paragraphs.clear()
                current.clear()
            elif (
                said
                and not paragraphs
                and not current
                and styled.lstrip().startswith("\x1b[0;1;34m")
            ):
                # The client wraps a question in the same bold blue as its prompt.
                said = " ".join((said + " " + row).split())
            elif said and _ANSWER_ROW.match(row):
                current.append(" ".join(row.split()))
            else:
                flush()
        flush()
        return said, " ".join(paragraphs)

    def quiet_for(self) -> float:
        """Seconds since the thinking model's spinner last moved."""
        return time.monotonic() - self._busy_at

    def phase(self) -> str:
        """What the call is doing now: listening, thinking or speaking."""
        if self.state == "speaking":
            return "speaking"
        if self.heard:
            return "listening"
        if self.state == "thinking" or self.quiet_for() < _BUSY_HOLD:
            # The row goes back to "listening" while the thinking model still works.
            return "thinking"
        return "listening"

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
        self.repainted.set()
        self.exited.set()


def _status_words(previous: str, incoming: str) -> str:
    """Keep the start of a line when the client scrolls its left edge away.

    Only join an explicitly elided window with a reliable overlap. The new
    window can revise its end, including names. A fresh snapshot replaces it.
    """
    if not previous or not incoming.startswith(("…", "...")):
        return incoming
    body = incoming.removeprefix("…").removeprefix("...").lstrip()
    if not body:
        return previous
    # The terminal is 120 columns. A repeated phrase should anchor to the
    # last occurrence in the visible tail, never to an earlier sentence.
    tail = previous[-120:]
    for size in range(min(len(body), len(tail)), 7, -1):
        offset = tail.rfind(body[:size])
        if offset >= 0:
            return (previous[:len(previous) - len(tail) + offset] + body)[-32000:]
    return incoming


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
        await asyncio.sleep(0.05)
    return screen.error or ("sign_in" if screen.signed_out else "unavailable")


async def _line_opens(
    screen: _Screen, voice: Any | None = None, *, greeted: bool = False, talk_over: bool = False,
) -> bool:
    """Wait until the client hears the person, not merely until it says "started".

    A call that sent an opening (``greeted``) gets an answer to it, and the
    voice reads that answer aloud once the voice chat is up. The client's ear
    is closed while it speaks, unless the person may talk over the voice
    (``talk_over``); words said then are lost. So the call opens after that
    greeting.

    With ``talk_over`` and the app's own speaker (``voice``) nobody hears the
    greeting and the person can speak over it: the call opens as soon as it is
    being read, three to four seconds earlier.
    """
    loop = asyncio.get_running_loop()
    started = loop.time()
    while not screen.finished.is_set():
        waited = loop.time() - started
        if screen.state not in ("", "starting"):
            break
        if not screen.state and waited >= _UNREAD_LINE_GRACE:
            log.warning("Google call: no readable status row, opening after %.0f s", waited)
            return True
        if waited >= _LINE_TIMEOUT:
            log.warning("Google call: the client stayed in 'starting' for %.0f s", waited)
            return False
        await asyncio.sleep(0.05)
    up = loop.time()
    while not screen.finished.is_set():
        waited = loop.time() - started
        reading = screen.state == "speaking"
        if reading and talk_over and voice is not None and voice.voice_quiet_for() < _VOICE_FLOWS:
            screen.unheard = True
            log.info("Google call: the client listens after %.1f s, under a greeting nobody "
                     "hears", waited)
            return True
        # Answered, and the answer has been read or is not going to be.
        settled = screen.quiet_for() >= _GREETING_SETTLE and (
            not greeted or loop.time() - up >= _GREETING_START
        )
        if not reading and settled:
            log.info("Google call: the client listens after %.1f s", waited)
            return True
        if waited >= _LINE_TIMEOUT:
            log.warning("Google call: opening although the client is still busy")
            return True
        await asyncio.sleep(0.05)
    return False


async def _send_opening(manager: PtyManager, tid: str, opening: str) -> None:
    """Who the assistant is and which language it speaks, as the first message.

    The voice only knows what the conversation holds. Pasted as one block:
    typed characters can hit the client's shortcuts (Option+S, which a German
    Mac keyboard sends for its sharp s, opened another view). One line of
    printable text only: nothing in it can end the block or act as a key.
    """
    line = "".join(c for c in " ".join(opening.split()) if c.isprintable())
    manager.write(tid, f"\x1b[200~{line}\x1b[201~")
    await asyncio.sleep(0.35)
    manager.write(tid, "\r")


async def _answered(screen: _Screen) -> bool:
    """Wait until the thinking model has answered the opening message."""
    sent = time.monotonic()
    while not screen.finished.is_set() and not screen.exited.is_set():
        quiet = screen.quiet_for()
        # The spinner moved after the message was sent, and has stood still since.
        if _ANSWERED_QUIET <= quiet < time.monotonic() - sent:
            return True
        if time.monotonic() - sent >= _LINE_TIMEOUT:
            log.warning("Google call: the opening message was not answered in time")
            return False
        await asyncio.sleep(0.1)
    return False


async def _open_ready(
    manager: PtyManager, tid: str, screen: _Screen, report: Callable[[str], Awaitable[None]],
) -> str:
    """Start the voice of a client that is ready; "" once it hears the person.

    It reports "early" when its voice chat has started: the call shows itself
    open from there and keeps the person's words until the client hears them.
    "stale" means the client did not start its voice chat; nothing was shown
    yet and the call may start a fresh client.
    """
    manager.write(tid, "/voice live")
    await asyncio.sleep(0.05)
    manager.write(tid, "\r")
    try:
        await asyncio.wait_for(screen.ready.wait(), _READY_START)
    except TimeoutError:
        log.warning("Google call: the client held ready did not start its voice chat")
        return "stale"
    if not screen.active or screen.error or screen.ended:
        log.info("Google call: the client held ready refused (%s)", screen.error or "unavailable")
        return "stale" if not screen.error else screen.error
    await report("early")
    # The opening was answered long ago: no greeting comes any more.
    if not await _line_opens(screen):
        return screen.error or "unavailable"
    return ""


async def _open_call(
    manager: PtyManager, tid: str, screen: _Screen, opening: str,
    voice: Any | None = None, *, talk_over: bool = False, greeted: bool | None = None,
) -> str:
    """Send the opening and start voice; "" once the client hears the person.

    Any other answer names why the call did not open. ``voice`` and
    ``talk_over`` are passed on to :func:`_line_opens`.
    """
    if opening:
        await _send_opening(manager, tid, opening)
        await asyncio.sleep(0.3)
    manager.write(tid, "/voice live")
    await asyncio.sleep(0.35)
    manager.write(tid, "\r")
    try:
        await asyncio.wait_for(screen.ready.wait(), _START_TIMEOUT)
    except TimeoutError:
        log.warning("Google call: the client never confirmed the voice chat")
        return "unavailable"
    if not screen.active or screen.error or screen.ended:
        log.info("Google call: refused (%s)", screen.error or "unavailable")
        return screen.error or "unavailable"
    greeted = bool(opening) if greeted is None else greeted
    if not await _line_opens(screen, voice, greeted=greeted, talk_over=talk_over):
        return screen.error or "unavailable"
    return ""


def _maybe_dismiss_permission_prompt(
    screen: _Screen, manager: PtyManager | None, tid: str, last_dismissed: float,
) -> float:
    """Auto-dismiss an unexpected hidden-PTY permission menu so the call cannot deadlock."""
    now = time.monotonic()
    if (
        not screen.permission_prompt
        or manager is None
        or not tid
        or now - last_dismissed < _PERMISSION_DISMISS_COOLDOWN_S
    ):
        return last_dismissed
    screen.permission_prompt = False
    if manager.write(tid, _DISMISS):
        log.warning(
            "Google call: dismissed unexpected client permission prompt in hidden terminal"
        )
    return now


async def _follow(
    screen: _Screen, phase: Callable[[str], Awaitable[None]] | None, voice: Any | None = None,
    words: Callable[[str, str, str], Awaitable[None]] | None = None,
    *, manager: PtyManager | None = None, tid: str = "",
) -> None:
    """Pass each change of the call's state on until the call ends.

    ``voice`` is the app's own speaker side of the call when it carries the
    client's voice (``live.client_audio.ClientAudio``): it knows whether
    anything is being said. In one call the client's row stayed on "speaking"
    for 100 s after its last answer, and the person waited for an assistant
    that had long finished (December 2026).
    """
    last = ""
    was_silent = False
    drawn: tuple[str, str, str] = ("", "", "")
    awaiting_answer = False
    last_dismissed = float("-inf")
    while not screen.finished.is_set():
        last_dismissed = _maybe_dismiss_permission_prompt(screen, manager, tid, last_dismissed)
        if words is not None and (seen := (screen.heard, *screen.exchange())) != drawn:
            if seen[0]:
                awaiting_answer = False
            elif seen[1] and (seen[1] != drawn[1] or drawn[0]):
                awaiting_answer = True
            drawn = seen
            await words(*seen)
        now = screen.phase()
        if now == "speaking":
            awaiting_answer = False
        elif now == "listening" and awaiting_answer:
            now = "thinking"
        if screen.unheard:
            # The greeting nobody hears is still being read: for the person
            # the call listens. It is over with the first other state.
            screen.unheard = now == "speaking"
            now = "listening"
        silent = (
            now == "speaking" and voice is not None
            and voice.voice_quiet_for() > _SILENT_SPEAKING
        )
        if silent:
            now = "listening"
            if not was_silent:
                log.info("Google call: the client says it speaks, but has sent no voice for "
                         "%.0f s", _SILENT_SPEAKING)
        was_silent = silent
        if phase is not None and now != last:
            last = now
            log.info("Google call: %s", now)
            await phase(now)
        try:
            # A repaint during an awaited callback wakes the next iteration
            # immediately. Several writes can share one read.
            async with asyncio.timeout(0.1):
                await screen.repainted.wait()
                screen.repainted.clear()
        except TimeoutError:
            # Spinner and speaker timeouts also advance on a quiet terminal.
            continue


async def _hang_up(manager: PtyManager, tid: str, screen: _Screen) -> None:
    """End the client's own call before its terminal is closed.

    Closing the terminal alone left the client's record of the call empty and
    its session with Google to time out. The client stops microphone and
    speaker at once and confirms a moment later.
    """
    if not screen.active or screen.finished.is_set():
        return
    if not manager.write(tid, _HANG_UP):
        return
    try:
        await asyncio.wait_for(screen.finished.wait(), _HANG_UP_WAIT)
    except TimeoutError:
        log.info("Google call: the client did not confirm the hang-up in time")


class ClientControls:
    """Controls for one admitted official-client call, on its owning loop."""

    def __init__(
        self, manager: PtyManager, tid: str, own_volume: int = 100, *, own_audio: bool = False,
    ) -> None:
        self.manager = manager
        self.tid = tid
        self._muted = False
        #: What the person's client was set to before this call, in percent.
        self.model = ""
        self.own_volume = own_volume
        #: Whether this call typed a volume: the client then saved it for good.
        self.volume_typed = False
        #: The client takes microphone and speaker from the app. Mute and volume
        #: then work on the app's own devices and nothing is typed for them.
        self.own_audio = own_audio

    def mic(self, muted: bool) -> None:
        if self.own_audio:
            return
        if muted != self._muted and self.manager.write(self.tid, "\x1b[17;2~"):
            self._muted = muted

    def volume(self, value: float) -> None:
        if self.own_audio:
            return
        if self.manager.write(self.tid, f"/voice volume {_percent(value)}\r"):
            self.volume_typed = True


async def _leave(manager: PtyManager, tid: str, screen: _Screen) -> None:
    """Let the client end by itself before its terminal is closed.

    A client whose terminal is simply closed leaves the marker of a running
    process behind in its own folder, one per call.
    """
    if screen.exited.is_set() or not manager.write(tid, _LEAVE):
        return
    try:
        await asyncio.wait_for(screen.exited.wait(), _LEAVE_WAIT)
    except TimeoutError:
        log.info("Google call: the client did not leave by itself in time")


async def _to_prompt(manager: PtyManager, tid: str, screen: _Screen) -> None:
    """Dismiss whatever the client shows instead of its prompt.

    The commands typed after a call end with Enter. In front of a question of
    the client (a tool it wants to run, a form of its thinking model) that
    Enter would be its answer: hanging up would say yes. Esc says no, stops
    work nobody listens to any more, and does nothing at an empty prompt.
    """
    if not screen.exited.is_set() and manager.write(tid, _DISMISS):
        await asyncio.sleep(_DISMISS_WAIT)


async def _said_in(workspace: Path, screen: _Screen) -> tuple[str, tuple[Any, ...]]:
    """The call's conversation in the client, and what was said in it."""
    from dodaios.live import client_record

    conversation = await client_record.conversation_in(workspace)
    if not conversation or not screen.active:
        return conversation, ()
    return conversation, await client_record.read(conversation)


async def _end(
    manager: PtyManager, tid: str, screen: _Screen, handle: ClientControls | None,
    workspace: Path, executable: str, record: Callable[[tuple[Any, ...]], None] | None,
    *, at_prompt: bool,
) -> None:
    """Hang up, take the client's record of the call and leave nothing of it behind.

    ``record`` gets what was said (``live.client_record.Turn``) as soon as the
    client has it, before the slower rest of the goodbye; always exactly once.
    ``at_prompt`` says the client reached its own prompt: only there is a typed
    command a command, and not an answer to whatever question it shows instead.
    """
    from dodaios.live import client_record

    conversation = ""
    said: tuple[Any, ...] = ()
    told = False

    def tell() -> None:
        nonlocal told
        if record is not None and not told:
            told = True
            record(said)

    try:
        try:
            await _hang_up(manager, tid, screen)
            conversation, said = await _said_in(workspace, screen)
            if said:
                tell()
        finally:
            try:
                if at_prompt:
                    await _to_prompt(manager, tid, screen)
                await _restore_volume(manager, tid, handle)
                if at_prompt:
                    await _leave(manager, tid, screen)
            finally:
                manager.close(tid)
        if not said:
            # The client files a conversation under its folder with the first
            # typed message; a call without one is found only once it has left.
            conversation, said = await _said_in(workspace, screen)
        if screen.active and not conversation:
            log.warning("Google call: the client names no conversation for this call's "
                        "folder; what was said is not kept")
    finally:
        tell()
    # The conversation was this call's own: it does not stay in the person's client.
    await client_record.forget(executable, conversation, _client_env())


async def forget_left_behind(executable: str, workspace: Path) -> None:
    """Remove what a client killed with its app left behind: its conversation, its folder.

    A client held ready for the next call runs while nobody calls; an app that
    is ended hard takes it along before it could clean up.
    """
    from dodaios.live import client_record

    root = workspace.parent
    if not root.name.startswith("dodaios-google-voice-"):
        return
    # The client keeps the folder's conversation also when the system has
    # already emptied its temporary folders (a restart does).
    conversation = await client_record.conversation_in(workspace)
    if conversation:
        await client_record.forget(executable, conversation, _client_env())
    await asyncio.to_thread(shutil.rmtree, root, True)


async def _restore_volume(manager: PtyManager, tid: str, handle: ClientControls | None) -> None:
    """Put the client's own volume back after a call that changed it.

    The client saves a typed volume for good, also for the conversations the
    person starts in it themselves: after a call with the speaker off it would
    stay silent there. Its command still works once the call has ended.
    """
    if handle is None or not handle.volume_typed:
        return
    if manager.write(tid, f"/voice volume {handle.own_volume}\r"):
        await asyncio.sleep(_VOLUME_SAVE_WAIT)


async def _spawn(
    manager: PtyManager, argv: tuple[str, ...], workspace: Path, screen: _Screen,
    audio: Any | None = None,
) -> str:
    """Start the client in its own terminal and return the terminal's id.

    ``audio`` is the app's microphone and speaker for this call; it learns
    which process may connect to it.
    """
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
            env=_client_env(audio.address if audio is not None else ""),
            on_probe=screen.reply,
        )
    )
    try:
        session = await asyncio.shield(launch)
    except asyncio.CancelledError:
        session = await launch
        manager.close(session.terminal_id)
        raise
    if audio is not None:
        audio.owned_by(int(getattr(session, "pid", 0) or 0))
    return session.terminal_id


async def _controls(manager: PtyManager, tid: str, audio: Any | None) -> ClientControls:
    """The call's controls, by whose devices carry it."""
    own = audio is not None and await audio.settled()
    if audio is not None:
        log.info("Google call: audio through %s", "the app" if own else "the client's own devices")
    return ClientControls(manager, tid, _client_volume(), own_audio=own)


class VoiceClient:
    """One of Google's clients in a terminal of its own, for one call.

    A call starts it and then its voice (:meth:`start`, :meth:`talk`). It can
    also be started before anybody calls and told who it is (:meth:`prepare`):
    the call that takes it over only starts its voice. Starting, signing in and
    answering the opening took nine to ten seconds of every call (December
    2026); the voice alone starts in three to four.
    """

    def __init__(
        self, executable: str, *, manager: PtyManager | None = None, harness: Any | None = None,
        call: Any | None = None, volume: float | None = None, audio: Any | None = None,
        check_only: bool = False,
    ) -> None:
        self.executable = executable
        self.manager = manager if manager is not None else PtyManager()
        self.harness = harness
        self.call = call
        self.volume = volume
        self.audio = audio
        self.check_only = check_only
        self.screen = _Screen()
        self.tid = ""
        self.workspace: Path | None = None
        #: The opening message was sent and answered: only the voice is left.
        self.prepared = False
        #: The opening message was sent; its answer may still be on its way.
        self.opened = asyncio.Event()
        self._at_prompt = False
        self.model = ""
        self._handle: ClientControls | None = None
        self._stack = AsyncExitStack()
        self._closed = False

    @property
    def alive(self) -> bool:
        """Whether the client still runs and waits at its prompt."""
        screen = self.screen
        return bool(self.tid) and self._at_prompt and not (
            screen.exited.is_set() or screen.finished.is_set() or screen.ended or screen.error
        )

    async def start(self) -> str:
        """Start the client: "eligible", or what its account says instead."""
        root = await self._stack.enter_async_context(_temporary_workspace())
        workspace = root / "conversation"
        workspace.mkdir()
        self.workspace = workspace
        status = root / "account.json"
        checking = root / "account.json.checking"
        checking.touch()
        argv: tuple[str, ...] = (
            self.executable, "--settings",
            str(_settings(root, self.harness, self.call, self.volume)), "--sandbox",
        )
        if self.call is not None and not self.check_only:
            # An id the account does not list leaves the client on its own default.
            argv += ("--model", self.call.model)
        self.tid = await _spawn(self.manager, argv, workspace, self.screen, self.audio)
        account = await _await_entitlement(self.manager, self.tid, self.screen, status)
        self._at_prompt = account == "eligible"
        if self._at_prompt and not self.check_only:
            plan, self.model = _account_facts(status)
            log.info("Google call: plan %s, thinking model %s", plan or "?", self.model or "?")
            checking.unlink()
            status.unlink(missing_ok=True)
            if self.harness is not None:
                await self.harness.admit(workspace)
        return account

    async def prepare(self) -> bool:
        """Send the opening and wait for its answer; whether the client is ready."""
        opening = self.harness.opening() if self.harness is not None else ""
        if opening:
            await _send_opening(self.manager, self.tid, opening)
            self.opened.set()
            if not await _answered(self.screen):
                return False
        self.opened.set()
        self.prepared = True
        return self.alive

    async def talk(
        self, report: Callable[[str], Awaitable[None]], *,
        controls: Callable[[ClientControls | None], None] | None = None,
        phase: Callable[[str], Awaitable[None]] | None = None,
        words: Callable[[str, str, str], Awaitable[None]] | None = None,
    ) -> None:
        """Start the voice and pass the call's states on until it ends.

        ``words`` gets what the client draws of the conversation whenever it
        changes: the words it hears now, the person's last line, its answer.
        """
        if self.prepared:
            refusal = await _open_ready(self.manager, self.tid, self.screen, report)
        elif self.opened.is_set():
            # Taken over while the opening's answer is still on its way: the
            # client starts its voice once it has answered, like a fresh one.
            refusal = await _open_call(
                self.manager, self.tid, self.screen, "", self.audio,
                talk_over=bool(self.call is not None and self.call.interruptions), greeted=True,
            )
        else:
            opening = self.harness.opening() if self.harness is not None else ""
            refusal = await _open_call(
                self.manager, self.tid, self.screen, opening, self.audio,
                talk_over=bool(self.call is not None and self.call.interruptions),
            )
        if refusal:
            await report(refusal)
            return
        try:
            if controls is not None:
                self._handle = await _controls(self.manager, self.tid, self.audio)
                self._handle.model = self.model
                controls(self._handle)
            await report("active")
            own = self._handle is not None and self._handle.own_audio
            await _follow(
                self.screen, phase, self.audio if own else None, words,
                manager=self.manager, tid=self.tid,
            )
            log.info("Google call: ended by the client (%s)", self.screen.error or "ended")
            await report(self.screen.error or "ended")
        finally:
            if controls is not None:
                controls(None)

    async def close(self, record: Callable[[tuple[Any, ...]], None] | None = None) -> None:
        """Hang up, hand on what was said and leave nothing of the client behind."""
        if self._closed:
            return
        self._closed = True
        try:
            if self.harness is not None:
                self.harness.revoke()
            if self.tid and self.workspace is not None:
                await _end(self.manager, self.tid, self.screen, self._handle, self.workspace,
                           self.executable, record, at_prompt=self._at_prompt)
            elif record is not None:
                record(())
        finally:
            await self._stack.aclose()


async def run_voice_client(
    manager: PtyManager | None,
    executable: str,
    report: Callable[[str], Awaitable[None]],
    *,
    harness: Any | None = None,
    check_only: bool = False,
    controls: Callable[[ClientControls | None], None] | None = None,
    phase: Callable[[str], Awaitable[None]] | None = None,
    call: Any | None = None,
    volume: float | None = None,
    audio: Any | None = None,
    record: Callable[[tuple[Any, ...]], None] | None = None,
    client: VoiceClient | None = None,
    words: Callable[[str, str, str], Awaitable[None]] | None = None,
) -> None:
    """Start voice in the very process that proves its personal subscription.

    ``call`` carries the person's choices (``core.google_access.CallOptions``)
    and ``volume`` the app's own speaker volume (0 to 1) the call starts at.
    ``audio`` (``live.client_audio.ClientAudio``, already started) offers the
    client the app's microphone and speaker; the controls say whether it took
    them. "active" is reported when the client hears the person, and ``phase``
    gets every later change between listening, thinking and speaking.
    ``record`` gets what was said once the call is over (``live.client_record``).
    ``client`` is one started earlier and held ready (:meth:`VoiceClient.prepare`);
    it then reports "early" when its voice chat has started, before "active".
    """
    if client is None:
        client = VoiceClient(executable, manager=manager, harness=harness, call=call,
                             volume=volume, audio=audio, check_only=check_only)
    try:
        if not client.tid:
            account = await client.start()
            if account != "eligible" or check_only:
                if not check_only:
                    log.info("Google call: not started (%s)", account)
                await report(account)
                return
        await client.talk(report, controls=controls, phase=phase, words=words)
    finally:
        await client.close(record)
