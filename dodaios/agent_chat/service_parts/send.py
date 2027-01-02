"""Receiving a message and dispatching it as a turn."""

from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from dodaios.agent_chat import app_tools
from dodaios.agent_chat import service as _s
from dodaios.agent_chat.runner_api import TurnHandle
from dodaios.agent_chat.runner_cli.turn import app_actions_bound
from dodaios.agent_chat.store import (
    AgentChatSession,
)
from dodaios.core.home_lights_config import LightCommand
from dodaios.society.delivery import IncomingMessage

if TYPE_CHECKING:
    from contextvars import Token

    from dodaios.agent_chat.service_parts._host_state import AgentChatHostState as _HostBase
    from dodaios.agent_chat.surface_kits import SurfaceKit
    from dodaios.agent_chat.tool_catalog import ToolChoice
    from dodaios.agent_chat.turn_completion import TurnCompletion
    from dodaios.agentic_ide.turn_checkpoints import TurnStart
else:
    _HostBase = object


def _with_phone_style(
    runner: str, prompt: str, text: str, display_text: str | None
) -> tuple[str, str | None, str]:
    """Return the prompt, display text and brain system context for this turn."""
    from dodaios.agent_chat.screen_reference import is_away

    if not is_away():
        return prompt, display_text, ""

    from dodaios.channels.output_contract import STYLE_BLOCK

    if runner == "brain":
        # Routing and language detection read the message before the model
        # sees its system prompt.
        return prompt, display_text, STYLE_BLOCK
    return prompt + "\n\n" + STYLE_BLOCK, text if display_text is None else display_text, ""


@dataclass
class _SendState:
    """Everything the phases of one ``SendMixin.send`` call share.

    Created inside ``send``, one per call, never stored on the service, a class or a module:
    two sends on one service can run at the same time. A phase writes a field exactly where
    the single long ``send`` used to rebind the local of the same name, so the cleanup paths
    and the turn task read the values they always read.
    """

    # What the caller passed. ``session``, ``text``, ``display_text``, ``tool_choices``,
    # ``output_language`` and ``control_owned`` are rebound by the phases, as before.
    session: AgentChatSession
    session_id: str
    text: str
    attachments: list[dict[str, Any]] | None
    tool_choices: list[str] | None
    incoming: IncomingMessage | None
    direct_user: bool
    read_only: bool
    control_owned: bool
    control_runner: Any
    output_language: str
    native_goal: bool
    display_text: str | None
    routine_run: bool
    author: dict[str, str] | None
    background_result: bool
    allow_paid_fallback: bool = False
    reply_to: dict[str, Any] | None = None
    approved_plan: bool = False
    # The seat the subscription probe picked; written once, by the seat phase.
    selected_runner: str | None = None
    light_command: LightCommand | None = None
    # The mark of whoever ordered this turn and asks first, so it gets less than its chat has
    # (``_send_narrow``). The ``turn_started`` event keeps it: whatever goes on with the turn
    # later reads it back (``turn_order``).
    order: dict[str, Any] = field(default_factory=dict)
    # The reservation: written once, by the reservation phase, never rebound afterwards.
    turn_id: str = field(init=False)
    cancel: asyncio.Event = field(init=False)
    run: _s._Running = field(init=False)
    control_revision: int | None = None
    control_text: str = ""
    # The message as the turn receives it: written by the preparation phases.
    kit: SurfaceKit = field(init=False)
    prompt_text: str = ""
    prompt: str = ""
    attached: list[Any] = field(default_factory=list)
    images: tuple[str, ...] = ()
    visual_references: list[str] = field(default_factory=list)
    selected: list[ToolChoice] = field(default_factory=list)
    # Written by the start phases: what the runner and the turn task read.
    turn_started_emitted: bool = False
    set_chat_read_only: Callable[[str, bool], None] = field(init=False)
    history_start: int = 0
    history: list[dict[str, Any]] = field(default_factory=list)
    runner: str = ""
    channel_style: str = ""
    bus: Any = None
    lead_contract: bool = False
    lead_pre: Any = None
    handle: TurnHandle = field(init=False)
    checkpoint_start: TurnStart | None = None


