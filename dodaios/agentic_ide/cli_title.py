"""The title a pane's coding CLI gave its own session — taken, never written.

Claude Code and Codex both name a conversation themselves, with their own
subscription, a moment after it starts: Claude Code appends an ``ai-title``
record to its transcript (and a ``custom-title`` one on ``/rename``) and puts
the same words in the terminal's window title as ``"✳ <topic>"``; Codex keeps
a ``thread_name`` per thread in ``session_index.jsonl``. That is exactly the
navigation label a pane header wants — so the header takes it instead of
paying a second model to write another one.

Two sources, in order:

* **The CLI's own record on disk.** Durable: it survives a backend restart and
  a pane that has not repainted its title since. Read off the event loop,
  incrementally (only the bytes appended since the last read), and re-checked
  on a slow clock, because a CLI renames a session rarely.
* **The live window title** (OSC 0/2, :attr:`ScreenBuffer.title`). Works for
  every CLI that sets one, before the record exists, and on a pane running on
  another computer whose files are not on this disk. Spinner and status glyphs
  are stripped, and a title that only names the program, the folder or a
  shell executable is not a title.

Never raises: this sits on the path of every state read.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sqlite3
import threading
import time
import weakref
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

from loguru import logger

from dodaios.core.native_title import (
    MAX_CHARS,
    clean_native_title,
)
from dodaios.core.native_title import (
    OPENCODE_PLACEHOLDER_RE as _OPENCODE_PLACEHOLDER_RE,
)
from dodaios.core.native_title import (
    PLACEHOLDER_TITLES as _PLACEHOLDER_TITLES,
)
from dodaios.core.native_title import (
    clip_title as _clip,
)

from . import agent_sessions
from .transcript import screen_of

#: How often a pane's record is looked at again. A CLI names a session once,
#: shortly after the first message, and renames it rarely; a few seconds of
#: delay on a rename is invisible, a file read per pane per poll is not.
RECHECK_S = 15.0

#: Entries are dropped on pane close (:func:`forget`); this bound only keeps a
#: process that never closes anything from growing without limit.
MAX_ENTRIES = 512

#: The coding CLIs whose own conversation title a chat thread can take.
THREAD_AGENTS = frozenset(
    {"claude", "glm", "codex", "grok-build", "opencode", "antigravity", "kimi", "cursor", "devin"}
)

#: Protobuf text format title line in Antigravity's ``annotations/<id>.pbtxt``.
_AGY_PBTXT_TITLE_RE = re.compile(r'(?:^|\n)\s*title\s*:\s*"((?:[^"\\]|\\.)*)"')

#: Window titles that name the program rather than the session.
_GENERIC = frozenset({"claude", "claude code", "codex", "openai codex", "gemini", "opencode"})

#: Leading spinner / status glyphs: anything up to the first letter or digit.
_LEAD_RE = re.compile(r"^[\W_]+", flags=re.UNICODE)

#: A shell or executable path set as the title (``C:\WINDOWS\system32\cmd.exe``).
_EXE_RE = re.compile(r"(?i)^(?:[a-z]:)?[\\/].*|.*\.(?:exe|cmd|bat|ps1)$")


@dataclass(eq=False)
class _Source:
    """What has been read of one session's record, shared by every cache that shows it.

    Keyed by ``(agent, session_id, home)``: a pane and a chat thread on the
    same conversation read the same file once, not once each.
    """

    lock: threading.Lock = field(default_factory=threading.Lock)
    #: The record files, resolved once; ``None`` until found (or after they vanished).
    paths: tuple[Path, ...] | None = None
    #: ``(size, mtime_ns)`` of every path when last read; ``None`` forces a read.
    sig: tuple[tuple[int, int] | None, ...] | None = None
    #: When the record was last read in full, for the slow expiry of :data:`sig`.
    read_at: float = 0.0
    #: Set by a reader that hit a file mid-rewrite: read again at the next check.
    unsettled: bool = False
    #: The transcript ``offset`` counts into (an incrementally read record).
    offset_path: Path | None = None
    offset: int = 0
    ai_title: str = ""
    custom_title: str = ""
    #: The search roots' signature and the time of the last resolve: a glob
    #: runs again only when the roots changed, or after RESOLVE_FALLBACK_S.
    root_sig: tuple[Any, ...] | None = None
    resolved_at: float = 0.0
    #: Negative cache: no lookup of a missing record before ``retry_at``.
    backoff: float = 0.0
    retry_at: float = 0.0
    #: The last submission a pane reported (its ``last_submit_at``) and when
    #: it was first seen: a CLI writes or names its record after a prompt.
    epoch: object = None
    epoch_seen_at: float | None = None

    @property
    def title(self) -> str:
        return self.custom_title or self.ai_title


@dataclass
class _Record:
    """One cache's view of a session: when it last asked, and the shared read state."""

    source: _Source | None = None
    checked_at: float = 0.0
    inflight: bool = False

    @property
    def title(self) -> str:
        return self.source.title if self.source is not None else ""


@dataclass
class _CodexIndex:
    """``session_index.jsonl`` of one CODEX_HOME, read incrementally."""

    offset: int = 0
    names: dict[str, str] = field(default_factory=dict)


@dataclass
class _AgyMetadata:
    """Antigravity's ``conversation_metadata.json``, parsed once per change."""

    sig: tuple[int, int] | None = None
    conversations: dict[str, Any] = field(default_factory=dict)


