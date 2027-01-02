"""The provider-chain half of a brain turn: one attempt per chain entry."""
from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Any

from dodaios.brain import manager as _m
from dodaios.brain import provider_health_ledger as _health_ledger
from dodaios.brain import seat_health as _seat_health
from dodaios.brain.manager import (
    _DELEGATE_DEADLINE_S,
    _DELEGATE_MAX_TURNS,
    _DELEGATE_REASONING_EFFORT,
    _DESKTOP_ACTION_TOOL_NAMES,
    _MID_ANSWER_ERROR_PHRASES,
    _SPAWN_TOOL_NAMES,
    _estimate_usd_from_usage,
    _turn_cost_usd,
    log,
)
from dodaios.brain.manager_parts._turn_state import _TurnState
from dodaios.core.events import BrainProviderSwitched, BrainTurnCompleted, BrainTurnStarted
from dodaios.core.protocols import CostRecord
from dodaios.i18n import catalog as i18n_catalog

if TYPE_CHECKING:
    from dodaios.brain.manager_parts._host_state import BrainHostState as _HostBase
else:
    _HostBase = object


def _override_fault_stops_chain(turn_override: Any, exc: Exception) -> bool:
    """Picked turns retry quota/rate trouble only, never deterministic prompt/schema/auth faults."""
    if turn_override is None:
        return False
    return _seat_health.classify_seat_failure(exc) not in {
        _seat_health.CLASS_QUOTA,
        _seat_health.CLASS_RATE,
    }


def _record_brain_prompt_memories(disp: Any, turn_context: str) -> None:
    """Note the memory lines in the prompt this dispatch is about to send."""
    from dodaios.memory.vault.attached import record_sent_prompt

    system = getattr(disp, "_system_prompt", None)
    record_sent_prompt(system if isinstance(system, str) else "", turn_context, source="brain")


