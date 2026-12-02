"""Per-call loop state and the guard checks of one tool call in ``ToolUseLoop.run``.

``run`` is split into phase methods that share one ``_RunState``. The guards
that decide whether a call may execute live here; they read every name that
tests patch (``llm_spawn_allowed``, ``log`` ...) through the ``tool_use_loop``
module (``_m``) at the moment they use it.
"""
from __future__ import annotations

import asyncio
import enum
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from uuid import UUID

from dodaios.brain.loop_control import ToolRecord
from dodaios.brain.streaming import StreamingAggregate
from dodaios.core.protocols import BrainMessage, Tool


class _Step(enum.Enum):
    """What the loop does after a phase method returns."""

    PROCEED = "proceed"
    CONTINUE = "continue"
    BREAK = "break"
    RETURN = "return"


@dataclass
class _RunState:
    """Everything the phases of one ``ToolUseLoop.run`` call share.

    Created inside ``run``, one per call, never stored on the loop: calls on
    one loop can run at the same time.
    """

    # Set once at the start of the call and never rebound.
    tid: UUID
    user_utterance: str
    intent_level: str | None
    evidence_required_tool: str
    text_consumer: Callable[[str], None] | None
    ack_emitter: Callable[[str, dict[str, Any]], Awaitable[None]] | None
    reply_language: str
    conversation_language: str
    voice_confirm: bool
    progress: Callable[[], None]
    delta_progress: Callable[[object], None]
    loop_started: float
    # Loop state, written by the phases exactly where ``run`` used to write it.
    messages: list[BrainMessage]
    tools_payload: list[dict[str, Any]]
    final_agg: StreamingAggregate
    used_call_ids: set[str]
    ack_attempted: bool = False
    deadline_forced: bool = False
    # Provider ids seen during this run, separate from the ids in replayed history.
    seen_call_ids: set[str] = field(default_factory=set)
    tool_log: list[ToolRecord] = field(default_factory=list)
    verify_rounds: int = 0
    round_no: int = 0
    # Per round: reset at the top of ``_execute_round``.
    suppress_output: str | None = None
    meta_debug_ack: str | None = None
    unknown_tool_requested: bool = False
    round_calls: list[dict[str, Any]] = field(default_factory=list)
    prefetched: dict[int, tuple[str, asyncio.Task[Any]]] = field(default_factory=dict)
    round_lang: str = ""
    why: str = ""


if TYPE_CHECKING:

    class _GuardHost:
        """What the guard methods read from the loop; typing only."""

        _tools: dict[str, Tool]
        _hidden: set[str]

        async def _publish_guard_denied(
            self, tool_name: str, reason: str, tid: UUID,
        ) -> None: ...

    _HostBase = _GuardHost
else:
    _HostBase = object