_records: dict[tuple[str, str], _Record] = {}
#: Chat threads keep their own cache: a long thread list must not evict the
#: panes' entries, nor the panes the threads'.
_thread_records: dict[tuple[str, str], _Record] = {}
#: Read state shared by both caches. Weak: a source lives exactly as long as a
#: pane or thread entry still refers to it, so each cache keeps its own bound.
_sources: weakref.WeakValueDictionary[tuple[str, str, str], _Source] = weakref.WeakValueDictionary()
_sources_lock = threading.Lock()
#: Thread titles are read here, never on the request that lists the threads.
_reader = ThreadPoolExecutor(max_workers=2, thread_name_prefix="cli-title")
#: Bound on the thread cache — far above any real thread list.
MAX_THREAD_ENTRIES = 4096
#: One-shot callbacks waiting for a cold background thread title read to resolve.
_thread_listeners: dict[tuple[str, str], Callable[[str], None]] = {}
_listener_lock = threading.Lock()
_codex_indexes: dict[str, _CodexIndex] = {}
#: Several panes' reads run on executor threads and share one index per home.
_codex_lock = threading.Lock()
_agy_metadata: dict[str, _AgyMetadata] = {}
_agy_lock = threading.Lock()

#: Negative cache for a record that is not there (or names no title yet): the
#: next lookup waits this long, doubling per miss up to :data:`MISS_BACKOFF_MAX_S`.
MISS_BACKOFF_S = 15.0
MISS_BACKOFF_MAX_S = 600.0
#: After a pane submits a prompt, its CLI writes the record and names the
#: session within minutes; for this long a miss is looked up again after
#: :data:`MISS_BACKOFF_S`, not on the doubled backoff an idle pane earned.
SUBMISSION_WATCH_S = 600.0
#: A record unchanged by size and mtime is still read again this often, for a
#: rewrite that kept both.
SIG_TTL_S = 600.0
#: A resolver that globs runs again only when its search roots changed (see
#: :func:`_root_sig`) or, for a change the roots cannot show, this long after the last run.
RESOLVE_FALLBACK_S = 60.0
#: A file modified this recently may change again within the filesystem's
#: timestamp granularity without its signature moving, so it is not trusted.
_RACY_NS = 2_000_000_000
#: How long a synchronous read waits for a read of the same record in flight.
_SYNC_WAIT_S = 5.0
#: The clock the negative cache and the slow expiry run on (a seam for tests).
_clock: Callable[[], float] = time.monotonic


def title_for(term: Any) -> str:
    """The title ``term``'s CLI gave its session, or "" when it has none yet."""
    try:
        return _clip(_recorded(term) or window_title(term))
    except Exception as exc:  # noqa: BLE001 - a title must never break a state read
        logger.debug("Agentic IDE: CLI title of {} unreadable: {}", getattr(term, "key", "?"), exc)
        return ""


def window_title(term: Any) -> str:
    """The pane's live window title, cleaned — "" when it names no session."""
    with screen_of(getattr(term, "transcript", None)) as screen:
        raw = str(getattr(screen, "title", "") or "")
    return clean_window_title(
        raw,
        names=(
            str(getattr(term, "agent", "") or ""),
            str(getattr(term, "display_name", "") or ""),
            Path(str(getattr(term, "folder", "") or "")).name,
        ),
    )


def clean_window_title(raw: str, *, names: tuple[str, ...] = ()) -> str:
    """``"⠋ Fix login test"`` → ``"Fix login test"``; a program/folder name → ""."""
    if _EXE_RE.match(raw.strip()):
        return ""
    text = " ".join(_LEAD_RE.sub("", raw.strip()).split())
    if not text or _EXE_RE.match(text):
        return ""
    lowered = text.casefold()
    if lowered in _GENERIC or lowered in {n.strip().casefold() for n in names if n.strip()}:
        return ""
    return text


def on_thread_title(agent: str, session_id: str, callback: Callable[[str], None]) -> None:
    """Register a one-shot callback invoked if a cold background read resolves a title."""
    norm_agent = (agent or "").strip().lower()
    norm_sid = (session_id or "").strip()
    if norm_agent not in THREAD_AGENTS or not norm_sid:
        return
    with _listener_lock:
        if len(_thread_listeners) >= MAX_THREAD_ENTRIES:
            _thread_listeners.pop(next(iter(_thread_listeners)))
        _thread_listeners[(norm_agent, norm_sid)] = callback


def clear_thread_title_listener(agent: str, session_id: str) -> None:
    """Drop any pending one-shot listener for ``(agent, session_id)``."""
    with _listener_lock:
        _thread_listeners.pop(((agent or "").strip().lower(), (session_id or "").strip()), None)


def _recorded(term: Any) -> str:
    """The title from the CLI's record on disk — cached, read off the loop."""
    if getattr(term, "computer_id", ""):
        return ""  # its record lives on the other computer
    agent = str(getattr(term, "agent", "") or "").strip().lower()
    if agent not in THREAD_AGENTS:
        return ""
    handle = getattr(term, "resume", None)
    session_id = str(getattr(handle, "id", "") or "").strip() if handle is not None else ""
    if not session_id or "/" in session_id or "\\" in session_id:
        return ""
    # Lifetime id, like the recap cache: two workspaces can each hold a "t5".
    pane = str(getattr(term, "history_id", "") or getattr(term, "key", "") or "")
    # The account folder is looked up only when a read is due, and then on the
    # reader's thread: finding it reads the account store, and asking for it on
    # every state read put a file read per pane on the event loop to answer
    # from a cache that almost never needed it.
    # The pane's last submission: a CLI writes its record after the first
    # prompt, so a new one ends the backoff that an idle pane ran up.
    return _cached_title(
        _records,
        MAX_ENTRIES,
        (pane, session_id),
        agent,
        session_id,
        lambda: _home(term),
        epoch=getattr(term, "last_submit_at", None),
    )


