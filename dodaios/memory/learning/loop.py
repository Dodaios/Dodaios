"""The loop: collect finished turns, keep what matters, cheaply and reliably.

What it costs:

* nothing for an ordinary turn. A deterministic filter
  (:mod:`dodaios.memory.learning.signals`) marks the few turns in which the
  user talks about themselves, a preference, a correction or a plan; a
  conversation without such a turn is never shown to a model;
* next to nothing for "remember that X": an explicit request with its content is
  saved at once in the user's own words, without a model, so it can never be
  lost to a provider failure. On a turn without the remember tool (typed chat)
  one tiny call then asks whether the sentence is private, unless the word list
  has said so: no other model has judged it, and it would be always in mind. A
  private one is then reviewed once, to end what it corrects;
* one small model call per conversation that did hold a signal, when the
  call ends (``VoiceSessionEnded``), after ``idle_review_seconds`` of quiet,
  or after ``review_every_turns`` turns in a very long conversation. A bare
  "remember that" (pointing at something said before) is reviewed at once.

Where a review writes: into the memory vault (``data/memory/vault.db``,
ADR-0044) while one runs, which is the default; the lead's notebooks
(``society/jarvis/USER.md`` and ``MEMORY.md``) are written only on an install
without a vault. The assistant's profile page shows both (``soul_routes``).

Voice turns arrive as ``VoiceTurnCompleted`` (every voice engine publishes it).
Typed turns on Jarvis' own chat arrive through the chat surface's completion
hook (:meth:`JarvisLearningLoop.chat_turn_completed`). Society agents have
their own loop and never feed this one.

Turns stay pending until a review has really looked at them: a failed or
cancelled review hands them back, and a failing reviewer is retried after a
growing pause, never on every turn. The reviewer asks the Jarvis lead's
provider, on its subscription when one is signed in (``review.seat_choices``),
so after four failed reviews in a row the turns are dropped with one log line,
unless the cause is a configuration fault (a spent usage limit, a rejected key,
a signed-out login): then the turns stay pending, and ONE written notice
(``memory_health``) tells the person which seat stopped and how to fix it.
Every review and merge call leaves a ``review`` line in the learning ledger
naming its seat, its billing mode and how it ended (``answered``, ``failed``,
``dropped``). Nothing here runs on the voice path.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from typing import Any, Final

from dodaios.memory.learning.notebook import JarvisNotebook
from dodaios.memory.learning.review import Proposal, Turn, build_prompt, excerpt, validate
from dodaios.memory.learning.signals import has_signal, is_correction

log = logging.getLogger(__name__)

Reviewer = Callable[[str], Awaitable[list[dict[str, Any]] | None]]

#: Turns kept per conversation (enough for any review window).
_KEEP_TURNS: Final[int] = 40
#: Signal turns shown to one review; a conversation rarely has more.
_MAX_SIGNAL_TURNS: Final[int] = 8
#: Conversations tracked at once; the least recently active one goes beyond this.
_MAX_CONVERSATIONS: Final[int] = 32
#: Pause after a failed review, doubled per consecutive failure up to the cap.
_BACKOFF_S: Final[float] = 60.0
_BACKOFF_CAP_S: Final[float] = 3_600.0
#: Consecutive failed reviews (the first plus three retries after the pause)
#: after which the turns are dropped. The reviewer asks only the Jarvis
#: provider's seats, so a seat that keeps failing must not keep its turns forever.
_MAX_FAILURES: Final[int] = 4
#: Memory upkeep: first run after boot settles, then an hourly check whether
#: the daily tidy-up is due (the pass itself runs at most once a day).
_UPKEEP_FIRST_DELAY_S: Final[float] = 120.0
_UPKEEP_INTERVAL_S: Final[float] = 3_600.0
#: How often queued conversation episodes are picked up.
_UPKEEP_TICK_S: Final[float] = 600.0


_TRACE_NOTE_CHARS: Final[int] = 100
_TRACE_MAX_CHARS: Final[int] = 400


def _completed_chat_tools(events: list[dict[str, Any]]) -> tuple[str, ...]:
    """Count a remember call only when its result confirms the write."""
    successful = {
        (e.get("payload") or {}).get("call_id") for e in events
        if e.get("kind") == "tool_result" and not (e.get("payload") or {}).get("is_error")
    } - {None, ""}
    calls = [e.get("payload") or {} for e in events if e.get("kind") == "tool_call"]
    return tuple(
        str(call["name"]) for call in calls if call.get("name")
        and (call["name"] != "remember" or call.get("call_id") in successful)
    )


def tool_trace(events: list[dict[str, Any]]) -> str:
    """A factual line about a turn that is worth a lesson, else ``""``.

    Two cases, found without a model: a tool failed and a later tool call
    succeeded (the assistant worked around the failure), and the owner denied
    an approval. The review judges whether any of it is reusable.
    """
    names: dict[str, str] = {}
    results: list[tuple[str, bool, str]] = []
    denied: list[str] = []
    asked: dict[str, str] = {}
    for event in events:
        payload = event.get("payload") or {}
        kind = event.get("kind")
        call_id = str(payload.get("call_id") or "")
        if kind == "tool_call" and call_id:
            names[call_id] = str(payload.get("name") or "tool")
        elif kind == "tool_result":
            note = " ".join(str(payload.get("output") or "").split())[:_TRACE_NOTE_CHARS]
            results.append((names.get(call_id, "tool"), bool(payload.get("is_error")), note))
        elif kind == "approval_required":
            asked[str(payload.get("approval_id") or "")] = str(payload.get("name") or "tool")
        elif kind == "approval_resolved" and payload.get("decision") == "deny":
            denied.append(asked.get(str(payload.get("approval_id") or ""), "an action"))
    parts: list[str] = []
    first_failure = next((i for i, (_, failed, _) in enumerate(results) if failed), None)
    if first_failure is not None and results and not results[-1][1]:
        failed = [f"{name} ({note})" for name, bad, note in results if bad]
        worked = [name for name, bad, _ in results[first_failure:] if not bad]
        parts.append(f"failed: {'; '.join(failed[:3])}; then worked: {', '.join(worked[:3])}")
    if denied:
        parts.append(f"the owner denied approval for: {', '.join(denied[:3])}")
    return " | ".join(parts)[:_TRACE_MAX_CHARS]


def _seat_of(reviewer: Any) -> dict[str, str]:
    """Seat, runner and billing of the reviewer's last call, for the ledger."""
    fields = getattr(getattr(reviewer, "last_choice", None), "ledger_fields", None)
    return fields() if callable(fields) else {}


