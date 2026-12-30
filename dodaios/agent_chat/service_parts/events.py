"""Subscribers, notices and the persist-then-fan-out event path."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from dodaios.agent_chat import service as _s
from dodaios.agent_chat.credential_requests import (
    CredentialSpec,
)
from dodaios.agent_chat.events import is_transient

if TYPE_CHECKING:
    from dodaios.agent_chat.service import Subscriber


if TYPE_CHECKING:
    from dodaios.agent_chat.service_parts._host_state import AgentChatHostState as _HostBase
else:
    _HostBase = object


class EventsMixin(_HostBase):
    """Subscribers, notices and the persist-then-fan-out event path."""

    # ----------------------------------------------------------- subscribe

    def _drop_subscriber(self, session_id: str, q: Subscriber) -> None:
        """A reader that stopped draining: told so, then dropped.

        What it missed is in the store; the sentinel lets its handler close
        the socket so the client reconnects and re-syncs from its last seq,
        instead of waiting on a queue nothing feeds any more.
        """
        while not q.empty():
            q.get_nowait()
        q.put_nowait(_s.SUBSCRIBER_DROPPED)
        self.unsubscribe(session_id, q)

    def subscribe(self, session_id: str) -> Subscriber:
        q: Subscriber = asyncio.Queue(maxsize=4096)
        self._subscribers.setdefault(session_id, set()).add(q)
        return q

    def unsubscribe(self, session_id: str, q: Subscriber) -> None:
        subs = self._subscribers.get(session_id)
        if subs is None:
            return
        subs.discard(q)
        if not subs:
            self._subscribers.pop(session_id, None)

    def add_event_listener(self, listener: Callable[[str, dict[str, Any]], None]) -> None:
        """Call ``listener(session_id, stored_event)`` after every stored event.

        For coordinators that react to another chat's progress (an agent
        steering a coding thread). The listener runs inline on the emitting
        path, so it must only record and schedule — never await or do I/O.
        """
        listeners = getattr(self, "_event_listeners", None)
        if listeners is None:  # a service built without __init__ (test doubles)
            listeners = self._event_listeners = []
        if listener not in listeners:
            listeners.append(listener)

    def remove_event_listener(self, listener: Callable[[str, dict[str, Any]], None]) -> None:
        listeners = getattr(self, "_event_listeners", [])
        if listener in listeners:
            listeners.remove(listener)

    async def post_notice(self, session_id: str, payload: dict[str, Any]) -> None:
        """A system line in a session's timeline that is not a turn: the agent
        society posts learned skills, login requests and queued approvals here.
        Stored like any event (kind ``notice``) so a reopened chat still shows it.

        A notice the assistant tells on its own in its conversation (a
        reminder coming due, the memory tidy-up) is worded first, as the
        message the assistant sends (``proactive_voice``)."""
        from dodaios.agent_chat import proactive_voice

        payload = dict(payload)
        if not proactive_voice.wants_voice(payload) or not self._is_lead_chat(session_id):
            payload.pop(proactive_voice.CONTEXT_KEY, None)
            await self._emit(session_id, _s.make_event("notice", payload))
            return

        async def store(worded: dict[str, Any]) -> None:
            await self._emit(session_id, _s.make_event("notice", worded))

        await proactive_voice.desk().tell(self, session_id, payload, store)

    async def record_outside_turns(self, session_id: str, events: list[dict[str, Any]]) -> None:
        """Add turns the CLI ran on this conversation outside the chat.

        History, not live work: each event keeps the time it happened, and
        nothing that follows a turn ending here (seat health, usage, a file
        report) runs for it. A turn may come in parts while the CLI is at it.
        """
        async with self._publish_lock(session_id):
            for event in events:
                if is_transient(event):
                    continue  # Never stored, so it would keep a number that is not this log's.
                if event["kind"] == "turn_started":
                    self._outside_turns.add(session_id)
                elif event["kind"] == "turn_finished":
                    self._outside_turns.discard(session_id)
                stored = await asyncio.to_thread(self.store.append_event, session_id, event)
                self._deliver_event(session_id, stored)

    async def show_voice_call(self, session_id: str, call: dict[str, Any] | None) -> None:
        """Tell the open thread what its voice call does now; ``None``: it is over."""
        if call is None:
            # With its terminal gone nothing works there, whatever its record still says.
            self._outside_turns.discard(session_id)
        self._deliver_event(session_id, _s.make_event("voice_call", call or {}))

    async def _event_vault_owner(self, session_id: str) -> str | None:
        """Only a cold, non-society chat needs to look up its session on disk."""
        if session_id.startswith("society:"):
            return self._vault_owner(session_id)
        owners = getattr(self, "_vault_owners", {})
        if session_id in owners:
            return owners[session_id]
        async with self._publish_lock(session_id):
            return await asyncio.to_thread(self._vault_owner, session_id)

    def _is_lead_chat(self, session_id: str) -> bool:
        try:
            from dodaios.agent_chat.lead import SURFACE

            session = self.store.get_session(session_id)
        except Exception:  # noqa: BLE001 - an unreadable chat gets its notice unworded
            _s.log.debug("agent chat: no session for a worded notice", exc_info=True)
            return False
        return session is not None and str(getattr(session, "surface", "") or "") == SURFACE

    def _refresh_picture_handoffs(self, session: Any) -> None:
        """Register the Dodaios chat's earlier pictures again (off the event loop).

        A lead conversation and all of its side threads are one chat to the
        person, so earlier screenshots from both the parent session and its
        recent side threads are refreshed under the canonical conversation
        scope.
        """
        try:
            from dodaios.agent_chat.side_threads import conversation_of
            from dodaios.core.image_references import register_chat_parent

            canonical_id = conversation_of(self, session.session_id)
            if canonical_id != session.session_id:
                register_chat_parent(session.session_id, canonical_id)
            events = list(
                self.store.list_events(
                    canonical_id, tail=_s.chat_attachments.EARLIER_PICTURES_EVENTS
                )
            )
            list_sides = getattr(self.store, "side_threads", None)
            if callable(list_sides):
                try:
                    side_rows = list(list_sides(canonical_id))[-20:]
                except (
                    _s.sqlite3.Error,
                    OSError,
                    RuntimeError,
                    ValueError,
                    KeyError,
                    AttributeError,
                ):
                    _s.log.debug(
                        "chat: side thread rows not listed for picture refresh", exc_info=True
                    )
                    side_rows = []
                for row in side_rows:
                    side_id = str(row.get("session_id") or "")
                    if not side_id:
                        continue
                    register_chat_parent(side_id, canonical_id)
                    events.extend(self.store.list_events(side_id, tail=20))
                events.sort(key=lambda ev: int(ev.get("ts_ms") or 0))
            _s.chat_attachments.refresh_handoffs(session.cwd, events, session_id=session.session_id)
        except Exception:  # noqa: BLE001 - only the earlier pictures go unoffered; the turn runs
            _s.log.warning("chat: earlier pictures not re-registered", exc_info=True)

    def _restore_field_save(self, session_id: str, spec: CredentialSpec) -> Callable | None:
        owner = spec.agent or self._vault_owner(session_id)
        return self._restore_credential_save(session_id, spec, owner)

    @staticmethod
    def _media_key(session_id: str, payload: dict[str, Any]) -> tuple[str, ...]:
        keys = ("turn_id", "agent_id", "call_id")
        return (session_id, *(str(payload.get(k) or "") for k in keys))

    def _image_event(
        self, session_id: str, event: dict[str, Any]
    ) -> dict[str, Any] | None:
        if event.get("kind") not in {
            "tool_call", "tool_result", "image_preview", "turn_finished",
            "conversation_cleared", "user_message",
        }:
            return event
        from dodaios.agent_chat.image_activity import ImageActivity

        if not hasattr(self, "_image_activity"):
            self._image_activity = ImageActivity()
        return self._image_activity.apply(session_id, event)

    def _vault_owner(self, session_id: str) -> str | None:
        """Whose credential vault masks this chat's events, or ``None``.

        A society seat's chat masks its agent's secrets; the lead's own chat
        (surface ``jarvis``) masks the owner's vault, which the lead keeps. A
        coding thread holds no vault. The surface is read once per chat: this
        runs for every streamed token.
        """
        if session_id.startswith("society:"):
            from dodaios.society.surface import agent_id_of

            return agent_id_of(session_id)
        owners: dict[str, str | None] = self.__dict__.setdefault("_vault_owners", {})
        if session_id in owners:
            return owners[session_id]
        session = self.store.get_session(session_id)
        if session is None:
            return None
        owner: str | None = None
        if str(getattr(session, "surface", "") or "") == "jarvis":
            from dodaios.society.roster import LEAD_AGENT_ID

            owner = LEAD_AGENT_ID
        if len(owners) > 4096:
            # A worker may still be reading the old dictionary.
            owners = self._vault_owners = {}
        owners[session_id] = owner
        return owner

    def _maybe_cancel_voice_draft(self, event: dict[str, Any], payload: dict[str, Any]) -> None:
        if event.get("kind") != "draft_resolved":
            return
        draft_id = str(payload.get("draft_id") or "")
        if not draft_id:
            return
        from dodaios.agent_chat.voice_chat_cards import (
            cancel_linked_voice_confirm,
            has_linked_voice_confirm,
        )

        if not has_linked_voice_confirm(draft_id):
            return
        task = asyncio.create_task(
            cancel_linked_voice_confirm(draft_id), name=f"voice-draft-cancel-{draft_id[:8]}"
        )
        tasks: set[asyncio.Task[Any]] = self.__dict__.setdefault("_voice_draft_tasks", set())
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    @staticmethod
    def _media_normalizable(kind: Any, payload: dict[str, Any]) -> tuple[bool, bool]:
        is_call_msg = kind == "notice" and payload.get("kind") == "call_message"
        is_queued_attachments = (
            kind == "notice"
            and payload.get("kind") == "message_queued"
            and bool(payload.get("attachments"))
        )
        should = (
            kind in {"assistant_text", "tool_result", "user_message"}
            or is_call_msg
            or is_queued_attachments
        )
        return should, is_call_msg

    def _remember_media_tool(
        self, kind: Any, call_key: tuple[str, ...], payload: dict[str, Any]
    ) -> None:
        if not hasattr(self, "_media_calls"):
            self._media_calls: dict[tuple[str, ...], tuple[str, bool]] = {}
        if kind == "tool_call" and call_key[-1]:
            from dodaios.agent_chat.media import is_node_inspection

            # Keep only the delivery decision, never the whole node spec.
            if len(self._media_calls) > 4096:
                self._media_calls.clear()
            name = str(payload.get("name") or "")
            self._media_calls[call_key] = name, is_node_inspection(name, payload.get("input"))

    async def _emit(self, session_id: str, event: dict[str, Any]) -> None:
        # Every runner's reply passes here, so no reader sees the raw block.
        event, suggestion = _s.turn_prompts.take_next_message(event)
        await self._deliver(session_id, event)
        if suggestion is not None:
            await self._deliver(session_id, suggestion)
        if event.get("kind") == "session_updated" and "permission_mode" in event["payload"]:
            self._settle_in_bypass(session_id)

    async def _deliver(self, session_id: str, event: dict[str, Any]) -> None:
        # One delivery path for every runner. Normalize only finished receipts;
        # token deltas and voice-critical streaming never perform file I/O.
        try:
            owner = await self._event_vault_owner(session_id)
        except Exception:  # noqa: BLE001 — fails closed: whose secrets to mask is not known
            _s.log.warning("agent chat: no session for vault lookup", exc_info=True)
            owner, event = None, _s._withheld_event(event)
        if owner is not None:
            event = await _s._redact_credentials(session_id, event, owner)
        selected = self._image_event(session_id, event)
        if selected is None:
            return
        event = selected
        payload = event.get("payload") or {}
        call_key = self._media_key(session_id, payload)
        self._remember_media_tool(event.get("kind"), call_key, payload)
        self._maybe_cancel_voice_draft(event, payload)
        should_norm, is_call_msg = self._media_normalizable(event.get("kind"), payload)
        if should_norm:
            from dodaios.agent_chat.media import (
                node_inspection_log,
                normalize_media_event,
                temp_roots,
            )

            tool_name, inspection = (
                self._media_calls.pop(call_key, ("", False))
                if event.get("kind") == "tool_result"
                else ("", False)
            )
            if inspection:
                # The runner has already seen the pictures. Only the textual
                # result goes to history and subscribers, with no media import.
                await self._publish_event_off_loop(
                    session_id, await asyncio.to_thread(node_inspection_log, event)
                )
                return
            from dodaios.core.paths import repo_root, resolve_outputs_root

            session = await asyncio.to_thread(self.store.get_session, session_id)
            if session is not None:
                try:
                    expanded = await asyncio.to_thread(
                        normalize_media_event,
                        event,
                        cwd=_s.Path(session.cwd),
                        outputs_root=resolve_outputs_root(repo_root()),
                        scope=session_id,
                        tool_name=tool_name,
                        # A coding agent (or an in-call graphic) saves what it only
                        # wants to show outside the person's repository, and cites
                        # workspace image assets inline without auto-embedding blocks
                        # unless written with explicit ``![...](...)`` syntax.
                        extra_roots=(
                            temp_roots()
                            if (session.surface == "agent" or is_call_msg)
                            else ()
                        ),
                        preview_images=session.surface == "agent",
                        prose_images=session.surface != "agent" and not is_call_msg,
                    )
                except (OSError, ValueError):
                    _s.log.warning("agent chat: media normalization failed", exc_info=True)
                    expanded = [
                        event,
                        _s.make_event(
                            "error",
                            {
                                "turn_id": (event.get("payload") or {}).get("turn_id"),
                                "message": "Media could not be added to the chat.",
                            },
                        ),
                    ]
                if event.get("kind") == "user_message" and payload.get("attachments"):
                    self._image_activity.remember(
                        session_id, session.cwd, payload, expanded[0]["payload"]
                    )
                for item in expanded:
                    if payload.get("voice_transcript"):
                        item["payload"]["voice_transcript"] = payload["voice_transcript"]
                    await self._publish_event_off_loop(session_id, item)
                return
        await self._publish_event_off_loop(session_id, event)

    async def _publish_event_off_loop(self, session_id: str, event: dict[str, Any]) -> None:
        """``_publish_event`` with the database write on a worker thread.

        Every streamed event of every running turn passes through here, and
        ``append_event`` ends in an SQLite commit. On the event loop, one slow
        commit (a full disk, a paging system) froze the whole app for 15 s at a
        time: the Dodaios Bar stopped mid-dictation, the key release waited and
        nothing was pasted. The write now runs beside the loop; a lock per
        session keeps the events of a chat in the order they were sent.
        Finishing a turn reads its history, which can wait on the same
        store lock. Keep that read and the final commit on a worker too.
        """
        async with self._publish_lock(session_id):
            if event.get("kind") in {"turn_finished", "error"}:
                loop = asyncio.get_running_loop()
                # Once submitted, a SQLite write cannot be cancelled. Keep
                # ordering and fan-out intact even if the caller goes away.
                task = asyncio.create_task(
                    asyncio.to_thread(self._persist_event, session_id, event, loop)
                )
                try:
                    result = await asyncio.shield(task)
                except asyncio.CancelledError:
                    self._finish_publication(session_id, await task)
                    raise
                self._finish_publication(session_id, result)
            elif event.get("kind") == "tool_output":
                preview = await asyncio.to_thread(self.store.save_tool_preview, session_id, event)
                if preview is not None:
                    self._deliver_event(session_id, preview)
            elif _s.is_transient(event):
                self._publish_event(session_id, event)
            else:
                stored = await asyncio.to_thread(self.store.append_event, session_id, event)
                self._deliver_event(session_id, stored)

    def _publish_lock(self, session_id: str) -> asyncio.Lock:
        """The lock that keeps one chat's events in order, for the running loop."""
        locks: dict[tuple[int, str], asyncio.Lock] = self.__dict__.setdefault("_publish_locks", {})
        key = (id(asyncio.get_running_loop()), session_id)
        lock = locks.get(key)
        if lock is None:
            if len(locks) > 4096:
                for stale in [k for k, held in locks.items() if not held.locked()]:
                    del locks[stale]
            lock = locks[key] = asyncio.Lock()
        return lock

    def _publish_event(self, session_id: str, event: dict[str, Any]) -> None:
        self._finish_publication(session_id, self._persist_event(session_id, event))

    def _persist_event(
        self, session_id: str, event: dict[str, Any], loop: asyncio.AbstractEventLoop | None = None
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        if event.get("kind") == "turn_finished":
            turn_id = str((event.get("payload") or {}).get("turn_id") or "")
            if turn_id and self.store.turn_terminal(session_id, turn_id) is not None:
                _s.log.warning("agent chat: ignored duplicate completion for turn %s", turn_id)
                return None
            # The raw error, before it is made readable: seat health reads its words.
            _s.seat_outcomes.observe_turn_finished(self, session_id, event, loop=loop)
            event = _s.token_efficiency.annotate_turn_finished(self.store, session_id, event)
            payload = event["payload"]
            if payload.get("status") == "error" and "usage_limit" not in payload:
                # A runner without a limit signal of its own: its words decide.
                from dodaios.agent_chat.limit_resume import usage_limit

                if limit := usage_limit(payload.get("error")):
                    event = {**event, "payload": {**payload, "usage_limit": limit}}
        if event.get("kind") in {"turn_finished", "error"}:
            event = self._readable_error(session_id, event)
        stored = self.store.append_event(session_id, event)
        if event.get("kind") == "turn_finished":
            finished_id = str((event.get("payload") or {}).get("turn_id") or "")
            if finished_id:
                try:
                    self.store.delete_remote_turn(session_id, finished_id)
                except _s.sqlite3.Error as exc:
                    _s.log.debug(
                        "agent chat %s: remote turn cleanup failed for %s: %s",
                        session_id,
                        finished_id,
                        exc,
                    )
        return event, stored

    def _finish_publication(
        self, session_id: str, result: tuple[dict[str, Any], dict[str, Any]] | None
    ) -> None:
        if result is None:
            return
        event, stored = result
        if event.get("kind") == "turn_finished":
            from dodaios.orchestrator import traces

            traces.close_turn(
                str((event.get("payload") or {}).get("turn_id") or ""), event.get("payload") or {}
            )
            # Before anyone hears of it: a session list fetched on this event
            # must already read the turn as over (``reports_running``).
            run = self._running.get(session_id)
            finished_id = str((event.get("payload") or {}).get("turn_id") or "")
            if run is not None and run.turn_id == finished_id:
                run.finished = True
        self._deliver_event(session_id, stored)
        if event.get("kind") == "turn_finished":
            from dodaios.agent_chat import turn_file_report

            turn_file_report.schedule(self, session_id, finished_id)

    def _deliver_event(self, session_id: str, stored: dict[str, Any]) -> None:
        """Hand a stored event to the listeners and the open chat sockets (on the loop)."""
        run = self._running.get(session_id)
        if run is not None and not run.has_output and run.is_output(stored):
            run.has_output = True
        for listener in list(getattr(self, "_event_listeners", ())):
            try:
                listener(session_id, stored)
            except Exception:  # noqa: BLE001 — an observer never breaks the chat it watches
                _s.log.warning(
                    "agent chat: event listener failed for %s", session_id, exc_info=True
                )
        for q in list(self._subscribers.get(session_id, ())):
            try:
                q.put_nowait(stored)
            except asyncio.QueueFull:
                # A reader that stopped draining is dropped: the WS handler
                # re-syncs from the store when it reconnects.
                _s.log.info("agent chat: subscriber queue full for %s — dropping it", session_id)
                self._drop_subscriber(session_id, q)

    def _readable_error(self, session_id: str, event: dict[str, Any]) -> dict[str, Any]:
        """``event`` with its error as a short reason; a raw dump moves to ``error_details``.

        One place for every runner: a stderr dump, prompt text, an internal
        URL or a bare "Internal error" never reaches the failed-turn card
        (``turn_errors.readable_turn_error``).
        """
        payload = event.get("payload") or {}
        field = "error" if event.get("kind") == "turn_finished" else "message"
        raw = payload.get(field)
        if not isinstance(raw, str) or not raw.strip():
            return event
        session = self.store.get_session(session_id)
        provider = session.provider if session is not None else ""
        runner = ""
        if provider:
            row = _s.provider_row(provider)
            runner = row.runner if row is not None else ""
        reason, details = _s.turn_errors.readable_turn_error(raw, runner=runner, provider=provider)
        if reason == raw and details is None:
            return event
        if details:
            _s.log.warning("agent chat %s: turn failed; details: %s", session_id, details)
        new_payload = {**payload, field: reason}
        if details:
            new_payload["error_details"] = details
        return {**event, "payload": new_payload}
