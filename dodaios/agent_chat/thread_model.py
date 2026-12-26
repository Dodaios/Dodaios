"""Which model a coding thread runs on when nobody picked one.

A thread an agent opens without naming a model keeps ``model = ""`` and its CLI
runs on its own default. The CLI itself says which model that is, so the thread
takes it over: the composer names what runs, and the next turns stay on it.
Nothing is guessed from a config file (a profile, a project setting, a seat or a
managed default can each override it).

* **Claude Code** names the model in its first line (``system`` / ``init``); for
  a thread that ran before, the last answer in its session file does.
* **Codex** writes it to its rollout (``turn_context``), never to the stream.
* **OpenCode** and **Antigravity** keep it in their own databases.

Any other CLI names no model this app could pass back; its thread shows the
agent's name.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sqlite3
from collections.abc import Mapping
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Final

from dodaios.agent_chat.events import make_event

log = logging.getLogger(__name__)

#: The CLIs whose record is read, by runner.
RUNNERS: Final[frozenset[str]] = frozenset({"claude-cli", "codex-cli", "opencode-cli", "agy-cli"})
_POLL_S: Final = 0.5
#: How long a running turn is asked; its end asks one last time.
_FOLLOW_S: Final = 120.0
#: How much of each end of a rollout is searched for its model.
_ROLLOUT_BYTES: Final = 2 * 1024 * 1024


# ------------------------------------------------------------- the CLIs' records


def _rollout(homes: list[Path], conversation: str, *, sweep: bool) -> Path | None:
    """The rollout of ``conversation``; the last days' folders first (a full sweep is slow)."""
    name = f"rollout-*{conversation}*.jsonl"
    today = datetime.now().date()
    for home in homes:
        for back in (0, 1, -1):  # the folder's date can be local or UTC
            day = today - timedelta(days=back)
            folder = home / "sessions" / f"{day:%Y}" / f"{day:%m}" / f"{day:%d}"
            found = next(folder.glob(name), None)
            if found is not None:
                return found
    if not sweep:
        return None
    for home in homes:
        found = next((home / "sessions").glob(f"*/*/*/{name}"), None)
        if found is not None:
            return found
    return None


def _rollout_model(path: Path) -> str:
    """The model of the newest ``turn_context`` near the file's end, else near its start."""
    try:
        with path.open("rb") as handle:
            head = handle.read(_ROLLOUT_BYTES)
            size = handle.seek(0, os.SEEK_END)
            tail = b""
            if size > _ROLLOUT_BYTES:
                handle.seek(max(_ROLLOUT_BYTES, size - _ROLLOUT_BYTES))
                tail = handle.read()
    except OSError as exc:
        log.debug("rollout %s unreadable (%s)", path.name, type(exc).__name__)
        return ""
    for part in (tail, head):
        for line in reversed(part.splitlines()):
            if b'"turn_context"' not in line:
                continue
            try:
                row = json.loads(line)
            except ValueError:  # the line the cut went through, or one still being written
                continue
            if not isinstance(row, dict) or row.get("type") != "turn_context":
                continue
            payload = row.get("payload")
            model = payload.get("model") if isinstance(payload, dict) else None
            if isinstance(model, str) and model:
                return model
    return ""


def _codex(conversation: str, account_id: str, env: Mapping[str, str], sweep: bool) -> str:
    from dodaios.agent_chat.subagent_transcripts import codex_homes

    own = env.get("CODEX_HOME")
    homes = [Path(own)] if own else codex_homes(account_id)
    path = _rollout(homes, conversation, sweep=sweep)
    return _rollout_model(path) if path is not None else ""


def _claude(conversation: str, account_id: str) -> str:
    from dodaios.agent_chat import context_window

    found = context_window.find_session_file(conversation, account_id)
    reading = context_window.read_recorded(found[0]) if found else None
    return str(reading["model"]) if reading else ""


def _opencode(conversation: str) -> str:
    from dodaios.agentic_ide import agent_sessions

    for (raw,) in agent_sessions._opencode_rows(
        None,
        "SELECT data FROM message WHERE session_id = ? ORDER BY time_created DESC LIMIT 6",
        (conversation,),
    ):
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):  # a row of another shape names no model
            continue
        if not isinstance(data, dict):
            continue
        # An answer carries the pair itself, the person's message in ``model``.
        pair = data["model"] if isinstance(data.get("model"), dict) else data
        if pair.get("providerID") and pair.get("modelID"):
            return f"{pair['providerID']}/{pair['modelID']}"
    return ""


def _antigravity(conversation: str) -> str:
    from dodaios.agent_chat import runner_cli
    from dodaios.agentic_ide import agent_sessions
    from dodaios.costs.cli_usage_index import _agy_model_from_blob

    db = agent_sessions._agy_conversation_db(agent_sessions._agy_cli_root(), conversation)
    if db is None:
        return ""
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=1.0)
    try:
        blobs = con.execute("SELECT data FROM gen_metadata ORDER BY idx DESC LIMIT 6").fetchall()
    finally:
        con.close()
    # It also records names that cannot be picked (a helper's model, a
    # server-side "...-trial"): the newest one agy offers counts. Only a list
    # already read is asked: ``agy models`` can take minutes on a busy machine,
    # and the end of a turn waits for this.
    rows = runner_cli._agy_catalog_cached()
    offered = {str(row["id"]) for row in rows} if rows else {
        entry[0] for entry in runner_cli.AGY_FALLBACK_MODELS
    }
    named = (_agy_model_from_blob(bytes(blob)) for (blob,) in blobs if blob)
    return next((model for model in named if model in offered), "")


