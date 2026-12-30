"""``society_browser`` — the agent's browser hand.

One call = one browser-use run in the agent's own profile (or its attached
Chrome), capped in steps and time, one at a time per agent. The run is
observable: a ``DIGEST`` per step batch and a final ``DIGEST`` with the cost
land on the board, so the chat, the ledger and the world see it.

Reading, searching, navigating and filling a form run without a card. The
live browser asks at the one control that commits something for the person
(cancel, buy, send, delete): the run works up to it, the card names exactly
that click, and a yes runs it (``commit_gate.py``, ``bridge.py``). The wording
of the task decides nothing there: "do not book anything" is a read. Only the
one-shot runner, which cannot pause inside a run, still asks up front for a
task whose wording commits something. The agent's approval rules and ceiling
apply through ``approvals.decide`` on the capability ``core:browser``.
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import replace
from typing import Any, Final

from dodaios.core.protocols import ToolResult

from ..events import MsgType, SocietyEnvelope
from ..failure_reasons import FailureReason, retry_action
from ..roster import AgentState
from .llm import LLMUnavailable, llm_spec_for
from .session import DEFAULT_MAX_STEPS, MAX_STEPS_CEILING, BrowserJobs, BrowserUnavailable

log = logging.getLogger(__name__)

__all__ = ["BROWSER_TOOL_NAME", "BrowserTool", "task_needs_approval"]

BROWSER_TOOL_NAME: Final[str] = "society_browser"
CAPABILITY_ID: Final[str] = "core:browser"


async def stop_chat_browser(session_id: str) -> None:
    """A disconnected planner cannot leave its browser running into the next turn."""
    import asyncio

    from ..runtime import current_runtime

    runtime = current_runtime()
    if runtime is None:
        return
    live = runtime.browser.live
    for session in list(live.sessions.values()):
        if session.active_chat != session_id or not session.run_lock.locked():
            continue
        try:
            async with asyncio.timeout(5):
                await live.cancel(session)
                # Wait until the original tool has released its ownership; do
                # not advertise an idle chat while its browser is still busy.
                async with session.run_lock:
                    pass
        except Exception:
            log.warning("Could not stop the completed chat's browser task", exc_info=True)


def lead_browser_tools(session: Any = None, *, read_only: bool = False) -> dict[str, Any]:
    """The Jarvis root chat drives the same browser shown on the lead's card."""
    from ..runtime import current_runtime

    runtime = current_runtime()
    if runtime is None:
        return {}
    # Not every surface passes a full ChatSession (the jarvis-chat kit hands
    # over a lightweight namespace), so only pin a model when both are known.
    provider = getattr(session, "provider", None)
    model = getattr(session, "model", None)
    pick = (provider, model) if provider and model else None
    return {
        BROWSER_TOOL_NAME: BrowserTool(
            runtime,
            runtime.lead_id,
            runtime.browser,
            model_pick=pick,
            read_only=read_only or getattr(session, "permission_mode", "") in ("plan", "read-only"),
        )
    }


_ASK_VERBS: Final[re.Pattern[str]] = re.compile(
    r"\b(send|submit|post|publish|tweet|reply|buy|purchase|order|pay|checkout|delete|remove|"
    r"cancel|unsubscribe|transfer|book|sign up|register|accept|agree|"
    r"senden|abschicken|posten|veröffentlichen|kaufen|bestellen|bezahlen|löschen|"  # i18n-allow
    r"kündigen|überweisen|buchen|registrieren|zustimmen)\b",  # i18n-allow: verb list
    re.I,
)


def task_needs_approval(task: str) -> bool:
    """Whether the task text asks for an action a person should confirm."""
    return bool(_ASK_VERBS.search(task or ""))


def _failure(reason: FailureReason, detail: str, **extra: Any) -> ToolResult:
    return ToolResult(
        success=False,
        output={"reason": str(reason), "retry": str(retry_action(reason)), **extra},
        error=f"{reason}: {detail}",
    )


