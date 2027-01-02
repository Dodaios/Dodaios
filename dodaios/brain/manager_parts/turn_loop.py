"""The untagged generate loop: one full brain turn with tool rounds."""
from __future__ import annotations

import asyncio
import base64
import time
from collections.abc import Callable
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from dodaios.brain import manager as _m
from dodaios.brain.action_honesty import (
    has_unbacked_action_claim,
    replace_unbacked_action_claim,
)
from dodaios.brain.history_speakers import SpokenMessage, keep_current_speaker, speaker_of_turn
from dodaios.brain.local_action_gate import LocalActionMode
from dodaios.brain.manager import (
    _REPLY_LANG_NAMES,
    _TURN_HISTORY_OVERRIDE,
    _TURN_OVERRIDE,
    _conversational_turn_suppresses_read_mandate,
    _primary_provider_down_cause,
    _turn_phrase_language,
    _unfulfilled_replacement,
    log,
)
from dodaios.brain.manager_parts._turn_state import _TurnState
from dodaios.brain.manager_parts.turn_chain import _TurnChainMixin
from dodaios.brain.mission_command_gate import match_mission_command
from dodaios.brain.turn_origin import from_channel
from dodaios.core.protocols import BrainMessage, ImageBlock
from dodaios.core.turn_language import TURN_LANGUAGE
from dodaios.i18n.locales import is_known_language
from dodaios.voice.command_queue import (
    SpeechCommandQueue,
    format_queue_replies,
    split_spoken_commands,
)
from dodaios.voice.local_clock import CLOCK_LOCALES, answer_local_clock_query

_IN_SPOKEN_COMMAND_QUEUE: ContextVar[bool] = ContextVar(
    "_in_spoken_command_queue", default=False
)


def _is_spoken_source(source_layer: str | None) -> bool:
    """True when the turn originated from a spoken voice surface."""
    layer = (source_layer or "").strip().lower()
    return layer.startswith(("speech", "voice", "live"))

if TYPE_CHECKING:
    from dodaios.brain.manager_parts._host_state import BrainHostState as _HostBase
else:
    _HostBase = object