def read_model(
    runner: str,
    conversation: str,
    *,
    account_id: str = "",
    env: Mapping[str, str] | None = None,
    sweep: bool = True,
) -> str:
    """The model the CLI's own record of ``conversation`` names, or ``""``.

    Blocking (files, a database; never a process): call it off the event
    loop. ``env`` is the turn's own environment, which names its seat.
    ``sweep=False`` looks for a Codex rollout in the last days' folders only.
    """
    from dodaios.agent_chat.thread_sessions import split_fork

    own, source = split_fork(conversation)
    sid = own or source or ""
    # The id becomes part of a file name pattern.
    if runner not in RUNNERS or not sid or any(char in sid for char in "/\\*?[]"):
        return ""
    try:
        if runner == "codex-cli":
            return _codex(sid, account_id, env or {}, sweep)
        if runner == "claude-cli":
            return _claude(sid, account_id)
        return _opencode(sid) if runner == "opencode-cli" else _antigravity(sid)
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        log.info("%s: the model of a conversation is unreadable (%s)", runner, exc)
        return ""


# ------------------------------------------------------------------- the thread


def _reported(model: str) -> dict[str, Any]:
    """The composer's update. ``reported``: the thread did not change its model."""
    return make_event("session_updated", {"model": model, "reported": True})


class ModelWatch:
    """Learns a running turn's model from its CLI and stores it on the thread.

    Only for a coding thread without a model. ``state`` is the turn's stream
    translator: it names the conversation, and Claude Code's the model itself.
    """

    def __init__(
        self, handle: Any, runner: str, env: Mapping[str, str] | None, state: Any, *, local: bool
    ) -> None:
        session = handle.session
        self._handle = handle
        self._runner = runner
        self._env = env
        self._state = state
        #: A remote thread's record is on the other computer.
        self._local = local
        self._store: Any = getattr(handle.control_service, "store", None)
        # The record of a resumed conversation names its last turn's model
        # until this turn has written its own: it is read at the end.
        self._fresh = not getattr(session, "vendor_session", None)
        self._open = (
            runner in RUNNERS
            and getattr(session, "surface", "") == "agent"
            and not getattr(session, "model", "")
            and self._store is not None
        )
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._open:
            self._task = asyncio.create_task(self._follow())

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is None:
            return
        task.cancel()
        for outcome in await asyncio.gather(task, return_exceptions=True):
            if isinstance(outcome, Exception):
                log.warning("agent chat %s: model not read: %r", self._handle.turn_id, outcome)

    async def finish(self) -> None:
        """The turn is over: ask one last time (a short or a resumed turn)."""
        if self._open:
            await self._learn(record=self._local, sweep=True)

    async def _follow(self) -> None:
        for _ in range(int(_FOLLOW_S / _POLL_S)):
            await asyncio.sleep(_POLL_S)
            await self._learn(record=self._local and self._fresh, sweep=False)
            if not self._open:
                return

    async def _learn(self, *, record: bool, sweep: bool) -> None:
        session = self._handle.session
        model = str(getattr(self._state, "init_model", "") or "")
        conversation = getattr(self._state, "vendor_session", None)
        if not model and record and conversation:
            model = await asyncio.to_thread(
                read_model,
                self._runner,
                str(conversation),
                account_id=str(getattr(session, "account_id", "") or ""),
                env=self._env,
                sweep=sweep,
            )
        if not model:
            return
        try:
            kept = await asyncio.to_thread(
                self._store.adopt_model, session.session_id, session.provider, model
            )
        except sqlite3.Error as exc:
            # The turn's end asks again; the turn itself must go on.
            log.warning("agent chat %s: model not stored (%s)", self._handle.turn_id, exc)
            return
        if kept:
            await self._handle.emit(_reported(model))
        # Only now: a stop between the two leaves the telling to ``finish``.
        self._open = False


async def fill_in(service: Any, session_id: str) -> None:
    """Name the model of an opened thread that ran before its model was kept.

    Reads the CLI's record beside the open socket. The event is not stored: the
    thread's row is, and every later snapshot carries it.
    """
    from dodaios.agent_chat.service import session_runner

    session = await asyncio.to_thread(service.store.get_session, session_id)
    if (
        session is None
        or session.surface != "agent"
        or session.model
        or session.computer_id
        or not session.vendor_session
    ):
        return
    model = await asyncio.to_thread(
        read_model,
        session_runner(session),
        session.vendor_session,
        account_id=session.account_id,
    )
    if model and await asyncio.to_thread(
        service.store.adopt_model, session_id, session.provider, model
    ):
        service._deliver_event(session_id, _reported(model))  # noqa: SLF001 — same package boundary
