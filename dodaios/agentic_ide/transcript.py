"""Readable transcript of what a coding agent is doing in its terminal.

The problem: a PTY carries a *terminal protocol*, not a log. Claude Code and
Codex are full-screen TUIs — they position the cursor absolutely, erase regions,
and repaint rows in place. Handing that stream to a language model verbatim
wastes context on control codes, and merely filtering the escape sequences out
is worse than useless: the leftovers arrive in an order nobody read. Measured on
a real Claude Code startup, 872 characters of output reduced to one usable line.

So a terminal screen is replayed instead (:mod:`.screen`), and the transcript is
read off it in two parts:

* **history** — rows that scrolled off the top, i.e. what already happened,
* **display** — the rows currently on screen, i.e. what is happening now.

On top of that sits one light editorial pass for the benefit of a model reading
it: blank and decoration-only rows are dropped, and consecutive identical rows
are folded (a repainted spinner row is one event, not two hundred).

Honest limits: no double-width glyph handling, so a CJK character can shift a
box border by a column; and a two-column TUI layout still reads left-to-right
per row, exactly as it looks on screen. Both are irrelevant for answering "what
is this agent working on?", and both keep the module dependency-free.
"""

from __future__ import annotations

import re
import threading
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from loguru import logger

from dodaios.core.terminal_sanitize import strip_osc_sequences

from .screen import ScreenBuffer
from .scrollback import ScrollbackMirror

# Kept for callers that want plain text out of a coloured string (the prompt
# sanitizer uses it). Screen replay does NOT go through this.
_CSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_ESC_RE = re.compile(r"\x1b[@-Z\\-_]")
_MISC_RE = re.compile(r"\x1b[<>=]")

# A row made only of these draws a frame or an animation; it carries no
# information for a model summarizing the session.
# One COMPLETE escape sequence, anchored where a match is tried. Used to answer
# "did this chunk stop in the middle of one?" — see :func:`_ends_mid_escape`.
_ANY_ESC_RE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_]|[<>=])"
)
# The TAIL of a CSI sequence whose ESC was dropped: parameters, then optional
# intermediates, then the final byte. The leading "[" is optional because the
# split may have fallen either side of it.
_CSI_TAIL_RE = re.compile(r"\[?[0-?]*[ -/]*[@-~]")

#: ``ESC [ ? <params> h|l`` — how a CLI turns terminal features on and off.
_PRIVATE_MODE_RE = re.compile(r"\x1b\[\?([0-9;]+)([hl])")
# A private-mode prefix at the END of the bytes seen so far. PTY reads can cut
# after any byte, including between ``ESC[?10`` and ``00h``.
_PRIVATE_MODE_PARTIAL_RE = re.compile(r"\x1b(?:\[(?:\?(?:[0-9;]*))?)?$")
_PRIVATE_MODE_PARTIAL_MAX = 128
# A full erase is either ED 2, or ED 0 after moving to the top-left cell.
# Codex uses the latter. Missing it made successful redraws trigger all five
# height nudges, visibly moving the terminal down and up every half second.
# Only intervening controls that cannot move the cursor are accepted.
# Kept in step with frontend/terminalRepaint.ts by shared protocol fixtures.
_FULL_CLEAR_RE = re.compile(
    r"\x1b\[2J|\x1b\[(?:0*1?)(?:;0*1?)?[Hf]"
    r"(?:\x1b\[[0-9;:]*m|\x1b\[\?(?:25|2026)[hl])*\x1b\[0*J"
)
_FULL_CLEAR_SCAN_TAIL = 128

#: How much output a pane may hold back from its emulators before the next
#: feed replays it at once. Output is replayed when something reads the screen
#: and, for a live pane, ~100 ms after it arrives on a worker thread
#: (:mod:`.screen_settle`); this bounds the backlog of a pane nobody reads and
#: whose settle has not run yet.
SETTLE_BACKLOG_CHARS = 64 * 1024


@contextmanager
def screen_of(transcript: Any) -> Iterator[Any]:
    """A pane's screen held still for one read; None when it keeps none.

    :meth:`Transcript.reading` when there is one, the plain ``screen``
    attribute otherwise (a stand-in in a test, an older extension).
    """
    reading = getattr(transcript, "reading", None)
    if callable(reading):
        with reading() as screen:
            yield screen
    else:
        yield getattr(transcript, "screen", None)


