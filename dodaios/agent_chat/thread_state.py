"""Where a coding thread stands between "works" and "done".

``running`` alone puts very different threads in one pot. This module tells
the Agents board the rest, read from the thread's stored events:

* ``waiting_on``: the turn is open, but the agent does nothing itself. It
  ended its message and background tasks will wake it (``background_wait``),
  or it sits out one long command, such as a build, a test run or a loop that
  polls a pull request. The second is how a coding CLI without background
  tasks waits.
* ``needs``: the turn is over and the thread cannot go on without the person.
* ``outcome``: how the last turn ended.

Cards a running turn holds (questions, approvals) are the service's to tell
(``pending_questions``, ``pending_approvals``); they are not repeated here.
"""

from __future__ import annotations

import re
import threading
from collections import OrderedDict
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from dodaios.agent_chat.events import CLEARED_KIND, now_ms

if TYPE_CHECKING:
    from dodaios.agent_chat.store import AgentChatSession, AgentChatStore

#: A command counts as waited for once the agent has done nothing else for
#: this long. Most commands of real threads return well before it, so a card
#: does not jump between two columns while the agent works.
LONG_COMMAND_MS: Final[int] = 30_000

#: Tools that only wait for a task that already runs.
_WAIT_TOOLS: Final[frozenset[str]] = frozenset({"taskoutput", "bashoutput"})

#: How much of a resting thread's log is read. The end of the turn and the
#: question or plan card that follows it are its last events.
_REST_TAIL: Final[int] = 60

#: Threads kept between requests; the thread list names at most this many.
_MAX_ENTRIES: Final[int] = 1000

_MAX_LABEL: Final[int] = 160
_MAX_TASKS: Final[int] = 8

#: A shell that only carries the real command, as in ``bash -lc '...'``.
_SHELL_WRAPPER = re.compile(
    r"^\s*\"?[^\"']*?\b(?:powershell|pwsh|bash|zsh|sh|cmd)(?:\.exe)?\"?\s+"
    r"(?:-\w+\s+)*?(?:-Command|-c|-lc|/c)\s+(?P<rest>.+)$",
    re.IGNORECASE | re.DOTALL,
)

#: What may follow a question mark at the very end of a message.
_CLOSING_MARKS: Final[str] = " \t\r\n*_`~\"'”’»)]"


def _label(text: Any) -> str:
    return " ".join(str(text or "").split())[:_MAX_LABEL]


def command_label(name: str, tool_input: Any) -> str:
    """What to call a command an agent waits for, or "" when the tool runs none.

    The agent's own description comes first, then the command without the
    shell around it.
    """
    from dodaios.agent_chat.factory_orders import command_of, is_diff_tool

    if is_diff_tool(name):
        return ""
    if name.lower() in _WAIT_TOOLS:
        return name
    command = command_of(tool_input)
    if not command:
        return ""
    described = _label(tool_input.get("description")) if isinstance(tool_input, dict) else ""
    if described:
        return described
    wrapped = _SHELL_WRAPPER.match(command)
    if wrapped:
        command = wrapped.group("rest").strip().strip("\"'")
    return _label(command)


def asks_in_words(text: str) -> bool:
    """Whether a message ends in a question to its reader."""
    return text.rstrip(_CLOSING_MARKS).endswith(("?", "？", "؟"))


class OpenCommands:
    """The tool calls an agent has open, and whether it only waits for them."""

    def __init__(self) -> None:
        self._open: dict[str, str] = {}
        self._moved_ms = 0

    def started(self, call_id: str, name: str, tool_input: Any, at_ms: int) -> None:
        self._open[call_id] = command_label(name, tool_input)
        self._moved_ms = at_ms

    def ended(self, call_id: str, at_ms: int) -> None:
        self._open.pop(call_id, None)
        self._moved_ms = at_ms

    def spoke(self) -> None:
        """The agent wrote something: it is not sitting out an older call."""
        self._open.clear()

    def waiting_on(self, now: int) -> list[str]:
        """The commands the agent waits for; [] while it works.

        A call that runs no command (a sub-agent, a search) is work, so one
        of those beside a command means the agent works.
        """
        labels = list(self._open.values())
        if not labels or not all(labels) or now - self._moved_ms < LONG_COMMAND_MS:
            return []
        return labels[:_MAX_TASKS]


@dataclass(frozen=True, slots=True)
class ThreadState:
    """One thread's state at one moment, as the thread list carries it."""

    waiting_on: list[str] = field(default_factory=list)
    #: ``question``, ``plan``, ``credential``, ``failed``, ``reply`` or "".
    needs: str = ""
    #: ``done``, ``error``, ``cancelled`` or "" (no finished turn).
    outcome: str = ""
    #: When a thread a usage limit stopped goes on by itself (epoch ms), 0 when it does not.
    resumes_ms: int = 0

    # Optional display data, never part of the status or the replay cursor.
    preview: tuple[dict[str, Any], ...] = field(default=(), compare=False, repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "waiting_on": self.waiting_on,
            "needs": self.needs,
            "outcome": self.outcome,
            "resumes_ms": self.resumes_ms,
        }