def session_title(agent: str, session_id: str, account_id: str = "") -> str:
    """The title a CLI gave the conversation ``session_id``, or "" when it has none.

    For a chat thread rather than a pane: the thread knows its CLI, the
    vendor's session id and the subscription seat it runs on, but has no
    terminal and therefore no window title. Same records; the read runs on a
    worker thread, so a list of many threads answers from the cache at once
    and picks a new title up on its next read.
    """
    try:
        agent = (agent or "").strip().lower()
        session_id = (session_id or "").strip()
        if agent not in THREAD_AGENTS or not session_id:
            return ""
        if "/" in session_id or "\\" in session_id:
            return ""
        title = _cached_title(
            _thread_records,
            MAX_THREAD_ENTRIES,
            (agent, session_id),
            agent,
            session_id,
            lambda: _account_home(agent, account_id),
            background=True,
        )
        return clean_native_title(title)
    except Exception as exc:  # noqa: BLE001 - a title must never break a session list
        logger.debug("Agentic IDE: CLI title of thread {} unreadable: {}", session_id, exc)
        return ""


#: Original implementation reference so callers can detect test monkeypatches.
_SESSION_TITLE_IMPL = session_title


def read_session_title_now(agent: str, session_id: str, account_id: str = "") -> str:
    """Read the CLI's native title synchronously (off the event loop) and update the cache.

    Skips the negative cache's wait, so a record that appeared a moment ago is
    found, but still answers from the last read when the record has not
    changed, and waits for a read of the same record already in flight instead
    of reading it a second time.
    """
    try:
        agent = (agent or "").strip().lower()
        session_id = (session_id or "").strip()
        if agent not in THREAD_AGENTS or not session_id:
            return ""
        if "/" in session_id or "\\" in session_id:
            return ""
        home = _account_home(agent, account_id)
        key = (agent, session_id)
        entry = _thread_records.get(key)
        if entry is None:
            if len(_thread_records) >= MAX_THREAD_ENTRIES:
                _thread_records.pop(next(iter(_thread_records)))
            entry = _thread_records[key] = _Record()
        source = entry.source = _source_for(agent, session_id, home)
        if not source.lock.acquire(timeout=_SYNC_WAIT_S):
            # A read of this record is stuck on a slow disk; the cached title is
            # what that read will improve on, and blocking longer helps no one.
            logger.debug("Agentic IDE: title read of {} still in flight", session_id)
            return clean_native_title(entry.title)
        try:
            _refresh(source, agent, session_id, home, force=True)
        finally:
            source.lock.release()
        entry.checked_at = time.monotonic()
        return clean_native_title(entry.title)
    except (OSError, sqlite3.Error, ValueError, RuntimeError) as exc:
        logger.debug("Agentic IDE: sync CLI title of {} unreadable: {}", session_id, exc)
        return ""


def _source_for(agent: str, session_id: str, home: Path | None) -> _Source:
    """The read state of ``session_id`` under ``home``, shared by panes and threads."""
    key = (agent, session_id, str(home) if home is not None else "")
    with _sources_lock:
        source = _sources.get(key)
        if source is None:
            source = _Source()
            _sources[key] = source
        return source