#: Queued in a :class:`ReplayBuffer` backlog where a rebase took place: the
#: history mark is read off the mirror once it has replayed what came before.
_HISTORY_MARK = object()


class _Backlog:
    """Output a terminal emulator has been handed but has not replayed yet.

    Appended to from the event loop, drained under ``lock`` by whichever thread
    reads the screen next (the loop, a worker serving a poll, or the settle
    worker). ``deque.append`` and ``popleft`` are atomic, so the loop never
    waits for a drain in progress just to hand over a chunk.
    """

    __slots__ = ("items", "lock", "size")

    def __init__(self) -> None:
        self.items: deque[Any] = deque()
        # Re-entrant: a read settles, then reads under the same lock.
        self.lock = threading.RLock()
        # Approximate across threads; it only decides when to drain early.
        self.size = 0

    def add(self, item: Any, size: int) -> bool:
        """Queue ``item``; True when the backlog has grown past its bound."""
        self.items.append(item)
        self.size += size
        return self.size >= SETTLE_BACKLOG_CHARS

    def take(self) -> list[Any]:
        """Everything queued so far, oldest first. Call with ``lock`` held."""
        items = self.items
        taken = [items.popleft() for _ in range(len(items))]
        self.size = 0
        return taken


_DECORATION_CHARS = set("─│┌┐└┘├┤┬┴┼━┃╭╮╯╰═║╔╗╚╝╠╣╦╩╬▀▄█▌▐░▒▓▔▁·.-_=*#~ ")
_SPINNER_CHARS = set("|/\\-◐◓◑◒✻✽✢·✳✶⣿")


def strip_ansi(text: str) -> str:
    """Remove terminal escape sequences, leaving printable text."""
    text = strip_osc_sequences(text)
    text = _CSI_RE.sub("", text)
    text = _MISC_RE.sub("", text)
    text = _ESC_RE.sub("", text)
    return "".join(ch for ch in text if ch >= " " or ch in "\t\n\r")


def _ends_mid_escape(text: str) -> bool:
    """Does ``text`` stop INSIDE an escape sequence?

    A PTY read ends wherever the kernel filled its buffer, so an escape can be
    split across two chunks. The last ``ESC`` decides it: if what follows is a
    complete sequence the chunk is self-contained, and if it is not, the rest is
    at the front of the NEXT chunk.
    """
    esc = text.rfind("\x1b")
    return esc >= 0 and _ANY_ESC_RE.match(text, esc) is None


def _is_decorative(ch: str) -> bool:
    """True for a glyph that only ever draws a frame or an animation.

    Braille patterns (U+2800..U+28FF) get a range check rather than a character
    list: every modern CLI spinner cycles through dozens of them, and listing
    the ones a given agent uses today would go stale when it changes its
    spinner.
    """
    if ch in _DECORATION_CHARS or ch in _SPINNER_CHARS:
        return True
    return 0x2800 <= ord(ch) <= 0x28FF


#: ``_is_decorative`` for a whole row at once. The same characters and the same
#: Braille range, matched by the regex engine instead of one Python call per
#: character: a workspace state read cleans every row of every pane's
#: scrollback, and box borders are made of nothing else, so the per-character
#: loop was most of what answering a workspace switch cost.
_NOISE_RE = re.compile(
    "["
    + "".join(re.escape(ch) for ch in sorted(_DECORATION_CHARS | _SPINNER_CHARS))
    + "\u2800-\u28ff]*"
)


def is_noise(line: str) -> bool:
    """True for a line that carries no information worth keeping."""
    # An empty row matches too: blank is noise.
    return _NOISE_RE.fullmatch(line.strip()) is not None


