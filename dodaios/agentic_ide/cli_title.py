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
from collections.abc import Callable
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


@dataclass
class _Record:
    """What has been read of one pane's record file so far."""

    path: Path | None = None
    offset: int = 0
    ai_title: str = ""
    custom_title: str = ""
    checked_at: float = 0.0
    inflight: bool = False

    @property
    def title(self) -> str:
        return self.custom_title or self.ai_title


@dataclass
class _CodexIndex:
    """``session_index.jsonl`` of one CODEX_HOME, read incrementally."""

    offset: int = 0
    names: dict[str, str] = field(default_factory=dict)


_records: dict[tuple[str, str], _Record] = {}
#: Chat threads keep their own cache: a long thread list must not evict the
#: panes' entries, nor the panes the threads'.
_thread_records: dict[tuple[str, str], _Record] = {}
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


def title_for(term: Any) -> str:
    """The title ``term``'s CLI gave its session, or "" when it has none yet."""
    try:
        return _clip(_recorded(term) or window_title(term))
    except Exception as exc:  # noqa: BLE001 - a title must never break a state read
        logger.debug("Agentic IDE: CLI title of {} unreadable: {}", getattr(term, "key", "?"), exc)
        return ""


def window_title(term: Any) -> str:
    """The pane's live window title, cleaned — "" when it names no session."""
    transcript = getattr(term, "transcript", None)
    screen = getattr(transcript, "screen", None)
    return clean_window_title(
        str(getattr(screen, "title", "") or ""),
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
    return _cached_title(
        _records, MAX_ENTRIES, (pane, session_id), agent, session_id, lambda: _home(term)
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
        home = _account_home(agent, account_id)
        key = (agent, session_id)
        title = _cached_title(
            _thread_records, MAX_THREAD_ENTRIES, key, agent, session_id, home, background=True
        )
        return clean_native_title(title)
    except Exception as exc:  # noqa: BLE001 - a title must never break a session list
        logger.debug("Agentic IDE: CLI title of thread {} unreadable: {}", session_id, exc)
        return ""


#: Original implementation reference so callers can detect test monkeypatches.
_SESSION_TITLE_IMPL = session_title


def read_session_title_now(agent: str, session_id: str, account_id: str = "") -> str:
    """Read the CLI's native title synchronously (off the event loop) and update the cache."""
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
        _read_into(entry, agent, session_id, home)
        entry.checked_at = time.monotonic()
        return clean_native_title(entry.title)
    except (OSError, sqlite3.Error, ValueError, RuntimeError) as exc:
        logger.debug("Agentic IDE: sync CLI title of {} unreadable: {}", session_id, exc)
        return ""


def _read_into(entry: _Record, agent: str, session_id: str, home: Path | None) -> None:
    if agent in ("claude", "glm"):
        _read_claude(entry, session_id, home)
    elif agent == "codex":
        entry.ai_title = _codex_name(session_id, home)
    elif agent == "grok-build":
        entry.ai_title = _grok_summary(session_id, home)
    elif agent == "opencode":
        entry.ai_title = _opencode_title(session_id, home)
    elif agent == "antigravity":
        entry.ai_title = _agy_title(session_id, home)
    elif agent == "kimi":
        entry.ai_title = _kimi_title(session_id, home)
    elif agent == "cursor":
        entry.ai_title = _cursor_title(session_id, home)
    elif agent == "devin":
        entry.ai_title = _devin_title(session_id, home)


def _cached_title(
    records: dict[tuple[str, str], _Record],
    limit: int,
    key: tuple[str, str],
    agent: str,
    session_id: str,
    home: Path | None | Callable[[], Path | None],
    *,
    background: bool = False,
) -> str:
    """The title cached under ``key``, refreshed from the CLI's record on a slow clock.

    ``home`` may be a callable, resolved only by the read itself.
    """
    entry = records.get(key)
    if entry is None:
        if len(records) >= limit:
            records.pop(next(iter(records)))
        entry = records[key] = _Record()
    now = time.monotonic()
    if entry.inflight or (entry.checked_at and now - entry.checked_at < RECHECK_S):
        return entry.title
    entry.inflight = True

    def _read() -> None:
        try:
            _read_into(entry, agent, session_id, home() if callable(home) else home)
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


def _read_claude(entry: _Record, session_id: str, home: Path | None) -> None:
    """Fold the records appended since the last read into ``entry``."""
    if entry.path is None:
        projects = agent_sessions._claude_home(home) / "projects"
        if not projects.is_dir():
            return
        entry.path = next(projects.glob(f"*/{session_id}.jsonl"), None)
        if entry.path is None:
            return
    try:
        size = entry.path.stat().st_size
    except OSError:
        entry.path = None  # moved or deleted; look it up again next time
        return
    if size < entry.offset:
        entry.offset = 0  # rewritten from scratch
    if size == entry.offset:
        return
    with entry.path.open("rb") as handle:
        handle.seek(entry.offset)
        chunk = handle.read(size - entry.offset)
    # Only whole lines: a record being appended right now is read next time.
    end = chunk.rfind(b"\n") + 1
    entry.offset += end
    for line in chunk[:end].splitlines():
        if b"-title" not in line:
            continue  # cheap pre-filter; almost every line is conversation
        row = _json(line)
        kind = row.get("type")
        if kind == "custom-title":
            entry.custom_title = str(row.get("customTitle") or "").strip()
        elif kind == "ai-title":
            entry.ai_title = str(row.get("aiTitle") or "").strip()


def _codex_name(session_id: str, home: Path | None) -> str:
    """Newest native thread name Codex kept in ``session_index.jsonl`` or ``state_*.sqlite``."""
    codex_home = agent_sessions._codex_home(home)
    path = codex_home / "session_index.jsonl"
    with _codex_lock:
        indexed = _codex_name_locked(path, session_id)
    if indexed:
        return clean_native_title(indexed)
    return _codex_state_db_name(codex_home, session_id)


def _codex_state_db_name(codex_home: Path, session_id: str) -> str:
    """Fallback to Codex SQLite ``threads.name`` (never ``threads.title``, the raw prompt)."""
    if not codex_home.is_dir():
        return ""
    candidates = sorted(
        (p for p in codex_home.glob("state_*.sqlite") if p.is_file()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for db in candidates:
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


def _grok_summary(session_id: str, home: Path | None) -> str:
    """The ``session_summary`` Grok Build keeps in the session's ``summary.json``.

    Grok files a session under its working folder's encoded name; the id is a
    UUID, so it is found by id across every folder group.
    """
    root = agent_sessions._grok_home(home) / "sessions"
    if not root.is_dir():
        return ""
    found = next(root.glob(f"*/{session_id}/summary.json"), None)
    if found is None:
        return ""
    try:
        row = json.loads(found.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # being rewritten right now; read next time
        return ""
    if not isinstance(row, dict):
        return ""
    return clean_native_title(row.get("session_summary") or row.get("generated_title") or "")


def _opencode_title(session_id: str, home: Path | None) -> str:
    """The native ``title`` OpenCode wrote to its SQLite ``session`` table."""
    rows = agent_sessions._opencode_rows(
        home, "SELECT title FROM session WHERE id = ? LIMIT 1", (session_id,)
    )
    if not rows:
        return ""
    title = str(rows[0][0] or "").strip()
    if not title or _OPENCODE_PLACEHOLDER_RE.match(title):
        return ""
    return title


def _agy_title(session_id: str, home: Path | None) -> str:
    """The native title Antigravity recorded in annotations, metadata cache, or summary DB."""
    root = agent_sessions._agy_cli_root(home)
    if home is not None and (Path(home) / "antigravity-cli").is_dir():
        root = Path(home) / "antigravity-cli"
    return (
        _agy_annotation_title(root, session_id)
        or _agy_metadata_title(root, session_id)
        or _agy_summary_db_title(root, session_id)
    )


def _agy_annotation_title(root: Path, session_id: str) -> str:
    ann = root / "annotations" / f"{session_id}.pbtxt"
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


def _agy_metadata_title(root: Path, session_id: str) -> str:
    try:
        metadata = root / "cache" / "conversation_metadata.json"
        data = json.loads(metadata.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # missing, or being rewritten right now
        return ""
    conversations = data.get("conversations") if isinstance(data, dict) else None
    row = conversations.get(session_id) if isinstance(conversations, dict) else None
    summary = row.get("summary") if isinstance(row, dict) else None
    return str(summary.get("Title") or "").strip() if isinstance(summary, dict) else ""


def _agy_summary_db_title(root: Path, session_id: str) -> str:
    db = root / "conversation_summaries.db"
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


def _kimi_title(session_id: str, home: Path | None) -> str:
    """The native ``title`` Kimi Code recorded in its session ``state.json``."""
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
    for root in roots:
        sessions = root / "sessions"
        if not sessions.is_dir():
            continue
        found = next(sessions.glob(f"*/{session_id}/state.json"), None)
        if found is None:
            continue
        try:
            row = json.loads(found.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.debug("Agentic IDE: kimi session state unreadable: {}", exc)
            return ""
        if not isinstance(row, dict):
            return ""
        # Kimi Code 0.29.2 populates ``title`` with a raw prompt slice when
        # ``isCustomTitle`` is explicitly ``False`` (no AI title generator).
        if row.get("isCustomTitle") is False and not row.get("customTitle"):
            return ""
        return clean_native_title(row.get("customTitle") or row.get("title") or "")
    return ""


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


def _devin_title(session_id: str, home: Path | None) -> str:
    """The native ``title`` Devin CLI recorded in its local ``sessions.db``."""
    for db in _devin_db_candidates(home):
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
                return cleaned
    return ""


def _cursor_title(session_id: str, home: Path | None) -> str:
    """The native ``name`` Cursor CLI stored in its chat ``store.db`` metadata."""
    root = (Path(home).expanduser() if home is not None else Path.home() / ".cursor") / "chats"
    if not root.is_dir():
        return ""
    db = next(root.glob(f"*/{session_id}/store.db"), None)
    if db is None or not db.is_file():
        return ""
    uri = f"file:{quote(db.resolve().as_posix(), safe='/:')}?mode=ro"
    try:
        con = sqlite3.connect(uri, uri=True, timeout=1.0)
    except sqlite3.Error as exc:
        logger.debug("Agentic IDE: cursor chat DB unreadable: {}", exc)
        return ""
    try:
        row = con.execute("SELECT value FROM meta WHERE key = '0' LIMIT 1").fetchone()
    except sqlite3.Error as exc:
        logger.debug("Agentic IDE: cursor chat meta query failed: {}", exc)
        return ""
    finally:
        con.close()
    if not row or not row[0]:
        return ""
    raw = str(row[0]).strip()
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