def _stat(path: Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
    except OSError:  # missing or locked right now: part of the signature, not an error
        return None
    return (st.st_size, st.st_mtime_ns)


def _signature(paths: tuple[Path, ...]) -> tuple[tuple[int, int] | None, ...]:
    """Size and mtime of each record file, plus a SQLite write-ahead log if any.

    A SQLite writer appends to ``-wal`` and leaves the main file alone until a
    checkpoint, so the log is part of what "changed" means.
    """
    sig: list[tuple[int, int] | None] = []
    for path in paths:
        sig.append(_stat(path))
        if path.suffix in (".db", ".sqlite"):
            sig.append(_stat(path.with_name(path.name + "-wal")))
    return tuple(sig)


def _is_racy(sig: tuple[tuple[int, int] | None, ...]) -> bool:
    """True when a file changed so recently that its next change may keep the signature."""
    newest = max((item[1] for item in sig if item is not None), default=0)
    return time.time_ns() - newest < _RACY_NS


def _miss(source: _Source, now: float) -> None:
    watching = source.epoch_seen_at is not None and now - source.epoch_seen_at < SUBMISSION_WATCH_S
    cap = MISS_BACKOFF_S if watching else MISS_BACKOFF_MAX_S
    source.backoff = MISS_BACKOFF_S if source.backoff <= 0 else min(source.backoff * 2, cap)
    source.retry_at = now + source.backoff


def _note_submission(source: _Source, epoch: object, now: float) -> None:
    """A pane submitted a prompt: forget the misses, look again at once.

    A pane learns its session id at launch, but its CLI writes the record (and
    later its title) only after the first prompt. Misses while the pane sat
    idle doubled the backoff up to :data:`MISS_BACKOFF_MAX_S`; without this the
    title showed up to that long after the prompt.
    """
    source.epoch = epoch
    source.epoch_seen_at = now
    source.backoff = 0.0
    source.retry_at = now
    source.root_sig = None  # the CLI just got a prompt: search once, whatever the roots say


def _refresh(
    source: _Source,
    agent: str,
    session_id: str,
    home: Path | None,
    *,
    force: bool = False,
    epoch: object = None,
) -> None:
    """Bring ``source`` up to date with the CLI's record — only when it changed.

    Called with ``source.lock`` held. A record that is not there is looked up
    again only after a backoff (``force`` skips the wait); a record whose files
    kept their size and mtime is not read again until :data:`SIG_TTL_S`.
    ``epoch`` is the pane's last submission (``None`` for a caller without
    one): a new one ends the backoff (:func:`_note_submission`).
    """
    resolver, reader = _AGENT_IO[agent]
    now = _clock()
    if epoch is not None and epoch != source.epoch:
        _note_submission(source, epoch, now)
    # Found, but naming no title, and the backoff is over: the session may
    # since have landed in another file (a newer database), so resolve again.
    stale_lookup = (
        source.paths is not None
        and not source.title
        and source.retry_at > 0
        and now >= source.retry_at
    )
    paths = _resolved_paths(source, agent, session_id, home, now, force, stale_lookup)
    if paths is None:
        return
    sig = _signature(paths)
    if all(item is None for item in sig):
        # Moved or deleted: keep the title already read, look it up again later.
        source.paths = source.sig = None
        _miss(source, now)
        return
    if sig == source.sig and now - source.read_at < SIG_TTL_S:
        if stale_lookup:
            _miss(source, now)  # still nothing there: wait longer next time
        return
    source.unsettled = False
    reader(source, session_id, home)
    source.read_at = now
    source.sig = None if source.unsettled or _is_racy(sig) else sig
    if source.title:
        source.backoff = source.retry_at = 0.0
    elif stale_lookup or now >= source.retry_at:
        _miss(source, now)


def _resolved_paths(
    source: _Source,
    agent: str,
    session_id: str,
    home: Path | None,
    now: float,
    force: bool,
    stale_lookup: bool,
) -> tuple[Path, ...] | None:
    """The record's files, cached or found again; ``None`` in the backoff or when none exist."""
    if source.paths is not None and (not stale_lookup or agent in _PATH_HAS_SESSION_ID):
        return source.paths  # a path with the session id in it cannot move to another file
    if source.paths is None and not force and now < source.retry_at:
        return None
    sig = _root_sig(agent, home) if agent in _SEARCH_ROOTS and not force else None
    if sig is not None and sig == source.root_sig and now - source.resolved_at < RESOLVE_FALLBACK_S:
        # Nothing was added where the record could appear: searching again finds nothing new.
        if source.paths is None:
            _miss(source, now)
        return source.paths
    source.root_sig, source.resolved_at = sig, now
    paths = _AGENT_IO[agent][0](session_id, home)
    if not paths:
        source.paths = source.sig = None
        _miss(source, now)
        return None
    if paths != source.paths:
        source.paths, source.sig = paths, None
    return paths


def _root_sig(agent: str, home: Path | None) -> tuple[Any, ...]:
    """What a directory listing of the resolver's search roots would show, without the glob.

    A directory's mtime moves when an entry is added to it, not when a nested
    one gains a file, so the roots that nest the record one level down
    (``<project>/<id>.jsonl``) add their children's mtimes too.
    """
    sig: list[Any] = []
    for root in _SEARCH_ROOTS[agent](home):
        sig.append(_stat(root))
        if agent in _NESTED_RECORD:
            try:
                with os.scandir(root) as entries:
                    sig.extend(
                        sorted((e.name, e.stat().st_mtime_ns) for e in entries if e.is_dir())
                    )
            except OSError:  # no such root yet: the plain stat above says so
                continue
    return tuple(sig)


def _cached_title(
    records: dict[tuple[str, str], _Record],
    limit: int,
    key: tuple[str, str],
    agent: str,
    session_id: str,
    home: Path | None | Callable[[], Path | None],
    *,
    background: bool = False,
    epoch: object = None,
) -> str:
    """The title cached under ``key``, refreshed from the CLI's record on a slow clock.

    ``home`` may be a callable, resolved only by the read itself. ``epoch`` is
    the pane's last submission, passed on to :func:`_refresh`.
    """
    entry = records.get(key)
    if entry is None:
        if len(records) >= limit:
            records.pop(next(iter(records)))
        entry = records[key] = _Record()
    now = time.monotonic()
    if entry.inflight or (entry.checked_at and now - entry.checked_at < RECHECK_S):
        return entry.title
    # Bind the thread's active account before queueing, only when a read is due.
    if background and callable(home):
        home = home()
    entry.inflight = True

    def _read() -> None:
        try:
            resolved_home = home() if callable(home) else home
            source = entry.source = _source_for(agent, session_id, resolved_home)
            with source.lock:
                _refresh(source, agent, session_id, resolved_home, epoch=epoch)
            if background:
                resolved = clean_native_title(entry.title)
                if resolved:
                    with _listener_lock:
                        listener = _thread_listeners.pop(key, None)
                    if listener is not None:
                        try:
                            listener(resolved)
                        except (OSError, sqlite3.Error, ValueError, RuntimeError) as cb_exc:
                            logger.debug(
                                "Agentic IDE: title listener for {} failed: {}",
                                session_id,
                                cb_exc,
                            )
        except Exception as exc:  # noqa: BLE001 - a title must never break a state read
            logger.debug("Agentic IDE: title record of {} unreadable: {}", session_id, exc)
        finally:
            entry.checked_at = time.monotonic()
            entry.inflight = False

    if background:
        _reader.submit(_read)
        return entry.title
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        # No loop (a worker thread, a test): nothing to keep free, so answer now.
        _read()
        return entry.title
    loop.run_in_executor(None, _read)
    return entry.title


# ------------------------------------------------------------ record readers
#
# Each CLI has a resolver (session id → the files its record lives in, found
# once and cached on the source) and a reader (those files → the title). The
# resolver may glob; the reader only opens what the resolver found.


def _resolve_claude(session_id: str, home: Path | None) -> tuple[Path, ...]:
    projects = agent_sessions._claude_home(home) / "projects"
    if not projects.is_dir():
        return ()
    found = next(projects.glob(f"*/{session_id}.jsonl"), None)
    return (found,) if found is not None else ()


def _title_lines(chunk: bytes, end: int) -> Iterator[bytes]:
    """Only split matching records. Almost all transcript bytes are conversation."""
    cursor = 0
    while (hit := chunk.find(b"-title", cursor, end)) >= 0:
        start = chunk.rfind(b"\n", 0, hit) + 1
        # The caller bounds the search at a complete newline.
        stop = chunk.index(b"\n", hit, end)
        cursor = stop + 1
        for line in chunk[start:stop].splitlines():  # also preserve CR-separated records
            if b"-title" in line:
                yield line


def _read_claude(source: _Source, session_id: str, home: Path | None) -> None:
    """Fold the records appended since the last read into ``source``."""
    path = source.paths[0] if source.paths else None
    if path is None:
        return
    if source.offset_path != path:
        source.offset_path, source.offset = path, 0  # a different file: start over
    try:
        size = path.stat().st_size
    except OSError:  # moved or deleted since the signature; the next check resolves again
        return
    if size < source.offset:
        source.offset = 0  # rewritten from scratch
    if size == source.offset:
        return
    with path.open("rb") as handle:
        handle.seek(source.offset)
        chunk = handle.read(size - source.offset)
    # Only whole lines: a record being appended right now is read next time.
    end = chunk.rfind(b"\n") + 1
    source.offset += end
    for line in _title_lines(chunk, end):
        row = _json(line)
        kind = row.get("type")
        if kind == "custom-title":
            source.custom_title = str(row.get("customTitle") or "").strip()
        elif kind == "ai-title":
            source.ai_title = str(row.get("aiTitle") or "").strip()


def _resolve_codex(session_id: str, home: Path | None) -> tuple[Path, ...]:
    """``session_index.jsonl`` first, then the ``state_*.sqlite`` fallbacks, newest first."""
    codex_home = agent_sessions._codex_home(home)
    if not codex_home.is_dir():
        return ()
    dbs = sorted(
        (p for p in codex_home.glob("state_*.sqlite") if p.is_file()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    return (codex_home / "session_index.jsonl", *dbs)


def _read_codex(source: _Source, session_id: str, home: Path | None) -> None:
    """Newest native thread name Codex kept in ``session_index.jsonl`` or ``state_*.sqlite``."""
    paths = source.paths or ()
    if not paths:
        return
    with _codex_lock:
        indexed = _codex_name_locked(paths[0], session_id)
    if indexed:
        source.ai_title = clean_native_title(indexed)
        return
    source.ai_title = _codex_state_db_name(paths[1:], session_id)


def _codex_state_db_name(candidates: tuple[Path, ...], session_id: str) -> str:
    """Fallback to Codex SQLite ``threads.name`` (never ``threads.title``, the raw prompt)."""
    for db in candidates:
        if not db.is_file():
            continue
        uri = f"file:{quote(db.resolve().as_posix(), safe='/:')}?mode=ro"
        try:
            con = sqlite3.connect(uri, uri=True, timeout=1.0)
        except sqlite3.Error as exc:
            logger.debug("Agentic IDE: codex state DB unreadable: {}", exc)
            continue
        try:
            row = con.execute(
                "SELECT name FROM threads WHERE id = ? AND name IS NOT NULL AND name != '' LIMIT 1",
                (session_id,),
            ).fetchone()
        except sqlite3.Error as exc:
            logger.debug("Agentic IDE: codex state DB query failed: {}", exc)
            continue
        finally:
            con.close()
        if row and row[0]:
            cleaned = clean_native_title(row[0])
            if cleaned:
                return cleaned
    return ""


def _codex_name_locked(path: Path, session_id: str) -> str:
    index = _codex_indexes.setdefault(str(path), _CodexIndex())
    try:
        size = path.stat().st_size
    except OSError:  # A missing or locked CLI index leaves the live terminal title in use.
        return ""
    if size < index.offset:
        index.offset, index.names = 0, {}
    if size > index.offset:
        with path.open("rb") as handle:
            handle.seek(index.offset)
            chunk = handle.read(size - index.offset)
        end = chunk.rfind(b"\n") + 1
        index.offset += end
        for line in chunk[:end].splitlines():
            row = _json(line)
            thread, name = str(row.get("id") or ""), str(row.get("thread_name") or "").strip()
            if thread and name:
                index.names[thread] = name
    return index.names.get(session_id, "")


def _resolve_grok(session_id: str, home: Path | None) -> tuple[Path, ...]:
    """Grok files a session under its working folder's encoded name; the id is a UUID."""
    root = agent_sessions._grok_home(home) / "sessions"
    if not root.is_dir():
        return ()
    found = next(root.glob(f"*/{session_id}/summary.json"), None)
    return (found,) if found is not None else ()


def _read_grok(source: _Source, session_id: str, home: Path | None) -> None:
    """The ``session_summary`` Grok Build keeps in the session's ``summary.json``."""
    if not source.paths:
        return
    try:
        row = json.loads(source.paths[0].read_text(encoding="utf-8"))
    except (OSError, ValueError):  # being rewritten right now; read next time
        source.unsettled = True
        return
    if not isinstance(row, dict):
        source.ai_title = ""
        return
    source.ai_title = clean_native_title(
        row.get("session_summary") or row.get("generated_title") or ""
    )


def _resolve_opencode(session_id: str, home: Path | None) -> tuple[Path, ...]:
    db = agent_sessions._opencode_db(home)
    return (db,) if db is not None else ()


def _read_opencode(source: _Source, session_id: str, home: Path | None) -> None:
    """The native ``title`` OpenCode wrote to its SQLite ``session`` table."""
    if not source.paths:
        return
    db = source.paths[0]
    # Read-only and never ``immutable``: the CLI may be running and holding a
    # write-ahead log that has exactly the session just created.
    try:
        con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=1.0)
    except sqlite3.Error as exc:
        logger.debug("Agentic IDE: opencode session DB unreadable: {}", exc)
        source.unsettled = True
        return
    try:
        row = con.execute(
            "SELECT title FROM session WHERE id = ? LIMIT 1", (session_id,)
        ).fetchone()
    except sqlite3.Error as exc:
        logger.debug("Agentic IDE: opencode session query failed: {}", exc)
        source.unsettled = True
        return
    finally:
        con.close()
    title = str(row[0] or "").strip() if row else ""
    source.ai_title = "" if not title or _OPENCODE_PLACEHOLDER_RE.match(title) else title


def _agy_root(home: Path | None) -> Path:
    root = agent_sessions._agy_cli_root(home)
    if home is not None and (Path(home) / "antigravity-cli").is_dir():
        root = Path(home) / "antigravity-cli"
    return root


def _resolve_agy(session_id: str, home: Path | None) -> tuple[Path, ...]:
    """Annotations, the metadata cache and the summary DB, in that order of trust."""
    root = _agy_root(home)
    return (
        root / "annotations" / f"{session_id}.pbtxt",
        root / "cache" / "conversation_metadata.json",
        root / "conversation_summaries.db",
    )


def _read_agy(source: _Source, session_id: str, home: Path | None) -> None:
    """The native title Antigravity recorded in annotations, metadata cache, or summary DB."""
    if not source.paths or len(source.paths) < 3:
        return
    ann, metadata, db = source.paths[:3]
    source.ai_title = (
        _agy_annotation_title(ann)
        or _agy_metadata_title(metadata, session_id)
        or _agy_summary_db_title(db, session_id)
    )


def _agy_annotation_title(ann: Path) -> str:
    if not ann.is_file():
        return ""
    try:
        text = ann.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        logger.debug("Agentic IDE: antigravity annotation unreadable: {}", exc)
        return ""
    match = _AGY_PBTXT_TITLE_RE.search(text)
    if not match:
        return ""
    raw = match.group(1)
    try:
        decoded = json.loads(f'"{raw}"')
    except ValueError as exc:
        logger.debug("Agentic IDE: antigravity annotation title unescaped fallback: {}", exc)
        decoded = raw
    return str(decoded or "").strip()


def _agy_conversations(metadata: Path) -> dict[str, Any]:
    """The metadata cache's ``conversations`` map — parsed once per change, for every session."""
    sig = _stat(metadata)
    if sig is None:
        return {}
    with _agy_lock:
        cached = _agy_metadata.get(str(metadata))
        if cached is not None and cached.sig == sig:
            return cached.conversations
        try:
            data = json.loads(metadata.read_text(encoding="utf-8"))
        except (OSError, ValueError):  # being rewritten right now; parsed again next time
            return {}
        conversations = data.get("conversations") if isinstance(data, dict) else None
        if not isinstance(conversations, dict):
            conversations = {}
        racy = time.time_ns() - sig[1] < _RACY_NS
        _agy_metadata[str(metadata)] = _AgyMetadata(
            sig=None if racy else sig, conversations=conversations
        )
        return conversations


def _agy_metadata_title(metadata: Path, session_id: str) -> str:
    row = _agy_conversations(metadata).get(session_id)
    summary = row.get("summary") if isinstance(row, dict) else None
    return str(summary.get("Title") or "").strip() if isinstance(summary, dict) else ""


def _agy_summary_db_title(db: Path, session_id: str) -> str:
    if not db.is_file():
        return ""
    uri = f"file:{quote(db.resolve().as_posix(), safe='/:')}?mode=ro"
    try:
        con = sqlite3.connect(uri, uri=True, timeout=1.0)
    except sqlite3.Error as exc:
        logger.debug("Agentic IDE: antigravity summary DB unreadable: {}", exc)
        return ""
    try:
        row = con.execute(
            "SELECT title FROM conversation_summaries WHERE conversation_id = ? LIMIT 1",
            (session_id,),
        ).fetchone()
    except sqlite3.Error as exc:
        logger.debug("Agentic IDE: antigravity summary query failed: {}", exc)
        return ""
    finally:
        con.close()
    return str(row[0] or "").strip() if row else ""


def _kimi_roots(home: Path | None) -> list[Path]:
    roots: list[Path] = []
    if home is not None:
        roots.append(Path(home).expanduser())
    else:
        primary = agent_sessions._kimi_root(None)
        if primary is not None:
            roots.append(primary)
        for fallback in (Path.home() / ".kimi-code", Path.home() / ".kimi"):
            if fallback not in roots:
                roots.append(fallback)
    return roots


def _resolve_kimi(session_id: str, home: Path | None) -> tuple[Path, ...]:
    """The session's ``state.json`` under whichever Kimi data root holds it."""
    roots = _kimi_roots(home)
    for root in roots:
        sessions = root / "sessions"
        if not sessions.is_dir():
            continue
        found = next(sessions.glob(f"*/{session_id}/state.json"), None)
        if found is not None:
            return (found,)
    return ()


def _read_kimi(source: _Source, session_id: str, home: Path | None) -> None:
    """The native ``title`` Kimi Code recorded in its session ``state.json``."""
    if not source.paths:
        return
    try:
        row = json.loads(source.paths[0].read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.debug("Agentic IDE: kimi session state unreadable: {}", exc)
        source.ai_title, source.unsettled = "", True
        return
    if not isinstance(row, dict):
        source.ai_title = ""
        return
    # Kimi Code 0.29.2 populates ``title`` with a raw prompt slice when
    # ``isCustomTitle`` is explicitly ``False`` (no AI title generator).
    if row.get("isCustomTitle") is False and not row.get("customTitle"):
        source.ai_title = ""
        return
    source.ai_title = clean_native_title(row.get("customTitle") or row.get("title") or "")


def _devin_db_candidates(home: Path | None) -> list[Path]:
    """Candidate paths for Devin CLI's local ``sessions.db`` across OS conventions."""
    if home is not None:
        base = Path(home).expanduser()
        return [
            base / "sessions.db",
            base / "cli" / "sessions.db",
            base / "devin" / "cli" / "sessions.db",
        ]
    candidates: list[Path] = []
    appdata = os.environ.get("APPDATA", "").strip()
    if appdata:
        candidates.append(Path(appdata) / "devin" / "cli" / "sessions.db")
        candidates.append(Path(appdata) / "devin" / "sessions.db")
    xdg = os.environ.get("XDG_DATA_HOME", "").strip()
    if xdg:
        candidates.append(Path(xdg).expanduser() / "devin" / "cli" / "sessions.db")
        candidates.append(Path(xdg).expanduser() / "devin" / "sessions.db")
    user_home = Path.home()
    candidates.extend(
        [
            user_home / ".local" / "share" / "devin" / "cli" / "sessions.db",
            user_home / ".local" / "share" / "devin" / "sessions.db",
            user_home / "Library" / "Application Support" / "devin" / "cli" / "sessions.db",
            user_home / "Library" / "Application Support" / "devin" / "sessions.db",
            user_home / ".config" / "devin" / "cli" / "sessions.db",
            user_home / ".devin" / "sessions.db",
        ]
    )
    return candidates


def _resolve_devin(session_id: str, home: Path | None) -> tuple[Path, ...]:
    return tuple(db for db in _devin_db_candidates(home) if db.is_file())


def _read_devin(source: _Source, session_id: str, home: Path | None) -> None:
    """The native ``title`` Devin CLI recorded in its local ``sessions.db``."""
    source.ai_title = ""
    for db in source.paths or ():
        if not db.is_file():
            continue
        uri = f"file:{quote(db.resolve().as_posix(), safe='/:')}?mode=ro"
        try:
            con = sqlite3.connect(uri, uri=True, timeout=1.0)
        except sqlite3.Error as exc:
            logger.debug("Agentic IDE: devin sessions DB unreadable: {}", exc)
            continue
        try:
            row = con.execute(
                "SELECT title FROM sessions WHERE id = ? LIMIT 1",
                (session_id,),
            ).fetchone()
        except sqlite3.Error as exc:
            logger.debug("Agentic IDE: devin sessions query failed: {}", exc)
            continue
        finally:
            con.close()
        if row and row[0]:
            cleaned = clean_native_title(row[0])
            if cleaned:
                source.ai_title = cleaned
                return


def _resolve_cursor(session_id: str, home: Path | None) -> tuple[Path, ...]:
    root = (Path(home).expanduser() if home is not None else Path.home() / ".cursor") / "chats"
    if not root.is_dir():
        return ()
    db = next(root.glob(f"*/{session_id}/store.db"), None)
    return (db,) if db is not None and db.is_file() else ()


def _read_cursor(source: _Source, session_id: str, home: Path | None) -> None:
    """The native ``name`` Cursor CLI stored in its chat ``store.db`` metadata."""
    if not source.paths:
        return
    uri = f"file:{quote(source.paths[0].resolve().as_posix(), safe='/:')}?mode=ro"
    try:
        con = sqlite3.connect(uri, uri=True, timeout=1.0)
    except sqlite3.Error as exc:
        logger.debug("Agentic IDE: cursor chat DB unreadable: {}", exc)
        source.unsettled = True
        return
    try:
        row = con.execute("SELECT value FROM meta WHERE key = '0' LIMIT 1").fetchone()
    except sqlite3.Error as exc:
        logger.debug("Agentic IDE: cursor chat meta query failed: {}", exc)
        source.unsettled = True
        return
    finally:
        con.close()
    source.ai_title = _cursor_name(row[0] if row else None)


def _cursor_name(value: Any) -> str:
    if not value:
        return ""
    raw = str(value).strip()
    try:
        meta = json.loads(bytes.fromhex(raw).decode("utf-8"))
    except ValueError as hex_exc:
        try:
            meta = json.loads(raw)
        except ValueError as json_exc:
            logger.debug(
                "Agentic IDE: cursor chat meta undecodable (hex={}, json={})",
                hex_exc,
                json_exc,
            )
            return ""
    name = str(meta.get("name") or "").strip() if isinstance(meta, dict) else ""
    if not name or name.casefold() in _PLACEHOLDER_TITLES:
        return ""
    return name


_SearchRoots = Callable[[Path | None], tuple[Path, ...]]

#: The directories each globbing resolver searches; a new record appears in or under one.
_SEARCH_ROOTS: dict[str, _SearchRoots] = {
    "claude": lambda home: (agent_sessions._claude_home(home) / "projects",),
    "glm": lambda home: (agent_sessions._claude_home(home) / "projects",),
    "codex": lambda home: (agent_sessions._codex_home(home),),
    "grok-build": lambda home: (agent_sessions._grok_home(home) / "sessions",),
    "kimi": lambda home: tuple(r / "sessions" for r in _kimi_roots(home)),
    "cursor": lambda home: (
        (Path(home).expanduser() if home is not None else Path.home() / ".cursor") / "chats",
    ),
}
#: Records at ``<root>/<folder>/...``: the folder may exist before the record does.
_NESTED_RECORD = frozenset({"claude", "glm", "grok-build", "kimi", "cursor"})
#: Records whose path names the session, so a found one never moves to another file.
_PATH_HAS_SESSION_ID = _NESTED_RECORD

_Resolver = Callable[[str, Path | None], tuple[Path, ...]]
_Reader = Callable[[_Source, str, Path | None], None]

#: How each CLI's record is found and read.
_AGENT_IO: dict[str, tuple[_Resolver, _Reader]] = {
    "claude": (_resolve_claude, _read_claude),
    "glm": (_resolve_claude, _read_claude),
    "codex": (_resolve_codex, _read_codex),
    "grok-build": (_resolve_grok, _read_grok),
    "opencode": (_resolve_opencode, _read_opencode),
    "antigravity": (_resolve_agy, _read_agy),
    "kimi": (_resolve_kimi, _read_kimi),
    "cursor": (_resolve_cursor, _read_cursor),
    "devin": (_resolve_devin, _read_devin),
}


def _json(line: bytes) -> dict[str, Any]:
    try:
        row = json.loads(line)
    except ValueError:  # An incomplete CLI record has no usable title; keep the existing title.
        return {}
    return row if isinstance(row, dict) else {}


def _home(term: Any) -> Path | None:
    """The config dir this pane's CLI keeps its history in, when redirected."""
    account = str(getattr(term, "account", "") or "")
    agent = str(getattr(term, "agent", "") or "")
    if not account:
        return None
    try:
        from dodaios import agent_accounts

        if agent not in agent_accounts.platforms():
            return None
        return agent_accounts.config_dir_for(agent, account)  # type: ignore[arg-type]
    except Exception as exc:  # noqa: BLE001 - the default home is the honest fallback
        logger.debug("Agentic IDE: account folder for {} is unknown: {}", agent, exc)
        return None


def _account_home(agent: str, account_id: str) -> Path | None:
    """The config dir a chat thread's CLI writes its record to.

    A thread with no seat of its own runs on the platform's active account,
    so that account's folder is where its record lands.
    """
    try:
        from dodaios import agent_accounts

        if agent not in agent_accounts.platforms():
            return None
        seat = account_id or agent_accounts.active_account(agent).id  # type: ignore[arg-type]
        return agent_accounts.config_dir_for(agent, seat)  # type: ignore[arg-type]
    except Exception as exc:  # noqa: BLE001 - the default home is the honest fallback
        logger.debug("Agentic IDE: account folder for thread on {} is unknown: {}", agent, exc)
        return None


def forget(key: str) -> None:
    """Drop what is remembered about one pane (its lifetime id) — it has been closed."""
    for cached in [item for item in _records if item[0] == key]:
        _records.pop(cached, None)


def reset_for_tests() -> None:
    _records.clear()
    _thread_records.clear()
    _codex_indexes.clear()
    with _agy_lock:
        _agy_metadata.clear()
    with _sources_lock:
        _sources.clear()
    with _listener_lock:
        _thread_listeners.clear()


__all__ = [
    "MAX_CHARS",
    "RECHECK_S",
    "THREAD_AGENTS",
    "clean_native_title",
    "clean_window_title",
    "clear_thread_title_listener",
    "forget",
    "on_thread_title",
    "read_session_title_now",
    "reset_for_tests",
    "session_title",
    "title_for",
    "window_title",
]