@dataclass(slots=True)
class Transcript:
    """Readable view of one terminal, backed by a replayed screen.

    **Output is replayed in batches, not per chunk** (ADR 0049, item 15). An
    agent's TUI repaints its spinner several times a second, and replaying
    every one of those chunks character by character on the event loop kept
    the loop busy with a workspace of panes. :meth:`feed` only queues the
    chunk; the screen catches up the moment anything reads it (every reader
    goes through :attr:`screen`, :meth:`lines`, :attr:`generation`...), when
    the queue grows past ``SETTLE_BACKLOG_CHARS``, and — for a live pane —
    shortly after on a worker thread (:mod:`.screen_settle`). A reader never
    sees a screen older than the output fed so far.
    """

    cols: int = 100
    rows: int = 30
    max_lines: int = 600
    # Characters of raw PTY output seen — a cheap "is this agent doing
    # anything?" signal that survives every row being filtered as noise.
    raw_chars: int = 0
    _screen: ScreenBuffer = field(init=False, repr=False, compare=False)
    # Bumped by everything that changes the screen (feed, resize, clear), so a
    # second read of a pane that printed nothing since the first answers from
    # the rows already cleaned. Every workspace switch and every state poll
    # reads every pane of the front workspace, and most of them sit still
    # between two reads.
    _revision: int = field(default=0, init=False, repr=False, compare=False)
    _cleaned: tuple[int, list[str]] | None = field(
        default=None, init=False, repr=False, compare=False
    )
    # What a reader derived from the rows of one generation (see
    # ``recap._line_facts``), kept beside them so it goes when they do.
    derived: Any = field(default=None, init=False, repr=False, compare=False)
    # Output fed but not replayed onto the screen yet (see the class docstring).
    _backlog: _Backlog = field(default_factory=_Backlog, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        self._screen = ScreenBuffer(self.cols, self.rows, scrollback=self.max_lines)

    @property
    def screen(self) -> ScreenBuffer:
        """The replayed screen, caught up with every chunk fed so far.

        For one quick look at one attribute. A reader that looks at more than
        one thing (the rows AND the cursor, say) uses :meth:`reading`, or a
        batch landing between its two looks hands it two different screens.
        """
        self.settle()
        return self._screen

    @contextmanager
    def reading(self) -> Iterator[ScreenBuffer]:
        """The screen, caught up and held still for as long as the block runs.

        The settle worker replays queued output on its own thread; holding the
        lock keeps it from changing the screen halfway through a read.
        """
        with self._backlog.lock:
            self.settle()
            yield self._screen

    @property
    def generation(self) -> int:
        """Bumped by every change to the screen: equal numbers, equal output.

        A reader that keeps what it derived from this pane's output, keyed by
        this number, does no work for a pane that printed nothing since.
        """
        with self._backlog.lock:
            self.settle()
            return self._revision

    # ------------------------------------------------------------------ input
    def feed(self, chunk: str) -> None:
        """Queue a raw PTY chunk (escape sequences and all) for the screen."""
        if not chunk:
            return
        self.raw_chars += len(chunk)
        if self._backlog.add(chunk, len(chunk)):
            self.settle()

    def settle(self) -> None:
        """Replay every queued chunk onto the screen, in one batch.

        Always through the lock, even with nothing queued: the settle worker
        may have taken the last batch and still be replaying it, and returning
        then would hand the caller a screen without it.
        """
        backlog = self._backlog
        with backlog.lock:
            pending = backlog.take()
            if not pending:
                return  # Another thread replayed them while this one waited.
            try:
                self._screen.feed("".join(pending))
            finally:
                # After the change, never before: ``/state`` is also served
                # from a worker thread, and a read that saw the new number
                # while the screen was still being written would keep half a
                # repaint.
                self._revision += 1

    @property
    def backlog_chars(self) -> int:
        """Roughly how much fed output the screen has not replayed yet."""
        return self._backlog.size

    def resize(self, cols: int, rows: int) -> None:
        """Follow the pane's size so the replayed screen matches the real one."""
        with self._backlog.lock:
            # What was printed before the resize was laid out at the old size.
            self.settle()
            self.cols, self.rows = cols, rows
            try:
                self._screen.resize(cols, rows)
            finally:
                self._revision += 1

    # ----------------------------------------------------------------- output
    def lines(self) -> list[str]:
        """History plus the current screen, cleaned and de-duplicated.

        A fresh list on every call: callers are free to change what they get
        without reaching into the copy kept for the next read.
        """
        with self._backlog.lock:
            self.settle()
            cached = self._cleaned
            if cached is not None and cached[0] == self._revision:
                return list(cached[1])
            revision = self._revision
            noise = _NOISE_RE.fullmatch
            out: list[str] = []
            screen = self._screen
            for line in [*screen.history(), *screen.display()]:
                text = line.rstrip()
                if noise(text.lstrip()) is not None:
                    continue
                if out and out[-1] == text:
                    continue  # a repainted, unchanged row
                out.append(text)
            self._cleaned = (revision, out)
            return list(out)

    def tail(self, count: int = 40) -> list[str]:
        """Last ``count`` meaningful lines, oldest first."""
        if count <= 0:
            return []
        return self.lines()[-count:]

    def clear(self) -> None:
        with self._backlog.lock:
            # Replayed rather than dropped: a reset keeps the window title the
            # queued output may have set, exactly as when it was fed one by one.
            self.settle()
            self._screen.reset()
            self.raw_chars = 0
            self._revision += 1


"""How much raw PTY output a pane keeps for its next viewer.

Enough to cover several full repaints of a coding agent's TUI, so a pane that
is looked at again shows what it was showing rather than a black rectangle —
and small enough that a dozen panes across a handful of workspaces stay a
rounding error in memory (12 panes x 6 workspaces x 128 KB is under 10 MB).

This bounds the bytes that redraw the SCREEN, not how far back a pane can be
scrolled: the rows above the screen are kept separately, as text, up to
``scrollback.HISTORY_LIMIT_ROWS`` (see :class:`ReplayBuffer`, "The history").
"""
REPLAY_LIMIT_CHARS = 128 * 1024


@dataclass(slots=True)
class ReplayBuffer:
    """The tail of a terminal's RAW output, kept for a viewer that comes back.

    Separate from :class:`Transcript` because the two answer different
    questions. The transcript is for a *reader*: escape sequences replayed onto
    a screen and turned into readable rows. This is for a *terminal*: the exact
    bytes, in order, so xterm on the other side can be handed them verbatim and
    end up in the state the pane was in.

    That distinction is load-bearing for switching workspaces. The agent keeps
    running while nobody watches, so reconnecting has to reconstruct the screen
    from something — and the only thing that reconstructs a full-screen TUI is
    the stream that drew it. Cleaned-up text would come back as a wall of
    prose where a framed, coloured interface used to be.

    Bounded by total characters, dropping whole chunks from the front — and
    ``truncated`` then says so, because **a cut stream does not repair
    itself**. This buffer used to assume it did ("a TUI repaints itself
    constantly"), and that assumption is what put empty rectangles in two panes
    of a live workspace (reported 2026-07-27). A coding agent built on Ink
    paints its interface ONCE and afterwards rewrites only the row that
    changed, addressed by RELATIVE cursor moves — so a tail that lost its front
    replays the spinner row the agent wrote last onto rows where the prompt box
    it drew twenty minutes ago is simply missing. Nothing later redraws it.

    Whoever replays a truncated buffer therefore has to ask the agent for a
    fresh paint afterwards; :meth:`SessionRegistry.attach` does it with a
    window-size change, the one request every TUI answers with a full redraw —
    usually. Claude Code 2.1.283 let half of them pass unanswered while busy
    (measured 2026-09-28), so the answer is checked for, via :attr:`clears`.

    **The modes are kept even when the bytes that set them are gone.** A CLI
    negotiates what kind of terminal it is talking to exactly ONCE, in its first
    few hundred bytes — measured against Claude Code 2.1.220: ``ESC[?1049h``
    (take the whole screen) and ``ESC[?1000h ESC[?1002h ESC[?1003h ESC[?1006h``
    (send me the mouse). Those bytes fall out of a 128 KB tail within minutes of
    an agent working, and every viewer that re-joined afterwards built a
    terminal that did not know any of it: xterm stayed on the normal buffer and
    kept the wheel to itself, while the agent went on believing it owned both.
    A wheel turn then scrolled the viewer's own stale buffer — which the agent
    overwrote on its next repaint, since it addresses the screen absolutely — so
    scrolling a Claude Code pane did nothing at all, in the app, forever, while
    a Codex pane (which negotiates neither) was unaffected. Reported four times
    over as "the scrollbar only works in Codex"; the scrollbar was the symptom.

    So every private mode the agent has set is remembered as it goes past, and a
    truncated replay is prefixed with the ones still in force. Cheap — a regex
    over each chunk, a dict of at most a dozen entries — and it puts the viewer
    in the state the agent thinks it is in, which is the whole job of a replay.

    **The history is kept even when the bytes that drew it are gone.** The tail
    above redraws a screen; it never held a conversation. A CLI that prints into
    the normal buffer (Claude Code by default, Codex, a shell) leaves its past
    in the viewer's scrollback, and a viewer is rebuilt from this buffer every
    time the pane is looked at again. Handed 128 KB of raw output — or, after a
    resize, none of it — the rebuilt pane could be scrolled back a few screens
    and no further, however long its agent had been working (reported
    2026-11-12: "I could scroll a little, but not all the way to the top").

    So the stream is also replayed onto a grid here
    (:class:`~dodaios.agentic_ide.scrollback.ScrollbackMirror`), and every row
    that scrolls off the top is kept as text and colour, up to
    ``HISTORY_LIMIT_ROWS``. A replay for a normal-buffer pane then has one of
    three shapes, and :meth:`text` picks:

    * nothing was dropped: the raw stream, verbatim, exactly as before;
    * a resize started a new epoch (:meth:`rebase_for_resize`): the rows that
      had scrolled off by then, pushed out of the viewport, then the stream
      since — which opens with the agent's repaint for the new size;
    * the tail lost its front: the whole history, then the mirrored screen,
      then the modes and the cursor. ``truncated`` stays set, so the agent is
      still asked to repaint the screen it owns.

    A pane on the alternate screen is unaffected: there the agent scrolls its
    own conversation and the terminal has no history to keep.

    The mirror has to know the pane's size, or it scrolls rows off at the wrong
    moment — :meth:`resize` is called wherever the PTY is given one.

    **The mirror is fed in batches** (ADR 0049, item 15), like the
    :class:`Transcript`: it is the expensive part of a feed, and only the
    history it keeps is read, when a viewer is handed a replay. Everything the
    live path decides on — the kept chunks, the modes, ``clears`` — is still
    updated chunk by chunk; the mirror catches up before anything reads it
    (:meth:`settle`).
    """

    limit: int = REPLAY_LIMIT_CHARS
    _chunks: deque[str] = field(default_factory=deque, init=False)
    _size: int = field(default=0, init=False)
    #: Has anything been dropped since the last :meth:`clear`? Read by the
    #: viewer path to decide whether the replay alone can be trusted.
    truncated: bool = field(default=False, init=False)
    #: Did the last dropped chunk stop inside an escape sequence? Then the rest
    #: of that sequence is at the front of what remains.
    _open_escape: bool = field(default=False, init=False)
    #: Every private mode seen, in the order it was first negotiated, with the
    #: value it was last given. Insertion order matters: a screen switch has to
    #: be replayed before what was drawn on that screen.
    _modes: dict[str, bool] = field(default_factory=dict, init=False)
    #: Incomplete private-mode prefix from the preceding PTY read.
    _mode_scan_tail: str = field(default="", init=False)
    #: How many whole-screen erases have gone past — a counter, never reset by
    #: a rebase. A full repaint of a full-screen TUI starts with one, so this
    #: rising is how the repaint nudge knows it was answered (see
    #: ``SessionRegistry._confirm_repaint``).
    clears: int = field(default=0, init=False)
    #: The last bytes of the preceding read, in case it split an erase.
    _clear_scan_tail: str = field(default="", init=False)
    #: Does the kept drawing belong to a terminal size the agent has since
    #: left? Set by :meth:`rebase_for_resize` for an agent that paints whole
    #: frames, cleared by that agent's next whole-screen erase — the fresh
    #: frame that replaces the old one. A replay taken meanwhile still shows
    #: the old frame, and its viewer has to ask for the new one.
    awaiting_frame: bool = field(default=False, init=False)
    #: Has this process painted a whole frame — an erase while holding the
    #: screen? Per process, unlike ``clears``: a pane's next agent may repaint
    #: differently.
    _paints_frames: bool = field(default=False, init=False)
    #: The stream replayed onto a grid, with the rows that scrolled off it.
    _mirror: ScrollbackMirror = field(default_factory=ScrollbackMirror, init=False)
    #: How many rows had scrolled off when the kept chunks began — the history
    #: those chunks do not redraw. Zero until a rebase starts a new epoch.
    _history_mark: int = field(default=0, init=False)
    #: The mirror raised on this process's output and is no longer fed. The
    #: replay then falls back to the raw tail alone, as it was before the
    #: history existed: a pane that scrolls back less far, not a pane whose
    #: output stopped arriving.
    _mirror_failed: bool = field(default=False, init=False)
    #: Output the mirror has not replayed yet, and where a rebase marked the
    #: history (``_HISTORY_MARK``) — see "The mirror is fed in batches".
    _backlog: _Backlog = field(default_factory=_Backlog, init=False, repr=False, compare=False)

    def feed(self, chunk: str) -> None:
        if not chunk:
            return
        if self._backlog.add(chunk, len(chunk)):
            self.settle()
        self._note_modes(chunk)
        previous = len(self._clear_scan_tail)
        scanned = self._clear_scan_tail + chunk
        # The longer scan tail can contain an already counted erase. Count
        # only matches completed by this read, including split home/ED pairs.
        erases = [match for match in _FULL_CLEAR_RE.finditer(scanned) if match.end() > previous]
        self.clears += len(erases)
        self._clear_scan_tail = scanned[-_FULL_CLEAR_SCAN_TAIL:]
        if erases:
            # A fresh frame has started, including an erase split across reads.
            self.awaiting_frame = False
            if self.holds_screen:
                self._paints_frames = True
        erase = erases[-1].start() if erases and self.holds_screen else -1
        if erase >= 0:
            # A full-screen agent just emptied its screen, so everything it
            # drew before this is gone from it — and what follows is a frame
            # built from nothing, the one replay that rebuilds a viewer on its
            # own. Keeping the older bytes instead is what let the tail lose
            # its front: a busy agent's 128 KB fill within minutes, and a
            # viewer re-joining then got partial row updates for a frame it
            # never saw, rows drawn over rows until a repaint nudge was
            # answered — which a busy Claude Code does only half the time
            # (2026-09-29). The modes the dropped bytes negotiated are kept
            # the same way ``rebase_for_resize`` keeps them.
            self._rebase(scanned[erase:], mark_later=True)
            return
        self._chunks.append(chunk)
        self._size += len(chunk)
        while self._size > self.limit and len(self._chunks) > 1:
            dropped = self._chunks.popleft()
            self._size -= len(dropped)
            self.truncated = True
            self._open_escape = _ends_mid_escape(dropped)

    def settle(self) -> None:
        """Replay the queued output onto the mirror, in as few calls as it takes.

        Through the lock even with nothing queued, for the reason
        :meth:`Transcript.settle` gives.
        """
        backlog = self._backlog
        with backlog.lock:
            run: list[str] = []
            for item in backlog.take():
                if item is _HISTORY_MARK:
                    self._feed_mirror("".join(run))
                    run.clear()
                    self._history_mark = self._mirror.scrolled
                else:
                    run.append(item)
            self._feed_mirror("".join(run))

    def _feed_mirror(self, text: str) -> None:
        if not text or self._mirror_failed:
            return
        try:
            self._mirror.feed(text)
        except Exception as exc:  # noqa: BLE001 - see ``_mirror_failed``
            self._give_up_on_history("output", exc)

    def _note_modes(self, chunk: str) -> None:
        """Remember what the agent has told the terminal it wants.

        ``ESC[?1000;1006h`` sets several at once, so each parameter is recorded
        on its own. Modes are kept whichever way they were set — a mode the
        agent turned OFF is restored as off, because several of them (wraparound,
        the cursor) are ON in a terminal that was just built. The scan carries
        an incomplete prefix across PTY reads because the kernel may split the
        sequence after any byte.
        """
        scanned = self._mode_scan_tail + chunk
        for params, action in _PRIVATE_MODE_RE.findall(scanned):
            for param in params.split(";"):
                if param:
                    self._modes[param] = action == "h"
        partial = _PRIVATE_MODE_PARTIAL_RE.search(scanned)
        candidate = partial.group(0) if partial is not None else ""
        self._mode_scan_tail = (
            candidate if len(candidate) <= _PRIVATE_MODE_PARTIAL_MAX else ""
        )

    @property
    def holds_screen(self) -> bool:
        """Is the agent drawing on the alternate screen, i.e. a full-screen TUI?"""
        return self._modes.get("1049", False)

    def _mode_prologue(self) -> str:
        """The negotiation a truncated replay lost, re-stated in order."""
        return "".join(f"\x1b[?{mode}{'h' if on else 'l'}" for mode, on in self._modes.items())

    def text(self) -> str:
        """Everything kept, oldest first — ready to be written to a terminal.

        A truncated tail is repaired at its front before it goes out. Dropping
        whole chunks can still leave the CONTINUATION of a sequence there — a
        terminal handed ``[38;5;214m`` with no ``ESC`` prints it as visible text
        in the middle of the agent's interface — so that remnant is skipped, and
        an attribute reset makes the starting colour deterministic rather than
        inherited from bytes that are gone.

        The repair also re-states the modes the agent negotiated (see the class
        docstring): they are set once at startup and are the first thing a long
        tail loses, and a viewer that never heard them is a terminal the agent
        cannot reach with the mouse.

        A pane on the normal buffer also gets its history back (see the class
        docstring, "The history"): in front of the kept stream when that stream
        is whole, and together with the mirrored screen when it is not — a cut
        tail of relative cursor moves draws on rows it cannot rebuild, and the
        mirror holds exactly those rows.
        """
        with self._backlog.lock:
            self.settle()
            text = "".join(self._chunks)
            if not self.holds_screen and not self._mirror_failed:
                if self.truncated:
                    return self._rebuilt()
                history = self._mirror.history_text(upto=self._history_mark)
                if not history:
                    return text
                # One line feed per row of the screen pushes every history row out
                # of the viewport, whether they filled it or not. The stream that
                # follows starts at the top left, as it always has after a rebase,
                # and so draws on an empty screen instead of over the newest rows
                # of the history.
                return "\x1b[0m" + history + "\r\n" * self._mirror.rows + "\x1b[H" + text
            if not self.truncated or not text:
                return text
            if self._open_escape:
                remnant = _CSI_TAIL_RE.match(text)
                if remnant is not None:
                    text = text[remnant.end() :]
            return self._mode_prologue() + "\x1b[0m" + text

    def _rebuilt(self) -> str:
        """History, screen, modes and cursor, written from the mirror.

        In that order: the rows are laid out under the modes a new terminal
        starts with (wraparound on), and leaving the alternate screen — which
        the prologue re-states for an agent that once used it — moves the
        cursor, so the cursor is placed last.
        """
        mirror = self._mirror
        return "\x1b[0m" + mirror.rows_text() + self._mode_prologue() + mirror.cursor_text()

    def resize(self, cols: int, rows: int) -> None:
        """Tell the mirror the size the pane's PTY now has.

        Not the one-row repaint nudge: the viewer's terminal does not change
        size for it, and neither should the grid that stands in for it.
        """
        with self._backlog.lock:
            # What was printed before the resize scrolled at the old size.
            self.settle()
            if self._mirror_failed:
                return
            try:
                self._mirror.resize(cols, rows)
            except Exception as exc:  # noqa: BLE001 - see ``_mirror_failed``
                self._give_up_on_history("a resize", exc)

    def _give_up_on_history(self, during: str, exc: Exception) -> None:
        """Stop feeding the mirror for this process, and say so once.

        This buffer sits in the path every byte of a pane's output takes to its
        viewers. The history is an addition to that path and must never be able
        to break it, whatever a terminal stream turns out to contain.
        """
        self._mirror_failed = True
        logger.warning(
            "Agentic IDE: a pane's scrollback history could not follow {} and is no "
            "longer kept for this agent; its screen is unaffected: {!r}",
            during,
            exc,
        )

    @property
    def history_rows(self) -> int:
        """How many scrolled-off rows are kept for the next viewer."""
        with self._backlog.lock:
            self.settle()
            return 0 if self._mirror_failed else self._mirror.history_rows

    def rebase_for_resize(self) -> str:
        """Start a new replay epoch for a new terminal size; return the replay.

        Cursor-addressed TUI output only has meaning at the terminal size that
        produced it.  Replaying that stream into a differently sized viewer
        leaves old status rows and fragments between the newly painted ones.
        A resize therefore starts a new replay epoch: the caller sends the
        returned replay to a reset viewer, then asks the live TUI to repaint.

        **An agent that paints whole frames keeps its old one until the new
        one arrives.** Claude Code answers a resize with a frame that opens
        with a whole-screen erase (measured on 2.1.284), so the old drawing
        cannot leave fragments behind it — the erase wipes it, and the viewer
        stays hidden until that erase lands. Dropping it instead left the
        replay with nothing to draw: when the agent was too busy or starved to
        answer, every pane of a workspace came back as an empty black
        rectangle and stayed one until the agent next repainted on its own,
        which for an agent waiting for input is never (reported 2026-09-30,
        with the machine short of memory and disk). The old frame is kept and
        ``awaiting_frame`` says a new one is owed. Only an agent that has
        already shown a whole-screen erase qualifies: Codex repaints with
        partial erases, so a kept frame would show through its new one.

        Private modes survive because most coding CLIs negotiate alternate
        screen and mouse tracking only once, at process startup.  Dropping
        those together with the stale drawing would repair the text while
        silently breaking the pane's mouse and scrollbar.

        **The history survives too.** For a pane on the normal buffer the
        drawing dropped here used to be the only copy of everything it had
        printed, so one resize — a maximize, a dragged seam, the switch between
        Chat and Grid — emptied the scrollback of the next viewer. The rows
        that have scrolled off are kept in the mirror and go in front of the
        new epoch.
        """
        with self._backlog.lock:
            self.settle()
            if self.holds_screen and self._paints_frames:
                self.awaiting_frame = True
                return self.text()
            prologue = self._rebase("")
            return prologue if self.holds_screen or self._mirror_failed else self.text()

    def _rebase(self, frame: str, *, mark_later: bool = False) -> str:
        """Start a fresh replay epoch: the negotiated modes, then ``frame``.

        ``mark_later``: the mirror has not replayed the output up to here yet,
        so where the history ends is taken when it has (see :meth:`settle`).
        """
        prologue = self._mode_prologue() + "\x1b[0m"
        self._chunks.clear()
        self.truncated = False
        self._open_escape = False
        self.awaiting_frame = False
        if mark_later:
            self._backlog.add(_HISTORY_MARK, 0)
        else:
            self._history_mark = self._mirror.scrolled
        self._chunks.append(prologue)
        self._size = len(prologue)
        if frame:
            self._chunks.append(frame)
            self._size += len(frame)
            while self._size > self.limit and len(self._chunks) > 1:
                dropped = self._chunks.popleft()
                self._size -= len(dropped)
                self.truncated = True
                self._open_escape = _ends_mid_escape(dropped)
        return prologue

    def clear(self) -> None:
        """Forget everything — this buffer is being handed to a fresh process.

        Including the remembered modes. They describe what the PREVIOUS agent
        negotiated, and it is gone; the new one states its own within its first
        few hundred bytes, straight into the empty buffer below. Keeping them
        would put a dead process's screen mode at the front of the next
        truncated replay, and a viewer that clears before drawing a replay has
        nothing else to derive its state from.
        """
        with self._backlog.lock:
            # The mirror is reset below; what it had not replayed yet goes too.
            self._backlog.take()
            self._forget()

    def _forget(self) -> None:
        """:meth:`clear`, with the lock held."""
        self._chunks.clear()
        self._size = 0
        self.truncated = False
        self._open_escape = False
        self._modes.clear()
        self._mode_scan_tail = ""
        self._clear_scan_tail = ""
        self.awaiting_frame = False
        self._paints_frames = False
        # The dead process's history goes with its screen; the size stays, it
        # is the pane's.
        self._mirror.clear()
        self._history_mark = 0
        self._mirror_failed = False


__all__ = [
    "REPLAY_LIMIT_CHARS",
    "ReplayBuffer",
    "Transcript",
    "is_noise",
    "screen_of",
    "strip_ansi",
]
