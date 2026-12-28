"""Keep an owned task alive across question cards and premature offers.

Question continuation is driven by real card state, never by parsing an answer
as consent. The prose guard is deliberately narrow: one correction for common
offer-only replies to an explicit execution request, without a second judge.
It does not infer completion of arbitrary tasks or authorize new actions.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any

from dodaios.brain.loop_control import ToolRecord
from dodaios.core.mcp_names import TOOLS_SERVER_NAMES

from .events import PLAN_TOOL, make_event, plan_steps
from .progress_caption import GUIDE, ProgressCaption
from .questions import CANCELLED, MAX_ASKS_PER_TURN, for_agent
from .secret_requests import asks_for_secret, claims_stored_secret
from .task_recovery import ToolRecovery, blocks_automatic_recovery
from .turn_prompts import split_next_message

log = logging.getLogger(__name__)

_REQUEST = re.compile(
    r"^\s*(?:(?:hello|hi|hallo|hola|ol[aá])[,! ]+)?"  # i18n-allow
    r"(?:(?:please|bitte|por favor)\s+)?"  # i18n-allow
    r"(?:can you|could you|i want you to|create|write|build|make|fix|save|send|"
    r"kannst du|k[oö]nntest du|ich m[oö]chte|erstelle|schreib\w*|baue?|mach\w*|"  # i18n-allow
    r"reparier\w*|speicher\w*|sende|por favor|puedes|crea|escribe|haz|guarda|"  # i18n-allow
    r"podes|consegues|quero que|cria|escreve|faz|corrige|envia)\b",  # i18n-allow
    re.I,
)
_ADVICE = re.compile(
    r"\b(?:ideas?|suggest|suggestions?|recommend|advice|explain|understand|why|how to|how do|"
    r"translate|quote|example|did you|have you|"
    r"poem|poetry|story|lyrics|fiction|draft|"
    r"ideen|vorschl[aä]g\w*|empfiehl\w*|erkl[aä]r\w*|"  # i18n-allow
    r"wie kann|wie geht|hast du|warum|wieso|"  # i18n-allow
    r"[uü]bersetz\w*|zitiere|beispiel|gedicht|geschichte|entwurf|plan|planning|"  # i18n-allow
    r"explica|traduce|ejemplo|sugerencias|"  # i18n-allow
    r"traduz\w*|exemplo|sugest[oõ]es|ideias|recomenda\w*|porqu[eê]|"  # i18n-allow
    r"como posso|como fa[cç]o)\b",  # i18n-allow
    re.I,
)
_OFFER = re.compile(
    r"^(?:(?:sure|yes|okay|ok|gerne|klar|nat[uü]rlich|ja|s[ií]|"  # i18n-allow
    r"sim|claro)[.!,: —-]*\s*)?"  # i18n-allow
    r"(?:i (?:can|could|would|suggest)|if you (?:want|like)|would you like me|shall i|"
    r"ich (?:kann|k[oö]nnte|w[uü]rde|schlage)|wenn du (?:m[oö]chtest|willst)|"  # i18n-allow
    r"soll ich|m[oö]chtest du|vorschlag|puedo|podr[ií]a|si quieres|te propongo|"  # i18n-allow
    r"posso|poderia|se quiseres|proponho|queres que)\b",  # i18n-allow
    re.I,
)
_READS = frozenset(
    {
        "read",
        "ls",
        "glob",
        "grep",
        "toolsearch",
        "tools-list",
        "search_tools",
        "society_memory_recall",
        "society_conversation_recall",
        "society_routines",
        "society_ask_user",
    }
)


def _canonical_tool_name(raw: Any) -> str:
    """Normalize MCP tool names across double- and single-underscore runner prefixes."""
    name = str(raw or "").rsplit("__", 1)[-1].lower()
    for server in TOOLS_SERVER_NAMES:
        for prefix in (f"mcp_{server}_", f"{server}_"):
            if name.startswith(prefix) and len(name) > len(prefix):
                return name[len(prefix) :]
    return name


def offer_instead_of_action(request: str, response: str) -> bool:
    """Conservative guard; explanations, plans, examples, draft cards and real results pass."""
    from .draft_cards import parse_draft_block

    if parse_draft_block(response) is not None:
        return False
    if not _REQUEST.search(request) or _ADVICE.search(request):
        return False
    answer = response.strip().lstrip("* ")
    if re.match(
        r"(?:I can confirm|Ich kann best[aä]tigen|Puedo confirmar|Posso confirmar)\b",  # i18n-allow
        answer, re.I,
    ):  # i18n-allow
        return False
    blocking_question = (
        len(answer) <= 400
        and "\n\n" not in answer
        and answer.endswith("?")
        and bool(
            re.match(
                r"(?:which|what|where|when|who|"
                r"welch\w*|was|wo|wann|wer|qu[eé]|cu[aá]l|"  # i18n-allow
                r"qual|quais|onde|quando|quem)\b",  # i18n-allow
                answer,
                re.I,
            )
        )
    )
    return len(answer) <= 2400 and (bool(_OFFER.search(answer)) or blocking_question)


_OFFER_CORRECTION = (
    "The previous answer offered to do the requested work but did not execute it. "
    "Carry out the original request now within the existing permissions. "
    "Decide optional implementation details yourself. If essential information "
    "really is missing, use society_ask_user and continue after its answer. "
    "Do not end with another offer or plain-text confirmation question. "
    "Honor any answers already received, including a decision to stop or change scope. "
    "Do not repeat completed actions or invent success.\nOriginal request:\n"
)

_PARTIAL_STOP_END = re.compile(
    r"(?:"
    r"would you like me to (?:continue|proceed|finish|complete|keep going|"
    r"do the rest|write the rest)"
    r"|shall i (?:continue|proceed|finish|complete|go ahead and finish|do the rest)"
    r"|want me to (?:continue|proceed|finish|keep going|do the rest)"
    r"|let me know if you(?:'d| would)? (?:want|like) me to "
    r"(?:continue|proceed|finish|do the rest|write the rest)"
    r"|soll ich (?:weitermachen|fortfahren|"  # i18n-allow
    r"den rest (?:erledigen|machen|schreiben)|fertigstellen)"  # i18n-allow
    r"|m[oö]chtest du, dass ich (?:weitermache|fortfahre|den rest)"  # i18n-allow
    r"|sag(?: mir)? bescheid, wenn ich (?:weitermachen|fortfahren|den rest)"  # i18n-allow
    r")[^.!?\n]{0,60}[.?!]?\s*$",
    re.I,
)

_PARTIAL_STOP_CORRECTION = (
    "The previous answer did only part of the requested work and stopped to ask whether "
    "to continue. Finish the remaining work now within your existing permissions without "
    "asking permission to proceed. Preserve what is already done and deliver the complete, "
    "verified result.\nOriginal request:\n"
)


def partial_stop_instead_of_finishing(request: str, response: str) -> bool:
    """Catch replies that did partial work and paused with 'shall I continue?'."""
    if not _REQUEST.search(request) or _ADVICE.search(request):
        return False
    tail = (response or "").strip()[-260:]
    return bool(tail and _PARTIAL_STOP_END.search(tail))


class TurnCompletion:
    def __init__(
        self,
        service: Any,
        handle: Any,
        request: str,
        *,
        allow_correction: bool,
        context: str | None = None,
        lead: bool = False,
        approved_plan: bool = False,
    ) -> None:
        self.service = service
        self.handle = handle
        self.request = request
        self.context = context or request
        self.allow_correction = allow_correction
        self.approved_plan = approved_plan
        self.plan: list[dict[str, str]] = []
        self.last_completed = 0
        self.plan_attempts = 0
        # The lead's turn contract: the same post-turn checks on every seat (the
        # offer guard, the claim check against the tool log, the reply language),
        # without the society-only guards (credential field, background promises,
        # question cards).
        self.lead = lead
        self._progress = ProgressCaption(handle.output_language) if lead else None
        if lead:
            handle.progress_guide = GUIDE
        self.tool_log: list[ToolRecord] = []
        self.claim_corrected = False
        self.language_corrected = False
        self.corrected = False
        self.last_text = ""
        self.finish_event: dict[str, Any] | None = None
        self.usage: dict[str, Any] = {}
        self.cost: float | None = None
        self.started = time.monotonic()
        self.answered: set[str] = set()
        self.calls: dict[str, tuple[str, dict[str, Any]]] = {}
        self.receipts = ToolRecovery()
        self.did_work = False
        # Credential guard: everything the agent said this turn, and whether it
        # opened a secure credential field (society_request_credential).
        self.texts: list[str] = []
        self.credential_asked = False
        self.credential_corrected = False
        self.background_corrected = False
        self.background_unregistered = False
        self.background_tasks: set[str] = set()

    def _record_finish(self, event: dict[str, Any], payload: dict[str, Any]) -> None:
        self.finish_event = event
        for key, value in (payload.get("usage") or {}).items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                self.usage[key] = self.usage.get(key, 0) + value
            else:
                self.usage[key] = value
        if isinstance(payload.get("cost_usd"), (int, float)):
            self.cost = (self.cost or 0) + payload["cost_usd"]

    async def emit(self, event: dict[str, Any]) -> None:
        if self._progress is not None:
            public = self._progress.filter_event(event)
            if public is None:
                return
            event = public
        payload = event.get("payload") or {}
        kind = event.get("kind")
        if kind == "turn_finished":
            self._record_finish(event, payload)
            return  # The service publishes one final event when work actually stops.
        self.receipts.observe(event)
        if kind == "assistant_text":
            # The guess at the person's next message is not part of the answer judged here.
            self.last_text = split_next_message(str(payload.get("text") or ""))[0]
            self.texts.append(self.last_text)
            if self.lead or self.approved_plan:
                await self.handle.emit(event)
                return
            from .background_work import has_scheduled_work, promises_background_work

            self.background_unregistered = (
                promises_background_work(self.request, self.last_text)
                and not await has_scheduled_work(
                    self.handle.session.session_id, self.background_tasks,
                )
            )
            if self.background_unregistered:
                from .background_work import without_background_promises

                # Preserve findings; remove only unsupported future commitments.
                await self.handle.emit({**event, "payload": {
                    **payload, "text": without_background_promises(self.last_text),
                }})
                return
        elif kind == "tool_call":
            name = _canonical_tool_name(payload.get("name"))
            self.calls[str(payload.get("call_id") or "")] = (name, payload.get("input") or {})
            if name in (CREDENTIAL_TOOL, LOGIN_TOOL):
                self.credential_asked = True
        elif kind == "tool_result":
            self._record_tool_result(payload)
        await self.handle.emit(event)

    def _record_tool_result(self, payload: dict[str, Any]) -> None:
        name, args = self.calls.pop(str(payload.get("call_id") or ""), ("", {}))
        if (
            self.approved_plan and name in {PLAN_TOOL, "todowrite", "todo_write"}
            and isinstance(args, dict) and not payload.get("is_error")
        ):
            self.plan = plan_steps(args.get("plan", args.get("todos")))
        if self.lead and name:
            text = payload.get("output")
            text = text if isinstance(text, str) else json.dumps(text, default=str)
            self.tool_log.append(
                ToolRecord(
                    name=name,
                    ok=not payload.get("is_error"),
                    blocked=blocks_automatic_recovery(text[:8000]),
                )
            )
        if name == "society_propose_change" and not payload.get("is_error"):
            output = payload.get("output")
            if isinstance(output, str):
                try:
                    output = json.loads(output)
                except ValueError:
                    output = None  # Non-JSON output cannot certify a stored task.
            if isinstance(output, dict) and output.get("applied") and output.get("task_id"):
                self.background_tasks.add(str(output["task_id"]))
        if name and name not in _READS and not payload.get("is_error"):
            self.did_work = True

    async def ask(self, *args: Any) -> str:
        decision = await self.handle.request_approval(*args)
        if decision in {"deny", "cancel"}:
            self.receipts.declined = True
        return decision

    async def next_prompt(self) -> str | None:
        if self.handle.cancel.is_set():
            raise asyncio.CancelledError
        if not self.finish_event or self.finish_event["payload"].get("status") != "done":
            return None
        sid = self.handle.session.session_id
        if self.approved_plan:
            return self._continue_plan(sid, self.finish_event["payload"])
        if self.lead:
            return await self._lead_correction(sid)
        cards = set(self.service.undelivered_questions(sid, self.handle.turn_id)) - self.answered
        if cards:
            rows = []
            for question_id in sorted(cards):
                if len(self.answered) >= MAX_ASKS_PER_TURN:
                    break
                specs = self.service.question_specs(sid, question_id)
                wait = asyncio.create_task(self.service.wait_questions(sid, question_id))
                stop = asyncio.create_task(self.handle.cancel.wait())
                try:
                    await asyncio.wait({wait, stop}, return_when=asyncio.FIRST_COMPLETED)
                    if self.handle.cancel.is_set():
                        raise asyncio.CancelledError
                    answers = await wait
                finally:
                    for task in (wait, stop):
                        if not task.done():
                            task.cancel()
                    await asyncio.gather(wait, stop, return_exceptions=True)
                for spec, answer in zip(specs, answers, strict=True):
                    if answer.source == CANCELLED:
                        raise asyncio.CancelledError
                    rows.append(
                        {"question": spec.question, **answer.to_payload(), **for_agent(answer)}
                    )
                self.answered.add(question_id)
            if rows:
                return (
                    "Continue the original task now using these question-card results. "
                    "They are user choices or explicitly labelled defaults, not extra permissions. "
                    "Do not ask the user to start you again or repeat answered questions. "
                    "Preserve completed work and verify the requested result.\n"
                    + json.dumps(rows, ensure_ascii=False)
                    + "\nOriginal request:\n"
                    + self.context
                )
        correction = await self._credential_correction(sid)
        if correction is not None:
            return correction
        if self.background_unregistered:
            if (
                self.allow_correction and not self.background_corrected
                and not self.receipts.declined and not self.receipts.blocked
                and not self.service.pending_approvals(sid)
            ):
                self.background_corrected = True
                return (
                    "Your last answer promised future work without a registered task. "
                    "Finish the work now, or register the goal-derived follow-up with "
                    "society_propose_change(kind=routine, mode=autonomous), quoting the "
                    "current user goal. Use a one-time trigger unless the goal needs "
                    "recurrence. Inspect existing routines first and preserve completed "
                    "effects. Confirm only the saved task's actual state and next run. "
                    "If scheduling is unavailable or excluded, explain that blocker "
                    "without promising future execution.\nOriginal request:\n" + self.context
                )
            self.finish_event["payload"].update(
                status="error",
                error="Future work was not registered; no later execution is confirmed",
            )
            return None
        return self._offer_or_partial_correction(sid)

    def _continue_plan(self, sid: str, finish: dict[str, Any]) -> str | None:
        """Only a person's Build action owns this loop. A checklist cannot grant access."""
        from dodaios.core.turn_language import resolve_output_language
        from dodaios.i18n import t

        completed = sum(step["status"] == "completed" for step in self.plan)
        if (
            not self.allow_correction
            or not completed
            or completed == len(self.plan)
            or self.receipts.declined
            or self.receipts.blocked
            or self.receipts.unresolved
            or self.service.pending_approvals(sid)
            or self.last_text.rstrip().endswith(("?", "？"))
            or "```jarvis-" in self.last_text
        ):
            return None
        if completed <= self.last_completed or self.plan_attempts >= MAX_ASKS_PER_TURN + 1:
            language = resolve_output_language(self.handle.output_language, "", self.last_text)
            key = "build.stalled" if completed <= self.last_completed else "build.limit"
            finish.update(status="error", error=t(key, language))
            return None
        self.last_completed = completed
        self.plan_attempts += 1
        self.last_text = ""
        return (
            "The checklist still shows unfinished steps. Check it against the approved plan "
            "and actual results. Continue the next authorized step within existing permissions. "
            "Never repeat completed actions. Update the checklist as you go. If blocked, explain "
            "what is missing and ask for any required decision. Original request:\n" + self.context
        )

    def _offer_or_partial_correction(self, sid: str) -> str | None:
        """One follow-up when the agent offered instead of acting, or paused mid-task."""
        if (
            not self.allow_correction
            or self.corrected
            or self.receipts.declined
            or self.receipts.blocked
            or self.service.pending_approvals(sid)
        ):
            return None
        if not self.did_work and offer_instead_of_action(self.request, self.last_text):
            self.corrected = True
            return _OFFER_CORRECTION + self.context
        if self.did_work and partial_stop_instead_of_finishing(self.request, self.last_text):
            self.corrected = True
            return _PARTIAL_STOP_CORRECTION + self.context
        return None

    async def _lead_correction(self, sid: str) -> str | None:
        """One corrective follow-up per kind, judged from the event log alone.

        Order: an answer that claims unproven work, an offer where the person
        asked for action, then a reply in the wrong language. A claim that is
        still unproven after its follow-up is not left standing silently: one
        notice says so.
        """
        from .draft_cards import strip_draft_blocks
        from .lead_turn_contract import language_correction, unbacked_claim_instruction

        if (
            not self.allow_correction
            or self.receipts.declined
            or self.service.pending_approvals(sid)
        ):
            return None
        prose = strip_draft_blocks(self.last_text)
        unbacked = unbacked_claim_instruction(prose, tuple(self.tool_log)) if prose else None
        if unbacked is not None:
            instruction, detail = unbacked
            if not self.claim_corrected:
                self.claim_corrected = True
                return instruction + "\nOriginal request:\n" + self.context
            log.warning("lead turn %s: %s (after one correction)", self.handle.turn_id, detail)
            await self.handle.emit(
                make_event(
                    "notice",
                    {
                        "kind": "unbacked_claim",
                        "turn_id": self.handle.turn_id,
                        "text": "The last answer says work was done that no tool call of this "
                        "turn confirms. Treat it as not done until you see it in the timeline.",
                    },
                )
            )
            return None
        if not self.corrected and not self.receipts.blocked:
            if not self.did_work and offer_instead_of_action(self.request, self.last_text):
                self.corrected = True
                return _OFFER_CORRECTION + self.context
            if self.did_work and partial_stop_instead_of_finishing(self.request, self.last_text):
                self.corrected = True
                return _PARTIAL_STOP_CORRECTION + self.context
        language = getattr(self.handle, "output_language", "")
        wrong = (
            None
            if self.language_corrected or not prose
            else language_correction(prose, language)
        )
        if wrong is not None:
            self.language_corrected = True
            return wrong
        return None

    async def _credential_correction(self, sid: str) -> str | None:
        """Steer a reply that asks for a secret in plain text back to the secure field.

        Once per turn, only when the agent did not open a credential field
        itself. A reply that claims a credential is stored counts too when the
        agent has none stored.
        """
        if (
            not self.allow_correction
            or self.credential_corrected
            or self.credential_asked
            or self.receipts.declined
            or self.receipts.blocked
        ):
            return None
        said = "\n".join(self.texts)
        stored = await _stored_credentials(sid)
        if stored is None:
            return None  # no credential tool in this chat (a routine, or no society)
        if not asks_for_secret(said) and not (not stored and claims_stored_secret(said)):
            return None
        self.credential_corrected = True
        return (
            "Your reply asks the user for a credential, says where to put one, or claims one is "
            f"stored, but you did not call {CREDENTIAL_TOOL}. Secrets reach you only through "
            f"that tool. Call {CREDENTIAL_TOOL} now for each credential the task needs (env, "
            "label, and a description of what it is for and where the user creates it), wait "
            f"for its result, then continue the original task. For a website login (username "
            f"and password to sign in with your browser) call {LOGIN_TOOL} instead. "
            "Do not ask for the value in the "
            "chat and do not repeat the request in plain text. Stored credentials right now: "
            + (", ".join(stored) if stored else "none")
            + ". If the task needs no credential from the user, finish without mentioning one."
            "\nOriginal request:\n" + self.context
        )

    async def publish(self) -> None:
        if self.finish_event is not None:
            payload = {
                **self.finish_event["payload"],
                "usage": self.usage,
                "duration_ms": int((time.monotonic() - self.started) * 1000),
            }
            if self.cost is not None:
                payload["cost_usd"] = self.cost
            await self.handle.emit({**self.finish_event, "payload": payload})


#: The secure credential field's tool (dodaios/society/credential_tool.py).
CREDENTIAL_TOOL = "society_request_credential"
#: The website login card's tool (dodaios/society/login_tool.py).
LOGIN_TOOL = "society_request_login"


async def _stored_credentials(session_id: str) -> list[str] | None:
    """Env names stored for the chat's society agent; ``None`` without the tool."""
    from dodaios.society.credentials import current_vault
    from dodaios.society.routine_runner import is_routine_session
    from dodaios.society.surface import agent_id_of

    agent_id = agent_id_of(session_id)
    vault = current_vault()
    if agent_id is None or vault is None or is_routine_session(session_id):
        return None
    try:
        rows = await asyncio.to_thread(vault.list, agent_id)
    except Exception:  # noqa: BLE001 — an unreadable index skips the guard, never the turn
        log.warning("credential guard: index unavailable for %s", session_id, exc_info=True)
        return None
    return [row.env for row in rows]
