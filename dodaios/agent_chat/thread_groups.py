"""Thread groups: named bundles of coding threads inside one project's sidebar list.

A group is not a folder and changes nothing about where its threads run. It only
says "these belong to one task", so the sidebar can fold them under one name. A
thread is in one group at most; deleting a group leaves its threads where they
are. Stored next to the threads, so every window and every agent reads the same
groups (``GET /api/agent-chat/thread-groups``).
"""

from __future__ import annotations

import sqlite3
import threading
import unicodedata
import uuid
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, Final, Literal

from dodaios.agent_chat import session_reader
from dodaios.agent_chat.events import now_ms
from dodaios.core import view_invalidation

SCHEMA: Final[str] = """
CREATE TABLE IF NOT EXISTS agent_chat_thread_groups (
    group_id    TEXT PRIMARY KEY,
    project_id  TEXT NOT NULL,
    name        TEXT NOT NULL,
    color       TEXT NOT NULL DEFAULT '',
    icon        TEXT NOT NULL DEFAULT '',
    position    INTEGER NOT NULL DEFAULT 0,
    created_ms  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS agent_chat_thread_group_members (
    session_id  TEXT PRIMARY KEY,
    group_id    TEXT NOT NULL,
    added_ms    INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_chat_thread_group_members_group
    ON agent_chat_thread_group_members(group_id);
"""

NAME_MAX: Final[int] = 80

GroupColor = Literal["", "red", "orange", "green", "blue"]
#: What a new group takes when nobody chose: the first one its project does not use yet.
_NEXT_COLORS: Final[tuple[str, ...]] = ("blue", "green", "orange", "red")

#: The icons a group can carry, by their Lucide names, in the order the picker shows them.
#: The first one is drawn for a group without an icon of its own. One emoji works as well.
ICONS: Final[tuple[str, ...]] = (
    "layers", "rocket", "sparkles", "zap", "flame", "star", "heart", "target",
    "flag", "trophy", "lightbulb", "brain", "bot", "code", "terminal", "bug",
    "wrench", "hammer", "package", "boxes", "puzzle", "git-branch", "database", "server",
    "cloud", "globe", "shield", "lock", "key", "credit-card", "shopping-cart", "palette",
    "image", "music", "book-open", "file-text", "flask-conical", "microscope",
    "message-circle", "calendar",
)  # fmt: skip
#: Long enough for a family of four with skin tones, too short for a sentence of emoji.
_EMOJI_MAX: Final[int] = 16


class GroupNotFoundError(LookupError):
    """No group has this id."""


class ThreadsNotFoundError(LookupError):
    """Some of the named threads are not coding threads of this install."""

    def __init__(self, session_ids: Sequence[str]) -> None:
        super().__init__(f"no such chat: {', '.join(session_ids)}")


class GroupNameTakenError(ValueError):
    """The project already has a group with this name."""

    def __init__(self, name: str, group_id: str) -> None:
        super().__init__(f"this project already has a group named {name!r} (id {group_id})")


@dataclass(slots=True)
class ThreadGroup:
    group_id: str
    project_id: str
    name: str
    color: str
    icon: str
    position: int
    created_ms: int
    #: The member threads, in the order they joined.
    session_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def clean_name(name: str) -> str:
    """One line without control characters; raises ``ValueError`` when nothing is left."""
    text = " ".join("".join(c if c.isprintable() else " " for c in name).split())
    if not text:
        raise ValueError("a group needs a name")
    if len(text) > NAME_MAX:
        raise ValueError(f"a group name has at most {NAME_MAX} characters")
    return text


def clean_icon(icon: str) -> str:
    """A known icon name, one emoji or nothing; raises ``ValueError`` for anything else."""
    text = icon.strip()
    if not text or text in ICONS:
        return text
    kinds = {unicodedata.category(char) for char in text}
    # Symbols, with the joiners, variation marks and skin tones an emoji is built from.
    if len(text) <= _EMOJI_MAX and "So" in kinds and kinds <= {"So", "Sk", "Mn", "Me", "Cf"}:
        return text
    raise ValueError(f"icon must be one emoji or one of: {', '.join(ICONS)}")