class _TurnLoopMixin(_TurnChainMixin):
    """The untagged generate loop: one full brain turn with tool rounds."""

    async def _generate_untagged(
        self,
        user_text: str,
        *,
        use_history: bool = True,
        trace_id: UUID | None = None,
        text_consumer: Callable[[str], None] | None = None,
        on_progress: Callable[[], None] | None = None,
        source_layer: str | None = None,
        conversation_id: str | None = None,
        allow_voice_confirm: bool = False,
        prefer_tool_model: bool = False,
        emit_tool_ack: bool = True,
        force_output_language: str | None = None,
        consume_pending_voice_attachments: bool = False,
        language_text: str | None = None,
    ) -> str:
        """One full brain turn: phases run in order, each may end the turn with a reply.

        The per-turn locals live in ``_TurnState``. A phase method returns a string
        to end the turn (the original early return) or None to carry on; the
        order of awaits and side effects is the order of the phases.
        """
        t = _TurnState(
            user_text=user_text,
            use_history=use_history,
            trace_id=trace_id,
            text_consumer=text_consumer,
            on_progress=on_progress,
            source_layer=source_layer,
            conversation_id=conversation_id,
            # The slot of a waiting yes/no is one per manager, so only the owner's
            # own turns may fill it.
            allow_voice_confirm=allow_voice_confirm and not from_channel(source_layer),
            prefer_tool_model=prefer_tool_model,
            emit_tool_ack=emit_tool_ack,
            force_output_language=force_output_language,
            consume_pending_voice_attachments=consume_pending_voice_attachments,
            language_text=language_text,
            turn_trace_id=trace_id or uuid4(),
        )
        queued_reply = await self._maybe_run_spoken_command_queue(t)
        if queued_reply is not None:
            return queued_reply
        for phase in (
            self._turn_begin,
            self._turn_intercepts,
            self._turn_skill_routing,
            self._turn_fast_paths,
            self._turn_force_spawn_and_evidence,
        ):
            reply = await phase(t)
            if reply is not None:
                return reply
        await self._turn_mandates(t)
        reply = await self._turn_choose_chain(t)
        if reply is not None:
            return reply
        await self._turn_prepare_inputs(t)
        await self._turn_run_chain(t)
        reply = await self._turn_after_chain(t)
        if reply is not None:
            return reply
        return await self._turn_finish(t)

    async def _maybe_run_spoken_command_queue(self, t: _TurnState) -> str | None:
        """Split a multi-command spoken utterance and run each command FIFO."""
        if _IN_SPOKEN_COMMAND_QUEUE.get() or not _is_spoken_source(t.source_layer):
            return None
        commands = split_spoken_commands(t.user_text)
        if len(commands) < 2:
            return None
        pending_confirmation = getattr(self, "has_pending_voice_confirm", None)
        if callable(pending_confirmation) and pending_confirmation():
            return None

        def _confirmation_pending() -> bool:
            return bool(callable(pending_confirmation) and pending_confirmation())

        from dodaios.control.stop_tickets import get_stop_fence

        ticket = get_stop_fence().issue_ticket(scope="voice.command_queue")
        token = _IN_SPOKEN_COMMAND_QUEUE.set(True)
        streamed_tail = ""

        def _step_text_consumer() -> Callable[[str], None] | None:
            consumer = t.text_consumer
            if consumer is None:
                return None
            first_chunk = True

            def _consume(chunk: str) -> None:
                nonlocal first_chunk, streamed_tail
                if not chunk:
                    return
                if first_chunk:
                    if streamed_tail and not streamed_tail.isspace():
                        consumer(" ")
                    first_chunk = False
                consumer(chunk)
                streamed_tail = chunk[-1]

            return _consume

        try:
            async def _run_step(step_text: str) -> str:
                return await self._generate_untagged(
                    step_text,
                    use_history=t.use_history,
                    trace_id=t.trace_id,
                    text_consumer=_step_text_consumer(),
                    on_progress=t.on_progress,
                    source_layer=t.source_layer,
                    conversation_id=t.conversation_id,
                    allow_voice_confirm=t.allow_voice_confirm,
                    prefer_tool_model=t.prefer_tool_model,
                    emit_tool_ack=t.emit_tool_ack,
                    force_output_language=t.force_output_language,
                    consume_pending_voice_attachments=t.consume_pending_voice_attachments,
                    language_text=t.language_text,
                )

            results = await SpeechCommandQueue().run(
                commands,
                _run_step,
                is_stopped=lambda: not ticket.is_valid() or _confirmation_pending(),
            )
            return format_queue_replies(results)
        finally:
            _IN_SPOKEN_COMMAND_QUEUE.reset(token)

    async def _turn_begin(self, t: _TurnState) -> str | None:
        """Reset per-turn flags, refresh the tool surface, resolve the language, and
        resume a pending two-turn confirmation. A string ends the turn."""
        user_text = t.user_text
        use_history = t.use_history
        force_output_language = t.force_output_language
        language_text = t.language_text
        turn_trace_id = t.turn_trace_id
        if use_history:
            self._history = keep_current_speaker(self._history)
        # 1. Intercept meta-commands (cancel, switch, depth override).
        # User request 2026-04-25: no standardised confirmation phrases
        # ("OK, ich wechsle auf X", "Abgebrochen ..."). State changes remain
        # functional; feedback runs visually via bus events
        # (BrainProviderSwitched) or UI indicators. The pipeline stays silent
        # on empty responses (see pipeline.py:937).
        # AD-OE6 zero-silent-drop signal: reset per turn. Only the
        # failure-diagnostic returns below flip it True; the meta-command
        # early-returns ("") that follow correctly leave it False.
        self._last_turn_all_failed = False
        self._last_turn_suppressed = False
        self._last_turn_executed_action_tool = False
        # Clear last turn's provider identity so a helper prompt build before the
        # fallback loop (wiki-delta base) does not carry a stale provider name.
        self._active_turn_identity = None

        # Tool-surface self-heal (live 2026-07-13): a source that connects
        # AFTER the boot's last BrainToolsChanged — or whose event is lost to a
        # wedged plugin bootstrap — otherwise stays invisible for the WHOLE
        # session and the model refuses with "tool not available". Cheap
        # names-only drift check against the live CLI/plugin/MCP caches; one
        # refresh_tools() when they diverge. Never raises.
        from dodaios.brain.tool_surface import reconcile_tool_surface_async

        await reconcile_tool_surface_async(self)

        # Conversation use, never app boot: load the persistent team before
        # planning or building the first prompt, even if Agents was never opened.
        from dodaios.brain.factory import prepare_society_context

        await prepare_society_context()

        # auto mode: resolve this turn's language so _reply_language_directive()
        # hard-pins it (a soft "mirror" drifts to German on tool-synthesis
        # turns — live bug 2026-06-14: an English weather turn answered in
        # German). Conversation stickiness: a thin interjection ("Now") inherits
        # the running conversation language instead of flipping it (forensic
        # 2026-06-18); ambiguous text stays "unknown" -> soft mirror; an explicit
        # reply_language pin leaves it empty -> the directive uses the pin.
        self._update_turn_language(user_text if language_text is None else language_text)

        # Realtime-delegate language override (live 2026-07-23): the realtime
        # session is the ONE authoritative resolver for a voice turn — its own
        # model reply and the recorded jarvis_lang already consume that decision.
        # A delegated jarvis_action turn must speak the SAME language instead of
        # re-deriving it here from a possibly code-switched transcript, which let
        # an English realtime conversation answer a memory-save turn in German
        # ("Notiert ..."). Pin the caller-forced language so
        # _reply_language_directive() hard-locks it; an explicit
        # brain.reply_language pin still wins (checked first in that directive).
        if (
            is_known_language(force_output_language)
            and self._reply_language not in _REPLY_LANG_NAMES
        ):
            self._turn_detected_lang = force_output_language
            if TURN_LANGUAGE.get() is not None:
                TURN_LANGUAGE.set(force_output_language)

        # Two-turn voice/chat confirmation resume (turn N+1). MUST run before the
        # cancel-intent intercept: a "nein"/"stop" answer to a pending
        # confirmation is a VETO of that one action, not a global cancel-all.
        # Returns the spoken outcome (turn consumed) or None (user moved on →
        # the pending action is dropped and this utterance runs as a normal turn).
        # A turn that cannot ask for a yes (a channel, an agent's chat) cannot
        # give one either; the question stays open for the owner.
        if self._pending_voice_confirm is not None and t.allow_voice_confirm:
            resumed = await self._resume_voice_confirm(user_text)
            if resumed is not None:
                await self._record_response_side_effects(
                    user_text=user_text, response_text=resumed,
                    use_history=use_history, trace_id=turn_trace_id,
                )
                return resumed
        return None

    def _orders_a_stop(self, user_text: str) -> bool:
        """Work is stopped by its owner, in Plan mode, too: that limits what the
        assistant does. "Stop" from a group or to a team agent is no such order."""
        return self._shortcut_allowed(changes=False) and self._detect_cancel_intent(user_text)

    def _changes_no_setting(self, user_text: str) -> bool:
        """No fixed phrase may switch anything, or the words are for a named terminal."""
        return not self._shortcut_allowed() or self._agentic_ide_owns_turn(user_text)

    def _mission_command(self, user_text: str) -> Any:
        """A spoken question about a mission, or its owner's order to end it."""
        match = match_mission_command(user_text)
        cancels = match is not None and match.intent == "cancel"
        return None if cancels and not self._shortcut_allowed(changes=False) else match

    async def _turn_intercepts(self, t: _TurnState) -> str | None:
        """Deterministic meta-command intercepts that answer before any routing: a pending
        screen confirmation, cancel, society inventory, provider/language/depth
        switches and mission status or cancel. A string ends the turn."""
        user_text = t.user_text
        use_history = t.use_history
        source_layer = t.source_layer
        conversation_id = t.conversation_id
        allow_voice_confirm = t.allow_voice_confirm
        turn_trace_id = t.turn_trace_id
        screen_context = t.screen_context
        # A veto such as "stop" belongs to the pending one-shot look, not to
        # the global cancel-all gate below. Resolve only an already-armed,
        # conversation-scoped proposal here; ordinary turns still take the
        # cheap classifier at the normal Screen Context integration point.
        if self._has_pending_screen_confirm(
            source_layer=source_layer,
            conversation_id=conversation_id,
            allow_voice_confirm=allow_voice_confirm,
        ):
            screen_context = await self._resolve_screen_context_turn(
                user_text,
                source_layer=source_layer,
                conversation_id=conversation_id,
                allow_voice_confirm=allow_voice_confirm,
                trace_id=turn_trace_id,
            )
            if screen_context.ends_the_turn:
                screen_reply = screen_context.question or screen_context.message or ""
                await self._record_response_side_effects(
                    user_text=user_text,
                    response_text=screen_reply,
                    use_history=use_history,
                    trace_id=turn_trace_id,
                )
                return screen_reply

        if self._orders_a_stop(user_text):
            confirmation = self._cancel_readback(self._cancel_all_background_tasks())
            await self._record_response_side_effects(
                user_text=user_text,
                response_text=confirmation,
                use_history=use_history,
                trace_id=turn_trace_id,
            )
            return confirmation

        society_reply = await self._run_society_inventory_fast_path(
            user_text, trace_id=turn_trace_id,
        )
        if society_reply is not None:
            await self._record_response_side_effects(
                user_text=user_text, response_text=society_reply,
                use_history=use_history, trace_id=turn_trace_id,
            )
            return society_reply

        # An addressed Agentic-IDE pane outranks every self-configuration gate
        # below — the same precedence the desktop gate already honours further
        # down (``_agentic_ide_owns_turn`` there), applied here because the
        # config gates run FIRST and therefore get the only chance to be wrong.
        #
        # Live 2026-07-28 20:34, coding mode on, six panes open: a spoken
        # order to brief two of them was claimed by the reply-language gate on
        # three unrelated words scattered across the utterance. It applied the
        # setting and returned, so ``_run_agentic_ide_fast_path`` below never
        # ran and no agent was briefed — while the live model, which is told
        # none of this, reported both as working. The gate's own proximity
        # bound (``voice_command_gate._match_language_switch``) is the first
        # fix; this is the second, because a config gate winning a turn that
        # NAMES A RUNNING AGENT is wrong however plausible its match looked —
        # briefing an agent and changing a setting are not things a user can
        # mean at the same time.
        #
        # Deliberately NOT applied to the cancel intercept above: stopping work
        # is a safety control and must keep working under every phrasing.
        # Cheap enough for the hot path — an in-memory regex sweep, no IO and
        # no model call (AP-9/AP-11) — and it answers "no" on any fault.
        no_switch = self._changes_no_setting(user_text)

        switch_target = (
            None if no_switch else self._detect_switch_intent(user_text)
        )
        if switch_target:
            confirmation = await self._apply_main_provider_switch(switch_target)
            if confirmation:
                await self._record_response_side_effects(
                    user_text=user_text,
                    response_text=confirmation,
                    use_history=use_history,
                    trace_id=turn_trace_id,
                )
                return confirmation

        # Deterministic reply-language switch — runs BEFORE the force-spawn
        # heuristic so "stell auf Englisch um" sets brain.reply_language
        # directly (live + persisted) instead of being dispatched as a worker
        # mission (2026-06-22 forensic). Provider-independent: no LLM tool-call.
        lang_switch = (
            None if no_switch else self._detect_language_switch_intent(user_text)
        )
        if lang_switch:
            confirmation = self._apply_reply_language_switch(lang_switch)
            if confirmation:
                await self._record_response_side_effects(
                    user_text=user_text,
                    response_text=confirmation,
                    use_history=use_history,
                    trace_id=turn_trace_id,
                )
                return confirmation

        # Deterministic sub-agent (Heavy-Task worker) provider switch — same
        # reasoning as the language switch: runs BEFORE the force-spawn/LLM path
        # so "switch the sub-agent provider to X" sets brain.sub_jarvis.provider
        # directly instead of escalating to a worker mission (2026-06-22 forensic).
        subagent_switch = (
            None if no_switch else self._detect_subagent_switch_intent(user_text)
        )
        if subagent_switch:
            confirmation = await self._apply_subagent_provider_switch(subagent_switch)
            if confirmation:
                await self._record_response_side_effects(
                    user_text=user_text,
                    response_text=confirmation,
                    use_history=use_history,
                    trace_id=turn_trace_id,
                )
                return confirmation

        depth_override = (
            None if no_switch else self._detect_depth_override(user_text)
        )
        if depth_override in ("deep", "fast"):
            self._force_level = depth_override
            confirmation = self._depth_readback(depth_override)
            await self._record_response_side_effects(
                user_text=user_text,
                response_text=confirmation,
                use_history=use_history,
                trace_id=turn_trace_id,
            )
            return confirmation

        # AD-12 + AP-OC5 (Jarvis-Agent bridge wave-4 router): intercept status/cancel
        # phrases via pattern match BEFORE the force-spawn heuristic
        # misinterprets them as action verbs ("brich ab" contains the verb 'ab'
        # and would otherwise trigger a new spawn). Pattern-match-first is
        # mandatory — no LLM hallucination risk on "laeuft das noch?".
        oc_match = self._mission_command(user_text)
        if oc_match is not None:
            log.info(
                "Mission command recognized: intent=%s id=%s lang=%s text=%r",
                oc_match.intent,
                oc_match.mission_id,
                oc_match.language,
                user_text[:120],
            )
            if (
                oc_match.intent == "status"
                and self._jarvis_agent_status_fn is not None
            ):
                response = await self._jarvis_agent_status_fn(oc_match.mission_id)
                await self._record_response_side_effects(
                    user_text=user_text,
                    response_text=response,
                    use_history=use_history,
                    trace_id=turn_trace_id,
                )
                return response
            if (
                oc_match.intent == "cancel"
                and self._jarvis_agent_cancel_fn is not None
            ):
                response = await self._jarvis_agent_cancel_fn(oc_match.mission_id)
                await self._record_response_side_effects(
                    user_text=user_text,
                    response_text=response,
                    use_history=use_history,
                    trace_id=turn_trace_id,
                )
                return response
            # Pattern matched, but no handler registered — fall through to
            # the normal path. Logging aids debugging ("why does the status
            # read still spawn?": handlers not wired).
            log.warning(
                "Mission command match without a handler — fallback to "
                "the normal generate path. Bootstrap must call "
                "set_mission_command_handlers()."
            )
        t.screen_context = screen_context
        return None

    async def _turn_skill_routing(self, t: _TurnState) -> str | None:
        """Resolve the routing context and the skill match for this turn; a mission skill
        dispatch answers the turn (a string), anything else falls through."""
        user_text = t.user_text
        use_history = t.use_history
        turn_trace_id = t.turn_trace_id
        routing_text, contextual_tool_names = self._contextual_routing_state(
            user_text, use_history=use_history,
        )

        # Skill-aware routing guard (AD-S3): probe ONCE per turn, before any
        # fast path can grab the utterance. "starte die Morgenroutine" is an
        # is_open_app_intent hit AND a spawn-verb hit — without this early
        # probe the skill never gets a chance (the root cause of "Jarvis
        # never calls a skill"). Overwritten on every turn.
        self._skill_turn_match = self._match_skill_for_turn(user_text)
        # Evidence-gate state is strictly per-turn — a stale directive must
        # never leak into a later prompt build (e.g. a skill turn that
        # early-returns before the gate runs).
        self._evidence_directive = ""
        self._evidence_required_tool = ""
        self._evidence_required_is_write = False
        self._evidence_required_domain = ""
        self._public_fact_prefetched = False
        # AD-S4: a trigger noted by the speech pipeline / chat hook takes
        # precedence — it carries the captured content and the source label.
        self._consume_pending_skill_trigger(user_text)
        if self._skill_turn_match is None and routing_text != user_text:
            # Match the prior utterance independently before trying the
            # composite routing context. Whole-utterance (``^...$``) plugin
            # skill triggers cannot match the wrapper by design, yet they
            # still own an explicitly referential follow-up.
            previous_text = self._previous_user_turn_text(use_history=use_history)
            if previous_text:
                self._skill_turn_match = self._match_skill_for_turn(previous_text)
            if self._skill_turn_match is None:
                self._skill_turn_match = self._match_skill_for_turn(routing_text)
            if self._skill_turn_match is not None:
                self._skill_turn_source = "continuation"
        # AD-S9: an explicit heavy-work trigger ("Sub-Agent", "Jarvis-Agent",
        # "spawne", "deep dive", …) names the execution vehicle — the mission
        # path owns such a turn, not the inline skill prompt. Live bug
        # 2026-06-10 14:34: "spawne einen Sub-Agent … Gmail …" became a mute
        # inline gmail-skill turn instead of a mission.
        if (
            self._skill_turn_match is not None
            and self._is_explicit_heavy_request(user_text)
        ):
            log.info(
                "Skill match %s stands down — explicit heavy-work trigger in "
                "the utterance wins (AD-S9: mission, not inline skill).",
                getattr(self._skill_turn_match, "name", "?"),
            )
            self._skill_turn_match = None

        # Sibling of AD-S9: a plugin/marketplace skill that merely keyword-
        # matched an APP NAME ("Discord", "Spotify", "Slack") must NOT capture a
        # turn the deterministic desktop-control gate owns. Computer-Use is the
        # universal GUI integration — "open Discord and find the post on screen"
        # must reach it even when the plugin's API/MCP integration is absent,
        # instead of suppressing the local-action fast path and falling through
        # to a tool-less CLI talker that hallucinates a permissions refusal.
        # Live bug 2026-06-21 (sessions.db turn 67276501-…): plugin-discord
        # matched the bare word "Discord", the antigravity deep brain (a CLI
        # talker that drops all tools) then said "ich habe keinen Zugriff auf
        # Discord". The gate decision is authoritative and precise: only a
        # DIRECT open or a COMPUTER_USE plan stands the skill down — a pure
        # dispatch ("schick eine Discord-Nachricht", gate → None/UNSUPPORTED)
        # keeps its skill, and a non-app skill turn ("starte die Morgenroutine",
        # gate → None) is untouched.
        if self._skill_turn_match is not None:
            _gate_plan = _m.match_local_action(
                user_text,
                lang=self._spoken_reply_language(user_text),
                live_tool_names=self._live_tool_names(),
            )
            _claiming = _gate_plan is not None and _gate_plan.mode in (
                LocalActionMode.DIRECT,
                LocalActionMode.COMPUTER_USE,
            )
            # A relevance-channel match that is not instruction-only yields to
            # the desktop gate on ANY plan, not just a claiming one. The author
            # of a trigger asked for their phrase to win, so trigger matches keep
            # the narrower historical rule verbatim — this widening is additive
            # and applies only to the new, inferred channel, where nobody stated
            # an intent for the skill to beat local control.
            if not _claiming and _gate_plan is not None and not self._skill_stand_downs_allowed():
                _claiming = True
            if _claiming and _gate_plan is not None:
                log.info(
                    "Skill match %s stands down — the deterministic local-action "
                    "gate claims this turn as %s; Computer-Use owns it "
                    "(universal GUI integration, not a keyword-matched plugin).",
                    getattr(self._skill_turn_match, "name", "?"),
                    _gate_plan.mode.value,
                )
                self._skill_turn_match = None
        if self._skill_turn_match is not None:
            log.info(
                "Skill-matched turn: %r → skill %s (fast paths stand down)",
                user_text[:80],
                getattr(self._skill_turn_match, "name", "?"),
            )
            # AD-S5: mission skills never run inline — dispatch the worker
            # with the rendered instructions as the brief and return the
            # optimistic ACK. Falls through to the inline path when the
            # dispatch is not possible (AD-OE6: no silent drop).
            mission_reply = await self._maybe_dispatch_skill_mission(
                user_text, trace_id=turn_trace_id,
            )
            if mission_reply is not None:
                await self._record_response_side_effects(
                    user_text=user_text,
                    response_text=mission_reply,
                    use_history=use_history,
                    trace_id=turn_trace_id,
                )
                return mission_reply
        t.routing_text = routing_text
        t.contextual_tool_names = contextual_tool_names
        return None

    async def _turn_fast_paths(self, t: _TurnState) -> str | None:
        """Screen Context, desktop action, navigation and Agentic-IDE fast paths plus the
        unsupported-intent refusal. A string ends the turn."""
        user_text = t.user_text
        use_history = t.use_history
        source_layer = t.source_layer
        conversation_id = t.conversation_id
        allow_voice_confirm = t.allow_voice_confirm
        consume_pending_voice_attachments = t.consume_pending_voice_attachments
        turn_trace_id = t.turn_trace_id
        screen_context = t.screen_context
        # Screen Context is a one-shot, explicit look request. It must run on
        # the production BrainManager path before desktop-action routing: an
        # ambiguous request asks first, a privacy refusal shuts every alternate
        # screen path, and a successful capture owns the visual part of the turn.
        if screen_context is None:
            screen_context = await self._resolve_screen_context_turn(
                user_text,
                source_layer=source_layer,
                conversation_id=conversation_id,
                allow_voice_confirm=allow_voice_confirm,
                trace_id=turn_trace_id,
            )
        if screen_context.ends_the_turn:
            screen_reply = screen_context.question or screen_context.message or ""
            await self._record_response_side_effects(
                user_text=user_text,
                response_text=screen_reply,
                use_history=use_history,
                trace_id=turn_trace_id,
            )
            return screen_reply

        # An addressed Agentic-IDE terminal outranks the desktop gate — the
        # mirror image of the skill stand-down just above, and for the same
        # reason: whichever gate holds the MORE SPECIFIC evidence wins.
        #
        # Live bug 2026-07-26 09:44 (coding mode on, twelve panes open): "let
        # Bruno do a deep dive and look into why you cannot paste text in the
        # Agentic IDE" reached Computer-Use, which clicked into the workspace's
        # own chat box and typed a prompt there — Jarvis operating its own UI by
        # hand while the agent named in the sentence sat idle. The gate had
        # matched the GUI verb "kopieren", a word that appears in that sentence
        # as the DESCRIPTION of a bug, never as an order to copy anything. A
        # single-verb matcher cannot tell "copy this" from "copying is broken",
        # whereas naming a running pane is unambiguous.
        #
        # ``owns_turn`` is the shared precedence the force-spawn guard and the
        # spawn gate already consult (it stands down by itself when the user
        # names the background-worker vehicle), so this third consumer cannot
        # drift away from them. The turn is not answered here — it simply stays
        # available for the Agentic-IDE fast path a few lines below.
        if (
            not screen_context.has_image
            and self._skill_turn_match is None
            and not self._agentic_ide_owns_turn(user_text)
        ):
            if _TURN_OVERRIDE.get() is None:
                pin_lang = str(getattr(self, "_reply_language", "") or "").strip().lower()
                turn_lang = str(TURN_LANGUAGE.get() or "").strip().lower()
                clock_lang = (
                    pin_lang
                    if pin_lang.split("-", 1)[0] in CLOCK_LOCALES
                    else (turn_lang if turn_lang.split("-", 1)[0] in CLOCK_LOCALES else None)
                )
                clock_reply = answer_local_clock_query(user_text, language=clock_lang)
                if clock_reply is not None:
                    await self._record_response_side_effects(
                        user_text=user_text,
                        response_text=clock_reply,
                        use_history=use_history,
                        trace_id=turn_trace_id,
                    )
                    return clock_reply
            local_action = await self._run_local_action_fast_path(
                user_text, trace_id=turn_trace_id,
            )
            if local_action is not None:
                await self._record_response_side_effects(
                    user_text=user_text,
                    response_text=local_action,
                    use_history=use_history,
                    trace_id=turn_trace_id,
                )
                return local_action

        # Navigation fast-path: a clear "go to section X" command moves the UI
        # deterministically (a dumb action, AD-OE3). Placed BEFORE the capability
        # gate — which would refuse "zeig die Socials" because 'social' is an
        # external-integration marker — and before force-spawn. Pure regex, no
        # LLM (AP-11). See ADR-0011 amendment "Navigate tool".
        nav_reply = await self._run_navigation_fast_path(
            user_text, trace_id=turn_trace_id,
        )
        if nav_reply is not None:
            await self._record_response_side_effects(
                user_text=user_text,
                response_text=nav_reply,
                use_history=use_history,
                trace_id=turn_trace_id,
            )
            return nav_reply

        # Agentic-IDE fleet close: "close all Codex terminals" is a concrete
        # workspace action, not a question for the router to interpret. It runs
        # before addressed delivery so the word "all" cannot become a prompt
        # sent into the very panes the user asked to stop.
        ide_close_reply = await self._run_agentic_ide_close_fast_path(
            user_text, trace_id=turn_trace_id,
        )
        if ide_close_reply is not None:
            await self._record_response_side_effects(
                user_text=user_text,
                response_text=ide_close_reply,
                use_history=use_history,
                trace_id=turn_trace_id,
            )
            return ide_close_reply

        # Agentic-IDE fast-path: an instruction aimed at a named terminal of the
        # open coding workspace is DELIVERED to that terminal, deterministically.
        # Placed before force-spawn — whose depth-marker hoist used to swallow
        # exactly these turns (live bug 2026-07-25: "let Kai do a deep dive"
        # dispatched a background mission while Kai sat idle) — and before the
        # capability gate. Placed AFTER navigation so a section command still
        # moves the UI even when a pane happens to share that word. Returns None
        # on every turn that does not address a terminal.
        # Image-based assignments must reach workspace-orchestrate's scoped
        # selection and materialization boundary, not the text-only fast paths.
        from dodaios.core.image_references import fresh_scope_for, scope_for
        from dodaios.core.image_references import get_store as image_reference_store

        visual_assignment = (
            screen_context.has_image
            or bool(getattr(self, "_pending_turn_images", {}).get(turn_trace_id))
            or bool(getattr(self, "_pending_drop_images", ()))
            or "Visual reference IDs" in user_text
            or bool(image_reference_store().available(
                scope_for(trace_id=turn_trace_id),
                fresh_only=True,
                fresh_scope=fresh_scope_for(trace_id=turn_trace_id),
            ))
        )
        ide_reply = None if visual_assignment else await self._run_agentic_ide_fast_path(
            user_text,
            trace_id=turn_trace_id,
            consume_pending_voice_attachments=consume_pending_voice_attachments,
        )
        if ide_reply is not None:
            await self._record_response_side_effects(
                user_text=user_text,
                response_text=ide_reply,
                use_history=use_history,
                trace_id=turn_trace_id,
            )
            return ide_reply

        # Agentic-IDE pane spawn: "spawn five more Claude Code terminals" opens
        # five panes instead of dispatching a background mission. Same reason to
        # be deterministic and to sit ahead of force-spawn as the path above —
        # the utterance NAMES the spawn vehicle, so nothing but a narrower
        # deterministic rule can keep it in the workspace. Runs after the
        # addressed-terminal path because ``detect_spawn`` stands down for an
        # addressed pane ("sag Mika, sie soll ein Terminal öffnen" is Mika's
        # work), which makes the two mutually exclusive by construction.
        ide_spawn_reply = (
            None if visual_assignment else await self._run_agentic_ide_spawn_fast_path(
                user_text, trace_id=turn_trace_id,
            )
        )
        if ide_spawn_reply is not None:
            await self._record_response_side_effects(
                user_text=user_text,
                response_text=ide_spawn_reply,
                use_history=use_history,
                trace_id=turn_trace_id,
            )
            return ide_spawn_reply

        # Agent-C (capability-coupling): pre-generation capability gate.
        # If the utterance looks like an action request but no registered
        # capability covers it, return a deterministic "not supported" reply
        # and skip both brain and the Jarvis-Agent worker.  No LLM call, no latency cost
        # (AP-11 compliant — pure regex + registry lookup).
        # AD-S3: a matched skill IS the capability — the unsupported-intent
        # refusal must not fire on a skill turn.
        unsupported = (
            None
            if self._skill_turn_match is not None or screen_context.has_image
            else self._check_unsupported_intent(user_text)
        )
        if unsupported is not None:
            await self._record_response_side_effects(
                user_text=user_text,
                response_text=unsupported,
                use_history=use_history,
                trace_id=turn_trace_id,
            )
            return unsupported
        t.screen_context = screen_context
        return None

    async def _turn_force_spawn_and_evidence(self, t: _TurnState) -> str | None:
        """The force-spawn heuristic and the read evidence gate. A string ends the turn."""
        user_text = t.user_text
        use_history = t.use_history
        source_layer = t.source_layer
        turn_trace_id = t.turn_trace_id
        contextual_tool_names = t.contextual_tool_names
        screen_context = t.screen_context
        # Persona mandate phase 3: deterministic force-spawn heuristic before
        # the LLM tool-use loop. Prevents spawn reflex on ambiguous smalltalk
        # inputs (see docs/persona-research.md section 2 — 60% empty smalltalk
        # outputs from the reflexive LLM spawn path).
        if screen_context.has_image:
            forced_spawn = None
        elif (
            contextual_tool_names
            and not self._is_explicit_heavy_request(user_text)
            and not self._research_wants_artifact(user_text)
        ):
            log.info(
                "Force-spawn stood down for contextual live tool(s): %s",
                ", ".join(contextual_tool_names),
            )
            forced_spawn = None
        elif (
            _TURN_OVERRIDE.get() is not None
            and not _TURN_OVERRIDE.get().allow_force_spawn  # type: ignore[union-attr]
            and not self._is_explicit_heavy_request(user_text)
        ):
            # A caller-picked turn (the typed chat) IS the worker in its folder:
            # the heuristic must not hand its work to a background mission. An
            # explicit "spawn an agent for this" still spawns.
            forced_spawn = None
        else:
            forced_spawn = await self._force_spawn_worker(
                user_text, trace_id=turn_trace_id, source_layer=source_layer,
            )
        if forced_spawn is not None:
            # Bug fix 2026-04-30: history update also in the force-spawn path.
            # Previously returned directly → main Jarvis had no memory on the
            # NEXT turn that this question was ever asked.
            await self._record_response_side_effects(
                user_text=user_text,
                response_text=forced_spawn,
                use_history=use_history,
                trace_id=turn_trace_id,
            )
            return forced_spawn

        # Evidence gate (AD-CLI4..AD-CLI8): questions about external-data
        # domains (calendar/email/tasks/repos/deployments) are never answered
        # from the model's head. Either a connected CLI covers the domain
        # (mandatory-tool directive for this turn) or the answer is a
        # deterministic honest refusal. Pure regex + registry lookup, no LLM
        # (AP-11). Only MISSION skill turns returned above — an inline
        # plugin-skill turn reaches this point, so _run_evidence_gate itself
        # stands down on a matched skill (AD-S3); non-CLI capabilities
        # (paired skills, router tools, MCP) make the gate stand down (PASS).
        verdict = self._run_evidence_gate(user_text)
        if verdict.kind == "honest_refusal":
            await self._record_response_side_effects(
                user_text=user_text,
                response_text=verdict.refusal_text,
                use_history=use_history,
                trace_id=turn_trace_id,
            )
            return verdict.refusal_text
        if verdict.kind == "require_tool" and (
            _conversational_turn_suppresses_read_mandate(user_text)
        ):
            # Opinion/advice/conversational turn: never FORCE a read tool — and so
            # never void the answer — just because a domain keyword appeared. Live
            # 2026-06-30 (Bora-Bora): "...bei meinem Budget bei 25.000 Euro ...
            # passt es?" matched the cloud domain, the gate forced cli_gcloud, and
            # the backstop then deleted the model's good travel answer. The tool
            # stays in the surface, so the model keeps discretion to call it; it is
            # just never forced. A bare data lookup ("Was sind meine Abrechnungen?")
            # carries no opinion opener and stays gated (no confab regression).
            log.info(
                "Evidence gate stood down (conversational): domain=%s tool=%s "
                "— answering inline, not forcing the tool.",
                verdict.domain, verdict.tool_name,
            )
        elif verdict.kind == "require_tool":
            log.info(
                "Evidence gate: domain=%s requires tool %s this turn",
                verdict.domain, verdict.tool_name,
            )
            self._evidence_directive = verdict.directive
            self._evidence_required_tool = verdict.tool_name
            # Persist the domain so the honest "couldn't reach X" fallback can
            # NAME the capability (B3) instead of the generic "the tool".
            self._evidence_required_domain = verdict.domain
        return None

    async def _turn_mandates(self, t: _TurnState) -> None:
        """Say-do mandates (save, local outcome, routine, public fact): decide which tool
        this turn must call and prefetch evidence where needed."""
        user_text = t.user_text
        use_history = t.use_history
        turn_trace_id = t.turn_trace_id
        # Say-do honesty guard for WRITES. The read evidence gate above never
        # fires on a "save this" turn (it is not a lookup), so a confirmed offer
        # ("ja, leg die an … die Mail ist …") or an explicit "merk dir, dass …"
        # used to be answered with a chatty "Okay, sehr gut" and NO write call —
        # nothing persisted (live session 2026-06-30). Mandate the right write
        # tool this turn, reusing the evidence machinery: the prompt directive,
        # the smalltalk tool-widening (_evidence_required_tool stays visible),
        # and the unverified-answer backstop that catches a fake confirmation.
        # resolve_save_mandate routes contact data → contact-upsert and a
        # general fact → wiki-ingest. Only when the read gate did not already
        # mandate a tool, and only if the target tool is actually registered (a
        # deployment without contacts/wiki degrades to no mandate — never a
        # mandate for a missing tool, §3 open-source).
        if not self._evidence_required_tool:
            from dodaios.brain.contact_intent import resolve_save_mandate

            _save_mandate = resolve_save_mandate(user_text)
            if _save_mandate is not None and _save_mandate[0] in (
                getattr(self, "_tools", None) or {}
            ):
                self._evidence_directive = _save_mandate[1]
                self._evidence_required_tool = _save_mandate[0]
                self._evidence_required_is_write = True
                log.info(
                    "Say-do guard: save intent — mandating %s this turn",
                    _save_mandate[0],
                )

        # Say-do guard for LOCAL OUTCOMES (shell-consistency rework 2026-08-08).
        # A natural file/folder/system request ("erstell einen Ordner auf dem
        # Desktop") used to reach the LLM with run_shell merely OPTIONAL:
        # whether the model mapped the outcome onto a shell command was model
        # whim, and the capability block's "never invent tools" rule biased it
        # towards the dictated refusal ("mir fehlt das passende Werkzeug")
        # although the tool was registered and visible (maintainer report
        # 2026-08-08 — a timer request worked, a folder request refused).
        # Mirror the save mandate above: deterministically mandate run_shell so
        # the directive + honest write backstop turn "sometimes works" into
        # "always works or fails honestly". Never overrides an earlier mandate
        # (read evidence / save — those are more specific), stands down on a
        # skill-matched turn (AD-S3/AD-S9: a matched skill IS the capability
        # and must not be steamrolled by a generic shell mandate), and
        # degrades to no mandate when run_shell is not registered (§3
        # open-source).
        if not self._evidence_required_tool and self._skill_turn_match is None:
            from dodaios.brain.local_outcome_gate import resolve_local_outcome_mandate

            _local_mandate = resolve_local_outcome_mandate(user_text)
            if _local_mandate is not None and _local_mandate[0] in (
                getattr(self, "_tools", None) or {}
            ):
                self._evidence_directive = _local_mandate[1]
                self._evidence_required_tool = _local_mandate[0]
                self._evidence_required_is_write = True
                log.info(
                    "Local-outcome guard: file/system intent — mandating %s this turn",
                    _local_mandate[0],
                )

        # A society model can describe a routine without ever calling its
        # configuration tool. Make the write mandatory on explicit creation
        # turns, including a short confirmation after the details were agreed.
        # The live surface check keeps this guard out of other chat surfaces.
        if not self._evidence_required_tool and "society_propose_change" in self._live_tool_names():
            from dodaios.society.routine_intent import requests_routine_creation

            if requests_routine_creation(user_text):
                self._evidence_directive = (
                    "MANDATORY THIS TURN: read society_routines, then save the routine with "
                    "society_propose_change (kind=routine, mode=apply) from the agreed details, "
                    "and verify it."
                )
                self._evidence_required_tool = "society_propose_change"
                self._evidence_required_is_write = True
                self._evidence_required_domain = "routine"
                log.info("Society routine creation intent — mandating society_propose_change")

        # Jarvis itself (voice and the lead chat) schedules an agent's
        # recurring work through the society-create-routine app command. A
        # request like "a briefing every day at 8" never says "routine" and
        # used to end as an inactive draft skill (live 2026-09-29), so the
        # recurrence alone makes the save mandatory.
        if (
            not self._evidence_required_tool
            and "society-create-routine" in self._live_tool_names()
        ):
            from dodaios.society.routine_intent import wants_agent_routine

            if wants_agent_routine(user_text):
                self._evidence_directive = (
                    "MANDATORY THIS TURN: scheduled work. Call society-create-routine for "
                    "yourself (agent_id jarvis), never for another agent and never create an "
                    "agent for it, with a self-contained prompt and the schedule; never "
                    "create-skill. Report the returned next_run."
                )
                self._evidence_required_tool = "society-create-routine"
                self._evidence_required_is_write = True
                self._evidence_required_domain = "routine"
                log.info("Recurring-work intent — mandating society-create-routine")

        # A small on-device model answers public-fact questions from an
        # unreliable memory and often skips search_web (live 2026-10-28: an
        # invented train story with "[used tool search_web]" typed as text).
        # Mandate the search for those turns; the backstop below keeps a short
        # clarifying question and replaces any unsearched claim.
        if not self._evidence_required_tool and self._skill_turn_match is None:
            from dodaios.brain.app_control import LOCAL_PROVIDERS
            from dodaios.brain.public_fact_gate import (
                PUBLIC_FACT_DOMAIN,
                SEARCH_TOOL,
                public_fact_search_directive,
            )

            _pf_override = _TURN_OVERRIDE.get()
            _pf_provider = (
                str(getattr(_pf_override, "provider", "") or "")
                if _pf_override is not None
                else ""
            ) or str(getattr(self._config.brain, "primary", "") or "")
            _pf_directive = public_fact_search_directive(
                user_text,
                provider=_pf_provider,
                tool_names=self._live_tool_names(),
                previous_user_text=self._previous_user_turn_text(use_history=use_history),
                local_providers=LOCAL_PROVIDERS,
            )
            if _pf_directive is not None:
                self._evidence_directive = _pf_directive
                self._evidence_required_tool = SEARCH_TOOL
                self._evidence_required_domain = PUBLIC_FACT_DOMAIN
                log.info(
                    "Public-fact guard: on-device provider %s — mandating %s this turn",
                    _pf_provider,
                    SEARCH_TOOL,
                )
                # The small model calls the tool only now and then; run the one
                # search here and hand it the results (the realtime grounding).
                # A question naming no event ("an accident?") borrows its
                # subject from the last turns, or is answered with a question.
                from dodaios.brain.public_fact_gate import (
                    PUBLIC_FACT_CLARIFY_DIRECTIVE,
                    PUBLIC_FACT_CLARIFY_DOMAIN,
                    prefetch_public_fact_evidence,
                    public_fact_evidence_directive,
                    public_fact_search_query,
                )

                _pf_query = public_fact_search_query(
                    user_text, self._recent_user_turn_texts(2, use_history=use_history)
                )
                if _pf_query is None:
                    self._evidence_directive = PUBLIC_FACT_CLARIFY_DIRECTIVE
                    self._evidence_required_domain = PUBLIC_FACT_CLARIFY_DOMAIN
                else:
                    _pf_evidence = await prefetch_public_fact_evidence(
                        _pf_query, trace_id=turn_trace_id
                    )
                    if _pf_evidence is not None:
                        self._evidence_directive = public_fact_evidence_directive(_pf_evidence)
                        self._public_fact_prefetched = True
            elif not self._evidence_directive:
                # A hosted model without tools (the print-mode Claude CLI) cannot
                # search either (BC-250 2026-10-29: "je ne peux pas faire de
                # recherche en direct ici" about the latest Artemis II news). Run
                # the search for an explicitly fresh public fact and hand it the
                # results; its own answer is never replaced afterwards. The cheap
                # text check runs first: the capability probe builds the primary
                # brain, which only a turn that needs a search may do.
                from dodaios.brain.public_fact_gate import (
                    hosted_fresh_fact_query,
                    prefetch_public_fact_evidence,
                    public_fact_evidence_directive,
                )

                _pf_query = hosted_fresh_fact_query(
                    user_text,
                    provider=_pf_provider,
                    local_providers=LOCAL_PROVIDERS,
                    previous_user_text=self._previous_user_turn_text(use_history=use_history),
                    recent_user_texts=self._recent_user_turn_texts(2, use_history=use_history),
                )
                if _pf_query is not None and not self._brain_can_call_tools(
                    _pf_provider, self._fast_model(_pf_provider)
                ):
                    _pf_evidence = await prefetch_public_fact_evidence(
                        _pf_query, trace_id=turn_trace_id
                    )
                    if _pf_evidence is not None:
                        self._evidence_directive = public_fact_evidence_directive(_pf_evidence)
                        log.info(
                            "Public-fact search: tool-less provider %s answers from a "
                            "system-run %s",
                            _pf_provider,
                            SEARCH_TOOL,
                        )

    async def _turn_choose_chain(self, t: _TurnState) -> str | None:
        """Budget gate, smalltalk flag, router level and the provider chain. A string
        ends the turn (budget refusal or an empty chain)."""
        trace_uuid = t.turn_trace_id
        user_text = t.user_text
        prefer_tool_model = t.prefer_tool_model
        turn_trace_id = t.turn_trace_id
        # Phase 5 / ADR-0006: pre-call budget gate. Block rather than request
        # when cooldown is active or the task/daily budget is exhausted.
        trace_uuid = turn_trace_id
        if self._cost_meter is not None:
            budget_lang = _m._turn_phrase_language(self, user_text)
            if self._cost_meter.is_in_cooldown():
                return _m.action_phrase("cost_cooldown", budget_lang)
            if self._cost_meter.over_task_budget(trace_uuid):
                return _m.action_phrase("task_budget", budget_lang)
            if self._cost_meter.over_daily_budget():
                return _m.action_phrase("daily_budget", budget_lang)

        # Smalltalk spawn-hide (bug fix 2026-05-01): on clearly identified
        # smalltalk the spawn vehicles are hidden so the LLM cannot be tempted to
        # hallucinate "spawn_worker" (see voice session 2026-04-30 22:38, "es
        # geht ab" → fake spawn). Only those — the rest of the surface stays, so
        # a request the substring allowlist merely READS as chit-chat still has
        # something to act with (see _smalltalk_tool_override). Force-spawn
        # already ran (smalltalk wins there against verb match); now we also
        # constrain the LLM tool-choice path.
        is_smalltalk_turn = self._is_smalltalk(user_text)
        if is_smalltalk_turn:
            log.info(
                "Smalltalk-Turn → nur read-only Tools fuer LLM sichtbar: %r",
                user_text[:80],
            )

        # 2. Router: which level applies?
        decision = self._picked_level(user_text)
        log.debug("Router-Decision: level=%s reason=%s", decision.level, decision.reason)

        # 3. Build fallback chain and try each entry.
        # Provider-agnostic tool routing flags (consumed by _build_fallback_chain):
        #  - _turn_substantive: a non-smalltalk turn. With the intelligent router
        #    on, a tool-capable provider LEADS such a turn for a tool-incapable
        #    talker and the LLM picks the tool (or falls through to the talker).
        #  - _turn_needs_tools: the narrower action-intent signal used as the
        #    flag-OFF (kill-switch) delegation. Reuses the deterministic detectors.
        # Reset _router_lead_key here too so a monkeypatched _build_fallback_chain
        # (tests / callers that replace it) never leaves a stale fall-through marker.
        self._router_lead_key = None
        self._turn_substantive = not is_smalltalk_turn
        self._turn_needs_tools = (not is_smalltalk_turn) and self._turn_has_action_intent(
            user_text
        )
        chain = self._build_fallback_chain(decision.level)
        if prefer_tool_model:
            # Realtime delegation runs on the Tool Model pick; hoisted BEFORE
            # the empty-chain check so an all-dead chain keeps the honest
            # provider-down diagnostic below.
            chain = self._hoist_tool_model(chain)
        if not chain:
            # Empty chain means either (a) no providers registered or
            # (b) all filtered out by _dead_providers (no key set).
            # In production (b) is the common case — provide an actionable message.
            self._last_turn_all_failed = True
            # Keep the actionable provider/key diagnostic in the LOG (UI/console
            # surface it), but SPEAK only a localized, provider-agnostic apology
            # — never read setup hints or provider names aloud (AP-11/ADR-0010).
            if self._dead_providers:
                log.warning(
                    "Provider chain exhausted. Using spoken fallback (%d unavailable).",
                    len(self._dead_providers),
                )
            else:
                log.warning("No brain providers available — spoken fallback used.")
            # An all-keyless chain has exactly one honest spoken cause.
            return await self._provider_down_reply(trace_uuid, cause="missing_key")
        t.is_smalltalk_turn = is_smalltalk_turn
        t.decision = decision
        t.chain = chain
        return None

    async def _turn_prepare_inputs(self, t: _TurnState) -> None:
        """Collect history, images, the pointer context and the per-turn context that
        every provider attempt in the chain reuses."""
        trace_uuid = t.turn_trace_id
        user_text = t.user_text
        use_history = t.use_history
        emit_tool_ack = t.emit_tool_ack
        is_smalltalk_turn = t.is_smalltalk_turn
        chain = t.chain
        screen_context = t.screen_context
        history_override = _TURN_HISTORY_OVERRIDE.get()
        # The typed chat's pick, if any: its own credential scope and no
        # dead-listing — a chat key that fails must not silence the voice brain.
        turn_override = _TURN_OVERRIDE.get()
        history = (
            list(history_override)
            if history_override is not None
            else (self._history if use_history else [])
        )
        _drop_in_hist = sum(
            1 for m in history
            if isinstance(getattr(m, "content", None), str)
            and "\U0001F4CE" in m.content
        )
        if _drop_in_hist:
            log.info(
                "📎 DROP CONTEXT present in this turn's history: %d note(s), "
                "use_history=%s, total history=%d",
                _drop_in_hist, use_history, len(history),
            )
        # AI Pointer (deictic push): launch the cursor-element resolution BEFORE
        # the vision-image await so it overlaps with it instead of running serially
        # after (AP-9: keep the deictic turn off the serial hot path). The task does
        # the regex gate itself, so non-deictic turns complete instantly with
        # ("", None) and fast-skip on a headless host. Awaited just below.
        pointer_task = (
            None
            if screen_context.has_image
            else self._start_pointer_task(user_text, is_smalltalk_turn)
        )
        if screen_context.has_image:
            pending_images = getattr(self, "_pending_turn_images", None)
            injected = pending_images.pop(trace_uuid, ()) if pending_images else ()
            images = tuple(injected) + (
                ImageBlock(
                    mime=screen_context.mime,
                    data_b64=base64.b64encode(screen_context.image).decode("ascii"),
                    source_hash=screen_context.source_hash,
                ),
            )
        else:
            images = await self._collect_vision_images(
                trace_id=trace_uuid,
                user_text=user_text,
                is_smalltalk=is_smalltalk_turn,
            )
        # Per-provider error aggregation for a meaningful user message when
        # the whole chain fails. Pattern: (provider, model, kind, detail).
        # kind ∈ {"rate_limit", "missing_key", "skipped_cooldown", "init_fail",
        #         "call_fail"}

        # Personal memory vault (ADR-0044): memories that match this message and
        # are not in the always-on block ride along in the same per-turn slot.
        if not (
            turn_override is not None
            and turn_override.tool_context.get("tool_origin") == "society"
        ):
            recalled = await self._vault_recall(user_text)
            if recalled:
                self._memory_context_suffix = "\n\n".join(
                    p for p in (self._memory_context_suffix.strip(), recalled) if p
                )

        # Wave 2 (omni-latency): assemble the per-turn dynamic context (date +
        # wiki) once. In cache-optimized mode it rides on the user
        # message (keeping the cached system prompt stable); empty in legacy
        # mode. Reused for every provider in the fallback chain below.
        turn_context = self._build_turn_context()
        if screen_context.note:
            turn_context = (
                f"{turn_context}\n\n{screen_context.note}"
                if turn_context
                else screen_context.note
            )

        # AD-S3/S4: on a skill-matched turn the rendered instructions ride on
        # the per-turn context (guaranteed invocation, no run-skill round
        # trip needed) — deterministic code, not a prompt-only hope. The
        # cached system prefix stays byte-stable.
        _skill_block = self._render_skill_turn_injection(user_text)
        if _skill_block:
            turn_context = (
                f"{turn_context}\n\n{_skill_block}" if turn_context else _skill_block
            )
        else:
            # No capture, but the deterministic scorer may still have found
            # plausible candidates. Narrowing 20 undifferentiated bullets down
            # to the 1-3 that actually score is the cheapest part of this whole
            # change and the part with no blast radius: the model still decides.
            _narrow_block = self._render_skill_candidate_hint(user_text)
            if _narrow_block:
                turn_context = (
                    f"{turn_context}\n\n{_narrow_block}"
                    if turn_context
                    else _narrow_block
                )
        # AI Pointer (deictic push): collect the result of the resolution started
        # above. When the utterance points at the mouse cursor ("was ist das da?")  # i18n-allow
        # the resolved element rides on this turn's context + a tight crop is
        # attached only when the element is unlabeled. Unrelated turns ("how's the
        # weather?") yield ("", None). See docs/plans/ai-pointer/DESIGN.md.
        pointer_block = ""
        pointer_image: ImageBlock | None = None
        if pointer_task is not None:
            try:
                pointer_block, pointer_image = await pointer_task
            except Exception:  # noqa: BLE001 — never crash a turn on pointer context
                log.debug("AI Pointer per-turn injection skipped", exc_info=True)
                pointer_block, pointer_image = "", None

        # AI Pointer grounding (2026-06-02): a deictic pointer turn ("worauf zeige
        # ich?") must be scoped to the CURSOR region so the brain answers from the
        # cursor element/crop — it must NOT guess the pointing target from the
        # full-screen permanent-vision image (the live "described something
        # completely elsewhere" bug). On such a turn we (1) replace the full-screen
        # image with the tight cursor crop (or none, for a labelled element),
        # (2) drop the full-screen screenshot + inspect-pointer tools (below), and
        # (3) inject a "do not guess" instruction when resolution failed.
        pointing_turn = (not is_smalltalk_turn) and self._is_pointer_intent(user_text)
        if pointing_turn and not screen_context.has_image:
            images = (pointer_image,) if pointer_image is not None else ()
            if not pointer_block:
                pointer_block = (
                    "[AI Pointer] The user asked what they are pointing at, but the "
                    "element under the cursor could not be read right now. Tell them "
                    "you cannot tell what is under the cursor at the moment — do NOT "
                    "guess from the rest of the screen."
                )
            turn_context = (
                f"{turn_context}\n\n{pointer_block}" if turn_context else pointer_block
            )

        # Drag-drop SILENT context: pictures parked by ``add_dropped_context``
        # (a drop never triggers its own turn) are pulled into THIS real turn,
        # once — added AFTER vision + AI-Pointer image logic so neither clobbers
        # them. Cleared on consume; never re-sent on later turns.
        _dropped_imgs = getattr(self, "_pending_drop_images", ()) or ()
        if _dropped_imgs:
            self._pending_drop_images = ()
            images = tuple(_dropped_imgs) + tuple(images)

        # Grounded per-tool ack (perceived-latency): built ONCE per turn so a
        # provider-chain retry cannot double-announce. The loop fires it the
        # moment a tool is actually selected; None when the feature is off or
        # this is a Voice-Control utterance.
        _tool_ack_emitter = (
            self._build_tool_ack_emitter(user_text) if emit_tool_ack else None
        )

        if images:
            chain = self._lead_vision_chain(chain)
        screen_turn_t0 = time.perf_counter() if images else None
        t.turn_override = turn_override
        t.history = history
        t.images = images
        t.turn_context = turn_context
        t.pointing_turn = pointing_turn
        t.tool_ack_emitter = _tool_ack_emitter
        t.chain = chain
        t.screen_turn_t0 = screen_turn_t0

    async def _turn_after_chain(self, t: _TurnState) -> str | None:
        """Outcome of the chain: no vision provider, every provider failed, or a deferred
        confirmation question. A string ends the turn."""
        agg = t.agg
        trace_uuid = t.turn_trace_id
        vision_capable_seen = t.vision_capable_seen
        used_provider = t.used_provider
        user_text = t.user_text
        use_history = t.use_history
        turn_override = t.turn_override
        chain = t.chain
        provider_errors = t.provider_errors
        last_exc = t.last_exc
        screen_context = t.screen_context
        # When `used_provider` is set, AT LEAST ONE provider completed the turn
        # successfully — even if `response_text` is empty (e.g. suppress_response
        # for fire-and-forget tools like spawn_worker). In that case do NOT
        # return the "all failed" message — the UI receives feedback via bus events
        # (JarvisAgentAnnouncement, etc.).
        # B5 Agent C: reset per-turn wiki suffix regardless of outcome so
        # stale context cannot leak into the next voice turn.
        self._memory_context_suffix = ""

        if screen_context.has_image and not vision_capable_seen:
            from dodaios.screen_context.intent import (  # noqa: PLC0415
                no_vision_provider_reply,
            )

            language = _turn_phrase_language(self, user_text)
            response_text = no_vision_provider_reply(language)
            await self._record_response_side_effects(
                user_text=user_text,
                response_text=response_text,
                use_history=use_history,
                trace_id=trace_uuid,
            )
            return response_text

        if used_provider is None:
            self._last_turn_all_failed = True
            log.error("Alle %d Provider-Versuche fehlgeschlagen. Letzter Fehler: %s",
                     len(chain), last_exc)
            # Developer diagnostic → LOG only. The voice path gets a localized,
            # provider-agnostic apology (live complaint 2026-06-01: the grok/
            # Anthropic billing diagnostic was spoken while Gemini was active).
            log.warning(
                "Spoken fallback used instead of chain diagnostic: %s",
                _m._format_provider_chain_error(provider_errors),
            )
            down_cause = _primary_provider_down_cause(provider_errors)
            if turn_override is not None:
                turn_override.receipt.mark_provider_down(down_cause)
            return await self._provider_down_reply(trace_uuid, cause=down_cause)

        # Text-serialized calls are recovered inside BrainDispatcher's shared
        # ToolUseLoop, where the exact turn-scoped tool surface, deadline,
        # safety guards, and exactly-once tracking remain authoritative. Never
        # re-parse and execute here against the manager-global tool registry:
        # that old fallback bypassed per-turn plugin/screen/deadline gates.
        # Two-turn voice/chat confirmation (turn N): the tool-use loop deferred a
        # consequential tool and produced a confirmation QUESTION as its text.
        # Arm the pending state and return the question directly — the leaked-tool
        # recovery + evidence gate below do not apply to a deferral (no tool ran,
        # nothing to recover; the answer is a question, not an unverified claim).
        if (
            getattr(agg, "finish_reason", "") == "voice_confirm_pending"
            and getattr(agg, "voice_confirm", None)
        ):
            self._arm_voice_confirm(agg.voice_confirm, user_text)
            await self._record_response_side_effects(
                user_text=user_text, response_text=agg.text,
                use_history=use_history, trace_id=trace_uuid,
            )
            return agg.text
        return None

    async def _turn_finish(self, t: _TurnState) -> str:
        """Honesty guards on the final text, then history, the response event and the
        fire-and-forget curator."""
        response_text = t.response_text
        _turn_executed = t.turn_executed
        trace_uuid = t.turn_trace_id
        user_text = t.user_text
        use_history = t.use_history
        turn_override = t.turn_override
        # ONE output-language resolution for every honesty phrase this turn
        # (one resolver decides the turn for ALL layers). The two
        # guards below used to resolve separately with DIFFERENT defaults
        # ("de" here, DEFAULT_LOCALE there), so an undetectable turn could speak
        # a German evidence fallback followed by an English honesty phrase in the
        # same breath. All locales are equal — the shared DEFAULT_LOCALE decides.
        honesty_lang = _turn_phrase_language(self, user_text)

        # Evidence-gate enforcement (live repro 2026-06-17, session 296abc82):
        # the gate MANDATED a tool this turn, but neither the normal tool loop
        # nor the leaked-tool recovery above actually ran it — so the model's
        # answer is unverified, at worst a confabulation ("the gcloud tool
        # blocked execution because it classified the request as an explanatory
        # question"). Replace it with an honest non-data fallback; never speak an
        # answer a mandated read tool was supposed to ground. Shared-loop leak
        # recovery has already populated ``_turn_executed`` when it succeeded.
        if self._evidence_required_tool:
            from dodaios.brain.public_fact_gate import (
                PUBLIC_FACT_CLARIFY_DOMAIN,
                PUBLIC_FACT_DOMAIN,
                public_fact_answer_unverified,
                public_fact_clarifying_question,
                public_fact_unfulfilled_answer,
            )

            if self._evidence_required_domain == PUBLIC_FACT_CLARIFY_DOMAIN:
                # Too vague to search: ask, in the conversation's language (the
                # small model asked its own question in English on 2026-10-28).
                _replacement = (
                    None
                    if self._last_turn_suppressed
                    else public_fact_clarifying_question(honesty_lang)
                )
            elif self._evidence_required_domain == PUBLIC_FACT_DOMAIN:
                # The system search grounds the fact check only. It is not a
                # tool the model ran, so it must not silence the action-honesty
                # gate later in this turn.
                _fact_executed = _turn_executed
                if getattr(self, "_public_fact_prefetched", False):
                    _fact_executed = {*_turn_executed, self._evidence_required_tool}
                _replacement = (
                    public_fact_unfulfilled_answer(honesty_lang)
                    if public_fact_answer_unverified(
                        response_text,
                        executed=_fact_executed,
                        suppressed=self._last_turn_suppressed,
                    )
                    else None
                )
            else:
                _replacement = _unfulfilled_replacement(
                    required_tool=self._evidence_required_tool,
                    executed=_turn_executed,
                    response_text=response_text,
                    suppressed=self._last_turn_suppressed,
                    is_write=self._evidence_required_is_write,
                    lang=honesty_lang,
                    domain=self._evidence_required_domain,
                )
            if _replacement is not None:
                log.warning(
                    "Mandated tool %s never ran (executed=%s, write=%s) — "
                    "replacing the unverified answer with an honest fallback.",
                    self._evidence_required_tool,
                    sorted(_turn_executed),
                    self._evidence_required_is_write,
                )
                response_text = _replacement
                if turn_override is not None:
                    turn_override.receipt.mark_guard_failure("mandated_tool_unfulfilled")

        # A "[used tool …]" line in the model's text is an imitation of the
        # chat history marker, never a call (live 2026-10-28: an invented train
        # story behind "[used tool search_web]"). A claimed search that never
        # ran makes the whole answer a guess; any other marker is dropped.
        from dodaios.brain.tool_marker import strip_tool_markers

        _marker_free, _claimed_tools = strip_tool_markers(response_text)
        if _claimed_tools:
            _marker_executed = _turn_executed
            if getattr(self, "_public_fact_prefetched", False):
                _marker_executed = {*_turn_executed, "search_web"}
            _phantom = sorted(set(_claimed_tools) - set(_marker_executed))
            if "search_web" in _phantom:
                from dodaios.brain.public_fact_gate import public_fact_unfulfilled_answer

                log.warning(
                    "Model typed a search_web marker but no search ran — "
                    "replacing the unverified answer."
                )
                response_text = public_fact_unfulfilled_answer(honesty_lang)
                if turn_override is not None:
                    turn_override.receipt.mark_guard_failure("unbacked_action_claim")
            else:
                if _phantom:
                    log.warning("Model typed markers for tools that never ran: %s", _phantom)
                response_text = _marker_free

        execution_evidence = set(_turn_executed)
        full_action_fallback = not execution_evidence and has_unbacked_action_claim(response_text)
        honest_response = replace_unbacked_action_claim(
            response_text,
            executed_tools=execution_evidence,
            language=honesty_lang,
        )
        if honest_response != response_text:
            log.warning(
                "Blocked a model action promise with no execution evidence."
            )
            response_text = honest_response
            if full_action_fallback and turn_override is not None:
                turn_override.receipt.mark_guard_failure("unbacked_action_claim")

        # 4. History + Events
        if use_history:
            from dodaios.brain.tool_marker import sanitize_history_content

            persisted_assistant = sanitize_history_content(response_text)
            speaker = speaker_of_turn()
            self._history.append(SpokenMessage(role="user", content=user_text, speaker=speaker))
            self._history.append(
                SpokenMessage(role="assistant", content=persisted_assistant, speaker=speaker)
            )
            if len(self._history) > 40:
                self._history = self._history[-40:]

        await self._publish_response_generated(
            trace_id=trace_uuid,
            text=response_text,
        )

        # Fire-and-forget: the curator extracts personal facts from the turn
        # and merges them into USER.md / people/*.md in a controlled manner.
        # Runs async, does not block the response.
        if self._curator is not None and not (
            (profile_override := _TURN_OVERRIDE.get()) is not None
            and profile_override.tool_context.get("tool_origin") == "society"
        ):
            try:
                asyncio.create_task(
                    self._curator.process_turn(user_text, response_text),
                    name="curator-process-turn",
                )
            except RuntimeError:
                # No running event loop (sync context) — skip.
                log.debug("Curator-Task nicht scheduled (kein Event-Loop)")

        return response_text