class BrowserTool:
    name: str = BROWSER_TOOL_NAME
    risk_tier: str = "monitor"
    description: str = (
        "Use YOUR browser to do something on the web yourself: read a page, search, compare "
        "prices, fill a form, collect information from a site, work inside a web app the "
        "user is logged into, cancel or order what they asked for. "
        "Give one clear task (what to achieve, where, what to return) and optionally the "
        "URL to start at. The run is capped (max_steps); it returns the final result, the "
        "pages visited and any errors. Reading, searching, navigating and filling forms "
        "run without asking anyone. An action that commits something (cancel, buy, book, "
        "pay, send, post, delete) is worked up to its final confirming click. In a chat that "
        "asks, the user then gets an approval card that names exactly that click, and their "
        "yes runs it; in Bypass permissions it runs at once. So "
        "hand over the whole job including that last step: do not ask the user for "
        "permission first, and do not send them a link to do it themselves. The result "
        "lists each committing click and the user's answer under `consequential`; when "
        "they declined, nothing was clicked: report that and do not try another way. "
        "When the result carries `next_action` (a sign-in, a two-factor code, a human "
        "check), the browser is waiting on that page: do what it says "
        "(request_browser_takeover or society_request_login), then call this tool again "
        "to go on from there. This is the live browser shown in your Options rail. Call it "
        "even when "
        "the browser or its panel is closed: the managed browser prepares and starts "
        "automatically on demand, including for scheduled routines. Use this tool "
        "when the user selects Browser or asks to operate the visible browser, and "
        "for web tasks without a suitable connected API. Otherwise prefer a connected "
        "plugin or CLI when one exists for the service. If your own earlier call is "
        "still finishing, call this tool again: that run is replaced. If it is waiting "
        "for approval, leave it running. Do not cancel the browser over HTTP."
    )
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "files": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Explicit workspace files the task may upload.",
            },
            "task": {"type": "string", "description": "What to do and what to bring back."},
            "url": {"type": "string", "description": "Where to start (optional)."},
            "max_steps": {
                "type": "integer",
                "description": f"Step cap (default {DEFAULT_MAX_STEPS}, max {MAX_STEPS_CEILING}).",
            },
        },
        "required": ["task"],
    }
    is_action_tool: bool = True

    def __init__(
        self,
        runtime: Any,
        agent_id: str,
        jobs: BrowserJobs,
        *,
        model_pick: tuple[str, str] | None = None,
        read_only: bool = False,
    ) -> None:
        self._runtime = runtime
        self._agent_id = agent_id
        self._jobs = jobs
        self._model_pick = model_pick
        self._read_only = read_only
        if read_only:
            self.risk_tier = "safe"
            self.is_action_tool = False
            self.description = (
                "Read-only agent browser: navigate, inspect and extract website content. "
                "Form input, clicks, uploads and file writes are blocked in this mode."
            )

    def risk_tier_for_args(self, args: dict[str, Any]) -> str | None:
        # The live browser asks at the committing click itself, with the
        # control's own label on the card (``bridge.py``); a keyword in the
        # task text gated whole read tasks ("do not book anything") before
        # they started. Only the one-shot runner cannot pause inside a run,
        # so a task whose wording commits something asks once, up front.
        if getattr(self._jobs, "_python", None) is None:
            return None
        return "ask" if task_needs_approval(str(args.get("task") or "")) else None

    def reversibility_for_args(self, args: dict[str, Any]) -> str | None:
        """Browsing changes nothing by itself: the live browser asks at the committing
        click (``bridge.py``). The one-shot runner cannot, so there only a task that
        commits nothing passes."""
        live = getattr(self._jobs, "_python", None) is None
        return (
            "reversible" if live or not task_needs_approval(str(args.get("task") or "")) else None
        )

    def describe_args(self, args: dict[str, Any]) -> dict[str, str] | None:
        task = str(args.get("task") or "").strip()
        if not task:
            return None
        return {"task": task[:300], "url": str(args.get("url") or "")[:200]}

    async def _verdict(self, caller: Any, task: str, ctx: Any) -> Any:
        """What the one-shot runner may do: it cannot stop at the committing click."""
        from ..approvals import decide
        from ..surface import chat_approval_mode, chat_of_call

        if not task_needs_approval(task):
            return decide(caller, CAPABILITY_ID, "monitor", verb="read")
        mode = await chat_approval_mode(self._runtime, caller, chat_of_call(ctx, caller))
        return decide(caller, CAPABILITY_ID, "ask", verb="act", approval_mode=mode)

    async def execute(self, args: dict[str, Any], ctx: Any) -> ToolResult:
        from ..approvals import Verdict

        rt = self._runtime
        caller = await rt.roster.get(self._agent_id)
        if caller is None or caller.state is not AgentState.ACTIVE:
            return _failure(FailureReason.BLOCKED_BY_POLICY, "caller is not an active agent")
        if self._model_pick is not None:
            caller = replace(caller, provider=self._model_pick[0], model=self._model_pick[1])
        if await rt.store.kill_switch():
            return _failure(FailureReason.KILL_SWITCH, "the society is halted")
        if CAPABILITY_ID in caller.denies or (
            str(caller.grant_mode) == "allowlist" and CAPABILITY_ID not in caller.grants
        ):
            return _failure(FailureReason.BLOCKED_BY_POLICY, "browser access is not granted")
        task = str(args.get("task") or "").strip()
        if not task:
            return _failure(FailureReason.BLOCKED_BY_POLICY, "task is required")
        if self._jobs._python is None:
            from .bridge import execute_live

            return await execute_live(rt, caller, self._jobs, args, ctx, read_only=self._read_only)
        if not self._jobs.is_installed():
            return _failure(
                FailureReason.BLOCKED_BY_POLICY,
                "the browser is not set up yet; the user can install it from the agent card",
                install_action="POST /api/society/browser/install",
            )
        verdict = await self._verdict(caller, task, ctx)
        if verdict is Verdict.BLOCK:
            return _failure(FailureReason.BLOCKED_BY_POLICY, "browser use is blocked for you")
        trace_id = f"browser:{caller.agent_id}:{getattr(ctx, 'trace_id', '')}"[:120]
        if verdict is Verdict.QUEUE and getattr(ctx, "approved_by", None) != "user":
            item = await rt.approvals.enqueue(
                agent_id=caller.agent_id,
                trace_id=trace_id,
                capability=CAPABILITY_ID,
                action={"task": task[:2000], "url": str(args.get("url") or "")[:500]},
                summary=f"Browser: {task[:200]}",
            )
            return _failure(
                FailureReason.APPROVAL_REQUIRED,
                "the user has to allow this browser task",
                approval_id=item.id,
            )
        try:
            # Model discovery for a self-hosted proxy is a blocking HTTP call.
            # Off the event loop so a slow proxy cannot stall the rest of the app.
            spec = await asyncio.to_thread(
                llm_spec_for, caller.provider or _default_provider(rt), caller.model,
            )
        except LLMUnavailable as exc:
            return _failure(exc.reason, str(exc))
        steps_seen: list[dict[str, Any]] = []
        from .bridge import stored_logins

        logins = await stored_logins(caller.agent_id)

        async def _on_step(event: dict[str, Any]) -> None:
            if event.get("kind") != "step":
                return
            steps_seen.append(event)
            if len(steps_seen) % 5 == 0:
                await rt.store.append_and_publish(
                    SocietyEnvelope(
                        msg_type=MsgType.DIGEST,
                        from_agent=caller.agent_id,
                        trace_id=trace_id,
                        payload={
                            "kind": "browser_steps",
                            "steps": len(steps_seen),
                            "url": str(event.get("url") or ""),
                            "text": f"browser step {len(steps_seen)}",
                        },
                    )
                )

        try:
            outcome = await self._jobs.run(
                caller,
                task=task,
                llm=spec.to_request(),
                max_steps=int(args.get("max_steps") or DEFAULT_MAX_STEPS),
                start_url=str(args.get("url") or "").strip(),
                on_step=_on_step,
                sensitive_data=logins,
            )
        except BrowserUnavailable as exc:
            return _failure(exc.reason, str(exc))
        await rt.store.append_and_publish(
            SocietyEnvelope(
                msg_type=MsgType.DIGEST,
                from_agent=caller.agent_id,
                trace_id=trace_id,
                cost_usd=outcome.cost_usd or 0.0,
                payload={
                    "kind": "browser_done",
                    "ok": outcome.ok,
                    "steps": outcome.steps,
                    "urls": outcome.urls[:10],
                    "text": (outcome.final_result or outcome.error or "browser run ended")[:500],
                },
            )
        )
        body = outcome.to_dict()
        body["provider"] = spec.provider
        body["model"] = spec.model
        if not outcome.ok:
            return ToolResult(
                success=False, output=body, error=outcome.error or "browser run failed"
            )
        return ToolResult(success=True, output=body)


def _default_provider(runtime: Any) -> str:
    """The Agents tier's provider when the roster row has none."""
    try:
        from dodaios.local_models.assistant_session import agents_tier

        cfg = runtime._get_cfg()  # noqa: SLF001 — the tool is part of the runtime's surface
        tier = agents_tier(cfg)
        return tier.provider if tier.ready else ""
    except Exception:  # noqa: BLE001 — no tier means the typed "no browser model" answer
        return ""