def migrate(conn: sqlite3.Connection) -> None:
    """Add the column a database from an earlier preview of the groups lacks."""
    have = {row["name"] for row in conn.execute("PRAGMA table_info(agent_chat_thread_groups)")}
    if "icon" not in have:
        conn.execute(
            "ALTER TABLE agent_chat_thread_groups ADD COLUMN icon TEXT NOT NULL DEFAULT ''"
        )


class ThreadGroupStore:
    """Groups on the chat store's connection; every change tells the open windows."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        lock: threading.Lock,
        reader: session_reader.ReadConnection,
    ) -> None:
        self._conn = conn
        self._lock = lock
        self._reader = reader

    # ------------------------------------------------------------------ reads

    def list_groups(self, project_id: str = "") -> list[ThreadGroup]:
        """Every group in sidebar order, or only those of one project."""
        with self._reader.read() as conn:
            return self._read(conn, project_id)

    def get(self, group_id: str) -> ThreadGroup:
        for group in self.list_groups():
            if group.group_id == group_id:
                return group
        raise GroupNotFoundError(f"no such group: {group_id}")

    @staticmethod
    def _read(conn: sqlite3.Connection, project_id: str = "") -> list[ThreadGroup]:
        groups = {
            row["group_id"]: ThreadGroup(**dict(row))
            for row in conn.execute(
                "SELECT group_id, project_id, name, color, icon, position, created_ms "
                "FROM agent_chat_thread_groups WHERE ? = '' OR project_id = ? "
                "ORDER BY project_id, position, created_ms",
                (project_id, project_id),
            )
        }
        for row in conn.execute(
            "SELECT session_id, group_id FROM agent_chat_thread_group_members "
            "ORDER BY added_ms, rowid"
        ):
            if group := groups.get(row["group_id"]):
                group.session_ids.append(row["session_id"])
        return list(groups.values())

    # ----------------------------------------------------------------- writes

    def create(
        self,
        project_id: str,
        name: str,
        *,
        color: str | None = None,
        icon: str = "",
        session_ids: Sequence[str] = (),
    ) -> ThreadGroup:
        """A new group at the end of the project's groups, with its first threads.

        Without a ``color`` it takes one its project does not use yet.
        """
        title = clean_name(name)
        look = clean_icon(icon)
        group_id = f"grp_{uuid.uuid4().hex[:12]}"
        with self._lock, self._conn:
            self._check_name(project_id, title)
            self._check_threads(session_ids)
            if color is None:
                color = self._free_color(project_id)
            self._conn.execute(
                "INSERT INTO agent_chat_thread_groups "
                "(group_id, project_id, name, color, icon, position, created_ms) "
                "VALUES (?, ?, ?, ?, ?, "
                "(SELECT COALESCE(MAX(position), -1) + 1 FROM agent_chat_thread_groups "
                "WHERE project_id = ?), ?)",
                (group_id, project_id, title, color, look, project_id, now_ms()),
            )
            self._assign(group_id, session_ids)
        return self._changed(group_id)

    def update(
        self,
        group_id: str,
        *,
        name: str | None = None,
        color: str | None = None,
        icon: str | None = None,
    ) -> ThreadGroup:
        """Change a group's name or look; ``None`` leaves a field as it is."""
        with self._lock, self._conn:
            project_id = self._project_of(group_id)
            if name is not None:
                title = clean_name(name)
                self._check_name(project_id, title, but=group_id)
                self._conn.execute(
                    "UPDATE agent_chat_thread_groups SET name = ? WHERE group_id = ?",
                    (title, group_id),
                )
            for column, value in (
                ("color", color),
                ("icon", None if icon is None else clean_icon(icon)),
            ):
                if value is not None:
                    self._conn.execute(
                        f"UPDATE agent_chat_thread_groups SET {column} = ? WHERE group_id = ?",  # noqa: S608 - fixed names
                        (value, group_id),
                    )
        return self._changed(group_id)

    def reorder(self, project_id: str, group_ids: Sequence[str]) -> list[ThreadGroup]:
        """Put a project's groups in this order; groups left out follow in their old order."""
        with self._lock, self._conn:
            known = [group.group_id for group in self._read(self._conn, project_id)]
            unknown = [gid for gid in group_ids if gid not in known]
            if unknown:
                raise GroupNotFoundError(f"not a group of this project: {', '.join(unknown)}")
            wanted = list(dict.fromkeys(group_ids))
            wanted += [gid for gid in known if gid not in wanted]
            self._conn.executemany(
                "UPDATE agent_chat_thread_groups SET position = ? WHERE group_id = ?",
                list(enumerate(wanted)),
            )
        view_invalidation.invalidate(view_invalidation.TOPIC_THREAD_GROUPS)
        return self.list_groups(project_id)

    def delete(self, group_id: str) -> None:
        """Remove the group; its threads stay in the project."""
        with self._lock, self._conn:
            self._project_of(group_id)
            for table in ("agent_chat_thread_group_members", "agent_chat_thread_groups"):
                self._conn.execute(f"DELETE FROM {table} WHERE group_id = ?", (group_id,))  # noqa: S608 - fixed names
        view_invalidation.invalidate(view_invalidation.TOPIC_THREAD_GROUPS)

    def add(self, group_id: str, session_ids: Sequence[str]) -> ThreadGroup:
        """Put threads into a group, taking them out of the one they were in."""
        with self._lock, self._conn:
            self._project_of(group_id)
            self._check_threads(session_ids)
            self._assign(group_id, session_ids)
        return self._changed(group_id)

    def remove(self, group_id: str, session_ids: Sequence[str]) -> ThreadGroup:
        """Take threads out of a group; one that is not in it is left alone."""
        with self._lock, self._conn:
            self._project_of(group_id)
            self._conn.executemany(
                "DELETE FROM agent_chat_thread_group_members WHERE session_id = ? AND group_id = ?",
                [(sid, group_id) for sid in session_ids],
            )
        return self._changed(group_id)

    def join_group_of(self, source_id: str, session_id: str) -> None:
        """A fork or sibling belongs to the same task, so it stands in the same group."""
        with self._lock, self._conn:
            joined = self._conn.execute(
                "INSERT OR IGNORE INTO agent_chat_thread_group_members "
                "(session_id, group_id, added_ms) SELECT ?, group_id, ? "
                "FROM agent_chat_thread_group_members WHERE session_id = ?",
                (session_id, now_ms(), source_id),
            ).rowcount
        if joined:
            view_invalidation.invalidate(view_invalidation.TOPIC_THREAD_GROUPS)

    # ---------------------------------------------------------------- helpers

    def _changed(self, group_id: str) -> ThreadGroup:
        view_invalidation.invalidate(view_invalidation.TOPIC_THREAD_GROUPS)
        return self.get(group_id)

    def _project_of(self, group_id: str) -> str:
        row = self._conn.execute(
            "SELECT project_id FROM agent_chat_thread_groups WHERE group_id = ?", (group_id,)
        ).fetchone()
        if row is None:
            raise GroupNotFoundError(f"no such group: {group_id}")
        return str(row["project_id"])

    def _free_color(self, project_id: str) -> str:
        used = [
            row["color"]
            for row in self._conn.execute(
                "SELECT color FROM agent_chat_thread_groups WHERE project_id = ?", (project_id,)
            )
        ]
        return min(_NEXT_COLORS, key=used.count)

    def _check_name(self, project_id: str, name: str, *, but: str = "") -> None:
        for row in self._conn.execute(
            "SELECT group_id, name FROM agent_chat_thread_groups WHERE project_id = ?",
            (project_id,),
        ):
            if row["group_id"] != but and row["name"].casefold() == name.casefold():
                raise GroupNameTakenError(row["name"], row["group_id"])

    def _check_threads(self, session_ids: Sequence[str]) -> None:
        missing = [
            sid
            for sid in session_ids
            if self._conn.execute(
                "SELECT 1 FROM agent_chat_sessions WHERE session_id = ? AND surface = 'agent'",
                (sid,),
            ).fetchone()
            is None
        ]
        if missing:
            raise ThreadsNotFoundError(missing)

    def _assign(self, group_id: str, session_ids: Sequence[str]) -> None:
        now = now_ms()
        # A thread already in the group keeps its place in it.
        self._conn.executemany(
            "INSERT INTO agent_chat_thread_group_members (session_id, group_id, added_ms) "
            "VALUES (?, ?, ?) ON CONFLICT(session_id) DO UPDATE SET "
            "group_id = excluded.group_id, added_ms = excluded.added_ms "
            "WHERE group_id != excluded.group_id",
            [(sid, group_id, now) for sid in session_ids],
        )