class _TurnChainMixin(_HostBase):
    """Walk the provider chain: skips, brain, tool surface, dispatch, bookkeeping."""

    async def _override_spare_ready(
        self, t: _TurnState, idx: int, prov_name: str, model: str | None
    ) -> bool:
        """Lazily verify a non-picked override spare has a usable credential."""
        if t.turn_override is None or idx == 0:
            return True
        ready = t.credential_ready.get(prov_name)
        if ready is None:
            try:
                ready = await asyncio.to_thread(_m._override_spare_credential_ready, prov_name)
            except (ImportError, OSError, ValueError, RuntimeError):
                log.debug(
                    "override fallback credential probe crashed for %s",
                    prov_name,
                    exc_info=True,
                )
                ready = False
            t.credential_ready[prov_name] = ready
        if not ready:
            t.provider_errors.append(
                (prov_name, model or "", "missing_credential", "no usable credential")
            )
            log.debug("Skipping override fallback %s(%s): no usable credential", prov_name, model)
        return ready

    async def _turn_run_chain(self, t: _TurnState) -> None:
        """Walk the provider chain until one entry answers the turn."""
        for idx, (prov_name, model) in enumerate(t.chain):
            if await self._chain_entry(t, idx, prov_name, model) or t.stop_chain:
                break

    async def _chain_entry(
        self,
        t: _TurnState,
        idx: int,
        prov_name: str,
        model: str | None,
    ) -> bool:
        """One chain entry: skip checks, brain acquisition, tool surface, dispatch.
        True when this entry answered the turn (the loop stops)."""
        turn_override = t.turn_override
        images = t.images
        # Skip providers already marked dead in THIS turn.
        # Example: gemini-fast fails with missing_key → gemini-deep would
        # still be in the chain but would fail for the same reason. Skip
        # saves an avoidable subprocess/network call. An overridden turn
        # runs on its own credential scope, so the voice brain's dead-list
        # is not its truth.
        if turn_override is None and prov_name in self._dead_providers:
            return False
        # A FALLBACK whose key or login real calls found dead (a persisted
        # verdict with a TTL) is not re-walked. The first entry is the
        # owner's own choice: it always runs, and its failure is reported.
        if (
            turn_override is None
            and idx > 0
            and _seat_health.fallback_is_known_dead(prov_name, model)
        ):
            return False
        # Model-scoped dead-list: this exact (provider, model) took a
        # billing rejection earlier THIS turn but the provider itself
        # was kept alive because another model was still untried — see
        # `_dead_provider_models`.
        if turn_override is None and (prov_name, model) in self._dead_provider_models:
            return False
        # Circuit breaker: skip rate-limited providers during cooldown
        if not self._rate_tracker.is_available(prov_name, model):
            log.debug("Skip rate-limited: %s(%s)", prov_name, model)
            t.provider_errors.append(
                (prov_name, model, "skipped_cooldown",
                 "still in 30s rate-limit cooldown"))
            return False

        if not await self._override_spare_ready(t, idx, prov_name, model):
            return False

        try:
            # The classic call keeps its two-argument shape (tests and
            # callers replace ``_get_brain`` with that signature); only an
            # overridden turn asks for its own credential scope.
            brain = (
                self._get_brain(prov_name, model, scope=turn_override.credential_scope)
                if turn_override is not None
                else self._get_brain(prov_name, model)
            )
        except Exception as exc:  # noqa: BLE001
            t.last_exc = exc
            msg = str(exc)
            kind = _m._classify_provider_error(msg, default="init_fail")
            # The status dots read what real turns did; the record keeps
            # only the classification, never this message (AP-34). An
            # overridden turn (an agent chat) runs on its own credential
            # scope and model, so it is not the Brain tab's evidence.
            if turn_override is None:
                _health_ledger.record_failure(
                    prov_name, _health_ledger.MODALITY_BRAIN, exc, model=model
                )
            # On missing_key: remove provider from the chain for the rest
            # of the session. Prevents each voice turn from running 8x
            # sequentially against the same missing keys. Never for an
            # overridden turn: its key is the chat's, not the voice's.
            if (
                turn_override is None
                and kind in _m._DEAD_LIST_KINDS
                and prov_name not in self._dead_providers
            ):
                self._dead_providers.add(prov_name)
                if kind == "missing_key":
                    log.warning(
                        "Provider %s ohne API-Key — fuer diese Session deaktiviert. "
                        "Setup: Sidebar -> API-Keys.", prov_name)
                else:
                    log.warning(
                        "Provider %s account-blocked (Credit/Quota/Tier) — "
                        "fuer diese Session deaktiviert. Detail: %s",
                        prov_name, msg[:160])
            else:
                log.debug(
                    "Brain %s(%s) konnte nicht instantiiert werden: %s",
                    prov_name, model, exc)
            t.provider_errors.append((prov_name, model, kind, msg[:200]))
            return False

        # Attached pixels are evidence, not decoration. A provider that
        # cannot inspect them must never answer as though it had; skip it
        # by runtime capability and preserve the normal cross-family retry
        # order for the remaining vision-capable providers.
        if images and getattr(brain, "supports_vision", False) is not True:
            t.provider_errors.append(
                (prov_name, model, "vision_unsupported", "vision unsupported")
            )
            log.info(
                "Skipping %s(%s): this turn carries an image but the "
                "provider does not advertise vision support",
                prov_name,
                model,
            )
            return False
        if images:
            t.vision_capable_seen = True

        turn_tools = self._chain_tool_surface(t, brain, prov_name, model)
        return await self._chain_dispatch(t, idx, prov_name, model, brain, turn_tools)

    def _chain_tool_surface(
        self,
        t: _TurnState,
        brain: Any,
        prov_name: str,
        model: str | None,
    ) -> Any:
        """The tool surface this provider attempt may use: every per-turn hide/gate in order."""
        user_text = t.user_text
        routing_text = t.routing_text
        contextual_tool_names = t.contextual_tool_names
        is_smalltalk_turn = t.is_smalltalk_turn
        turn_override = t.turn_override
        images = t.images
        pointing_turn = t.pointing_turn
        screen_context = t.screen_context
        _turn_tools = (
            # Captured-screen turn: the pixels answer it, but the surface is
            # NARROWED, not emptied — a look glued to an action still needs
            # its vehicle, and cu_gate enforces the look/operate boundary per
            # call (see _image_turn_tool_override).
            self._image_turn_tool_override()
            if screen_context.has_image
            else self._smalltalk_tool_override() if is_smalltalk_turn
            # Non-smalltalk turn: drop plugin tools irrelevant to this
            # utterance (progressive disclosure), then hide any plugin whose
            # CLI counterpart is connected (req 4: CLI > plugin fallback).
            else self._suppress_plugins_covered_by_cli(
                self._apply_plugin_relevance(routing_text, self._tools), routing_text
            )
        )
        # Skill inline-injected (AD-S4): drop run-skill so a weak model
        # cannot make a redundant, garbled run-skill tool call — the
        # gemini-fast ``<call:tool.run-skill ...>`` text leak. The
        # instructions already ride on the turn context, so execution is
        # provider-/model-agnostic (no tool call needed).
        _turn_tools = self._drop_run_skill_when_inline_injected(_turn_tools)
        # Knowledge-question spawn-hide (forensic 2026-06-27): a plain
        # factual question ("Welche Unternehmen haben so viel Speicherplatz?")
        # must not be able to reach spawn_worker — the router-LLM reflexively
        # delegated it ("ich ziehe einen Experten hinzu") instead of answering
        # inline. The deterministic force-spawn gate already stood down; this
        # removes the spawn tools from the LLM surface so the reflex has no
        # tool to grab. search_web / reads / computer_use stay visible.
        if isinstance(_turn_tools, dict):
            _turn_tools = self._hide_spawn_on_knowledge_question(
                _turn_tools, user_text
            )
        # Signalless-turn action-hide (forensic 2026-06-27): inside a live
        # desktop episode a turn with NO actionable signal of its own ("Was
        # geht ab?" mis-heard as "Lask it up!" conf 0.509) must not reach
        # computer_use/spawn — the router-LLM would otherwise INHERIT the
        # previous turn's CU action from the conversation context. Outside an
        # episode there is nothing to inherit and the vehicle stays.
        if isinstance(_turn_tools, dict):
            _turn_tools = self._hide_action_tools_on_signalless_turn(
                _turn_tools, user_text
            )
        # Plugin-tool spawn-hide (forensic 2026-06-27, voice 17:44): "Schau
        # mal nach was in meinem Google Calendar am 29. ist" spawned a worker
        # ("umfangreicheres Stueck Arbeit") that has no google_calendar tool
        # (plugin tools are router-tier only, AP-5/AP-14) -> "kann ich nicht".
        # When a connected plugin's usage-card keywords match the turn, drop
        # the spawn vehicles so the router uses the plugin tool DIRECTLY.
        if isinstance(_turn_tools, dict):
            _turn_tools = self._hide_spawn_when_plugin_tool_handles_turn(
                _turn_tools, routing_text
            )
        # Agentic-IDE pane tools exist only relative to an OPEN workspace
        # (2026-07-28 cost audit): with none open they can only fail,
        # while their schemas ride every loop iteration. Status/resume
        # always stay visible.
        if isinstance(_turn_tools, dict):
            _turn_tools = self._hide_agentic_ide_tools_without_workspace(
                _turn_tools
            )
        # An artifact is built when the user asks to SEE something, never
        # because an answer might look nicer as a page (maintainer mandate
        # 2026-08-11). Structural, not prompt-level: on a turn that did not
        # ask, the model never sees the tool — and never pays for its schema
        # or starts a background mission.
        if isinstance(_turn_tools, dict):
            _turn_tools = self._hide_artifact_tool_without_request(
                _turn_tools, user_text
            )
        # A referential follow-up that inherited a currently registered
        # plugin/MCP tool remains inline even when that tool has no usage
        # card. The explicit heavy-work and artifact requests above retain
        # their normal mission path.
        if (
            isinstance(_turn_tools, dict)
            and contextual_tool_names
            and not self._is_explicit_heavy_request(user_text)
            and not self._research_wants_artifact(user_text)
        ):
            _turn_tools = {
                name: tool
                for name, tool in _turn_tools.items()
                if name not in _SPAWN_TOOL_NAMES
            }
        # PC-control run-skill hide (forensic 2026-07-02, voice 20:28): "ein
        # Terminal öffnen, Cloud-Code öffnen, … ein Prompt geben" — an
        # explicit desktop request — was hijacked by the semantically-similar
        # cloud-debug skill via the SKILLS-FIRST rule and dead-ended in the
        # capability refusal. When the user names the desktop vehicle,
        # computer_use is authoritative — drop run-skill from the surface.
        if isinstance(_turn_tools, dict):
            _turn_tools = self._hide_run_skill_on_pc_control_turn(
                _turn_tools, user_text
            )
        # Scheduled work for an agent is a routine, never a draft skill
        # with a cron line (live 2026-09-29: "every day at 8" became an
        # inactive skill while the routine was reported as set up).
        if (
            isinstance(_turn_tools, dict)
            and self._evidence_required_tool == "society-create-routine"
        ):
            _turn_tools = {n: t for n, t in _turn_tools.items() if n != "create-skill"}
        # AI Pointer: on a deictic pointer turn the cursor crop is already the
        # only attached image, so drop the redundant ``inspect-pointer`` PULL
        # tool (calling it produced an empty spoken answer — observed live).
        # The full-screen ``screenshot`` tool is deliberately KEPT: removing it
        # made the router refuse "Was siehst du hier?" with "I lack a tool"
        # (the capability gate maps "see" to a vision tool). With the tool
        # present there is no refusal, and the injected crop + prompt steer the
        # brain to answer from the crop, not the whole screen. See
        # docs/plans/ai-pointer/DESIGN.md.
        if pointing_turn and isinstance(_turn_tools, dict):
            _turn_tools = {
                k: v for k, v in _turn_tools.items() if k != "inspect-pointer"
            }
        # Screen-relevance gate (2026-06-14): the on-demand ``screenshot``
        # tool is only in scope when the utterance refers to the screen (or
        # an image is attached / it is a pointer turn). On a plain
        # conversation or cut-off small-talk fragment the brain must not be
        # able to reach for — and then narrate — the screen.
        if isinstance(_turn_tools, dict):
            _turn_tools = self._gate_screen_tool(
                _turn_tools,
                user_text=user_text,
                has_image=bool(images),
                pointing_turn=pointing_turn,
            )
        # A brain that cannot inspect pixels must never be OFFERED the
        # screenshot tool — see _hide_screenshot_for_blind_brain.
        if isinstance(_turn_tools, dict):
            _turn_tools = self._hide_screenshot_for_blind_brain(
                _turn_tools, brain, prov_name=prov_name, model=model
            )
        if turn_override is not None:
            # The caller's extra hands (a chat's folder tools) join the
            # surface AFTER every gate above, and a plan-mode filter runs
            # last — the gates decide what Jarvis may reach for, the
            # override only adds a folder and, in plan mode, takes the
            # writing hands away.
            _turn_tools = self._apply_turn_override_tools(_turn_tools, turn_override)
        asked = screen_context.request(user_text)
        return self._only_reading_tools_on_a_look(_turn_tools, asked, screen_context.has_image)

    async def _chain_dispatch(
        self,
        t: _TurnState,
        idx: int,
        prov_name: str,
        model: str | None,
        brain: Any,
        _turn_tools: Any,
    ) -> bool:
        """Run the dispatcher on one provider. True when it answered the turn."""
        trace_uuid = t.turn_trace_id
        user_text = t.user_text
        trace_id = t.trace_id
        text_consumer = t.text_consumer
        on_progress = t.on_progress
        allow_voice_confirm = t.allow_voice_confirm
        prefer_tool_model = t.prefer_tool_model
        decision = t.decision
        turn_override = t.turn_override
        history = t.history
        images = t.images
        turn_context = t.turn_context
        chain = t.chain
        # Active-model self-awareness: stamp the provider/model that is about
        # to answer so _build_system_prompt injects the correct, specific
        # self-identity (anti-"I'm Gemini" hallucination, forensic 2026-06-20).
        # Set here — after dead/cooldown skips — so it always names the
        # provider that genuinely runs this attempt, including a fallback win.
        self._active_turn_identity = (prov_name, model)
        # Delegated realtime voice turns get hard loop bounds so an
        # unbounded delegate can never run away (live 2026-07-14: 14
        # rounds / 66 s on "what is in my wiki"). They are ceilings, not
        # targets — see _DELEGATE_MAX_TURNS for why the round budget and
        # the wall clock carry different numbers. On either bound the loop
        # forces ONE final tool-less round over the evidence already
        # gathered, so the user still hears a grounded answer. Classic
        # turns call with the unchanged signature (kwargs only on
        # delegation).
        _disp_kwargs: dict[str, Any] = (
            {
                "max_turns": _DELEGATE_MAX_TURNS,
                "deadline_s": _DELEGATE_DEADLINE_S,
                "reasoning_effort": _DELEGATE_REASONING_EFFORT,
                "delegated_voice": True,
            }
            if prefer_tool_model
            else self._override_dispatch_kwargs(turn_override)
        )
        asked = t.screen_context.request(user_text)
        _disp_kwargs = self._held_to_reading(_disp_kwargs, asked, t.screen_context.has_image)
        await _m._settle_context_window(brain)
        disp = self._build_dispatcher(
            brain, tools_override=_turn_tools, **_disp_kwargs
        )
        # Intelligent router: the router LEAD must NOT stream its conversational
        # text to TTS. On the streaming path (generate_stream) text_consumer
        # speaks each chunk live DURING dispatch — so a no-tool router answer
        # would be spoken and THEN the fall-through talker would speak again
        # (double answer). Suppress the consumer for the lead: if it picks a
        # tool, the result is surfaced by generate_stream's final reconciliation
        # (nothing was yielded → it yields holder["final"]); if it picks none,
        # the chosen talker streams the answer normally after the fall-through.
        _is_router_lead = self._router_lead_key == (prov_name, model)
        _attempt_consumer = None if _is_router_lead else text_consumer
        try:
            # CostMeter: start per-trace tracking (idempotent if already started).
            if self._cost_meter is not None:
                self._cost_meter.start(trace_uuid, prov_name, model)
            # The lines under the chat message are the ones in THIS prompt.
            # No watcher (a voice turn) makes this a no-op. The helper keeps
            # the branch count of this function where it was.
            _record_brain_prompt_memories(disp, turn_context)
            agg = await disp.dispatch(
                user_text,
                images=images,
                history=history,
                trace_id=trace_id,
                intent_level=decision.level,
                evidence_required_tool=self._evidence_required_tool,
                text_consumer=_attempt_consumer,
                ack_emitter=t.tool_ack_emitter,
                on_progress=on_progress,
                turn_context=turn_context,
                reply_language=self._reply_language,
                conversation_language=self._conversation_language,
                voice_confirm=(allow_voice_confirm and self._voice_confirm_enabled),
            )
            t.agg = agg
            # Post-call cost hook: aggregated usage → meter.
            # The meter cancels on overrun via CancelToken (see ADR-0006);
            # the pre-call gate above catches that on the next turn.
            if self._cost_meter is not None and agg.usage:
                usd = _estimate_usd_from_usage(self._cost_meter, model, agg.usage)
                self._cost_meter.add(CostRecord(
                    trace_id=trace_uuid, provider=prov_name, model=model,
                    tokens_in=int(agg.usage.get("input_tokens", 0)),
                    tokens_out=int(agg.usage.get("output_tokens", 0)),
                    tokens_cache_hit=int(agg.usage.get("cache_hit_tokens", 0)),
                    usd=usd, timestamp_ns=time.time_ns(),
                ))
            # Empty-Response-Guard: wenn der Provider zwar erfolgreich
            # antwortet aber **leeren** Content liefert (Safety-Block,
            # truncated-Response, Schema-Mismatch), behandeln wir das wie
            # einen Soft-Fail und gehen zum naechsten Provider in der
            # Chain. Frueher: response_text = "" + break → die globale
            # `if not response_text`-Logik unten verschickte dann irrefuehrend
            # "Provider X, Y unerreichbar" statt einen anderen Provider zu
            # probieren. Empty != fail-permanently, aber empty != success.
            #
            # 2026-04-29 Fix: Tool-Calls + suppress_response sind LEGITIME
            # leere Texte. Beispiel: spawn_worker ist fire-and-forget
            # mit suppress_response=True; der Tool-Use-Loop setzt dann
            # final_agg.text="" und finish_reason="suppress_response". Vorher
            # hat das den Empty-Response-Guard getriggert, der dann zum
            # naechsten Provider gefallen ist — der hat denselben Spawn
            # nochmal probiert. Die Folge: 3 Provider gecallt, 2 Spawns
            # abgelehnt, drittes fiel auf multi_spawn zurueck und
            # scheiterte ebenfalls.
            response_empty = not (agg.text or "").strip()
            # A REQUESTED tool call only excuses empty text when a tool
            # could actually have run. On a turn that offered NO tools at
            # all — a Screen Context turn strips every one of them — a
            # model-emitted call executed nothing by construction, so
            # treating it as a legitimate silence is always wrong.
            #
            # Live 2026-08-02 09:58: "kannst du bitte schnell einen
            # Screenshot machen?" captured the screen correctly, the one
            # vision-capable provider in the chain answered with 1170
            # tokens of reasoning, zero text and finish_reason=tool_calls,
            # this guard read it as legitimate, no other provider was
            # tried, and the user heard "that didn't work just now" while a
            # fresh screenshot sat unused. Gating on ``_turn_tools`` keeps
            # the tools-present behaviour byte-identical, so no executed
            # side effect can ever be re-run by a fallback.
            tool_calls_executed = bool(agg.tool_calls) and bool(_turn_tools)
            suppressed = (agg.finish_reason == "suppress_response")
            if response_empty and not tool_calls_executed and not suppressed:
                log.warning(
                    "Brain %s(%s) lieferte leeren Content — "
                    "vermutlich Safety-Block oder Empty-Response. "
                    "Versuche naechsten Provider in der Chain.",
                    prov_name, model,
                )
                t.provider_errors.append((
                    prov_name, model, "empty_response",
                    "Provider gab leere Antwort zurueck (Safety/Schema?)",
                ))
                return False

            # INTELLIGENT ROUTER fall-through: this attempt is the tool-capable
            # router LEAD that was prepended for a tool-incapable talker. It got
            # first crack at tool selection; if it picked NO tool (pure
            # conversation) and a chosen talker follows in the chain, discard
            # its answer and fall through so the user keeps their selected
            # brain's voice. A tool it DID select (tool_calls non-empty) breaks
            # normally below and IS the turn's result. Placed BEFORE the events
            # publish below, so the discarded router turn is not recorded as the
            # turn; its cost was metered above (it genuinely ran). Reversible
            # via [brain.routing].intelligent_router (then _router_lead_key is
            # never set, so this never fires).
            if (
                self._router_lead_key == (prov_name, model)
                and not tool_calls_executed
                and idx < len(chain) - 1
            ):
                log.info(
                    "Intelligent router: %s picked no tool — falling through to "
                    "%s for the conversational answer.",
                    prov_name, chain[idx + 1][0],
                )
                return False

            t.response_text = agg.text
            # Honest mid-answer error notice (AD-OE6): the model round
            # AFTER tool execution died mid-stream (the provider sent
            # finish_reason="error") and produced no text. The empty-
            # response guard above is correctly skipped when tool calls
            # exist, so without this branch the turn counts as a success
            # with empty text and the user hears NOTHING (forensic
            # 2026-07-05, session 3e27dd8e, 223k-token round). Do NOT
            # fall through to the next provider — the executed tools
            # would re-run their side effects; speak honestly instead.
            if (
                response_empty
                and tool_calls_executed
                and str(agg.finish_reason or "") == "error"
            ):
                t.response_text = i18n_catalog.pick(
                    _MID_ANSWER_ERROR_PHRASES, self._resolve_turn_lang()
                )
                log.warning(
                    "Brain %s(%s): stream ended finish_reason=error AFTER "
                    "%d tool call(s) — speaking the honest mid-answer "
                    "error notice instead of an empty (silent) turn.",
                    prov_name, model, len(agg.tool_calls),
                )
            await self._chain_record_win(
                t, agg, idx, prov_name, model, suppressed=suppressed
            )
            return True
        except Exception as exc:  # noqa: BLE001
            self._chain_record_failure(t, exc, idx, prov_name, model)
            return False

    async def _chain_record_win(
        self,
        t: _TurnState,
        agg: Any,
        idx: int,
        prov_name: str,
        model: str | None,
        *,
        suppressed: bool,
    ) -> None:
        """Bookkeeping for the attempt that answered: turn flags, health, bus events."""
        decision = t.decision
        turn_override = t.turn_override
        screen_turn_t0 = t.screen_turn_t0
        # Record whether THIS (winning) turn was a fire-and-forget
        # ``suppress_response`` spawn, so the voice pipeline can stay
        # silent for it but speak a clarifying question for a different
        # empty turn (function_call/CU without speech). See
        # ``SpeechPipeline._handle_silent_brain_turn``.
        self._last_turn_suppressed = suppressed
        # AD-OE6 companion signal #2: did THIS winning turn SUCCESSFULLY
        # execute a desktop-action tool (computer_use / open_app / …)?
        # If so and it produced no narration, the voice pipeline speaks
        # a success confirmation instead of a clarifying question
        # (live bug 2026-06-09). Read ``executed_tool_names`` — the tools
        # that REALLY ran — not ``tool_calls`` (which also holds calls a
        # guard blocked, e.g. computer_use refused on a how-to question);
        # speaking "Erledigt." for a blocked action would be a lie.
        executed = getattr(agg, "executed_tool_names", None) or set()
        self._last_turn_executed_action_tool = bool(
            set(executed) & _DESKTOP_ACTION_TOOL_NAMES
        )
        # Remember the tools that REALLY ran so the post-recovery
        # evidence-gate enforcement (below) can tell whether a mandated
        # tool was actually called this turn.
        t.turn_executed = set(executed)
        t.used_provider, t.used_model = prov_name, model
        if turn_override is None:
            _health_ledger.record_success(
                prov_name, _health_ledger.MODALITY_BRAIN, model=model
            )

        # Bug C Fix (2026-04-29) — BrainTurnStarted/Completed publishen
        # NUR wenn der Brain-Call erfolgreich war (Stream lieferte
        # Tokens oder Tool-Calls). Vorher: Event wurde publisht bevor
        # _ensure_client crashte → Halluzinations-Tag in voice_turns
        # ("openai/gpt-4o" ohne Key). Jetzt: wir wissen dass dieser
        # Call wirklich Daten lieferte (`continue`-Pfade kommen hier
        # nicht an), also schreiben wir nur den ECHTEN Provider in
        # die Voice-Session-DB.
        tokens_in_total = int(agg.usage.get("input_tokens", 0)) if agg.usage else 0
        tokens_out_total = int(agg.usage.get("output_tokens", 0)) if agg.usage else 0
        # Every plugin reports cache hits under the protocol key and
        # keeps ``input_tokens`` to the uncached share.
        tokens_cached_total = int(agg.usage.get("cache_hit_tokens", 0)) if agg.usage else 0
        cost_usd_total = await _turn_cost_usd(
            prov_name, model, tokens_in_total, tokens_out_total, tokens_cached_total
        )
        await self._bus.publish(BrainTurnStarted(
            provider=prov_name,
            model=model,
            intent_level=decision.level,
        ))
        await self._bus.publish(BrainTurnCompleted(
            provider=prov_name,
            model=model,
            tokens_in=tokens_in_total,
            tokens_out=tokens_out_total,
            tokens_cached=tokens_cached_total,
            cost_usd=cost_usd_total,
            text_len=len(t.response_text or ""),
            finish_reason=str(getattr(agg, "finish_reason", "ok") or "ok"),
        ))
        if turn_override is not None:
            turn_override.receipt.record(
                provider=prov_name,
                model=model,
                tokens_in=tokens_in_total,
                tokens_out=tokens_out_total,
                cost_usd=cost_usd_total,
                finish_reason=str(getattr(agg, "finish_reason", "ok") or "ok"),
            )

        if idx > 0:
            log.info(
                "Fallback-Hit: %s(%s) — %d provider übersprungen",
                prov_name, model, idx,
            )
        if screen_turn_t0 is not None:
            log.info(
                "screen-turn answered by %s(%s) in %d ms (skipped=%d)",
                prov_name,
                model,
                int((time.perf_counter() - screen_turn_t0) * 1000),
                idx,
            )
            # Under an override the pick answering after its router
            # lead is the plan, not a fallback: the sidebar and its
            # "Brain -> X" toast follow this event, and the live brain
            # did not move (review 2026-08-25).
            if turn_override is None:
                await self._bus.publish(BrainProviderSwitched(
                    from_provider=self._active_name,
                    to_provider=prov_name,
                ))

    def _chain_record_failure(
        self,
        t: _TurnState,
        exc: Exception,
        idx: int,
        prov_name: str,
        model: str | None,
    ) -> None:
        """A provider attempt raised: classify, cool down or dead-list, record the error."""
        turn_override = t.turn_override
        chain = t.chain
        t.last_exc = exc
        msg = str(exc)
        # Classify FIRST so a terminal-billing 429 ("credits depleted",
        # "insufficient_quota") is treated as a DEAD provider, not a
        # transient rate-limit that keeps the empty provider leading the
        # chain every turn (live forensic 2026-06-28: a depleted Gemini
        # router bricked the whole turn even though OpenRouter was funded
        # — AP-22). Only a genuinely transient 429 takes the cooldown path.
        kind = _m._classify_provider_error(msg, default="call_fail")
        # A window too small for one request says nothing about whether
        # the provider works; recording it would turn its status dot
        # red for a setting, not a fault.
        if turn_override is None and kind != "local_context":
            _health_ledger.record_failure(
                prov_name, _health_ledger.MODALITY_BRAIN, exc, model=model
            )
        if kind == "rate_limit":
            self._rate_tracker.mark_rate_limited(prov_name, model)
            log.warning("Rate-Limited %s(%s) — 30s Cooldown aktiviert", prov_name, model)
            t.provider_errors.append(
                (prov_name, model, "rate_limit", "HTTP 429"))
        else:
            log.warning("Brain %s(%s) fehlgeschlagen: %s", prov_name, model, exc)
            if (
                turn_override is None
                and kind in _m._DEAD_LIST_KINDS
                and prov_name not in self._dead_providers
            ):
                # account_blocked (e.g. a bare 402) is model-scoped when
                # the SAME provider still has an untried model later in
                # this turn's chain (a capped paid model with a funded
                # free model behind it, tests/unit/brain/
                # test_depleted_credits_classification.py covers only the
                # classifier, not this chain policy). missing_key/bad_key
                # are credential problems and stay provider-wide — a dead
                # key blocks every model, not just this one.
                remaining_model = any(
                    other_name == prov_name
                    and other_model != model
                    and (other_name, other_model) not in self._dead_provider_models
                    for other_name, other_model in chain[idx + 1:]
                )
                if kind == "account_blocked" and remaining_model:
                    self._dead_provider_models.add((prov_name, model))
                    log.warning(
                        "Model %s(%s) billing-blocked — anderes Modell "
                        "desselben Anbieters bleibt in dieser Kette aktiv.",
                        prov_name, model)
                else:
                    self._dead_providers.add(prov_name)
                    log.warning(
                        "Provider %s fuer diese Session deaktiviert (%s) — die Kette "
                        "weicht auf einen anderen verfuegbaren Anbieter aus. "
                        "Setup: Sidebar -> API-Keys.", prov_name, kind)
            # The local-context sentence ends with the setting to
            # change; cutting it at 200 chars would drop exactly that.
            detail = msg if kind == "local_context" else msg[:200]
            t.provider_errors.append((prov_name, model, kind, detail))
        if _override_fault_stops_chain(turn_override, exc):
            t.stop_chain = True
        # NOTE BUG-019 (2026-05-11): this generic ``continue`` does
        # not touch the failing provider's *internal* state. For
        # most providers that's correct (an HTTP error is purely
        # transient). For Gemini specifically, however, a 403
        # "CachedContent not found" means the locally-cached
        # ``self._cached_content_name`` is stale — and because we
        # don't clear it here, every subsequent voice turn re-uses
        # the same dead cache id and re-fails, sending the whole
        # fallback chain into the 40-second pipeline timeout and
        # leaving the user with silent THINKING → LISTENING. The
        # root-cause annotation lives at the actual failure site
        # in ``dodaios/plugins/brain/gemini.py`` (search for
        # "BUG-019 ROOT CAUSE"). The right place to fix this is
        # *inside* the provider (catch the cache-not-found error,
        # call its own ``invalidate_cache()``, retry without the
        # cached_content field) — not by leaking Gemini-specific
        # error matching into this cross-provider chain.
