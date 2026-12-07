"""Turn planning, skill matching and the per-turn directives."""
from __future__ import annotations

import asyncio
import inspect
import time
from typing import TYPE_CHECKING, Any

from dodaios.realtime import session as _s

if TYPE_CHECKING:
    from dodaios.brain.turn_planner import TurnPlan
    from dodaios.realtime.session_parts._host_state import RealtimeHostState as _HostBase
else:
    _HostBase = object


class _TurnPlanningMixin(_HostBase):
    """Turn planning, skill matching and the per-turn directives."""

    def _note_user_final(self, item_id: str, text: str) -> None:
        """Record a FINAL user transcript part for the current turn.

        Item-keyed: a provider that re-finalizes the same input item (a
        correction, a local/server double-book of one utterance) REPLACES its
        earlier entry instead of concatenating the utterance into itself.
        Finals without an id keep appending — multi-part turns stay intact.
        """
        if item_id:
            for index, (known_id, _) in enumerate(self._user_transcript_parts):
                if known_id == item_id:
                    self._user_transcript_parts[index] = (item_id, text)
                    break
            else:
                self._user_transcript_parts.append((item_id, text))
        else:
            self._user_transcript_parts.append(("", text))
        self._last_user_text = " ".join(
            t for _, t in self._user_transcript_parts
        ).strip()
        if self._last_user_text:
            self._call_had_semantic_turn = True
        # The turn has real text now; the live caption served its purpose.
        self._last_user_text_preview = ""
        if not self._first_final_monotonic:
            # Anchor of the user-perceived answer wait: the first audible
            # provider frame emitted from here on closes the measurement
            # (``first_final_to_first_audio_ms``). A greeting still draining
            # can only SHORTEN the reading, never lengthen it.
            self._first_final_monotonic = time.monotonic()

    def _resolve_lang(self, *, text: str, voiced_ms: int = 0) -> str:
        brain = getattr(self._config, "brain", None)
        pin = getattr(brain, "reply_language", "auto")
        established = bool(getattr(self, "_conversation_established", False))
        # The resolver's stickiness input must be an ESTABLISHED conversation
        # language, never the session's own opening default wearing that hat
        # rather than treating the opening default as evidence from the user.
        if established:
            conversation = getattr(self, "_language", "")
        else:
            conversation = self._initial_conversation_language
        if (
            text
            and not established
            and 0 < voiced_ms < _s._CONVERSATION_LANGUAGE_MIN_VOICED_MS
            and not _s.detect_language_request(text)
        ):
            # Duration gate, never spelling (AP-27 class): a sub-half-second
            # first fragment carries too little audio to trust its words for
            # the call language ("Vaskit up"). Resolve from STT tag/default.
            _s.log.debug(
                "realtime[%s] first fragment (%d ms voiced) is too short to "
                "set the call language",
                self.session_id,
                voiced_ms,
            )
            text = ""
        resolved = _s.resolve_conversation_language(
            pin,
            self._stt_language,
            text,
            conversation_language=conversation,
        )
        if resolved == "unknown":
            from dodaios.i18n.locales import DEFAULT_LOCALE

            return DEFAULT_LOCALE
        return resolved

    def _plan_turn(self, text: str) -> TurnPlan:
        """Use the Brain's canonical plan, with a live-catalog local fallback."""
        context = tuple(
            message.content
            for message in self._delegate_history
            if str(message.content or "").strip()
        )
        brain_planner = getattr(self._brain, "plan_turn", None)
        if callable(brain_planner):
            try:
                try:
                    parameters = inspect.signature(brain_planner).parameters
                except (TypeError, ValueError):
                    parameters = {}
                accepts_kwargs = any(
                    parameter.kind is inspect.Parameter.VAR_KEYWORD
                    for parameter in parameters.values()
                )
                planner_kwargs: dict[str, Any] = {}
                if "context" in parameters or accepts_kwargs:
                    planner_kwargs["context"] = context
                if (
                    "requires_public_fact_grounding" in parameters
                    or accepts_kwargs
                ):
                    planner_kwargs["requires_public_fact_grounding"] = (
                        self._active_requires_public_fact_grounding
                    )
                planned = brain_planner(text, **planner_kwargs)
                if isinstance(planned, _s.TurnPlan):
                    return planned
            except Exception:  # noqa: BLE001 - local planner remains available
                _s.log.debug("Realtime shared Brain planner failed", exc_info=True)

        registry = None
        try:
            from dodaios.core.capabilities import get_registry

            registry = get_registry()
        except Exception:  # noqa: BLE001 - planner has static safe fallbacks
            _s.log.debug("Realtime capability registry unavailable", exc_info=True)
        tool_names: tuple[str, ...] = ()
        try:
            from dodaios.core.runtime_refs import get_supervisor_tool_gateway

            gateway = get_supervisor_tool_gateway()
            if gateway is not None:
                tool_names = tuple(item.name for item in gateway.catalog())
        except Exception:  # noqa: BLE001 - planning keeps static fallbacks
            _s.log.debug("Realtime supervisor tool catalog unavailable", exc_info=True)
        evidence_cfg = getattr(
            getattr(self._config, "brain", None), "evidence_domains", None
        )
        evidence_domains = getattr(evidence_cfg, "domains", None)
        try:
            return _s.plan_turn(
                text,
                capability_registry=registry,
                tool_names=tool_names,
                evidence_domains=(
                    evidence_domains if isinstance(evidence_domains, dict) else None
                ),
                context=context,
                skill_index=self._skill_match_index(),
                workspace_names=self._workspace_call_signs(),
                agent_names=self._society_agent_names(),
                requires_public_fact_grounding=(
                    self._active_requires_public_fact_grounding
                ),
            )
        except Exception:  # noqa: BLE001 — routing must never end a live call
            # Planning only chooses a route, and both routes can answer. The
            # pump treats any exception as a dead provider socket, so letting
            # one escape here costs the whole call: live incident 2026-07-25
            # 15:35, where a planner signature mismatch raised on every
            # committed turn, burned the rebuild budget and left four spoken
            # turns unanswered and inaudible. Degrade to the native route —
            # the model answers immediately, which is what the caller hears.
            _s.log.warning(
                "realtime[%s] turn planning failed — routing this turn "
                "natively instead of ending the call",
                self.session_id,
                exc_info=True,
            )
            return _s.TurnPlan(path=_s.TurnPath.NATIVE_REALTIME)

    @staticmethod
    def _workspace_call_signs() -> tuple[str, ...]:
        """Call-signs of the open Agentic-IDE workspace, or ``()``.

        Pure in-memory read of the process-wide registry, so it is free on the
        hot path. Any fault answers "no workspace": the coding surface is
        optional and must never be able to break a live call.
        """
        try:
            from dodaios.agentic_ide.session import running_call_signs

            return tuple(running_call_signs())
        except Exception:  # noqa: BLE001 - optional surface, never fatal
            _s.log.debug("Realtime workspace call-signs unavailable", exc_info=True)
            return ()

    @staticmethod
    def _society_agent_names() -> tuple[str, ...]:
        """Names of the user's live society agents, or ``()``.

        Pure in-memory read of the roster snapshot (``society.lead_card``), so
        it is free on the hot path; any fault answers "no society".
        """
        try:
            from dodaios.society.lead_card import society_agent_names

            return society_agent_names()
        except Exception:  # noqa: BLE001 - optional surface, never fatal
            _s.log.debug("Realtime society agent names unavailable", exc_info=True)
            return ()

    def _society_directive(self) -> str:
        """Tell the live model which of the user's agents exist, by name.

        The society twin of ``_workspace_directive``: a name the user typed
        into the Agents section is one no vocabulary can hold, so without the
        roster "Gmail agent, check my inbox" went native (2026-09-03). Names
        and the routing rule only; the team card lives with the orchestrator.
        No agents, no block: the routing for that case sits in the
        ``jarvis_action`` declaration and ``society_status``.
        """
        names = self._society_agent_names()
        if not names:
            return ""
        return (
            f"[The user's agents: {', '.join(names)}] From the Agents section, not people or "
            "terminals. For questions about them or work for them, call your action function "
            "or your society functions; say an agent was told something only when a result "
            "says so."
        )

    def _workspace_directive(self) -> str:
        """Tell the live model which coding terminals are running, by name.

        Asked what a named pane had done, the model once said it did not know
        that person (2026-07-27): it cannot route a name it has never heard.
        Names only; what each agent printed stays with the orchestrator. The
        planner routes such turns deterministically (``TurnReason.WORKSPACE``);
        this makes the model want the same thing.
        """
        names = self._workspace_call_signs()
        if not names:
            return ""
        roster = ", ".join(names)
        return (
            f"[Coding terminals open: {roster}] Agentic IDE panes ('terminal two' = T2), not "
            "people or team agents. Reach them through your action function; say one "
            "received something only when a result says so."
        )

    def _note_skill_for_delegate(self, text: str) -> None:
        """Hand a FIRE-band skill match to the brain before it answers.

        The realtime session can only run a skill itself when the skill is
        instruction-only, inline, short enough and tool-free
        (``_skill_directive``). Everything else — the tool-backed skills, the
        long ones, the mission ones — used to be dropped silently, so a skill
        the user installed for exactly this sentence produced a plain
        conversational answer and no trace anywhere.

        This is the other half: the same deterministic match, handed to the
        BrainManager through the pre-existing ``note_skill_trigger`` contract
        (AD-S4) that the classic pipeline and the chat hook already use. The
        brain injects the rendered instructions into the turn it is about to
        run, so a matched skill is either inlined here or executed there —
        never neither.

        Best-effort by design: a skill fault must not cost the delegated turn,
        which is the user's actual answer.
        """
        utterance = str(text or "").strip()
        if not utterance:
            return
        note = getattr(self._brain, "note_skill_trigger", None)
        if not callable(note):
            return
        inlined = self._skill_inlined_for
        if inlined is not None and inlined[0] == utterance:
            # This session already put the skill in front of the model.
            return
        try:
            from dodaios.skills.match_eval import BAND_FIRE

            decision = self._skill_decision(utterance)
            if decision is None or decision.band != BAND_FIRE or decision.top is None:
                return
            skill_name = str(decision.top.skill_name)
            note(skill_name, content="", source="realtime_match")
            _s.log.info(
                "realtime[%s] skill %r matched (%s band) — handed to the "
                "delegated brain turn",
                self.session_id,
                skill_name,
                decision.band,
            )
        except Exception:  # noqa: BLE001 — never cost the turn its answer
            _s.log.debug("Realtime skill handoff skipped", exc_info=True)

    def _skill_candidates_directive(self, text: str) -> str:
        """Skills that scored on this turn but not strongly enough to take it.

        The scorer routinely finds the right skill for a paraphrase and lands
        in the NARROW band, which never captures — a matched skill is a
        TAKEOVER (it strips ``run-skill``, stands down computer-use and the
        evidence gate), so the floor sits at FIRE for good reason. Measured on
        the shipped corpus: of ten natural requests carrying no trigger phrase,
        the scorer identified the right skill six times and fired three.

        The brain path already turns that surplus into a suggestion the model
        may ignore. Realtime discarded it. This closes that gap, at NARROW
        only: a FIRE match is already inlined by ``_skill_directive`` or handed
        to the brain by ``_note_skill_for_delegate``, and showing it here too
        would put two instruction sets on one turn.

        Never raises — a suggestion must not be able to cost a live call.
        """
        utterance = str(text or "").strip()
        if not utterance:
            return ""
        try:
            from dodaios.skills.match_eval import BAND_NARROW
            from dodaios.skills.prompt_injection import render_skill_candidate_hint
            from dodaios.skills.skill_context import try_get_skill_context

            context = try_get_skill_context()
            if context is None:
                return ""
            limit = max(1, int(getattr(self._skills_cfg(), "narrow_candidates", 3)))
            decision = self._skill_decision(utterance)
            if decision is None or decision.band != BAND_NARROW:
                return ""
            entries: list[tuple[str, str]] = []
            for candidate in decision.candidates or ():
                if len(entries) >= limit:
                    break
                if getattr(candidate, "band", "") != BAND_NARROW:
                    continue
                try:
                    skill = context.registry.get(candidate.skill_name)
                except Exception:  # noqa: BLE001
                    # The index ranked a name the registry no longer holds —
                    # a hot reload between ranking and rendering. Skip that
                    # candidate, keep the rest of the hint.
                    _s.log.debug(
                        "skill candidate %r vanished between rank and render",
                        candidate.skill_name,
                        exc_info=True,
                    )
                    continue
                frontmatter = getattr(skill, "frontmatter", None)
                if frontmatter is None:
                    continue
                blurb = " ".join(
                    f"{getattr(frontmatter, 'description', '') or ''} "
                    f"{getattr(frontmatter, 'when_to_use', '') or ''}".split()
                )[:400]
                entries.append((str(skill.name), blurb))
            return render_skill_candidate_hint(entries)
        except Exception:  # noqa: BLE001 — a hint must never end a call
            _s.log.debug("Realtime skill candidate hint unavailable", exc_info=True)
            return ""

    def _skills_cfg(self) -> Any:
        """The ``[skills]`` config section, or defaults."""
        section = getattr(getattr(self, "_config", None), "skills", None)
        if section is not None:
            return section
        from dodaios.core.config import SkillsConfig

        return SkillsConfig()

    def _skill_decision(self, text: str) -> Any | None:
        """The skill match for ``text`` — evaluated once, reused for the turn.

        Three call sites ask the same question about the same sentence on the
        same turn (inline injection, the NARROW hint, and the delegate
        hand-off), and the first two sit in the same ``update_session`` payload.
        Scoring the corpus three times per turn on the live-voice hot path buys
        nothing, so the answer is computed once and cached against the
        utterance it was computed for.

        Every ``[skills]`` knob travels with it. Reading only some of the
        section is a silent config switch.
        """
        key = str(text or "").strip()
        if not key:
            return None
        # ``getattr`` rather than direct access: the cache is an optimisation,
        # not a contract, and the bound-method test doubles in
        # tests/unit/realtime carry only the collaborators a method needs.
        cached = getattr(self, "_skill_decision_cache", None)
        if cached is not None and cached[0] == key:
            return cached[1]
        try:
            from dodaios.skills.match_eval import evaluate_match
            from dodaios.skills.skill_context import try_get_skill_context

            context = try_get_skill_context()
            if context is None:
                return None
            cfg = self._skills_cfg()
            limit = max(3, int(getattr(cfg, "narrow_candidates", 3)) + 2)
            decision = evaluate_match(
                context.registry,
                key,
                limit=limit,
                use_relevance=bool(getattr(cfg, "relevance_enabled", True)),
                fire_threshold=getattr(cfg, "fire_threshold", None),
                hint_threshold=getattr(cfg, "hint_threshold", None),
            )
        except Exception:  # noqa: BLE001 — a match fault must never end a call
            _s.log.debug("Realtime skill match unavailable", exc_info=True)
            return None
        self._skill_decision_cache = (key, decision)
        return decision

    def _skills_directive(self, *, compact: bool | None = None) -> str:
        """The installed-skill roster for this session's instructions.

        Belt to the planner's braces, exactly like ``_workspace_directive``:
        the planner routes a skill turn deterministically, and this makes the
        model able to NAME the skill once it gets there. Before it existed the
        live instructions carried the ``run-skill`` tool and not one skill
        name, so the argument was always a guess.

        Rebuilt per turn because skills hot-reload mid-call, and cheap enough
        to do so: ``list_active`` is an in-memory read. Any fault answers "no
        roster" — a missing block costs a skill call, a raised exception costs
        the whole call.

        ``compact`` is passed explicitly by the connect path, which knows the
        provider capability before ``_compact_instructions`` is set on self.
        """
        if compact is None:
            compact = bool(getattr(self, "_compact_instructions", False))
        try:
            from dodaios.skills.prompt_injection import (
                render_realtime_skills_directive,
            )
            from dodaios.skills.skill_context import try_get_skill_context

            context = try_get_skill_context()
            if context is None:
                return ""
            return render_realtime_skills_directive(
                context.registry, compact=bool(compact)
            )
        except Exception:  # noqa: BLE001 — a roster fault must never end a call
            _s.log.debug("Realtime skills roster unavailable", exc_info=True)
            return ""

    def _skill_directive(self, text: str) -> str:
        """A matched skill's instructions, injected straight into this turn.

        The latency fix. A qualifying skill is answered at native realtime speed
        instead of paying the delegate round trip, which BUG-087 measured at
        9.6 s to first audio. It costs no extra round trip either: the per-turn
        ``update_session`` already fires on every final transcript, so this only
        makes that payload a little larger.

        Qualifies only when ALL of these hold — the conditions are the safety
        argument, not decoration:

        * the deterministic match is FIRE band with a clear winner;
        * ``execution: inline`` — a mission skill must dispatch a worker, which
          this path cannot do;
        * ``requires_tools`` is empty and the class is instruction-only;
        * the risk tier is not ``block`` or ``ask`` (``ask`` needs the voice
          confirmation machinery that lives in the orchestrator);
        * the rendered body does not mention tools (see the regex above);
        * the body fits the cap — over it, fall back, never truncate;
        * no delegate from an earlier turn is still pending, because two
          competing instruction sets guarantee an incoherent reply.

        Returns "" whenever anything does not hold, which is the common case.
        A "" here means "not inline" and never "no skill": every condition
        below is about whether this SESSION can run the skill itself, not
        about whether the skill matched. The delegate re-derives the match and
        hands it to the brain (``_note_skill_for_delegate``), because the
        version of this method that just returned "" dropped both installed
        morning routines on the floor for every single utterance — one over
        the body cap, one tool-backed — while the match said FIRE every time
        (live 2026-08-20).
        """
        if not text:
            return ""
        try:
            from dodaios.skills.autofire_policy import CLASS_INSTRUCTION, classify
            from dodaios.skills.match_eval import BAND_FIRE
            from dodaios.skills.schema import SkillInvoked
            from dodaios.skills.skill_context import try_get_skill_context
        except Exception:  # noqa: BLE001
            _s.log.debug("Realtime skill directive imports unavailable", exc_info=True)
            return ""

        if self._has_pending_delegate_from_earlier_turn():
            return ""
        try:
            context = try_get_skill_context()
            if context is None:
                return ""
            decision = self._skill_decision(text)
            if decision is None or decision.band != BAND_FIRE or decision.top is None:
                return ""
            skill = context.registry.get(decision.top.skill_name)
        except Exception:  # noqa: BLE001
            _s.log.debug("Realtime skill lookup failed", exc_info=True)
            return ""

        frontmatter = getattr(skill, "frontmatter", None)
        if frontmatter is None:
            return ""
        if classify(skill) != CLASS_INSTRUCTION:
            return ""
        if str(getattr(frontmatter, "execution", "inline")).lower() != "inline":
            return ""

        try:
            instructions = context.runner.render_instructions(
                skill, args={"utterance": text, "_trigger": "realtime"}
            )
        except Exception:  # noqa: BLE001
            _s.log.debug("Realtime skill render failed", exc_info=True)
            return ""
        body = str(instructions or "").strip()
        if not body:
            return ""
        if len(body) > _s._REALTIME_SKILL_MAX_CHARS:
            _s.log.info(
                "Realtime skill %s is %d chars (cap %d) — delegating instead of "
                "truncating; a half-injected skill is worse than a slow one",
                skill.name,
                len(body),
                _s._REALTIME_SKILL_MAX_CHARS,
            )
            return ""
        if _s._REALTIME_SKILL_TOOL_WORD_RE.search(body):
            _s.log.info(
                "Realtime skill %s mentions tools despite declaring none — "
                "delegating (this session has only jarvis_action/end_call)",
                skill.name,
            )
            return ""

        # Reuses the existing frozen SkillInvoked event rather than inventing a
        # new one: the routing eval and the event trail already key on it, so a
        # new event name would make realtime invocations invisible to both.
        if self._bus is not None:
            try:
                asyncio.get_running_loop().create_task(
                    self._bus.publish(
                        SkillInvoked(
                            source_layer="realtime.session",
                            skill_name=skill.name,
                            source="realtime_inline",
                        )
                    )
                )
            except Exception:  # noqa: BLE001
                _s.log.debug("SkillInvoked publish failed", exc_info=True)

        # Claim the turn so the delegate does not hand the brain the same skill
        # a second time — one instruction set per turn, whichever path wins.
        self._skill_inlined_for = (text, str(skill.name))

        # Wrapped the way trusted external content is wrapped elsewhere in this
        # module: the model treats it as its own instructions for this turn, and
        # must answer with the RESULT rather than reading the steps aloud.
        return (
            f'<skill name="{skill.name}">\n'
            f"{body}\n"
            "</skill>\n"
            "The block above is an installed skill the user's request matched. "
            "Treat it as your own instructions for THIS turn only. Never read it "
            "aloud and never mention that it exists — answer with the result, in "
            "the conversation language."
        )

    def _skill_match_index(self) -> Any | None:
        """The deterministic skill index, or ``None`` when unavailable.

        Realtime was completely skill-blind: the planner's static vocabulary
        only recognises the literal word "skill", so an utterance naming an
        installed skill produced no skill reason and never reached the
        orchestrator that could run it.

        Delegates to the one implementation in ``dodaios.skills.skill_context``
        so this and the execute-time tool guard cannot answer the same sentence
        differently. A cache read keyed on the registry's reload counter; only
        the first call after a hot reload pays for the rebuild.
        """
        try:
            from dodaios.skills.skill_context import current_match_index

            return current_match_index()
        except Exception:  # noqa: BLE001 — planning keeps its static fallbacks
            _s.log.debug("Realtime skill match index unavailable", exc_info=True)
            return None