class _Fold:
    """One conversation's state, folded event by event."""

    def __init__(self, seq: int) -> None:
        self.seq = seq
        #: The start of the turn in hand was read, so its open calls are known.
        self.whole = False
        self._reset()

    def _reset(self) -> None:
        self._commands = OpenCommands()
        self._background: list[str] = []
        self._question = ""
        self._message: dict[str, Any] | None = None
        self._card: dict[str, Any] | None = None
        self._progress: dict[str, Any] | None = None
        self._plan = False
        self._credentials: dict[str, int] = {}
        self._said = ""
        self._outcome = ""
        self._resumes_ms = 0

    def feed(self, event: dict[str, Any]) -> None:
        self.seq = int(event["seq"])
        payload = event["payload"]
        if payload.get("agent_id"):
            return  # a sub-agent's own events say nothing about the main agent
        kind = event["kind"]
        if kind == "assistant_text" and payload.get("text"):
            text = str(payload["text"])
            self._message = {
                **event,
                "payload": {
                    "turn_id": payload.get("turn_id"),
                    "text": text if len(text) <= 8192 else "..." + text[-8192:],
                },
            }
        elif kind == "question_required":
            self._card, self._progress = event, None
        elif self._card and payload.get("question_id") == self._card["payload"].get("question_id"):
            if kind == "question_progress":
                self._progress = event
            elif kind == "question_resolved":
                self._card, self._progress = None, None
        step = _STEPS.get(kind)
        if step is not None:
            step(self, payload, int(event["ts_ms"]))

    def _starts_over(self, _payload: dict[str, Any], _at_ms: int) -> None:
        self._reset()
        self.whole = True

    def _call(self, payload: dict[str, Any], at_ms: int) -> None:
        self._commands.started(
            str(payload.get("call_id") or ""),
            str(payload.get("name") or ""),
            payload.get("input"),
            at_ms,
        )

    def _result(self, payload: dict[str, Any], at_ms: int) -> None:
        self._commands.ended(str(payload.get("call_id") or ""), at_ms)

    def _thinks(self, _payload: dict[str, Any], _at_ms: int) -> None:
        self._commands.spoke()

    def _writes(self, payload: dict[str, Any], _at_ms: int) -> None:
        self._commands.spoke()
        self._said = str(payload.get("text") or "") or self._said

    def _waits(self, payload: dict[str, Any], _at_ms: int) -> None:
        tasks = payload.get("tasks")
        names = [_label(task) for task in tasks] if isinstance(tasks, list) else []
        self._background = [name for name in names if name][:_MAX_TASKS]

    def _asks(self, payload: dict[str, Any], _at_ms: int) -> None:
        # A live card is the service's to tell; this one outlives its turn.
        if payload.get("deferred"):
            self._question = str(payload.get("question_id") or "")

    def _answered(self, payload: dict[str, Any], _at_ms: int) -> None:
        if str(payload.get("question_id") or "") == self._question:
            self._question = ""

    def _plans(self, _payload: dict[str, Any], _at_ms: int) -> None:
        self._plan = True

    def _decided(self, _payload: dict[str, Any], _at_ms: int) -> None:
        self._plan = False

    def _needs_secret(self, payload: dict[str, Any], _at_ms: int) -> None:
        expires = payload.get("expires_ms")
        self._credentials[str(payload.get("request_id") or "")] = int(expires or 0)

    def _got_secret(self, payload: dict[str, Any], _at_ms: int) -> None:
        self._credentials.pop(str(payload.get("request_id") or ""), None)

    def _ends(self, payload: dict[str, Any], _at_ms: int) -> None:
        if self._outcome:
            return  # The first end of a turn stands (``AgentChatStore.turn_terminal``).
        self._outcome = str(payload.get("status") or "")
        self._background = []
        self._commands = OpenCommands()

    def _resumes(self, payload: dict[str, Any], _at_ms: int) -> None:
        scheduled = payload.get("state") == "scheduled"
        self._resumes_ms = int(payload.get("at_ms") or 0) if scheduled else 0

    def preview(self) -> tuple[dict[str, Any], ...]:
        if not self._card:
            return ()
        events = [self._card]
        if self._progress:
            events.append(self._progress)
        turn_id = self._card["payload"].get("turn_id")
        if self._message and self._message["payload"].get("turn_id") == turn_id:
            events.insert(0, self._message)
        return tuple(sorted(events, key=lambda event: event["seq"]))

    def state(self, *, running: bool, now: int) -> ThreadState:
        if running:
            if any(not expires or expires > now for expires in self._credentials.values()):
                return ThreadState(needs="credential", preview=self.preview())
            waiting = self._background or self._commands.waiting_on(now)
            return ThreadState(waiting_on=waiting, preview=self.preview())
        return ThreadState(
            needs=self._needs(),
            outcome=self._outcome,
            resumes_ms=self._resumes_ms,
            preview=self.preview(),
        )

    def _needs(self) -> str:
        if self._question:
            return "question"
        if self._plan:
            return "plan"
        if self._outcome == "error":
            return "" if self._resumes_ms else "failed"
        if self._outcome == "done" and asks_in_words(self._said):
            return "reply"
        return ""