@dataclass
class _Conversation:
    turns: list[Turn] = field(default_factory=list)
    #: Parallel to ``turns``: did the signal filter pick this turn?
    signals: list[bool] = field(default_factory=list)
    unreviewed: int = 0
    timer: asyncio.TimerHandle | None = None
    last_seen: float = 0.0
    failures: int = 0
    retry_at: float = 0.0
    reviewing: bool = False

    def picked(self) -> list[int]:
        """Indices of the unreviewed turns the signal filter picked."""
        start = len(self.turns) - self.unreviewed
        return [i for i in range(start, len(self.turns)) if self.signals[i]]


class JarvisLearningLoop:
    """See the module docstring."""

    def __init__(
        self,
        notebook: JarvisNotebook,
        reviewer: Reviewer,
        *,
        review_every_turns: int = 30,
        idle_review_seconds: float = 300.0,
        compactor: Reviewer | None = None,
        vault_reviewer: Reviewer | None = None,
        upkeep_reviewer: Reviewer | None = None,
        episode_reviewer: Reviewer | None = None,
        privacy_judge: Callable[[str], Awaitable[Any]] | None = None,
    ) -> None:
        self.notebook = notebook
        self._reviewer = reviewer
        #: Reviews write into the memory vault (ADR-0044) while one runs.
        self._vault_reviewer = vault_reviewer
        #: Merges near-duplicate memories once a day (vault.consolidate).
        self._upkeep_reviewer = upkeep_reviewer
        #: Turns compacted conversation summaries into episodes (vault.episodes).
        self._episode_reviewer = episode_reviewer
        #: Says whether a sentence saved without a model is private.
        self._privacy_judge = privacy_judge
        self._compactor = compactor
        self._every = max(1, int(review_every_turns))
        self._idle_s = max(0.0, float(idle_review_seconds))
        self._conversations: dict[str, _Conversation] = {}
        self._lock = asyncio.Lock()
        self._tasks: set[asyncio.Task[Any]] = set()
        self._subscriptions: list[tuple[type[Any], Any]] = []
        self._bus: Any = None
        self._stopped = False
        #: Why the latest unanswered review failed (read by ``review``).
        self._last_failure: Any = None
        #: The reviewer the latest review asked: the vault's while a vault
        #: runs, else the notebooks'. Its seat goes into the ledger.
        self._asked: Any = reviewer
        #: The configuration fault already written up in the conversation
        #: (cause, provider, model); ``None`` after a recovery.
        self._health_key: tuple[str, str, str] | None = None
        #: Model calls made (diagnostics and tests).
        self.review_calls = 0
        self.compact_calls = 0

    # ── wiring ───────────────────────────────────────────────────────────

    def start(self, bus: Any) -> None:
        from dodaios.core.events import VoiceSessionEnded, VoiceTurnCompleted

        if self._bus is not None:
            return
        self._bus = bus
        self._stopped = False
        for event_type, handler in (
            (VoiceTurnCompleted, self._on_voice_turn),
            (VoiceSessionEnded, self._on_voice_ended),
        ):
            bus.subscribe(event_type, handler)
            self._subscriptions.append((event_type, handler))
        self._spawn(self._warm_and_compact(), name="jarvis-learning-warm")
        if self._vault_reviewer is not None:
            self._spawn(self._memory_upkeep(), name="memory-vault-upkeep")

    async def _memory_upkeep(self) -> None:
        """Background vault upkeep: learn once from the old chats, tidy up daily."""
        from dodaios.core.config import DATA_DIR
        from dodaios.memory.vault import backfill, calendar_sync, consolidate, episodes
        from dodaios.memory.vault import runtime as vault_runtime

        await asyncio.sleep(_UPKEEP_FIRST_DELAY_S)
        vault = vault_runtime.active()
        if vault is not None and self._vault_reviewer is not None and not self._stopped:
            await backfill.run_once(vault, self._vault_reviewer, DATA_DIR)
        last_hourly = 0.0
        while not self._stopped:
            vault = vault_runtime.active()
            if vault is not None and self._episode_reviewer is not None:
                await episodes.process(vault, self._episode_reviewer)
            if vault is not None and time.monotonic() - last_hourly >= _UPKEEP_INTERVAL_S:
                last_hourly = time.monotonic()
                if self._upkeep_reviewer is not None:
                    from dodaios.agent_chat.lead import post_memory_tidy

                    await consolidate.run_if_due(vault, self._upkeep_reviewer, post_memory_tidy)
                if not vault_runtime.learning_paused():
                    await calendar_sync.sync(vault)
            await asyncio.sleep(_UPKEEP_TICK_S)

    async def _warm_and_compact(self) -> None:
        await asyncio.to_thread(self.notebook.warm)
        await self.compact()

    async def stop(self, *, timeout_s: float = 5.0) -> None:
        """Detach and let running work finish briefly; explicit requests are already saved."""
        self._stopped = True
        for event_type, handler in self._subscriptions:
            try:
                self._bus.unsubscribe(event_type, handler)
            except Exception:  # broad-except: teardown reports, never raises
                log.debug("learning: could not detach %s", event_type.__name__, exc_info=True)
        self._subscriptions.clear()
        self._bus = None
        for conversation in self._conversations.values():
            if conversation.timer is not None:
                conversation.timer.cancel()
                conversation.timer = None
        tasks = tuple(self._tasks)
        if tasks:
            # Let a deterministic save that is already writing finish; a model
            # review still waiting on its provider is cancelled.
            _, pending = await asyncio.wait(tasks, timeout=min(1.0, timeout_s))
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.wait(pending, timeout=timeout_s)

    def _spawn(self, work: Awaitable[Any], *, name: str) -> None:
        try:
            task = asyncio.get_running_loop().create_task(self._guarded(work), name=name)
        except RuntimeError:  # no event loop (shutdown / sync caller): drop the work cleanly
            if asyncio.iscoroutine(work):
                work.close()
            return
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    @staticmethod
    async def _guarded(work: Awaitable[Any]) -> None:
        try:
            await work
        except asyncio.CancelledError:
            raise
        except Exception:  # broad-except: background learning must never surface
            log.warning("learning: background work failed", exc_info=True)

    # ── inputs ───────────────────────────────────────────────────────────

    @staticmethod
    def _voice_key(event: Any) -> str:
        session = str(getattr(event, "session_id", "") or "").strip()
        return "voice:" + (session or "unknown")

    async def _on_voice_turn(self, event: Any) -> None:
        key = self._voice_key(event)
        session_id = str(getattr(event, "session_id", "") or "")
        turn_id = str(getattr(event, "turn_id", "") or "")
        turns = getattr(event, "learning_turns", None)
        if turns is not None:
            for user, assistant, remembered in turns:
                self.record(key, Turn(
                    user=user, assistant=assistant, channel="voice", session_id=session_id,
                    turn_id=turn_id, tools=("remember",) if remembered else (),
                ))
            return
        tools = tuple(str(t) for t in (getattr(event, "tool_calls", ()) or ()))
        self.record(
            key,
            Turn(
                user=str(getattr(event, "user_text", "") or "").strip(),
                assistant=str(getattr(event, "jarvis_text", "") or "").strip(),
                channel="voice",
                tools=tools,
                session_id=session_id,
                turn_id=turn_id,
            ),
        )

    async def _on_voice_ended(self, event: Any) -> None:
        self._schedule(self._voice_key(event), reason="call ended", drop=True, force=True)

    async def chat_turn_completed(self, session: Any, completion: Any) -> None:
        """Jarvis chat surface hook: one typed turn with its tool names."""
        from dodaios.society.memory_intent import user_evidence

        if self._stopped:
            return
        turn = getattr(completion, "turn", None)
        if turn is not None and not getattr(turn, "direct_user", True):
            return  # Routine and agent-injected turns are not the user speaking.
        try:
            events = json.loads(completion.events_json)
        except (TypeError, ValueError):
            log.debug("learning: unreadable chat completion", exc_info=True)
            return
        # What the person typed, never attachments or transport scaffolding:
        # only those words may later serve as evidence.
        messages = [e for e in events if e.get("kind") == "user_message"]
        typed = [user_evidence(e) for e in messages]
        user = typed[-1].strip() if typed else ""
        try:
            seq = int(messages[-1].get("seq") or 0) if messages else 0
        except (TypeError, ValueError):
            seq = 0  # An unnumbered event: the memory links by its quote instead.
        if not messages:
            user = user_evidence({"payload": {"text": getattr(turn, "user_text", "")}}).strip()
        answer = "\n".join(
            str((e.get("payload") or {}).get("text") or "")
            for e in events
            if e.get("kind") == "assistant_text"
        ).strip()
        session_id = str(getattr(session, "session_id", "") or "")
        trace = tool_trace(events)
        self.record(
            "chat:" + (session_id or "unknown"),
            Turn(
                user=user,
                assistant=answer,
                channel="chat",
                tools=_completed_chat_tools(events),
                session_id=session_id,
                turn_id=str(getattr(turn, "turn_id", "") or ""),
                seq=seq,
                trace=trace,
            ),
        )

    def record(self, key: str, turn: Turn) -> None:
        """File one finished turn and fire whichever trigger it completes."""
        if not turn.user or self._stopped:
            return
        from dodaios.society.memory_intent import requested_memory

        conversation = self._conversations.get(key)
        if conversation is None:
            self._make_room()
            conversation = self._conversations[key] = _Conversation()
        conversation.last_seen = time.monotonic()
        request = requested_memory(turn.user)
        signal = request == "" or (request is None and (has_signal(turn.user) or bool(turn.trace)))
        if request is not None and "remember" in turn.tools:
            # The conversation model already saved it through the remember tool.
            request = None
            signal = bool(turn.trace)
        # A self-contained request is saved right here; only a bare "remember
        # that" still needs the model to see what "that" was.
        if is_correction(turn.user):
            self._spawn(self._count_repeat(turn.user), name="jarvis-learning-repeat")
        conversation.turns.append(turn)
        conversation.signals.append(signal)
        del conversation.turns[:-_KEEP_TURNS]
        del conversation.signals[:-_KEEP_TURNS]
        conversation.unreviewed = min(conversation.unreviewed + 1, _KEEP_TURNS)
        if request == "" and len(conversation.turns) > 1:
            # "Remember that" points at what was said just before: show it too.
            conversation.signals[-2] = True
            conversation.unreviewed = max(conversation.unreviewed, 2)
        if request:
            self._spawn(self._remember(turn, request), name="jarvis-learning-remember")
        if request == "":
            self._schedule(key, reason="remember request", force=True)
        elif conversation.unreviewed >= self._every:
            self._schedule(key, reason=f"{conversation.unreviewed} turns")
        else:
            self._arm_idle(key, conversation)

    async def _count_repeat(self, correction: str) -> None:
        """Count a correction that says a stored lesson again (free, no model)."""
        from dodaios.memory.vault import lessons
        from dodaios.memory.vault import runtime as vault_runtime

        vault = vault_runtime.active()
        if vault is None or vault_runtime.learning_paused():
            return
        repeated = await asyncio.to_thread(lessons.note_repeat, vault, correction)
        if repeated is not None:
            vault_runtime.changed()

    def _make_room(self) -> None:
        """Past the cap, review and forget the least recently active conversation."""
        idle = [key for key, c in self._conversations.items() if not c.reviewing]
        if len(self._conversations) < _MAX_CONVERSATIONS or not idle:
            return
        oldest = min(idle, key=lambda key: self._conversations[key].last_seen)
        self._schedule(oldest, reason="evicted", drop=True, force=True)

    # ── triggers ─────────────────────────────────────────────────────────

    def _arm_idle(self, key: str, conversation: _Conversation, delay: float | None = None) -> None:
        if conversation.timer is not None:
            conversation.timer.cancel()
            conversation.timer = None
        wait = self._idle_s if delay is None else delay
        if not wait or self._stopped:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:  # no event loop: no idle timer to arm, nothing lost
            return
        conversation.timer = loop.call_later(
            wait, lambda: self._schedule(key, reason="quiet conversation", force=True)
        )

    def _schedule(self, key: str, *, reason: str, drop: bool = False, force: bool = False) -> None:
        """Start a background review; ``drop`` forgets the conversation after it.

        A conversation whose unreviewed turns hold no signal is settled here,
        without a task and without a model call. ``force`` ignores the pause
        after a failed review (a call ended, the conversation went quiet).
        """
        conversation = self._conversations.get(key)
        if conversation is None or self._stopped:
            return
        if conversation.timer is not None:
            conversation.timer.cancel()
            conversation.timer = None
        if conversation.unreviewed and not conversation.picked() and not conversation.reviewing:
            conversation.unreviewed = 0  # Nothing worth a model call was said.
        if not conversation.unreviewed:
            if drop and not conversation.reviewing:
                self._conversations.pop(key, None)
            return
        if not force and time.monotonic() < conversation.retry_at:
            self._arm_idle(key, conversation, conversation.retry_at - time.monotonic())
            return
        self._spawn(self._review_then(key, reason, drop), name=f"jarvis-learning-{key[:24]}")

    async def _review_then(self, key: str, reason: str, drop: bool) -> None:
        try:
            await self.review(key, reason=reason)
        finally:
            conversation = self._conversations.get(key)
            if drop and conversation is not None:
                if conversation.unreviewed and not self._stopped:
                    # The review failed; keep the turns until the pause is over.
                    self._arm_idle(
                        key, conversation, max(1.0, conversation.retry_at - time.monotonic())
                    )
                elif not conversation.unreviewed:
                    self._conversations.pop(key, None)

    # ── the review ───────────────────────────────────────────────────────

    async def review(self, key: str, *, reason: str = "manual") -> int:
        """Review the picked turns of ``key``; returns the changes written."""
        async with self._lock:  # One writer; a later review sees the earlier result.
            conversation = self._conversations.get(key)
            if conversation is None or not conversation.unreviewed:
                return 0
            count = conversation.unreviewed
            picked = conversation.picked()[-_MAX_SIGNAL_TURNS:]
            if not picked:
                conversation.unreviewed = 0
                return 0
            said = excerpt(conversation.turns, picked)
            # Where each picked line was said, so a memory links back to it.
            anchors = [
                {"user": conversation.turns[i].user, **conversation.turns[i].anchor()}
                for i in picked
            ]
            conversation.unreviewed = 0
            conversation.reviewing = True
            answered = False
            written = 0
            outcome = "failed"
            self._last_failure = None
            try:
                written, answered = await self._review_said(said, reason, anchors)
            finally:
                conversation.reviewing = False
                if answered:
                    outcome = "answered"
                fault = self._last_failure if not answered else None
                #: Only the person can fix a configuration fault (a spent limit,
                #: a rejected key, a signed-out login), so the turns wait for
                #: that instead of being dropped after a few useless retries.
                waiting_on_person = bool(fault is not None and fault.configuration)
                if (
                    not answered
                    and not waiting_on_person
                    and conversation.failures + 1 >= _MAX_FAILURES
                ):
                    # The seat kept failing: give these turns up (turns that
                    # arrived meanwhile stay) and start the count afresh.
                    outcome = "dropped"
                    log.warning(
                        "learning: dropped %d turn(s) of %s after %d failed reviews; "
                        "only the assistant provider's seats are asked",
                        count,
                        key,
                        conversation.failures + 1,
                    )
                    conversation.failures = 0
                    conversation.retry_at = 0.0
                elif not answered:
                    # Hand the turns back for the next attempt, after a pause.
                    conversation.unreviewed = min(conversation.unreviewed + count, _KEEP_TURNS)
                    conversation.failures += 1
                    conversation.retry_at = time.monotonic() + min(
                        _BACKOFF_CAP_S, _BACKOFF_S * 2 ** min(conversation.failures - 1, 12)
                    )
                else:
                    conversation.failures = 0
                    conversation.retry_at = 0.0
            await asyncio.to_thread(
                self.notebook.note_review,
                source=f"review: {reason}",
                outcome=outcome,
                changes=written,
                seat=_seat_of(self._asked),
            )
            await self._note_health(answered, self._last_failure)
            if written:
                log.info("learning: %d memory change(s) from %s", written, key)
                await self._compact_locked()
                await asyncio.to_thread(self.notebook.warm)
            return written

    async def _note_health(self, answered: bool, failure: Any) -> None:
        """Write ONE notice per configuration fault; reset it on recovery.

        Never spoken, never on every failure: again only when the cause (or
        the seat) changes, or after a review answered and a new fault follows.
        """
        if answered:
            self._health_key = None
            return
        if failure is None or not failure.configuration:
            return
        key = (failure.cause, failure.provider, failure.model)
        if key == self._health_key:
            return
        from dodaios.agent_chat.lead import post_memory_health
        from dodaios.memory.learning.review import health_sentence

        log.warning(
            "learning: reviews stopped on %s/%s (%s); turns are kept until it is fixed",
            failure.provider,
            failure.model or "default model",
            failure.cause,
        )
        if await post_memory_health(
            health_sentence(failure), provider=failure.provider, cause=failure.cause
        ):
            self._health_key = key

    async def _review_said(
        self,
        said: list[dict[str, str]],
        reason: str,
        anchors: list[dict[str, Any]] | None = None,
    ) -> tuple[int, bool]:
        """``(changes written, a reviewer answered)``; raises only on I/O faults."""
        from dodaios.memory.vault import runtime as vault_runtime

        vault = vault_runtime.active()
        if vault is not None and self._vault_reviewer is not None:
            self._asked = self._vault_reviewer
            return await self._review_into_vault(vault, said, reason, anchors)
        self._asked = self._reviewer
        entries = await asyncio.to_thread(self.notebook.entries)
        prompt = build_prompt(said, entries=entries, usage=self.notebook.usage(entries))
        log.info("learning: reviewing %d picked turn(s) (%s)", len(said), reason)
        self.review_calls += 1
        try:
            raw = await self._reviewer(prompt)
        except asyncio.CancelledError:
            raise
        except Exception:  # broad-except: a provider fault is a failed review, retried later
            log.warning("learning: reviewer failed", exc_info=True)
            raw = None
        if raw is None:
            self._last_failure = getattr(self._reviewer, "last_failure", None)
            return 0, False
        seat = _seat_of(self._reviewer)
        # Evidence may come from the picked turns only: nothing else was shown.
        accepted, rejected = validate(
            raw, user_texts=[row["user"] for row in said], entries=entries
        )
        for why in rejected:
            log.info("learning: rejected a proposal — %s", why)
        written = 0
        for proposal in accepted:
            written += await asyncio.to_thread(self._apply_proposal, proposal, reason, seat)
        return written, True

    async def _review_into_vault(
        self,
        vault: Any,
        said: list[dict[str, str]],
        reason: str,
        anchors: list[dict[str, Any]] | None = None,
    ) -> tuple[int, bool]:
        """One reconcile call: what was said against the nearest stored memories."""
        from dodaios.memory.vault import reconcile
        from dodaios.memory.vault import runtime as vault_runtime

        reviewer = self._vault_reviewer
        if reviewer is None:
            return 0, False
        stored = said[-1].get("stored_as", "")
        if vault_runtime.learning_paused() and not stored:
            # The user paused learning: these turns are dropped, never queued for later. What
            # they asked to remember is no learning, and it is stored while paused.
            log.info("learning: paused by the user; %d turn(s) not reviewed", len(said))
            self._asked = None  # No model was asked, so the ledger names no seat.
            return 0, True
        if stored and not await asyncio.to_thread(self._is_private, vault, stored):
            return 0, True  # Forgotten, replaced or called "Not private" since: nothing to do.
        shown = await asyncio.to_thread(reconcile.nearest, vault, said)
        if stored:
            asked_at = (anchors or [{}])[-1].get("asked_at", "")
            shown = await asyncio.to_thread(self._correctable, vault, shown, asked_at)
        prompt = reconcile.build_prompt(said, shown)
        log.info("learning: reconciling %d picked turn(s) with the vault (%s)", len(said), reason)
        self.review_calls += 1
        try:
            raw = await reviewer(prompt)
        except asyncio.CancelledError:
            raise
        except Exception:  # broad-except: a provider fault is a failed review, retried later
            log.warning("learning: vault reviewer failed", exc_info=True)
            raw = None
        if raw is None:
            self._last_failure = getattr(reviewer, "last_failure", None)
            return 0, False
        ops, rejected = reconcile.validate(
            reconcile.corrections(raw, vault.get(stored)) if stored else raw,
            user_texts=[row["user"] for row in said],
            shown=shown,
            outside=[
                row.get(key, "") for row in said for key in ("assistant_before", "tool_trace")
            ],
        )
        for why in rejected:
            log.info("learning: rejected a vault op — %s", why)
        source = {"via": "review", "reason": reason, **_seat_of(reviewer)}
        receipts: list[dict[str, Any]] = []
        written = await asyncio.to_thread(
            reconcile.apply,
            vault,
            ops,
            source=source,
            receipts=receipts,
            anchors=anchors,
            stored=stored,
        )
        if written:
            vault_runtime.changed()
        if receipts:
            from dodaios.agent_chat.lead import post_learned

            await post_learned(receipts)
        return written, True

    def _apply_proposal(self, proposal: Proposal, reason: str, seat: dict[str, str]) -> int:
        return self._write(
            seat=seat,
            target=proposal.target,
            operation=proposal.operation,
            text=proposal.text,
            entry_id=proposal.entry_id,
            importance=proposal.importance,
            origin="review",
            evidence=proposal.evidence,
            source=f"review: {reason}",
            expected=proposal.before if proposal.operation != "add" else None,
        )

    def _write(self, **change: Any) -> int:
        try:
            written = self.notebook.apply(**change)
        except (ValueError, OSError) as exc:  # filelock.Timeout is an OSError subclass too
            log.info("learning: could not apply a %s — %s", change.get("operation"), exc)
            return 0
        return 1 if written is not None else 0

    def _keep_request(self, said: str, content: str, anchor: dict[str, Any] | None = None) -> int:
        """Save an explicit remember request in the user's own words, dated.

        A full notebook never refuses it (it merges later); a request the
        remember tool already saved in this conversation is not filed twice.
        While the memory vault runs, the request goes there instead.
        """
        from dodaios.memory.vault import runtime as vault_runtime

        if vault_runtime.active() is not None:
            try:
                result = vault_runtime.remember_explicitly(
                    content, evidence=said, source="explicit request", anchor=anchor
                )
            except (LookupError, ValueError) as exc:
                log.info("learning: explicit remember request not saved — %s", exc)
                return 0
            return 1 if result.action == "added" else 0
        try:
            change = self.notebook.keep_explicit(content, evidence=said)
        except (ValueError, OSError) as exc:  # filelock.Timeout is an OSError subclass too
            log.info("learning: explicit remember request not saved — %s", exc)
            return 0
        return 1 if change is not None else 0

    async def _remember(self, turn: Turn, content: str) -> None:
        saved = await asyncio.to_thread(self._keep_request, turn.user, content, turn.anchor())
        await self._settle(turn, content)  # also when it is stored already but was never judged
        if saved:
            await self.compact()

    def settle(self, said: str, content: str) -> None:
        """:meth:`_settle` for what the remember tool saved from the user's words ``said``."""
        self._spawn(self._settle(Turn(said, channel=""), content), name="jarvis-learning-private")

    async def _settle(self, turn: Turn, content: str) -> None:
        """Is a saved request private? Then a review ends what it corrects.

        It leaves the always-on part, so the outdated sentence would stand there alone, and the
        daily tidy-up sees no private memory. The review gets a conversation of its own, which
        tries again when the provider fails.
        """
        from dodaios.memory.vault import runtime as vault_runtime

        vault = vault_runtime.active()
        asked_at = "" if vault is None else vault.now()  # the judge may take a while
        await self._judge_privacy(content)
        vault = vault_runtime.active()
        if vault is None or self._vault_reviewer is None or not turn.user:
            return
        private = await asyncio.to_thread(self._to_correct, vault, content)
        if not private or not await asyncio.to_thread(vault.profile_selection):
            return
        self._make_room()
        key = f"request:{private[0]}"
        self._conversations[key] = _Conversation(
            turns=[replace(turn, stored_as=private[0], asked_at=asked_at)],
            signals=[True],
            unreviewed=1,
            last_seen=time.monotonic(),
        )
        self._schedule(key, reason="private request", drop=True, force=True)

    @staticmethod
    def _correctable(vault: Any, near: list[Any], asked_at: str) -> list[Any]:
        """What the review of a private request is shown: the memories ``near`` it and all that
        is in mind, because what it corrects may be told in quite other words ("vegan", "I eat
        fish again"). A second try may come after a newer request, which it does not correct."""
        from dodaios.memory.vault import runtime as vault_runtime

        found = {m.id: m for m in near}
        for _, group in vault.profile_selection(max_chars=vault_runtime.budget_chars()):
            found.update((m.id, m) for m in group)
        return [m for m in found.values() if not asked_at or m.recorded_at <= asked_at]

    @staticmethod
    def _to_correct(vault: Any, content: str) -> list[str]:
        """The private memories that say ``content``, without those that replaced one: that
        corrected it already. What a review ended does not count, more may be outdated."""
        found = []
        for memory in vault.saying(content):
            prior = vault.get(memory.supersedes_id) if memory.supersedes_id else None
            replaced = prior is not None and prior.expired_at is not None
            if memory.sensitivity == "sensitive" and not replaced:
                found.append(memory.id)
        return found

    @staticmethod
    def _is_private(vault: Any, memory_id: str) -> bool:
        memory = vault.get(memory_id)
        return bool(memory and memory.sensitivity == "sensitive" and memory.is_current(vault.now()))

    async def _judge_privacy(self, content: str) -> None:
        """Take a sentence that was saved as said out of the always-on part when it is private.

        The model decides; without its answer the broad list does, as in a review. While
        learning is paused no model is asked, and after "Not private" nothing is.
        """
        from dodaios.core.profile_vocabulary import do_not_record
        from dodaios.memory.vault import runtime as vault_runtime

        vault = vault_runtime.active()
        judge = None if vault_runtime.learning_paused() else self._privacy_judge
        saved = [] if vault is None else await asyncio.to_thread(vault.saying, content)
        open_to_all = [
            m.id
            for m in saved
            if m.sensitivity == "normal" and m.source.get("private") is not False
        ]
        if vault is None or not open_to_all:
            return
        answer = None
        if judge is not None:
            try:
                answer = await judge(json.dumps({"sentence": content}, ensure_ascii=False))
            except Exception:  # broad-except: without an answer the broad list decides
                log.warning("learning: could not ask whether a request is private", exc_info=True)
        marked = 0
        if do_not_record(content) if answer is None else answer:
            for memory_id in open_to_all:
                marked += await asyncio.to_thread(vault.mark_private, memory_id)
            vault_runtime.changed()
        if judge is not None:
            await asyncio.to_thread(
                self.notebook.note_review,
                source="review: is a request private",
                outcome="failed" if answer is None else "answered",
                changes=marked,
                seat=_seat_of(judge),
            )

    # ── compaction ───────────────────────────────────────────────────────

    async def compact(self, *, force: bool = False) -> int:
        """Drop duplicates (free) and merge a notebook past its fill trigger."""
        async with self._lock:
            return await self._compact_locked(force=force)

    async def _compact_locked(self, *, force: bool = False) -> int:
        from dodaios.memory.learning import compact

        changed = 0
        books = await asyncio.to_thread(self.notebook.entries)
        for target, rows in books.items():
            for dropped, kept in compact.duplicates(rows):
                changed += await asyncio.to_thread(
                    self._write,
                    target=target,
                    operation="remove",
                    entry_id=dropped,
                    source=f"compaction: duplicate of {kept}",
                )
        if changed:
            books = await asyncio.to_thread(self.notebook.entries)
        if self._compactor is None:
            return changed
        state = await asyncio.to_thread(self.notebook.read_state)
        now = time.time()
        for target, (used, budget) in self.notebook.usage(books).items():
            last = float(state.get(f"compacted:{target}", 0.0))
            if used < budget * compact.FILL_TRIGGER:
                continue
            if not force and now - last < compact.COOLDOWN_S:
                continue
            state[f"compacted:{target}"] = now
            await asyncio.to_thread(self.notebook.write_state, state)
            changed += await self._merge(target, books[target], used, budget)
        return changed

    async def _merge(self, target: str, rows: list[Any], used: int, budget: int) -> int:
        from dodaios.memory.learning import compact
        from dodaios.memory.learning.notebook import EXPLICIT_ORIGIN

        # What the user asked to remember is theirs: never merged, never
        # expired (its date prefix would otherwise read as a passed deadline).
        rows = [e for e in rows if getattr(e, "origin", "") != EXPLICIT_ORIGIN]
        if len(rows) < 2:
            return 0
        prompt = compact.build_prompt(rows, target=target, used=used, budget=budget)
        self.compact_calls += 1
        log.info("learning: compacting %s (%d/%d chars)", target, used, budget)
        try:
            raw = await self._compactor(prompt) if self._compactor else None
        except asyncio.CancelledError:
            raise
        except Exception:  # broad-except: a failed merge leaves the notebook as it was
            log.warning("learning: compaction failed", exc_info=True)
            raw = None
        seat = _seat_of(self._compactor)
        if not isinstance(raw, dict):
            await asyncio.to_thread(
                self.notebook.note_review,
                source=f"compaction: {target}",
                outcome="failed",
                changes=0,
                seat=seat,
            )
            return 0
        merges, outdated, rejected = compact.validate(raw, rows)
        for why in rejected:
            log.info("learning: rejected a compaction — %s", why)
        texts = {e.id: e.text for e in rows}
        changed = 0
        for merge in merges:
            added = await asyncio.to_thread(
                self._write,
                target=target,
                operation="add",
                text=merge.text,
                importance=merge.importance,
                origin="compaction",
                evidence=", ".join(merge.sources),
                source="compaction: merge",
                enforce_budget=False,
                seat=seat,
            )
            if not added:
                continue  # Keep the sources when the merged entry did not land.
            changed += added
            for source in merge.sources:
                changed += await asyncio.to_thread(
                    self._write,
                    target=target,
                    operation="remove",
                    entry_id=source,
                    expected=texts[source],
                    source="compaction: merged",
                )
        for entry_id in outdated:
            changed += await asyncio.to_thread(
                self._write,
                target=target,
                operation="remove",
                entry_id=entry_id,
                expected=texts[entry_id],
                source="compaction: outdated",
            )
        await asyncio.to_thread(
            self.notebook.note_review,
            source=f"compaction: {target}",
            outcome="answered",
            changes=changed,
            seat=seat,
        )
        return changed

    def pending(self) -> dict[str, int]:
        """Unreviewed turns per conversation (diagnostics and tests)."""
        return {key: c.unreviewed for key, c in self._conversations.items() if c.unreviewed}