class SendMixin(_HostBase):
    """Receiving a message and dispatching it as a turn."""

    # ---------------------------------------------------------------- turns

    async def receive_message(self, session_id: str, incoming: IncomingMessage) -> dict[str, Any]:
        """Persist a trusted internal message even while its receiving chat is busy."""
        if self.store.get_session(session_id) is None:
            raise _s.NoSuchSession(session_id)
        existing = self.store.incoming_message(session_id, incoming.message_id)
        if existing is not None:
            return existing
        await self._emit(session_id, _s.make_event("agent_message", incoming.model_dump()))
        return incoming.model_dump()

    async def message_status(
        self, session_id: str, message_id: str, status: str, *, turn_id: str = "", error: str = ""
    ) -> None:
        await self._emit(
            session_id,
            _s.make_event(
                "agent_message_status",
                {
                    "message_id": message_id,
                    "status": status,
                    "turn_id": turn_id,
                    "error": error,
                },
            ),
        )

    async def bind_society_session(
        self, session_id: str, *, routine_run: bool = False
    ) -> AgentChatSession:
        """Recheck the roster before a Society command or turn uses a session."""
        from dodaios.society.chat_binding import bind_society_session

        return await bind_society_session(self, session_id, routine_run=routine_run)

    async def clear_conversation(self, session_id: str, *, name: str = "") -> dict[str, Any]:
        """Start a coding thread's conversation over (``/clear``); the session afterwards.

        The thread shows empty and its agent's next turn opens a new
        conversation; what was said before stays stored (``thread_clear``).
        Raises :class:`SessionBusy` while a turn runs or is being prepared: the
        command then waits behind it like any message typed meanwhile.
        """
        session = self.store.get_session(session_id)
        if session is None:
            raise _s.NoSuchSession(session_id)
        if session.surface != "agent":
            raise ValueError("Only a coding thread is cleared this way")
        if session_id in self._preparing:
            raise _s.SessionBusy(session_id)
        # The UI calls a turn idle from its turn_finished on (reports_running).
        await self._await_finishing(session_id)
        async with self._publish_lock(session_id):
            # No await between this check and the write: the event itself
            # drops the CLI conversation, and a turn admitted in between would
            # resume the old one and bring it back. One small write, so it
            # runs on the loop like a turn's end does.
            if session_id in self._preparing or self.is_running(session_id):
                raise _s.SessionBusy(session_id)
            # Cards of the old conversation that still waited for an answer
            # (a question, a secure field) are closed with it.
            self._cancel_questions(session_id)
            stored = self.store.append_event(session_id, _s.make_event(_s.CLEARED_KIND, {}))
            if name:
                self.store.update_session(session_id, title=name)
            self._deliver_event(session_id, stored)
        _s.log.info("agent chat %s: conversation cleared by the person", session_id)
        cleared = self.store.get_session(session_id)
        if cleared is None:  # deleted while it was cleared
            return {}
        # The open windows hold the session row: its title and its
        # conversation changed with the clear.
        await self._emit(
            session_id,
            _s.make_event(
                "session_updated",
                {
                    "title": cleared.title,
                    "vendor_session": cleared.vendor_session or "",
                    "cleared_seq": cleared.cleared_seq,
                },
            ),
        )
        return cleared.to_dict()

    async def _intercept_coding_command(
        self,
        session: AgentChatSession,
        text: str,
        attachments: list[dict[str, Any]] | None,
        *,
        direct_user: bool,
        incoming: IncomingMessage | None,
        control_owned: bool,
        author: dict[str, str] | None,
        display_text: str | None,
    ) -> tuple[bool, AgentChatSession, str, str | None]:
        """Handle coding-thread slash commands; returns ``(done, session, text, display_text)``."""
        if not (direct_user and incoming is None and not control_owned and author is None):
            return False, session, text, display_text
        if _s.thread_clear.wants_clear(session, text, attachments):
            await self.clear_conversation(
                session.session_id, name=_s.thread_clear.clear_name(text) or ""
            )
            return True, session, text, display_text
        if session.surface != "agent" or not text.lstrip().startswith("/"):
            return False, session, text, display_text
        from dodaios.agent_chat import thread_commands, typeahead

        cmd_runner = _s.session_runner(session)
        if typeahead.SKILL_REF in typeahead.triggers_for(cmd_runner):
            prompt = await asyncio.to_thread(typeahead.skill_prompt, cmd_runner, session.cwd, text)
            if prompt is not None:
                return False, session, prompt, display_text or text
        if not thread_commands.handles(session, cmd_runner, text, attachments):
            return False, session, text, display_text
        outcome = await thread_commands.execute(self, session, cmd_runner, text, attachments)
        if not outcome.handled:
            return False, session, text, display_text
        if outcome.prompt is None:
            return True, session, text, display_text
        next_display = outcome.display_text if display_text is None else display_text
        refreshed = self.store.get_session(session.session_id) or session
        return False, refreshed, outcome.prompt, next_display

    async def send(
        self,
        session_id: str,
        text: str,
        attachments: list[dict[str, Any]] | None = None,
        *,
        tool_choices: list[str] | None = None,
        incoming: IncomingMessage | None = None,
        direct_user: bool = True,
        read_only: bool = False,
        control_owned: bool = False,
        control_runner: Any = None,
        output_language: str = "",
        native_goal: bool = False,
        display_text: str | None = None,
        routine_run: bool = False,
        author: dict[str, str] | None = None,
        background_result: bool = False,
        allow_paid_fallback: bool = False,
        reply_to: dict[str, Any] | None = None,
        approved_plan: bool = False,
    ) -> str:
        """Persist the person's message and start the turn. Returns turn_id.

        ``background_result`` continues an earlier request of the person whose
        delegates finished after its turn had closed (``parked_work``). It is
        their own task, so the turn runs with their standing, but nothing was
        typed: no command parsing, no goal steering, and the timeline draws
        no bubble or line for the message, only the answer.

        ``author`` marks a message another agent wrote on the person's behalf
        (``{"agent_id", "name"}``, a Jarvis agent steering a coding thread):
        it rides on the ``user_message`` so the thread shows who wrote it.

        ``attachments`` are what the composer already had read for this message
        (``dodaios.agent_chat.attachments``): a described screenshot, an
        extracted document. Their contents go INTO the message the turn
        receives, because a chat may be answered by a coding CLI or a
        text-only model that cannot open the file itself.

        A message with attachments may carry no sentence at all — dropping a
        picture and pressing Enter is a complete gesture — but an empty message
        with nothing attached is still refused.
        """
        session = self.store.get_session(session_id)
        if session is None:
            raise _s.NoSuchSession(session_id)
        if session.pending_move and not self.is_running(session_id):
            from dodaios.agent_chat import thread_moves

            # A move that waited for a turn the app lost (a restart) is made
            # before this one starts where the person last picked.
            session = await thread_moves.apply_pending_move(self, session_id) or session
        # Nothing was typed for a background result: it passes the gates a
        # control-owned message passes, and keeps the person's standing.
        control_owned = control_owned or background_result
        st = _SendState(
            session,
            session_id,
            text,
            attachments,
            tool_choices,
            incoming,
            direct_user,
            read_only,
            control_owned,
            control_runner,
            output_language,
            native_goal,
            display_text,
            routine_run,
            author,
            background_result,
            allow_paid_fallback,
            reply_to,
            approved_plan=approved_plan,
        )
        if await self._send_admit(st):
            return ""
        await self._send_reserve(st)
        delivered = await self._send_prepare(st)
        if delivered is not None:
            return delivered
        await self._send_start(st)
        try:
            st.run.task = asyncio.create_task(
                self._send_turn_body(st), name=f"agent-chat-{st.turn_id[:8]}"
            )
        except BaseException:
            if self._running.get(session_id) is st.run:
                self._running.pop(session_id, None)
            st.run.ready.set()
            await self._close_checkpoint(st)
            raise
        st.run.ready.set()
        return st.turn_id

    # ------------------------------------------------- send: before the seat is reserved

    async def _send_admit(self, st: _SendState) -> bool:
        """Settle the session, the seat and the refusals; True when a command ate the message."""
        done, st.session, st.text, st.display_text = await self._intercept_coding_command(
            st.session,
            st.text,
            st.attachments,
            direct_user=st.direct_user,
            incoming=st.incoming,
            control_owned=st.control_owned,
            author=st.author,
            display_text=st.display_text,
        )
        if done:
            return True
        st.light_command = self._send_match_light(st)
        if st.light_command is not None:
            st.selected_runner = "home-light"
            if st.session.surface == "society":
                st.session = await self.bind_society_session(st.session_id)
            await self._send_check_idle(st)
            return False
        if st.session.surface == "agent":
            from dodaios.agent_chat.runner_cli.cloud import is_cloud_target

            if st.session.model and (
                not st.session.computer_id or is_cloud_target(st.session.computer_id)
            ):
                from dodaios.agent_chat.launch_models import check_stored_model

                await asyncio.to_thread(check_stored_model, st.session)
            if not is_cloud_target(st.session.computer_id):
                # A worktree the app made for this thread and put away while the
                # thread rested is back before the turn needs its folder.
                from dodaios.orchestrator.verification import workdir

                if workdir.away(st.session.cwd):
                    await asyncio.to_thread(workdir.restore, st.session.cwd)
        if st.session.surface == "society":
            st.session = await self.bind_society_session(st.session_id, routine_run=st.routine_run)
        await self._send_pick_seat(st)
        self._send_refuse_command_text(st)
        await self._send_check_idle(st)
        return False

    def _send_match_light(self, st: _SendState) -> LightCommand | None:
        from dodaios.society.delivery import incoming_context

        if (
            not st.direct_user or st.incoming is not None or incoming_context.get() is not None
            or st.author is not None or st.control_owned or st.control_runner is not None
            or st.routine_run or st.native_goal or st.read_only or st.background_result
            or st.attachments or st.tool_choices or st.display_text is not None
            or st.session.permission_mode in ("plan", "read-only")
            or st.session.surface not in ("agent", "jarvis", "society")
        ):
            return None
        return self._home_lights.match(st.text)

    async def _send_pick_seat(self, st: _SendState) -> None:
        """The Dodaios chat's subscription seat, when its saved pick has one."""
        st.selected_runner = None
        if st.session.surface == "jarvis":
            from dodaios.brain.task_seats import subscription_seat_off_loop

            # The saved chat pick is authoritative. Global worker preferences
            # supply defaults when creating chats, never replace a user's
            # provider/model on send (#223). Resolve only that pick's seat.
            seat = await subscription_seat_off_loop(st.session.provider)
            if seat is not None:
                provider, st.selected_runner = seat
                if st.session.provider != provider:
                    st.session = _s.replace(
                        st.session,
                        provider=provider,
                        vendor_session=None,
                    )
                    self.store.reseat_session(
                        st.session_id, provider=provider, model=st.session.model
                    )

    def _send_refuse_command_text(self, st: _SendState) -> None:
        """A control command typed into a lead chat belongs to the command endpoint."""
        if (
            st.session.surface in ("jarvis", "society")
            and st.direct_user
            and st.incoming is None
            and not st.control_owned
        ):
            from dodaios.agent_chat.control_types import COMMANDS

            command = re.match(r"^/([a-z]+)(?:\s|$)", st.text.strip())
            if command and command[1] in {row["name"] for row in COMMANDS}:
                raise ValueError("Use the chat command endpoint for slash commands")

    async def _send_check_idle(self, st: _SendState) -> None:
        """Refuse the message while this chat, or its agent's other chat, holds a turn."""
        session_id = st.session_id
        if session_id in self._preparing:
            raise _s.SessionBusy(session_id)
        if st.session.surface == "agent":
            from dodaios.agentic_ide import thread_voice

            # The CLI's own terminal has the conversation (voice mode).
            if thread_voice.holds(session_id):
                raise _s.SessionBusy(session_id)
        # The UI calls a turn idle from its turn_finished on (reports_running).
        await self._await_finishing(session_id)
        if session_id in self._preparing:
            raise _s.SessionBusy(session_id)
        if self.is_running(session_id):
            # A person may steer an active Jarvis goal: user_message pauses
            # its old turn before this preparation can become a new runner.
            goal = (
                self._controls.state(session_id).goal
                if st.session.surface == "jarvis"
                and st.direct_user
                and st.incoming is None
                and not st.control_owned
                and hasattr(self, "_controls")
                else None
            )
            if goal is None or goal.status != "active":
                raise _s.SessionBusy(session_id)
        if st.session.surface == "society":
            from dodaios.society.chat_binding import direct_chat_owner

            owner = direct_chat_owner(session_id)
            if owner is not None and any(
                direct_chat_owner(sid) == owner for sid in self.running_session_ids()
            ):
                raise _s.SessionBusy(session_id)

    # ------------------------------------------------- send: the reservation

    async def _send_reserve(self, st: _SendState) -> None:
        """Reserve the seat for this turn and tell the control layer about the message."""
        session_id = st.session_id
        if st.session.surface == "agent" and self.store.handoffs.get(session_id):
            raise ValueError("Check the remote handoff before resuming here.")
        st.turn_id = uuid.uuid4().hex
        st.cancel = asyncio.Event()
        st.run = _s._Running(st.turn_id, st.cancel)
        self._preparing[session_id] = st.run
        st.control_revision = None
        st.control_text = st.text
        if (
            st.session.surface in ("jarvis", "society")
            and st.direct_user
            and st.incoming is None
            and not st.control_owned
        ):
            if hasattr(self, "_controls"):
                try:
                    st.control_revision = await self._controls.user_message(session_id, st.text)
                except (asyncio.CancelledError, Exception):
                    if self._preparing.get(session_id) is st.run:
                        self._preparing.pop(session_id, None)
                    st.run.ready.set()
                    raise

    # ------------------------------------------------- send: compose and admit

    async def _send_prepare(self, st: _SendState) -> str | None:
        """Compose the message under the reservation and move it to the running table.

        Returns the turn id of an internal message that was already delivered, else ``None``.
        The one ``try`` spans every phase, so a failure or a cancellation anywhere in them
        releases the reservation the same way.
        """
        session_id = st.session_id
        try:
            await self._send_keep_stance(st)
            self._send_apply_read_only(st)
            if st.incoming is not None:
                delivered = await self._send_receive_incoming(st, st.incoming)
                if delivered is not None:
                    return delivered
            if self.is_running(session_id):
                raise _s.SessionBusy(session_id)
            precomposed = st.display_text is not None
            self._send_base_prompt(st)
            if st.light_command is None:
                await self._send_expand_requests(st)
                await self._send_attach_pictures(st)
                await self._send_screen_reference(st)
                await self._send_resolve_tools(st)
                if not precomposed:
                    await self._send_engineering_notes(st)

            # Roster state can change while a control message or an internal
            # delivery is being recorded. Rebind after those awaits, then reserve
            # the seat without yielding again. Keep the caller's read-only choice.
            await self._send_rebind_society(st)

            # Revalidate after the last await, then transfer the reservation
            # to the runner without yielding. Scheduled runs stay independent.
            self._send_hand_over_seat(st)
        except (asyncio.CancelledError, Exception):
            if self._preparing.get(session_id) is st.run:
                self._preparing.pop(session_id, None)
            try:
                if st.control_revision is not None:
                    await self._controls.message_rejected(
                        session_id, st.control_text, st.control_revision
                    )
            except Exception:
                _s.log.exception(
                    "chat control status could not close rejected message in %s", session_id
                )
            finally:
                st.run.ready.set()
            raise
        return None

    async def _send_keep_stance(self, st: _SendState) -> None:
        """Read the thread's access mode in the words of the ladder it was picked on.

        A thread's runner can change by itself: with ``claude`` gone from PATH an
        Anthropic key answers it over the API, where Claude Code's "auto" (risky
        actions ask) is the word for full access.
        """
        from dodaios.agent_chat.permissions import modes_not_in_the_menu

        runner = _s.session_runner(st.session)
        if st.session.surface != "agent" or runner == "unknown":
            return  # the other surfaces have one ladder, whoever answers
        ladder = _s.ladder_key("agent", runner)
        if st.session.permission_ladder == ladder:
            return
        picked_on = _s.mode_ladder(st.session)
        fields = {"permission_ladder": ladder}
        mode = st.session.permission_mode
        if picked_on != ladder:
            fields = _s.folded_access(st.session, ladder)
        elif not st.session.own_mode and mode in {m.id for m in modes_not_in_the_menu(ladder)}:
            # A thread from before this mode left the menu.
            fields["permission_mode"] = _s.normalize_permission(ladder, mode)
        changed = {
            key: fields[key]
            for key in ("permission_mode", "build_mode")
            if key in fields and fields[key] != getattr(st.session, key)
        }
        before = st.session
        st.session = self.store.update_session(st.session_id, **fields) or st.session
        if changed:
            await self._emit(st.session_id, _s.make_event("session_updated", changed))
        if raised := _s.access_raised(before, st.session):
            await self._emit(st.session_id, raised)

    @staticmethod
    def _send_narrow(st: _SendState) -> None:
        """Give this one turn less than its chat has: Plan when the caller says so, and ``ask``
        when an event from outside or a chat that asks started the work (``safety.bypass``). A
        thread an agent opened runs as it stands, except for work from outside.
        A coding CLI's own shell and file tools never meet Dodaios' gate, so there only the
        mode holds them; the brain's calls all do."""
        from dodaios.agent_chat.permissions import asking_mode, society_mode_supported
        from dodaios.safety.bypass import asks_kind, handed_on, started_outside

        if st.read_only:
            st.session = _s.replace(st.session, permission_mode="plan")
            return
        runner = st.selected_runner or _s.session_runner(st.session)
        # What the person types may pass through something an earlier run started: that run's
        # origin is not theirs, and only a mark on the message itself counts.
        typed = st.direct_user and st.incoming is None and not (st.author or st.background_result)
        if _s.runs_as_it_stands(st.session) or (typed and not asks_kind()):
            return
        st.order = handed_on(in_chat=st.session_id)
        if runner == "brain":
            return
        if st.session.surface == "agent":
            mode = asking_mode(_s.mode_ladder(st.session), st.session.permission_mode)
            st.session = _s.replace(st.session, permission_mode=mode)
            return
        if st.session.surface not in (
            "jarvis", "society"
        ) or st.session.permission_mode in ("plan", "read-only", "ask", "always_ask"):
            return
        if not society_mode_supported(runner, "ask"):
            why = (
                "An event from outside started this work"
                if started_outside()
                else "The chat this work comes from asks before it acts"
            )
            raise ValueError(
                f"{why}, and this agent's model cannot ask for "
                "an approval in a background turn, so the turn did not start. Pick a model that "
                "can ask (Dodaios' own, Claude Code or Codex)."
            )
        st.session = _s.replace(st.session, permission_mode="ask")

    def _send_apply_read_only(self, st: _SendState) -> None:
        """Apply the caller's read-only choice; refuse a runner that cannot enforce it."""
        self._send_narrow(st)
        if st.session.permission_mode in ("plan", "read-only") and st.session.surface in (
            "jarvis",
            "society",
        ):
            from dodaios.agent_chat.control import supports_restricted_turn

            if not supports_restricted_turn(st.session):
                raise ValueError("This runner cannot enforce read-only mode; choose an API model")

    async def _send_receive_incoming(self, st: _SendState, incoming: IncomingMessage) -> str | None:
        """Record an internal message; the turn id when it was delivered before."""
        session_id = st.session_id
        receipt = await self.receive_message(session_id, incoming)
        if receipt["status"] == "delivered":
            if self._preparing.get(session_id) is st.run:
                self._preparing.pop(session_id, None)
            st.run.ready.set()
            return str(receipt.get("turn_id") or "")
        if receipt["status"] == "failed":
            raise ValueError("This internal message already failed")
        return None

    def _send_base_prompt(self, st: _SendState) -> None:
        """The surface kit, the typed sentence and the message the turn receives."""
        st.kit = _s.kit_for(st.session.surface)
        st.text = st.text.strip()
        st.attached = _s.chat_attachments.to_analysis(st.attachments, cwd=st.session.cwd)
        if not st.text and not st.attached:
            raise ValueError("empty message")
        # What the turn receives; ``text`` stays what the person typed so the
        # timeline shows their sentence rather than a page of extracted PDF.
        from dodaios.agent_chat.reply_context import normalize_reply_to

        st.reply_to = normalize_reply_to(st.reply_to)
        st.prompt_text = st.text
        st.prompt = _s.chat_attachments.compose(st.prompt_text, st.attached)

    async def _send_expand_requests(self, st: _SendState) -> None:
        """Node chips, dragged-in threads and decided proposals become part of the prompt."""
        if st.session.surface == "jarvis" and st.direct_user and not st.control_owned:
            # "New" in the Nodes library: the type chip rides in front of the
            # description. The bubble keeps the chip; the turn gets the request.
            from dodaios.agent_chat.node_request import expand_node_request

            node_request = expand_node_request(st.text)
            if node_request is not None:
                st.prompt_text = node_request
                st.prompt = _s.chat_attachments.compose(st.prompt_text, st.attached)
                if st.display_text is None:
                    st.display_text = st.text
        if st.session.surface == "agent" and st.direct_user and not st.control_owned:
            # Other threads dragged in from the sidebar arrive as thread
            # links; the turn gets a card for each, the bubble the words.
            from dodaios.agent_chat.thread_mentions import expand_thread_mentions

            mentioned = await asyncio.to_thread(
                expand_thread_mentions,
                self.store,
                st.text,
                own_session_id=st.session_id,
                is_running=self.is_running,
            )
            if mentioned is not None:
                st.prompt_text = mentioned
                st.prompt = _s.chat_attachments.compose(st.prompt_text, st.attached)
                if st.display_text is None:
                    st.display_text = st.text
        if st.session.surface == "society" and not st.text.startswith("/"):
            # Decisions on the agent's proposals reach it here, once, as a
            # system note in front of its next message: never as a message
            # from the person, and never as a turn of their own. A slash
            # command stays the first thing a CLI seat reads.
            from dodaios.society.proposals import decision_context

            decided = decision_context(self.store.list_events(st.session_id, tail=200))
            if decided:
                st.prompt_text = decided + "\n\n" + st.prompt_text if st.prompt_text else decided
                st.prompt = _s.chat_attachments.compose(st.prompt_text, st.attached)
                if st.display_text is None:
                    st.display_text = st.text
        if st.reply_to:
            from dodaios.agent_chat.reply_context import compose_reply_prompt

            st.prompt_text = compose_reply_prompt(st.prompt_text, st.reply_to)
            st.prompt = _s.chat_attachments.compose(st.prompt_text, st.attached)
            if st.display_text is None:
                st.display_text = st.text

    async def _send_attach_pictures(self, st: _SendState) -> None:
        """Pictures go to the model or the CLI directly, and the lead chat registers them."""
        # A plain chat shows its pictures to the model itself.
        st.images = ()
        native_pictures = False
        if st.attached and not st.kit.plain and st.session.surface != "jarvis":
            from dodaios.agent_chat import plain_chat

            # A coding thread's CLI sees the pictures itself (Claude Code and
            # GLM as image blocks, Codex through ``--image``), so no vision
            # description is needed and the 4-picture cap does not apply. The
            # file path stays in the text for the CLI's tools. A turn in a
            # provider cloud, or Codex on a connected computer, cannot take
            # this computer's picture: it keeps the description instead.
            if plain_chat.native_images_reach(
                st.selected_runner or _s.session_runner(st.session),
                str(getattr(st.session, "computer_id", "") or ""),
            ):
                found = await asyncio.to_thread(
                    plain_chat.image_paths, st.session.cwd, st.attached, limit=None
                )
                st.images = tuple(str(path) for path in found)
                native_pictures = bool(st.images)
        if native_pictures:
            st.attached = _s._seen_directly(st.session.cwd, st.attached, st.images)
            st.prompt = _s.chat_attachments.compose(st.prompt_text, st.attached)
        if st.attached and st.kit.plain:
            from dodaios.agent_chat import plain_chat

            found = await asyncio.to_thread(plain_chat.image_paths, st.session.cwd, st.attached)
            st.images = tuple(str(path) for path in found)
            if st.images:
                st.prompt += "\n\n" + plain_chat.IMAGES_NOTE
        if st.session.surface == "jarvis":
            # Pictures of earlier messages keep their IDs, so the task the
            # person confirms a message after the screenshot still carries it.
            await asyncio.to_thread(self._refresh_picture_handoffs, st.session)
        st.visual_references = []
        if st.attached and st.session.surface == "jarvis":
            st.visual_references = _s.chat_attachments.handoff_references(st.attached)
            image_context = await asyncio.to_thread(
                _s.chat_attachments.handoff_context,
                st.session.cwd,
                st.attached,
                session_id=st.session_id,
            )
            if image_context:
                st.prompt += "\n\n" + image_context

    @staticmethod
    async def _turn_computer(session: Any) -> str:
        """The computer or cloud the turn runs on; an agent's stands in the roster."""
        if session.surface == "society":
            from dodaios.society.remote import placement_for_session

            placed = await placement_for_session(session)
            return placed[0] if placed else ""
        return str(getattr(session, "computer_id", "") or "")

    async def _send_screen_reference(self, st: _SendState) -> None:
        """With Screen Context on, "this" in a typed lead message is what is on screen."""
        if (
            st.session.surface == "jarvis"
            and st.direct_user
            and st.incoming is None
            and not st.control_owned
            and st.text
        ):
            # "What's this?" / "turn this mail into an event": with Screen
            # Context on, "this" is what is on screen (screen_reference).
            from dodaios.agent_chat.screen_reference import screen_context_block

            screen_block = await screen_context_block(
                st.text,
                session_id=st.session_id,
                cwd=st.session.cwd,
                locale=st.output_language,
                bus=self._bus(),
            )
            if screen_block:
                st.prompt += "\n\n" + screen_block
                if st.display_text is None:
                    st.display_text = st.text

    async def _send_resolve_tools(self, st: _SendState) -> None:
        """Validate the tools and skills the person added to this message."""
        # Agent cards serialize Add selections as capability pins. Translate the
        # browser pin to the same validated receipt used by the root composer.
        if st.session.surface == "jarvis" and any(
            "core:browser" in {item.strip() for item in match.split(",")}
            for match in _s._TOOL_PIN_LINE.findall(st.text)
        ):
            st.tool_choices = list(
                dict.fromkeys([*(st.tool_choices or []), "tool:society_browser"])
            )
        st.selected = []
        if st.tool_choices:
            if st.session.surface != "jarvis":
                raise ValueError("Tool selections are supported by the Dodaios chat")
            from dodaios.agent_chat.runner_brain import brain_manager
            from dodaios.agent_chat.tool_catalog import live_catalog, resolve_choices

            inventory = await asyncio.to_thread(
                live_catalog,
                brain_manager(),
                cwd=st.session.cwd,
                stance=st.session.permission_mode,
            )
            st.selected = resolve_choices(st.tool_choices, inventory)
            # Discovery yields; another send may have acquired this session.
            if self.is_running(st.session_id):
                raise _s.SessionBusy(st.session_id)

    async def _send_engineering_notes(self, st: _SendState) -> None:
        """Translate only a person's coding turn, before recording the runner payload."""
        if st.session.surface != "agent" or not st.direct_user:
            return
        if any((st.author, st.incoming, st.control_owned, st.routine_run, st.native_goal,
                st.background_result, st.approved_plan, st.text.startswith("/"))):
            return
        from dodaios.briefs import Recipient, settings

        if settings.current().check == "off":
            return
        from dodaios.briefs import engineering, profiles

        seat = st.session
        target = Recipient(
            cli=st.selected_runner or _s.session_runner(seat), model=seat.model,
            effort=seat.effort, folder="" if seat.computer_id else seat.cwd,
        )
        notes = await engineering.translate(st.text, target)
        if notes:
            st.display_text = st.text
            if profiles.profile_for(target.cli, target.model).task_last:
                st.prompt = notes + "\n\n" + st.prompt
            else:
                st.prompt += "\n\n" + notes

    async def _send_rebind_society(self, st: _SendState) -> None:
        """Bind a Society chat to the live roster again before its seat is taken."""
        if st.session.surface == "society":
            st.session = await self.bind_society_session(st.session_id, routine_run=st.routine_run)
            self._send_narrow(st)
            if st.session.permission_mode in ("plan", "read-only"):
                from dodaios.agent_chat.control import supports_restricted_turn

                if not supports_restricted_turn(st.session):
                    raise ValueError(
                        "This runner cannot enforce read-only mode; choose an API model"
                    )

    def _send_hand_over_seat(self, st: _SendState) -> None:
        """Revalidate, then move the reservation to the running table without yielding."""
        session_id = st.session_id
        if st.cancel.is_set():
            raise asyncio.CancelledError
        if self._preparing.get(session_id) is not st.run or self.is_running(session_id):
            raise _s.SessionBusy(session_id)
        if st.session.surface == "society":
            from dodaios.society.chat_binding import direct_chat_owner

            owner = direct_chat_owner(session_id)
            if owner is not None and any(
                direct_chat_owner(sid) == owner and self.is_running(sid)
                for sid in self._running
                if sid != session_id
            ):
                raise _s.SessionBusy(session_id)

        self._preparing.pop(session_id, None)
        self._running[session_id] = st.run

    # ------------------------------------------------- send: announce the turn

    async def _send_start(self, st: _SendState) -> None:
        """Store and announce the message, then build the handle the runner gets.

        The one ``try`` spans every phase: a failure or a cancellation anywhere in them closes
        the turn the same way, and a message that was announced is never sent twice.
        """
        session_id = st.session_id
        st.turn_started_emitted = False
        try:
            await self._send_open_history(st)
            await self._send_announce_turn(st)
            await self._send_lead_and_language(st)
            await self._send_make_handle(st)
            await self._start_checkpoint(st)
        except BaseException as exc:
            try:
                if st.turn_started_emitted:
                    await self._emit(
                        session_id,
                        _s.make_event(
                            "turn_finished",
                            {
                                "turn_id": st.turn_id,
                                "status": (
                                    "cancelled"
                                    if isinstance(exc, asyncio.CancelledError)
                                    else "error"
                                ),
                                "duration_ms": 0,
                                "usage": {},
                                "error": (
                                    None if isinstance(exc, asyncio.CancelledError) else str(exc)
                                ),
                            },
                        ),
                    )
            except asyncio.CancelledError:
                pass  # A second stop still releases the pending reservation.
            except Exception:
                _s.log.exception("agent chat could not close the failed start for %s", st.turn_id)
            finally:
                if self._running.get(session_id) is st.run:
                    self._running.pop(session_id, None)
                st.run.ready.set()
                from dodaios.core.tool_read_only import set_chat_read_only

                stored_session = self.store.get_session(session_id)
                set_chat_read_only(
                    session_id,
                    bool(
                        stored_session and stored_session.permission_mode in ("plan", "read-only")
                    ),
                )
            await self._close_checkpoint(st)
            if hasattr(self, "_controls"):
                try:
                    await self._controls.turn_completed(
                        session_id,
                        st.turn_id,
                        st.display_text if st.display_text is not None else st.text,
                        st.direct_user and st.incoming is None,
                        st.read_only,
                    )
                except Exception:
                    _s.log.exception("chat completion hook failed for aborted start %s", st.turn_id)
            raise

    async def _send_open_history(self, st: _SendState) -> None:
        """Save the lead chat's pick, mark the read-only stance, read the history."""
        if (
            st.session.surface == "jarvis"
            and st.direct_user
            and st.incoming is None
            and not st.control_owned
        ):
            from dodaios.agent_chat.store import ChatSelection

            self.store.save_chat_selection(
                ChatSelection(
                    st.session.provider,
                    st.session.model,
                    st.session.effort,
                    st.session.account_id,
                )
            )
        from dodaios.core.tool_read_only import set_chat_read_only

        st.set_chat_read_only = set_chat_read_only
        set_chat_read_only(st.session_id, st.session.permission_mode in ("plan", "read-only"))

        if st.light_command is not None:
            st.history = await asyncio.to_thread(self.store.list_events, st.session_id, tail=20)
            return

        st.history_start = (
            st.kit.history_start(st.session) if st.kit.history_start is not None else 0
        )
        st.history = await asyncio.to_thread(
            self.store.list_events, st.session_id, after_seq=st.history_start
        )
        await asyncio.to_thread(
            _s.token_efficiency.note_turn_start,
            st.turn_id,
            st.history,
            start_seq=st.history_start,
            spill=st.session.surface == "jarvis",
        )

    def _subscription_origin_runner(self, st: _SendState) -> str:
        """Return the subscription runner this turn originated from, or ``""``."""
        from dodaios.agent_chat.catalog import (
            API_KEY_ACCOUNT,
            SUBSCRIPTION_ACCOUNT,
            provider_row,
        )
        from dodaios.agent_chat.model_fallback import is_subscription_runner

        account_id = str(getattr(st.session, "account_id", "") or "").strip()
        if account_id == API_KEY_ACCOUNT:
            return ""
        row = provider_row(st.session.provider)
        if account_id == SUBSCRIPTION_ACCOUNT:
            if row is not None and is_subscription_runner(row.runner):
                return row.runner
            return "claude-cli" if st.session.provider == "claude-api" else ""
        for event in reversed(st.history):
            if event.get("kind") != "turn_started":
                continue
            payload = event.get("payload") or {}
            if str(payload.get("provider") or "") != st.session.provider:
                break
            prev_runner = str(payload.get("runner") or "")
            return prev_runner if is_subscription_runner(prev_runner) else ""
        return ""

    async def _enforce_paid_fallback_guard(self, st: _SendState) -> None:
        """Refuse silent fallback from a subscription seat to a meter-billed API."""
        from dodaios.agent_chat.model_fallback import (
            PaidFallbackBlockedError,
            guard_paid_fallback,
        )

        origin_runner = self._subscription_origin_runner(st)
        if not origin_runner:
            return
        try:
            guard_paid_fallback(
                origin_runner,
                st.runner,
                target_provider=st.session.provider,
                allow_paid_fallback=st.allow_paid_fallback,
            )
        except PaidFallbackBlockedError as exc:
            await self._emit(
                st.session_id,
                _s.make_event("notice", {**exc.to_notice(), "turn_id": st.turn_id}),
            )
            raise

    @staticmethod
    def _user_message_payload(st: _SendState, receipt: dict | None) -> dict:
        return {
            # The full prompt: this is what was actually sent, and the
            # API runner rebuilds the conversation from these events --
            # storing only the sentence would lose the picture on the
            # NEXT turn (runner_api.messages_from_events).
            "text": st.prompt,
            **(
                {"origin": "control"} if st.control_owned and not st.direct_user else {}
            ),
            **({"origin": _s.BACKGROUND_ORIGIN} if st.background_result else {}),
            **({"author": dict(st.author)} if st.author else {}),
            **({"reply_to": receipt} if receipt else {}),
            **(
                {"tool_choices": [row.model_dump(mode="json") for row in st.selected]}
                if st.selected
                else {}
            ),
            # What the person typed, when it differs from the prompt.
            # Absent on an ordinary message, so nothing changes there.
            **(
                {"typed": st.display_text if st.display_text is not None else st.text}
                if st.attached or st.display_text is not None
                else {}
            ),
            **(
                {"attachments": _s._attachment_receipts(st.attached)}
                if st.attached
                else {}
            ),
            # The pictures a later message may still forward
            # (attachments.refresh_handoffs); the receipts above
            # lose their file references when they are shown.
            **(
                {"visual_references": st.visual_references}
                if st.visual_references
                else {}
            ),
        }

    async def _send_announce_turn(self, st: _SendState) -> None:
        """Store the message (or its delivery) and announce that the turn started."""
        session_id = st.session_id
        st.runner = st.selected_runner or _s.session_runner(st.session)
        if st.light_command is None:
            await self._enforce_paid_fallback_guard(st)
        st.channel_style = ""
        if st.session.surface == "jarvis" and st.direct_user and st.incoming is None and st.text:
            st.prompt, st.display_text, st.channel_style = _with_phone_style(
                st.runner, st.prompt, st.text, st.display_text
            )
        if st.incoming is not None:
            await self.message_status(
                session_id, st.incoming.message_id, "delivered", turn_id=st.turn_id
            )
        else:
            from dodaios.agent_chat.reply_context import reply_receipt

            receipt = reply_receipt(st.reply_to)
            await self._emit(
                session_id,
                _s.make_event("user_message", self._user_message_payload(st, receipt)),
            )
        st.turn_started_emitted = True
        await self._emit(
            session_id,
            _s.make_event(
                "turn_started",
                {
                    "turn_id": st.turn_id,
                    "provider": st.session.provider,
                    "model": st.session.model,
                    # The effort the turn RUNS with. It is the session's own
                    # pick: no surface overrides it any more (the kit's
                    # `effort` went with the setup helper), so reading one off
                    # the kit would only be a way to raise an AttributeError
                    # on every turn.
                    "effort": _s.normalize_effort(st.session.provider, st.session.effort),
                    "runner": st.runner,
                    "permission_mode": st.session.permission_mode,
                    "cwd": st.session.cwd,
                    "surface": st.session.surface,
                    **({"account_id": st.session.account_id} if st.session.account_id else {}),
                    **st.order,
                },
            ),
        )

    @staticmethod
    def _lead_language_sample(st: _SendState) -> str:
        from dodaios.agent_chat.turn_prompts import PLAN_GO_AHEAD

        if st.background_result or st.text == PLAN_GO_AHEAD:
            return ""
        return st.display_text if st.display_text is not None else st.text

    async def _send_lead_and_language(self, st: _SendState) -> None:
        """The lead's turn contract and the reply language of this turn."""
        if st.light_command is not None:
            from dodaios.agent_chat.lead_turn_contract import resolve_language

            st.output_language = resolve_language(st.text, st.history, st.output_language or "auto")
            return
        st.bus = self._bus()
        # The lead's one turn contract, whatever seat runs it
        # (lead_turn_contract): the reply language comes from the one
        # resolver, a CLI seat also gets the skill and recall blocks, and
        # the answer is checked after the turn (TurnCompletion, lead mode).
        from dodaios.agent_chat.side_threads import parent_of, speaks_as_lead

        st.lead_contract = (
            st.session.surface == "jarvis"
            and st.direct_user
            and st.incoming is None
            and st.control_runner is None
            and not st.native_goal
            and not st.kit.plain
            and bool(st.text)
            # A side thread of the conversation is the lead answering too.
            and speaks_as_lead(self, st.session_id)
        )
        st.lead_pre = None
        if st.lead_contract:
            from dodaios.agent_chat import lead_turn_contract
            from dodaios.agent_chat.runner_brain import brain_manager
            from dodaios.agent_chat.runner_cli import _CLAUDE_CODE_RUNNERS

            if not st.output_language:
                manager = brain_manager()
                spoken = st.history
                parent = parent_of(self, st.session_id)
                if parent:
                    # A side thread is the same conversation to the person:
                    # a short question beside it keeps its language.
                    spoken = await asyncio.to_thread(self.store.list_events, parent) + st.history
                st.output_language = lead_turn_contract.resolve_language(
                    # A background result, plan go-ahead, or card-answer wrapper
                    # is composed in English: the answer stays in the
                    # conversation's language set by the person's own words.
                    self._lead_language_sample(st),
                    spoken,
                    getattr(manager, "reply_language", "auto"),
                )
            if (
                st.runner != "brain"
                and _s.supports_cli_runner(st.runner)
                and not st.background_result
            ):
                st.lead_pre = await lead_turn_contract.prepare(
                    st.text,
                    carries_recall=st.runner in _CLAUDE_CODE_RUNNERS
                    or not st.session.vendor_session,
                )
        if st.author and not st.output_language and st.session.surface == "agent":
            # An agent briefs a coding thread for the person, usually in
            # English. The person reads the thread: it answers in theirs.
            st.output_language = await self._language_of_the_person(st.session_id, st.author)

    async def _send_make_handle(self, st: _SendState) -> None:
        """The handle the runner gets: where to emit, how to ask, when to stop."""
        session_id = st.session_id
        turn_id = st.turn_id
        session = st.session
        # A plain chat's system prompt is the surface's own. Written per
        # turn, so its workspace notes follow the session's folder.
        plain_system = (
            await st.kit.plain_chat(st.session, st.text, self._assistant_name())
            if st.kit.plain_chat is not None
            else ""
        )
        st.handle = _s.TurnHandle(
            session=st.session,
            turn_id=st.turn_id,
            emit=lambda ev: self._emit(session_id, ev),
            request_approval=lambda call_id, name, args, summary: self._ask(
                session_id, turn_id, call_id, name, args, summary
            ),
            cancel=st.cancel,
            history=st.history,
            tools_disabled=st.kit.plain,
            plain_system=plain_system,
            images=st.images,
            assistant_name=self._assistant_name(),
            bus=st.bus,
            surface=st.session.surface,
            # A read-only message names its stance on every surface: a restart
            # reads it back from here, the thread's own mode does not say it.
            stance=st.session.permission_mode if st.kit.uses_stance or st.read_only else "",
            output_language=st.output_language,
            channel_style=st.channel_style,
            goal_turn=st.native_goal,
            opened_by=_s._opened_by(st.session, st.author, st.history),
            started_by=_s._started_by(st.session, st.author, st.history),
            by_agent=bool(st.author) or not st.direct_user,
            control_service=self,
            on_activity_stop=st.run.bind_activity_stop,
            on_steer=lambda writer: self._set_steerer(session_id, turn_id, writer),
            on_conversation=lambda vendor: self._keep_conversation(session, vendor),
            on_remote_turn=lambda kind, state: self._note_remote_turn(
                session_id, turn_id, kind, {**state, "stance": "plan"} if st.read_only else state
            ),
            history_start=st.history_start,
        )

    # ------------------------------------------------- send: the turn task

    async def _send_turn_body(self, st: _SendState) -> None:
        """The turn task: run the attempts, close the turn, and clean up after it."""
        session_id = st.session_id
        turn_id = st.turn_id
        started = time.monotonic()
        origin = self._send_turn_origin(st)
        origin_token = _s.current_chat_turn.set(origin)
        from dodaios.orchestrator import traces

        traces.open_turn(
            origin,
            provider=st.session.provider,
            model=st.session.model,
            runner=st.selected_runner or "",
        )
        completion = (
            None if st.light_command is not None else self._send_turn_completion(st, origin)
        )
        run_handle = (
            _s.replace(st.handle, emit=completion.emit, request_approval=completion.ask)
            if completion is not None
            else st.handle
        )

        async def run_attempt(active_handle: TurnHandle, run_prompt: str) -> None:
            bridge = self._bridge_for(st.bus) if app_tools.offered(active_handle) else None
            always = self.always_allowed(session_id)
            with app_actions_bound(active_handle, st.runner, bridge, always):
                await self._send_attempt(st, active_handle, run_prompt)

        try:
            if st.light_command is not None:
                await self._home_lights.run(run_handle, st.text, st.light_command)
            else:
                with _s.turn_asks(st.session, st.order):
                    await self._send_turn_loop(st, origin, completion, run_handle, run_attempt)
        except asyncio.CancelledError:
            if st.run.detached:
                # The CLI keeps working in the turn host; the next app
                # start carries this turn on, so it stays open.
                raise
            _s.log.info(
                "agent chat %s: turn %s task was cancelled (stop flag %s)",
                session_id,
                turn_id,
                "set" if st.run.cancel.is_set() else "NOT set",
            )
            await self._emit(
                session_id,
                _s.make_event(
                    "turn_finished",
                    {
                        "turn_id": turn_id,
                        "status": "cancelled",
                        "duration_ms": int((time.monotonic() - started) * 1000),
                        "usage": completion.usage if completion is not None else {},
                        **(
                            {"cost_usd": completion.cost}
                            if completion and completion.cost is not None
                            else {}
                        ),
                        "error": None,
                    },
                ),
            )
            raise
        except _s.TurnHandedOver:
            # Another app process attached to the turn host and carries
            # this turn on; it stays open for that process to finish.
            st.run.detached = True
            _s.log.info("agent chat turn %s handed over to another app process", turn_id)
        except Exception as exc:  # noqa: BLE001 — a runner bug must not leave the UI spinning
            _s.log.exception("agent chat turn %s crashed", turn_id)
            await self._emit(
                session_id,
                _s.make_event(
                    "turn_finished",
                    {
                        "turn_id": turn_id,
                        "status": "error",
                        "duration_ms": 0,
                        "usage": completion.usage if completion is not None else {},
                        **(
                            {"cost_usd": completion.cost}
                            if completion and completion.cost is not None
                            else {}
                        ),
                        "error": f"{type(exc).__name__}: {exc}",
                    },
                ),
            )
        finally:
            try:
                await self._send_turn_cleanup(st, origin, origin_token)
            finally:
                await self._close_checkpoint(st)

    def _send_turn_origin(self, st: _SendState) -> _s.ChatTurn:
        """Who or what caused this turn, as the trace and the completion hooks read it."""
        from dodaios.society.delivery import incoming_context

        # What caused this turn: an assignment (the delivery names its event
        # id) or nothing above it. The person's own message is a root.
        cause = st.incoming if st.incoming is not None else incoming_context.get()
        if cause is not None and cause.sender_kind == "user":
            cause = None
        if st.routine_run:
            turn_origin = "routine"
        elif cause is not None:
            turn_origin = "agent"
        elif st.background_result:
            turn_origin = "chat"
        else:
            turn_origin = "chat" if st.direct_user else "system"
        return _s.ChatTurn(
            st.session_id,
            st.turn_id,
            st.display_text if st.display_text is not None else st.text,
            st.direct_user and st.incoming is None,
            str(st.handle.trace_id),
            span_id=st.turn_id,
            parent_span_id=cause.message_id if cause is not None else "",
            origin=turn_origin,
            typed=not (st.background_result or st.approved_plan or st.author),
        )

    def _send_turn_completion(self, st: _SendState, origin: _s.ChatTurn) -> TurnCompletion | None:
        """Hold the finish event while a chat or approved build can continue."""
        from dodaios.agent_chat.turn_completion import TurnCompletion

        if st.approved_plan and st.session.surface == "agent" and origin.direct_user:
            return TurnCompletion(
                self, st.handle, origin.user_text, context=st.prompt,
                allow_correction=not st.read_only, approved_plan=True,
            )
        return (
            TurnCompletion(
                self,
                st.handle,
                origin.user_text,
                allow_correction=origin.direct_user and not st.read_only,
                context=st.prompt,
                lead=st.session.surface != "society",
            )
            if (
                st.session.surface == "society" and st.control_runner is None and not st.native_goal
            )
            or st.lead_contract
            else None
        )

    async def _send_turn_loop(
        self,
        st: _SendState,
        origin: _s.ChatTurn,
        completion: TurnCompletion | None,
        run_handle: TurnHandle,
        run_attempt: Callable[[TurnHandle, str], Any],
    ) -> None:
        """Run the attempt, then as many continuations as the completion asks for."""
        run_prompt = st.prompt
        if st.approved_plan:
            run_prompt += (
                "\n\nWork through the approved steps within existing permissions. "
                "Keep the checklist current. Do not stop at a milestone. "
                "If you cannot continue, explain the blocker and what is needed."
            )
        for _ in range(_s.MAX_ASKS_PER_TURN + 2):
            if (
                origin.direct_user
                and st.session.surface in ("jarvis", "society")
                and st.control_runner is None
                and not st.native_goal
            ):
                from dodaios.agent_chat.delegation_wait import run_with_delegates

                await run_with_delegates(self, run_handle, run_prompt, run_attempt)
            else:
                await run_attempt(run_handle, run_prompt)
            if completion is None:
                break
            continuation = await completion.next_prompt()
            if continuation is None:
                break
            stored = self.store.get_session(st.session_id)
            run_handle = _s.replace(
                run_handle,
                session=_s.replace(
                    run_handle.session,
                    vendor_session=stored.vendor_session if stored else None,
                ),
                history=await asyncio.to_thread(
                    self.store.list_events, st.session_id, after_seq=st.history_start
                ),
                continuation=True,
                # The pictures went with the message they came with.
                images=(),
            )
            run_prompt = continuation
        if completion is not None:
            await completion.publish()

    async def _send_attempt(
        self, st: _SendState, active_handle: TurnHandle, run_prompt: str
    ) -> None:
        """One attempt of the turn on the runner this send picked."""
        from dodaios.agent_chat.speed_access import require_speed_runner

        require_speed_runner(st.runner, getattr(active_handle.session, "speed", ""))
        if st.session.surface == "society":
            environment = await _s.society_execution_environment(st.session_id)
            if environment is None and st.runner != "brain":
                raise ValueError(
                    "Agent execution environment is unavailable; native execution refused."
                )
            if environment == "sandbox" and (
                st.runner != "brain" or st.control_runner is not None or st.native_goal
            ):
                raise ValueError(
                    "The sandbox requires a Dodaios API or local model; "
                    "a native agent cannot run on the host in sandbox mode."
                )
        if st.control_runner is not None:
            vendor = await st.control_runner(active_handle, st.text)
            if vendor:
                self.store.keep_vendor_session(st.session, vendor)
        elif st.runner == "brain":
            async with self._brain_locks.setdefault(st.session_id, asyncio.Lock()):
                await _s.run_brain_turn(
                    active_handle,
                    run_prompt,
                    bridge=self._bridge_for(st.bus),
                    always_allowed=self.always_allowed(st.session_id),
                    **({"tool_choices": st.selected} if st.selected else {}),
                )
        elif _s.supports_cli_runner(st.runner):
            await self._send_cli_attempt(st, active_handle, run_prompt)
        elif st.runner == "api" and _s.supports_api_runner(st.session.provider):
            await _s.run_api_turn(active_handle, run_prompt)
        else:
            await self._emit(
                st.session_id,
                _s.make_event(
                    "turn_finished",
                    {
                        "turn_id": st.turn_id,
                        "status": "error",
                        "duration_ms": 0,
                        "usage": {},
                        "error": (
                            f"No runner for provider {st.session.provider!r} on this "
                            "machine. Connect it under API Keys → Agents."
                        ),
                    },
                ),
            )

    async def _send_cli_attempt(
        self, st: _SendState, active_handle: TurnHandle, run_prompt: str
    ) -> None:
        """One attempt on a coding CLI seat, with the lead's notes and the tool briefing."""
        from dodaios.agent_chat.tool_catalog import selection_briefing

        # A CLI runs AS Jarvis — its own tools over MCP, its calls
        # answered by the chat's approval card — only where the
        # surface both is Jarvis and seats a CLI at all. The front
        # page is the first and the second is now false there, so
        # today this is every CLI turn running as a plain coding
        # agent. Asked of the kit rather than the surface name, so
        # a surface that combines the two keeps working.
        as_jarvis = st.kit.brain_runner and st.kit.cli_seats
        # Requests still running behind this turn; the brain
        # runner carries the same note in its briefing.
        background = self.parked_work.context_note(st.session_id)
        if st.session.surface == "jarvis":
            from dodaios.agent_chat import side_threads

            # A side thread's brief, or the side threads running
            # beside this main-thread turn.
            # The repositories in play, for the lead's own
            # conversation and only when it differs from what that
            # conversation was last handed ([rsi] repo_index).
            repo_note = ""
            if not side_threads.is_side_thread(self, st.session_id):
                from dodaios.rsi.repo_cards import cli_note

                repo_note = cli_note(st.session_id, st.text)
            background = "\n\n".join(
                note
                for note in (
                    background,
                    side_threads.context_note(self, st.session_id),
                    side_threads.running_note(self, st.session_id),
                    repo_note,
                )
                if note
            )
        if st.lead_pre is not None and not active_handle.continuation:
            run_prompt = st.lead_pre.apply(run_prompt)
        vendor = await _s.run_cli_turn(
            active_handle,
            run_prompt
            + selection_briefing(st.selected)
            + (f"\n\n{background}" if background else ""),
            st.runner,
            identity=as_jarvis,
            bridge=self._bridge_for(st.bus),
            always_allowed=self.always_allowed(st.session_id),
            recall_text=st.text,
        )
        if vendor:
            if vendor != st.session.vendor_session:
                self.store.keep_vendor_session(st.session, vendor)
            from dodaios.agent_chat.runner_cli.claude import opens_with_command

            if not opens_with_command(st.text):
                recent = self.store.list_events(st.session_id, after_seq=st.history_start)
                for ev in reversed(recent):
                    ev_payload = ev.get("payload") or {}
                    if (
                        ev.get("kind") == "turn_finished"
                        and ev_payload.get("turn_id") == st.turn_id
                        and ev_payload.get("status") == "done"
                    ):
                        self.store.record_provider_sync(
                            st.session_id,
                            st.session.provider,
                            st.session.account_id,
                            int(ev.get("seq") or 0),
                        )
                        break

    async def _send_report_completion(self, st: _SendState, origin: _s.ChatTurn) -> None:
        """Hand the finished turn to the surface's own completion hook."""
        if st.kit.turn_completed is not None and not st.run.detached:
            try:
                first_seq = max(
                    (int(e.get("seq") or 0) for e in st.history), default=st.history_start
                )
                events = await asyncio.to_thread(
                    self.store.list_events, st.session_id, after_seq=first_seq
                )
                await st.kit.turn_completed(
                    st.session, _s.ChatCompletion(origin, json.dumps(events))
                )
            except Exception:
                _s.log.exception("chat completion hook failed for %s", st.turn_id)

    async def _make_waiting_move(self, session_id: str) -> None:
        """Move the thread where the person picked while its turn ran (``pending_move``)."""
        stored = self.store.get_session(session_id)
        if stored is None or not stored.pending_move or self.is_running(session_id):
            return
        from dodaios.agent_chat import thread_moves

        try:
            await thread_moves.apply_pending_move(self, session_id)
        except Exception:  # noqa: BLE001  # broad-except: the move waits on; the next send makes it
            _s.log.exception("agent chat: waiting move of %s failed", session_id)

    async def _start_checkpoint(self, st: _SendState) -> None:
        """Bracket the shared runner loop, including retries, for local coding turns."""
        if st.session.surface != "agent" or not st.session.cwd or st.session.computer_id:
            return
        from dodaios.agentic_ide.git_ops import GitError
        from dodaios.agentic_ide.turn_checkpoints import TurnStart

        st.checkpoint_start = TurnStart()
        try:
            await asyncio.to_thread(st.checkpoint_start.capture, st.session.cwd)
        except (GitError, OSError, ValueError):
            _s.log.exception("agent chat: no starting checkpoint for %s", st.turn_id)

    async def _close_checkpoint(self, st: _SendState) -> None:
        if st.checkpoint_start is not None:
            await asyncio.to_thread(st.checkpoint_start.close)
            st.checkpoint_start = None

    async def _capture_turn_checkpoint(self, st: _SendState, cwd: str) -> None:
        """Best-effort per-turn git checkpoint on coding threads with a local cwd."""
        if st.checkpoint_start is None or not cwd or st.run.detached:
            return
        try:
            from dodaios.agentic_ide.turn_checkpoints import capture_turn_checkpoint

            checkpoint = await asyncio.to_thread(
                capture_turn_checkpoint, cwd, st.session_id, st.turn_id, st.checkpoint_start
            )
            if checkpoint is None:
                return
            await self._emit(
                st.session_id,
                _s.make_event(
                    "checkpoint_created",
                    {
                        "turn_id": checkpoint.turn_id,
                        "ref": checkpoint.ref,
                        "commit": checkpoint.commit,
                        "files_changed": checkpoint.files_changed,
                        "before": checkpoint.before,
                        "workspace": checkpoint.workspace,
                    },
                ),
            )
        except Exception:  # broad-except: checkpoint failure must never break turn cleanup
            _s.log.exception("agent chat: turn checkpoint failed for %s", st.turn_id)

    def _clear_turn_requests(self, session_id: str) -> None:
        """Close requests only while the ending turn still owns the session."""
        for aid in self.pending_approvals(session_id):
            fut = self._approvals.pop(aid, None)
            self._approval_session.pop(aid, None)
            if fut is not None and not fut.done():
                fut.set_result("cancel")
        self._cancel_questions(session_id)

    async def _send_turn_cleanup(
        self, st: _SendState, origin: _s.ChatTurn, origin_token: Token[_s.ChatTurn | None]
    ) -> None:
        """What every turn does when its task ends, whatever ended it."""
        session_id = st.session_id
        turn_id = st.turn_id
        if st.session.surface in ("jarvis", "society"):
            from dodaios.society.browser.tool import stop_chat_browser

            await stop_chat_browser(session_id)
        if self._running.get(session_id) is st.run:
            self._running.pop(session_id, None)
        await self._make_waiting_move(session_id)
        stored_session = self.store.get_session(session_id)
        st.set_chat_read_only(
            session_id,
            bool(stored_session and stored_session.permission_mode in ("plan", "read-only")),
        )
        if st.run.cancel.is_set() and not st.run.detached and st.session.surface == "agent":
            # Send now can take the released seat without waiting for a poll
            # or for the old turn's Git checkpoint and completion hooks.
            from dodaios.agent_chat import send_queue

            send_queue.wake(self, session_id)
        await self._capture_turn_checkpoint(st, st.session.cwd)
        await self._close_checkpoint(st)
        _s.current_chat_turn.reset(origin_token)
        if st.light_command is None:
            await self._send_report_completion(st, origin)
        if st.session.surface == "jarvis" and not st.run.detached and st.light_command is None:
            # The summary of a long conversation is written now, in the
            # background, so the next turn does not wait for it.
            _s.lead_compaction.schedule_after_turn(self, st.session)
        self._clear_turn_requests(session_id)
        if not st.run.detached:
            if (
                st.kit.turn_prompts
                and st.light_command is None
                and origin.direct_user
                and st.control_runner is None
                and not st.native_goal
            ):
                try:
                    await self._open_turn_prompts(session_id, turn_id, st.runner)
                except Exception:  # noqa: BLE001 — a missing card leaves the reply readable
                    _s.log.exception("agent chat: end-of-turn card failed for %s", turn_id)
            if st.light_command is None:
                await self._open_end_of_turn_drafts(session_id, turn_id)
        if hasattr(self, "_controls"):
            await self._controls.turn_completed(
                session_id, turn_id, origin.user_text, origin.direct_user, st.read_only
            )