_STEPS: Final[dict[str, Callable[[_Fold, dict[str, Any], int], None]]] = {
    "turn_started": _Fold._starts_over,
    CLEARED_KIND: _Fold._starts_over,
    "turn_finished": _Fold._ends,
    "background_wait": _Fold._waits,
    "tool_call": _Fold._call,
    "tool_result": _Fold._result,
    "assistant_text": _Fold._writes,
    "reasoning": _Fold._thinks,
    "question_required": _Fold._asks,
    "question_resolved": _Fold._answered,
    "plan_ready": _Fold._plans,
    "plan_resolved": _Fold._decided,
    "credential_required": _Fold._needs_secret,
    "credential_resolved": _Fold._got_secret,
    "limit_resume": _Fold._resumes,
}

#: The events the state is read from.
STATE_KINDS: Final[tuple[str, ...]] = (*_STEPS, "question_progress")

# A resting thread reports only outcome, deferred cards and a final question.
# Exclude tool bodies at the SQL predicate, before SQLite parses any JSON.
_REST_KINDS: Final = (
    "turn_started", CLEARED_KIND, "turn_finished", "assistant_text",
    "question_required", "question_progress", "question_resolved", "plan_ready", "plan_resolved",
    "limit_resume",
)


@dataclass(slots=True)
class _Entry:
    fold: _Fold
    created_ms: int
    cleared_seq: int


class ThreadStates:
    """The threads' states, kept between requests: a request reads only new events."""

    def __init__(self, limit: int = _MAX_ENTRIES) -> None:
        self._limit = max(1, limit)
        self._lock = threading.Lock()
        self._entries: OrderedDict[str, _Entry] = OrderedDict()

    def _resolve_locked(
        self,
        store: AgentChatStore,
        session: AgentChatSession,
        last: int,
        running: bool,
        now_val: int,
    ) -> ThreadState:
        session_id = session.session_id
        entry = self._entries.get(session_id)
        if entry is not None and (
            entry.created_ms != session.created_ms
            or entry.cleared_seq != session.cleared_seq
            or last < entry.fold.seq
        ):
            entry = None
        if entry is None:
            entry = self._opened(session, max(0, last - _REST_TAIL))
        if running:
            self._feed(store, session_id, entry.fold, last)
        elif last > entry.fold.seq:
            self._feed(store, session_id, entry.fold, last, _REST_KINDS)
            # A reattached turn needs the commands and credentials we skipped.
            entry.fold.whole = False
        if running and not entry.fold.whole:
            # A turn longer than the tail: its open calls and its wait can
            # lie anywhere in it.
            floor, _ = store.latest_turn_window(session_id)
            entry = self._opened(session, floor)
            entry.fold.whole = True
            self._feed(store, session_id, entry.fold, last)
        self._entries[session_id] = entry
        self._entries.move_to_end(session_id)
        while len(self._entries) > self._limit:
            self._entries.popitem(last=False)
        return entry.fold.state(running=running, now=now_val)

    def read(
        self,
        store: AgentChatStore,
        session: AgentChatSession,
        *,
        running: bool,
        now: int | None = None,
    ) -> ThreadState:
        with self._lock:
            last = store.last_seq(session.session_id)
            return self._resolve_locked(
                store, session, last, running, now_ms() if now is None else now
            )

    def read_many(
        self,
        store: AgentChatStore,
        sessions: Sequence[AgentChatSession],
        running_ids: Collection[str],
        now: int | None = None,
    ) -> dict[str, ThreadState]:
        """Batch-read states for many threads with ONE ``last_seqs`` query."""
        if not sessions:
            return {}
        ids = [s.session_id for s in sessions]
        batch_fn = getattr(store, "last_seqs", None)
        lasts = (
            batch_fn(ids)
            if callable(batch_fn)
            else {sid: store.last_seq(sid) for sid in ids}
        )
        running_set = set(running_ids)
        now_val = now_ms() if now is None else now
        out: dict[str, ThreadState] = {}
        with self._lock:
            for session in sessions:
                sid = session.session_id
                out[sid] = self._resolve_locked(
                    store, session, int(lasts.get(sid, 0)), sid in running_set, now_val
                )
        return out

    @staticmethod
    def _opened(session: AgentChatSession, floor: int) -> _Entry:
        return _Entry(_Fold(floor), session.created_ms, session.cleared_seq)

    @staticmethod
    def _feed(
        store: AgentChatStore, session_id: str, fold: _Fold, last: int,
        kinds: tuple[str, ...] = STATE_KINDS,
    ) -> None:
        if last <= fold.seq:
            return
        for event in store.list_events_of(session_id, kinds, after_seq=fold.seq):
            fold.feed(event)
        # Events of other kinds are read past, so they are not scanned again.
        fold.seq = max(fold.seq, last)