class _GuardsMixin(_HostBase):
    """The checks that run before a tool call may execute."""

    async def _guard_request_shape(
        self, st: _RunState, tool: Any, tool_name: str
    ) -> dict[str, Any] | None:
        """Guards on what the turn is: a how-to question, a self-introduction,
        a tool that is not in this turn's set. ``None`` lets the call go on."""
        if (
            tool is not None
            and _m._is_instructional_question(st.user_utterance)
            and _m._is_side_effect_tool(tool)
        ):
            _m.log.info(
                "tool_use_loop: side-effect tool '%s' blocked for a how-to question",
                tool_name,
            )
            await self._publish_guard_denied(
                tool_name,
                "guard: how-to question — side-effect tool not executed",
                st.tid,
            )
            return {
                "success": False,
                "output": None,
                "error": (
                    "Tool not executed: the user is asking a how-to or "
                    "explanation question. Answer directly with the "
                    "appropriate short instructions. Do not run any "
                    "app, shell, harness, or computer-use action."
                ),
            }
        elif (
            tool is not None
            and _m._is_self_identification(st.user_utterance)
            and _m._is_side_effect_tool(tool)
        ):
            _m.log.info(
                "tool_use_loop: side-effect tool '%s' blocked for self-identification",
                tool_name,
            )
            await self._publish_guard_denied(
                tool_name,
                "guard: self-identification turn — side-effect tool not executed",
                st.tid,
            )
            return {
                "success": False,
                "output": None,
                "error": (
                    "Tool not executed: the user is introducing "
                    "themselves (name, salutation, or pronouns). Reply "
                    "with a short, friendly acknowledgement (1-2 "
                    "sentences max). The Curator extracts the facts "
                    "automatically in the background and persists them "
                    "to USER.md — you must NOT manually edit USER.md, "
                    "spawn a worker, or invoke a shell."
                ),
            }
        elif tool is None:
            # AD-OE6 anti-silence: the model named a tool that is not in
            # the router tool set (e.g. the prompt advertised a tool that
            # was missing from ROUTER_TOOLS). Feed the error back AND set
            # a spoken fallback so the turn never ends in silence — the
            # historical "action command -> empty -> user hears nothing"
            # failure (BUG-007/016/020/028 class). With the ROUTER_TOOLS
            # fix this should be rare, but never silent again.
            _m.log.warning(
                "tool_use_loop: tool '%s' not in the router tool set — "
                "anti-silence fallback instead of an empty response", tool_name,
            )
            await self._publish_guard_denied(
                tool_name,
                "unknown tool name — not in this turn's tool set "
                "(model-invented or gated off this turn)",
                st.tid,
            )
            # Name what IS available: a scheduled turn whose system
            # prompt advertises skills/CLIs it was not granted recovers
            # from "run-skill is not here" only if it learns what is
            # (BUG-212 — the briefing ended on the fallback phrase).
            available = (
                ", ".join(sorted(n for n in self._tools if n not in self._hidden))
                or "none"
            )
            tool_result_payload: dict[str, Any] = {
                "error": (
                    f"Tool '{tool_name}' is not available in this turn. "
                    f"Available tools: {available}. Continue with those "
                    "and answer from what they return."
                ),
            }
            st.unknown_tool_requested = True
            return tool_result_payload
        return None

    async def _guard_policy(
        self,
        st: _RunState,
        tool: Any,
        tool_name: str,
        tool_args: Any,
        stt_blocked: bool,
        stt_reason: str,
    ) -> dict[str, Any] | None:
        """Policy guards: meta/debug spawn, explicit-delegation, explicit-desktop,
        STT hallucination, research intent. ``None`` lets the call go on."""
        user_utterance = st.user_utterance
        if (
            _m.is_spawn_vehicle_call(tool_name, tool_args)
            and _m._is_meta_debug_intent(user_utterance)
            # A turn that names the vehicle out loud ("spawn an agent
            # that finds out why the fallback fired") is a delegation
            # request, not meta-conversation. The explicit-delegation
            # gate below stays the authority on whether it may run;
            # this guard only stops the model from delegating a
            # conversation the user wanted answered. ``names_spawn_
            # vehicle`` is the pure form of that test — calling
            # ``llm_spawn_allowed`` here would consume the offer window
            # a second time in the same turn.
            and not _m.names_spawn_vehicle(user_utterance)
        ):
            _m.log.info(
                "tool_use_loop: spawn_worker blocked for a meta/debug utterance"
            )
            await self._publish_guard_denied(
                tool_name,
                "guard: meta/debug utterance — spawn_worker not executed",
                st.tid,
            )
            # Asking the LLM to "answer directly and concretely" via a
            # tool_result error message turned out to be unreliable —
            # Gemini Flash regularly ignores the instruction, the
            # outer loop never produces a text chunk, and Brain-Stream
            # times out after 40s with nothing in `final_agg.text`.
            # The user then hears silence ("listens, thinks, listens
            # again, never speaks").
            #
            # The Meta-Debug verdict is already deterministic and
            # high-precision (intent classifier matched the utterance
            # against a curated keyword set). Short-circuit the loop
            # with a neutral acknowledgement so the user always hears
            # *something*, and let the LLM weigh in next turn instead
            # of stalling this one.
            #
            # Only ever a LAST resort: parked here and applied after
            # the round (see ``_close_round``), because it ends the turn — and it
            # used to do so even when another call in the same round
            # had already succeeded, throwing that work away.
            st.meta_debug_ack = _m._meta_debug_ack_phrase(
                user_utterance, st.reply_language, st.conversation_language
            )
            return {
                "success": False,
                "blocked": True,
                "output": None,
                "error": (
                    "spawn_worker was not executed: the user is talking "
                    "about Dodaios/provider/transcript behavior. Answer "
                    "directly and concretely; no delegation, no "
                    "confirmation phrase."
                ),
            }
        elif (
            _m.is_spawn_vehicle_call(tool_name, tool_args)
            and not _m.llm_spawn_allowed(user_utterance)
        ):
            # Explicit-delegation gate (maintainer mandate 2026-07-18):
            # an LLM-chosen spawn runs ONLY when the user's own turn
            # asks for an agent (or confirms an offer one turn later).
            # Deterministic enforcement — the SPAWN-CRITERIA prompt and
            # the tool description alone failed to stop conversational
            # auto-spawns repeatedly. See dodaios/brain/spawn_gate.py.
            _m.log.info(
                "tool_use_loop: %s blocked — no explicit delegation "
                "request in the user turn", tool_name,
            )
            await self._publish_guard_denied(
                tool_name,
                "guard: no explicit delegation request — spawn not executed",
                st.tid,
            )
            # ``blocked`` marks a POLICY decision, never a broken tool.
            # Two readers, both real: the MODEL sees it in the tool
            # result JSON below and can tell "not permitted" from
            # "broken" (a broken tool is worth retrying, a gated one
            # never is), and the realtime bridge sets the same flag so
            # its voice layer skips the block when it composes the
            # turn's spoken outcome. The error text itself is addressed
            # to the model and must never be read out (live forensic
            # 2026-08-20 13:41:24 — a block became the spoken result of
            # the turn and buried the real reason from an earlier call).
            return {
                "success": False,
                "blocked": True,
                "output": None,
                "error": _m.spawn_blocked_feedback(user_utterance),
            }
        elif (
            tool_name in _m.CU_VEHICLE_TOOL_NAMES
            and not _m.llm_computer_use_allowed(user_utterance)
        ):
            # Explicit-desktop gate (live incident 2026-07-21 11:36):
            # a pure knowledge question delegated by realtime was
            # answered by physically googling in the user's browser.
            # An LLM-chosen computer_use runs ONLY when the user's own
            # turn asks for an on-screen action (or the conversation is
            # still inside a recent desktop episode). Deterministic —
            # the tool description alone is advice, not enforcement
            # (spawn-gate lesson). See dodaios/brain/cu_gate.py.
            _m.log.info(
                "tool_use_loop: computer_use blocked — no explicit "
                "desktop request in the user turn"
            )
            await self._publish_guard_denied(
                tool_name,
                "guard: no explicit desktop request — "
                "computer_use not executed",
                st.tid,
            )
            return {
                "success": False,
                "blocked": True,
                "output": None,
                "error": _m.CU_BLOCKED_MODEL_FEEDBACK,
            }
        elif stt_blocked:
            # Arg sanity guard: the tool args look like a Whisper
            # hallucination (ad outro, copyright string, overly long app name).
            # Do NOT execute the tool; the LLM gets a structured error
            # and should ask the user again.
            _m.log.info(
                "tool_use_loop: STT-hallucination guard blocked %s — %s",
                tool_name, stt_reason,
            )
            await self._publish_guard_denied(
                tool_name,
                f"guard: STT-hallucination suspect args — {stt_reason}",
                st.tid,
            )
            return {
                "success": False,
                "blocked": True,
                "output": None,
                "error": (
                    f"Tool '{tool_name}' NOT executed: {stt_reason}. "
                    f"Likely an STT misheard word. Answer the user "
                    f"with a short follow-up question (max 1 sentence) "
                    f"instead of calling the tool again with the same value."
                ),
            }
        elif _m._should_block_action_as_research(
            tool, tool_name, user_utterance, st.intent_level,
            st.evidence_required_tool,
        ):
            # Intent sanity guard: the user used a research keyword but
            # the LLM still wants to fire an action tool (CLI or MCP)
            # against the connected system. This is almost always a wrong
            # choice (user wants info *about* Supabase, not to query their DB).
            # Instead of executing → tool result with redirect hint;
            # the LLM corrects itself in the next turn.
            _m.log.info(
                "tool_use_loop: action tool '%s' blocked on research intent "
                "(intent_level=%s) — LLM redirected to search_web",
                tool_name, st.intent_level,
            )
            await self._publish_guard_denied(
                tool_name,
                "guard: research intent — action tool redirected to search_web",
                st.tid,
            )
            return {
                "success": False,
                "blocked": True,
                "output": None,
                "error": (
                    f"Tool '{tool_name}' was not executed: the utterance "
                    f"'{user_utterance[:120]}' sounds like research (info "
                    f"*about* a topic), not an action on the connected "
                    f"system. Use search_web instead for general research. "
                    f"Action tools (cli_* and MCP) are only meant for "
                    f"targeted operations on your own resources, e.g. "
                    f"'list my projects'."
                ),
            }
        return None


from dodaios.brain import tool_use_loop as _m  # noqa: E402  (module attribute lookups, see top)