# ── the process-wide loop ─────────────────────────────────────────────────

_loop: JarvisLearningLoop | None = None


def current_loop() -> JarvisLearningLoop | None:
    return _loop


def start_learning(config: Any, bus: Any) -> JarvisLearningLoop | None:
    """Wire the loop for this process; ``None`` when it is switched off."""
    global _loop
    from dodaios.memory.learning import compact
    from dodaios.memory.learning import notebook as notebook_module
    from dodaios.memory.learning.review import ModelReviewer
    from dodaios.memory.vault import consolidate, episodes, reconcile

    _connect_write_feedback(bus)
    _open_vault(config)
    cfg = config.memory.learning
    if not cfg.enabled:
        notebook_module.set_active(None)
        return None
    if _loop is not None:
        return _loop
    book = notebook_module.notebook_from_config(config)
    _loop = JarvisLearningLoop(
        book,
        ModelReviewer(config),
        review_every_turns=cfg.review_every_turns,
        idle_review_seconds=cfg.idle_review_seconds,
        compactor=ModelReviewer(
            config,
            system=compact.system_prompt,
            parser=compact.parse,
            max_tokens=compact.COMPACT_MAX_TOKENS,
            caller="learning-compaction",
        ),
        vault_reviewer=ModelReviewer(
            config,
            system=reconcile.system_prompt,
            parser=reconcile.parse,
            max_tokens=reconcile.REVIEW_MAX_TOKENS,
            caller="memory-vault",
        ),
        upkeep_reviewer=ModelReviewer(
            config,
            system=consolidate.system_prompt,
            parser=consolidate.parse,
            max_tokens=consolidate.REVIEW_MAX_TOKENS,
            caller="memory-vault-upkeep",
            allow_metered=False,
        ),
        episode_reviewer=ModelReviewer(
            config,
            system=episodes.system_prompt,
            parser=episodes.parse,
            max_tokens=episodes.REVIEW_MAX_TOKENS,
            caller="memory-vault-episodes",
        ),
        privacy_judge=ModelReviewer(
            config,
            system=reconcile.judge_prompt,
            parser=reconcile.parse_judgement,
            max_tokens=reconcile.REVIEW_MAX_TOKENS,
            caller="memory-vault-private",
        ),
    )
    _loop.start(bus)
    notebook_module.set_active(book)
    return _loop


def _open_vault(config: Any) -> None:
    """Open the memory vault (ADR-0044); a fault leaves the notebooks in charge."""
    from dodaios.memory.vault import runtime as vault_runtime

    try:
        vault = vault_runtime.open_from_config(config)
    except Exception:  # broad-except: memory must never block the boot
        log.warning("memory vault: could not open it; using the notebooks", exc_info=True)
        return
    if vault is not None:
        log.info("memory vault: %s (%d current memories)", vault.path, vault.stats()["current"])
        threading.Thread(
            target=_import_legacy_once,
            args=(config, vault),
            name="memory-vault-import",
            daemon=True,
        ).start()


def _import_legacy_once(config: Any, vault: Any) -> None:
    """Copy the old wiki, notebooks and profile into a new vault, once (chunk 4)."""
    from dodaios.core.config import DATA_DIR
    from dodaios.memory.vault import legacy_import
    from dodaios.memory.vault import runtime as vault_runtime

    try:
        wiki_root = legacy_import.legacy_wiki_root(config)
    except Exception:  # broad-except: no wiki configured: import the other sources only
        log.info("memory vault import: no wiki vault found", exc_info=True)
        wiki_root = None
    try:
        if legacy_import.import_once(vault, wiki_root=wiki_root, data_dir=DATA_DIR):
            vault_runtime.changed()
    except Exception:  # broad-except: a failed import is retried on the next boot
        log.warning("memory vault: importing the old memory failed", exc_info=True)
    try:
        if legacy_import.retire_template_defaults(vault, data_dir=DATA_DIR):
            vault_runtime.changed()
    except Exception:  # broad-except: retried on the next boot
        log.warning("memory vault: closing the old template defaults failed", exc_info=True)


def _connect_write_feedback(bus: Any) -> None:
    """Show Jarvis' memory writes in the UI (``MemoryFileWrite`` on ``bus``).

    Wired even when learning is off: the remember and update_soul tools still
    write memory files then, and the person should see those writes too.
    """
    from dodaios.memory import write_feedback

    try:
        write_feedback.connect(bus)
    except RuntimeError:
        # No running event loop (a synchronous test harness): nothing to show it on.
        log.debug("learning: memory write receipts not wired (no running loop)")


async def stop_learning() -> None:
    global _loop
    from dodaios.memory import write_feedback
    from dodaios.memory.learning import notebook as notebook_module
    from dodaios.memory.vault import runtime as vault_runtime

    loop, _loop = _loop, None
    notebook_module.set_active(None)
    vault_runtime.set_active(None)
    write_feedback.disconnect()
    if loop is not None:
        await loop.stop()
