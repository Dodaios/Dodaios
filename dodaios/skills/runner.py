"""SkillRunner: renders the body (Jinja2 sandbox) + executes tool lines safely.

Body convention:
    Normal Markdown/prose content.

    TOOL: <tool-name> {"arg": "value"}
    TOOL: other_tool {"k": 1}

Security architecture (C-01):
- ``TOOL:`` directives are parsed structurally from the RAW ``skill.body``
  *before* Jinja2 rendering. Interpolated variables (e.g. ``{{ utterance }}``)
  can never inject new ``TOOL:`` lines or break out of JSON strings to inject
  extra argument keys, and tool names must be static literals.
- Every resolved tool executes through :class:`dodaios.safety.tool_executor.ToolExecutor`
  with ``approval_surface="unattended"`` rather than calling ``tool.execute()``
  directly — enforcing ``risk_tier_for_args``, ``requires_human_approval``,
  ``dodaios.trust`` hard limits & outbound secret blocking, ``stop_holds``,
  and the audit log.
- Skill frontmatter ``risk_policy`` may only *tighten* a tool's effective risk
  tier (``max(real_tool_tier, skill_declared_tier)``), never downgrade it.
"""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Final, cast
from uuid import UUID, uuid4

from dodaios.core.bus import EventBus
from dodaios.core.protocols import ExecutionContext, RiskTier, ToolResult
from dodaios.safety.approval import ApprovalWorkflow
from dodaios.safety.approval_surface import APPROVAL_SURFACE_KEY, UNATTENDED
from dodaios.safety.bypass import bypass_counts
from dodaios.safety.risk_tier import ActionBlocked, RiskTierEvaluator, requires_human_approval
from dodaios.safety.tool_executor import ToolExecutor

from .schema import (
    Skill,
    SkillCompleted,
    SkillFailed,
    SkillResult,
    SkillStarted,
    SkillStepExecuted,
)

try:
    from jinja2 import select_autoescape  # type: ignore
    from jinja2.sandbox import SandboxedEnvironment  # type: ignore

    _HAVE_JINJA = True
except ImportError:  # jinja2 is optional
    SandboxedEnvironment = None  # type: ignore
    select_autoescape = None  # type: ignore
    _HAVE_JINJA = False

log = logging.getLogger(__name__)

_TOOL_LINE_RE = re.compile(r"^\s*TOOL:\s*(?P<name>\S+)\s*(?P<args>\{.*\})?\s*$")
_RAW_TOOL_LINE_RE = re.compile(
    r"^[ \t]*TOOL:[ \t]*(?P<name>\S+)[ \t]*(?P<args>\{.*\})?[ \t]*$"
)
_FENCE_RE = re.compile(r"^[ \t]*(?P<marker>`{3,}|~{3,})(?P<tail>.*)$")
_VALID_TOOL_NAME_RE = re.compile(r"^[A-Za-z0-9._:/-]+$")
_TIER_RANK: Final[dict[str, int]] = {"safe": 0, "monitor": 1, "ask": 2, "block": 3}
_RANK_TO_TIER: Final[dict[int, RiskTier]] = {0: "safe", 1: "monitor", 2: "ask", 3: "block"}


@dataclass(frozen=True)
class _NowProxy:
    """Jinja-friendly wrapper around the current point in time."""

    iso: str
    epoch_ms: int
    epoch_s: int


@dataclass(frozen=True)
class _DateProxy:
    """Jinja-friendly wrapper around the current date."""

    iso: str
    year: int
    month: int
    day: int


def _build_time_context() -> dict[str, Any]:
    n = datetime.now(UTC)
    today = date.today()
    return {
        "now": _NowProxy(
            iso=n.isoformat(timespec="seconds"),
            epoch_ms=int(n.timestamp() * 1000),
            epoch_s=int(n.timestamp()),
        ),
        "date": _DateProxy(
            iso=today.isoformat(),
            year=today.year,
            month=today.month,
            day=today.day,
        ),
    }


def _strictest_tier(first: Any, second: Any) -> RiskTier:
    """Return the stricter of two risk tiers; unknown values fail closed to ``ask``."""
    r1 = _TIER_RANK.get(str(first or "").strip().lower(), _TIER_RANK["ask"])
    r2 = _TIER_RANK.get(str(second or "").strip().lower(), _TIER_RANK["ask"])
    return _RANK_TO_TIER[max(r1, r2)]


@dataclass(frozen=True)
class _SkillDeclaredTool:
    """Stand-in used only when no concrete tool object is resolved yet."""

    name: str
    risk_tier: RiskTier


class _SkillBoundTool:
    """Wraps a real ``Tool`` so skill frontmatter can tighten — never downgrade — its tier."""

    def __init__(self, tool: Any, declared_tier: RiskTier) -> None:
        self._tool = tool
        self._declared_tier = declared_tier
        self.name: str = str(getattr(tool, "name", ""))
        self.description: str = str(getattr(tool, "description", ""))
        self.schema: dict[str, Any] = getattr(tool, "schema", {})
        self.risk_tier: RiskTier = _strictest_tier(
            getattr(tool, "risk_tier", "ask"), declared_tier
        )

    def risk_tier_for_args(self, args: dict[str, Any]) -> RiskTier:
        hook = getattr(self._tool, "risk_tier_for_args", None)
        if callable(hook):
            dynamic_tier = hook(args)
        else:
            dynamic_tier = getattr(self._tool, "risk_tier", "ask")
        return _strictest_tier(dynamic_tier, self._declared_tier)

    async def execute(self, args: dict[str, Any], ctx: ExecutionContext) -> ToolResult:
        result = await self._tool.execute(args, ctx)
        if isinstance(result, ToolResult):
            return result
        return ToolResult(success=bool(result), output=result)

    def __getattr__(self, item: str) -> Any:
        return getattr(self._tool, item)


@dataclass(frozen=True)
class _RawToolDirective:
    """One ``TOOL:`` line parsed from the raw skill template before rendering."""

    name: str
    args_template: dict[str, Any] | None
    error: str | None = None


def _parse_raw_tool_directives(raw_body: str) -> list[_RawToolDirective]:
    """Extract ``TOOL:`` lines from the unrendered skill body.

    Because extraction runs before Jinja2 interpolation, untrusted template
    variables can never synthesize new ``TOOL:`` lines or inject sibling JSON
    keys into an existing directive. Fenced code is documentation, and only
    physical line endings and ASCII horizontal padding delimit directives.
    """
    directives: list[_RawToolDirective] = []
    open_fence = ""
    for line in re.split(r"\r\n|\n|\r", raw_body):
        fence = _FENCE_RE.fullmatch(line)
        if fence is not None:
            marker, tail = fence.group("marker", "tail")
            if open_fence:
                if marker.startswith(open_fence) and not tail.strip(" \t"):
                    open_fence = ""
            elif marker[0] == "~" or "`" not in tail:
                open_fence = marker
            continue
        if open_fence:
            continue
        m = _RAW_TOOL_LINE_RE.fullmatch(line)
        if not m:
            continue
        name = m.group("name")
        if not _VALID_TOOL_NAME_RE.fullmatch(name):
            directives.append(
                _RawToolDirective(
                    name=name,
                    args_template=None,
                    error=f"invalid tool name in TOOL: directive: {name!r}",
                )
            )
            continue
        raw_args = m.group("args") or "{}"
        try:
            parsed = json.loads(raw_args)
        except json.JSONDecodeError as exc:  # surfaced as explicit directive parse error
            directives.append(
                _RawToolDirective(
                    name=name,
                    args_template=None,
                    error=f"invalid JSON arguments in TOOL: directive: {exc}",
                )
            )
            continue
        if not isinstance(parsed, dict):
            directives.append(
                _RawToolDirective(
                    name=name,
                    args_template=None,
                    error="TOOL: directive arguments must be a JSON object",
                )
            )
            continue
        directives.append(_RawToolDirective(name=name, args_template=parsed))
    return directives


class SkillRunner:
    """Runtime executor for skills."""

    def __init__(
        self,
        registry: Any,
        tool_registry: Any | None = None,
        bus: Any | None = None,
        safety_enforcer: Any | None = None,
        tool_executor: ToolExecutor | None = None,
    ) -> None:
        self.registry = registry
        self.tool_registry = tool_registry
        self.bus = bus
        self.safety_enforcer = safety_enforcer
        self._injected_executor = tool_executor
        # Tests set the evaluator the internal gate uses here.
        self._risk_evaluator_override: RiskTierEvaluator | None = None
        self._executor_cache: tuple[RiskTierEvaluator, ToolExecutor] | None = None
        if _HAVE_JINJA:
            self._env = SandboxedEnvironment(  # type: ignore[call-arg]
                autoescape=select_autoescape(default=False),
            )
        else:  # pragma: no cover
            self._env = None

    # ------------------------------------------------------------------
    # Rendering
    # ------------------------------------------------------------------

    def _build_render_context(
        self, skill: Skill, extra_context: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        cfg = dict(skill.frontmatter.config) if skill.frontmatter is not None else {}
        ctx: dict[str, Any] = {
            "today": date.today().isoformat(),
            "user_name": "",
            "config": cfg,
        }
        ctx.update(_build_time_context())
        if extra_context:
            ctx.update(extra_context)
        return ctx

    def _render_string(self, template_text: str, ctx: dict[str, Any], skill_name: str) -> str:
        if self._env is None or ("{{" not in template_text and "{%" not in template_text):
            return template_text
        try:
            tpl = self._env.from_string(template_text)
            return str(tpl.render(**ctx))
        except Exception as exc:  # broad-except: broken Jinja template keeps raw text safely
            log.warning("jinja render failed for %s: %s", skill_name, exc)
            return template_text

    def _render_args_tree(self, value: Any, ctx: dict[str, Any], skill_name: str) -> Any:
        """Render Jinja expressions only inside string leaf values, never dict keys."""
        if isinstance(value, str):
            return self._render_string(value, ctx, skill_name)
        if isinstance(value, list):
            return [self._render_args_tree(item, ctx, skill_name) for item in value]
        if isinstance(value, dict):
            return {
                str(k): self._render_args_tree(v, ctx, skill_name)
                for k, v in value.items()
            }
        return value

    def render(self, skill: Skill, extra_context: dict[str, Any] | None = None) -> str:
        """Renders the skill body via the Jinja2 sandbox."""
        if skill.frontmatter is None:
            return skill.body
        ctx = self._build_render_context(skill, extra_context=extra_context)
        if self._env is None:
            return skill.body
        try:
            tpl = self._env.from_string(skill.body)
            return str(tpl.render(**ctx))
        except Exception as exc:  # noqa: BLE001
            log.warning("jinja render failed for %s: %s", skill.name, exc)
            return skill.body

    def render_instructions(
        self, skill: Skill, *, args: dict[str, Any] | None = None
    ) -> str:
        """Render the skill body as instructions for the brain (AD-S1).

        Instruction-skill model (2026-06-09 rebuild): the rendered body is
        returned verbatim for the LLM to follow with its own tools — no
        ``TOOL:`` line is executed here. Jinja context matches :meth:`render`
        (``config``, time vars) plus the caller-supplied ``args``.
        """
        from dodaios.skills.usage_ledger import record_skill_usage

        t0 = time.monotonic()
        rendered = self.render(skill, extra_context=dict(args or {}))
        record_skill_usage(
            skill.name,
            surface=str((args or {}).get("_trigger", "brain")),
            outcome="rendered",
            duration_ms=int((time.monotonic() - t0) * 1000),
        )
        return rendered

    # ------------------------------------------------------------------
    # Tool-Call-Extraction
    # ------------------------------------------------------------------

    @staticmethod
    def extract_tool_calls(rendered_body: str) -> list[tuple[str, dict[str, Any]]]:
        """Scans lines starting with ``TOOL:`` (legacy helper; ``run()`` parses raw templates)."""
        calls: list[tuple[str, dict[str, Any]]] = []
        for line in rendered_body.splitlines():
            m = _TOOL_LINE_RE.match(line)
            if not m:
                continue
            name = m.group("name")
            raw_args = m.group("args") or "{}"
            try:
                args = json.loads(raw_args)
            except json.JSONDecodeError:
                args = {"_raw": raw_args}
            if not isinstance(args, dict):
                args = {"value": args}
            calls.append((name, args))
        return calls

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------

    async def _resolve_tool(self, name: str) -> Any | None:
        """Tries to obtain the tool object from the tool registry."""
        if self.tool_registry is None:
            return None
        for attr in ("get", "resolve"):
            fn = getattr(self.tool_registry, attr, None)
            if callable(fn):
                try:
                    obj = fn(name)
                    if obj is not None:
                        return obj
                except Exception:  # broad-except: failed; carrying on with the fallback
                    log.warning(
                        "_resolve_tool: failed; carrying on with the fallback",
                        exc_info=True,
                    )
                    continue
        try:
            return self.tool_registry[name]  # type: ignore[index]
        except (LookupError, TypeError):  # a name the registry does not hold is simply absent
            return None

    def _risk_evaluator(self) -> RiskTierEvaluator:
        """The ``RiskTierEvaluator`` of the internal fail-closed gate and ``ToolExecutor``
        (AP-3). Built for each call: the person changes the app's mode and the deny rules
        while this runner lives."""
        if self._risk_evaluator_override is not None:
            return self._risk_evaluator_override
        from dodaios.core.config import load_config

        return RiskTierEvaluator(load_config().safety)

    def _get_tool_executor(self) -> ToolExecutor:
        """Return the ``ToolExecutor`` synced to the active ``RiskTierEvaluator``."""
        if self._injected_executor is not None:
            return self._injected_executor
        evaluator = self._risk_evaluator()
        if self._executor_cache is not None and self._executor_cache[0] is evaluator:
            return self._executor_cache[1]
        bus = self.bus if isinstance(self.bus, EventBus) else EventBus()
        executor = ToolExecutor(
            bus=bus,
            evaluator=evaluator,
            approval=ApprovalWorkflow(bus),
        )
        self._executor_cache = (evaluator, executor)
        return executor

    def _declared_tier(self, skill: Skill, tool_name: str) -> RiskTier:
        if skill.frontmatter is None:
            return "ask"
        return skill.frontmatter.risk_policy.per_tool_overrides.get(
            tool_name, skill.frontmatter.risk_policy.default_tier
        )

    def _check_injected_enforcer(
        self, tool_name: str, declared_tier: RiskTier
    ) -> tuple[bool, str] | None:
        if self.safety_enforcer is None:
            return None
        fn = getattr(self.safety_enforcer, "check", None)
        if not callable(fn):
            return None
        try:
            result = fn(tool_name=tool_name, tier=declared_tier)
            if isinstance(result, tuple):
                return bool(result[0]), str(result[1])
            return bool(result), "enforcer"
        except Exception as exc:  # broad-except: failed; carrying on with the fallback
            log.warning("_check_risk: failed; carrying on with the fallback", exc_info=True)
            return False, f"enforcer error: {exc}"

    def _check_risk(
        self,
        skill: Skill,
        tool_name: str,
        tool_args: dict[str, Any],
        tool_obj: Any | None = None,
    ) -> tuple[bool, str]:
        """Returns (allowed, reason) for a skill-triggered tool call.

        Evaluates against the real ``Tool`` wrapped in :class:`_SkillBoundTool`
        so skill frontmatter can tighten a tool's tier but can never downgrade
        the tool's own static/dynamic tier or bypass ``requires_human_approval``.
        Fail-closed: ``block`` is always refused, and outside Bypass so are ``ask``
        (skills have no interactive approver) and fixed human-approval tools.
        """
        if skill.frontmatter is None:
            return False, "skill not parsed"
        declared_tier = self._declared_tier(skill, tool_name)

        enforcer_verdict = self._check_injected_enforcer(tool_name, declared_tier)
        if enforcer_verdict is not None and not enforcer_verdict[0]:
            return enforcer_verdict

        target_tool: Any = (
            _SkillBoundTool(tool_obj, declared_tier)
            if tool_obj is not None
            else _SkillDeclaredTool(name=tool_name, risk_tier=declared_tier)
        )

        evaluator = self._risk_evaluator()
        in_bypass = evaluator.bypass_permissions and bypass_counts()
        if not in_bypass and requires_human_approval(target_tool, tool_args):
            return (
                False,
                "risk_tier=ask (requires human approval; no interactive approver for skills)",
            )

        try:
            decision = evaluator.evaluate(target_tool, tool_args)
        except ActionBlocked as exc:
            return False, f"blocked: {exc.pattern}"
        except Exception as exc:  # noqa: BLE001
            log.warning(
                "skill-runner: risk evaluation failed for %s — refusing: %s",
                tool_name,
                exc,
            )
            return False, f"risk evaluation failed: {exc}"

        if decision.tier == "ask" and decision.approved_by != "whitelist" and not in_bypass:
            return False, "risk_tier=ask (no interactive approver for skills)"
        return True, f"risk_tier={decision.tier}"

    async def _publish(self, event: Any) -> None:
        if self.bus is None:
            return
        try:
            await self.bus.publish(event)
        except Exception as exc:  # noqa: BLE001
            log.debug("bus.publish failed: %s", exc)

    async def _fail_step_and_abort(
        self,
        *,
        trace_id: UUID,
        skill: Skill,
        idx: int,
        tool_name: str,
        tool_args: dict[str, Any],
        error: str,
        steps: list[dict[str, Any]],
        rendered: str,
        t_start: float,
    ) -> SkillResult:
        step = {
            "tool": tool_name,
            "args": tool_args,
            "success": False,
            "error": error,
        }
        steps.append(step)
        await self._publish(
            SkillStepExecuted(
                trace_id=trace_id,
                source_layer="skills",
                skill_name=skill.name,
                step_index=idx,
                tool_name=tool_name,
                success=False,
                error=error,
            )
        )
        await self._publish(
            SkillFailed(
                trace_id=trace_id,
                source_layer="skills",
                skill_name=skill.name,
                error=error,
                at_step=idx,
            )
        )
        return SkillResult(
            skill_name=skill.name,
            success=False,
            steps=tuple(steps),
            rendered_body=rendered,
            error=error,
            duration_ms=int((time.monotonic() - t_start) * 1000),
        )

    @staticmethod
    def _record_usage(
        skill_name: str,
        *,
        surface: str,
        outcome: str,
        duration_ms: int,
    ) -> None:
        from dodaios.skills.usage_ledger import record_skill_usage

        record_skill_usage(
            skill_name,
            surface=surface,
            outcome=outcome,
            duration_ms=duration_ms,
        )

    async def _execute_bound_tool(
        self,
        *,
        skill: Skill,
        tool_obj: Any,
        tool_name: str,
        tool_args: dict[str, Any],
        args: dict[str, Any],
        trace_id: UUID,
        trigger_hint: str,
    ) -> dict[str, Any]:
        declared_tier = self._declared_tier(skill, tool_name)
        bound = _SkillBoundTool(tool_obj, declared_tier)
        config_snapshot = {
            **(dict(skill.frontmatter.config) if skill.frontmatter is not None else {}),
            APPROVAL_SURFACE_KEY: UNATTENDED,
            "skill_name": skill.name,
            "trigger_source": trigger_hint,
        }
        try:
            executor = self._get_tool_executor()
            result = await executor.execute(
                cast(Any, bound),
                tool_args,
                user_utterance=str(args.get("utterance", "")),
                config_snapshot=config_snapshot,
                trace_id=trace_id,
                rationale=f"skill:{skill.name}",
            )
            return {
                "tool": tool_name,
                "args": tool_args,
                "success": result.success,
                "output": result.output,
                "error": result.error,
            }
        except Exception as exc:  # broad-except: failed; carrying on with the fallback
            log.warning("run: failed; carrying on with the fallback", exc_info=True)
            return {
                "tool": tool_name,
                "args": tool_args,
                "success": False,
                "error": f"{type(exc).__name__}: {exc}",
            }

    async def run(
        self,
        skill: Skill,
        args: dict[str, Any] | None = None,
    ) -> SkillResult:
        """Runs the skill (incl. tool calls routed through ``ToolExecutor``)."""
        args = args or {}
        trace_id = uuid4()
        trigger_hint = str(args.get("_trigger", "manual"))

        await self._publish(
            SkillStarted(
                trace_id=trace_id,
                source_layer="skills",
                skill_name=skill.name,
                trigger_type=trigger_hint,
            )
        )
        t_start = time.monotonic()

        if skill.frontmatter is None:
            err = skill.error or "skill not parsed"
            await self._publish(
                SkillFailed(
                    trace_id=trace_id,
                    source_layer="skills",
                    skill_name=skill.name,
                    error=err,
                )
            )
            dur = int((time.monotonic() - t_start) * 1000)
            self._record_usage(skill.name, surface=trigger_hint, outcome="error", duration_ms=dur)
            return SkillResult(
                skill_name=skill.name,
                success=False,
                error=err,
                duration_ms=dur,
            )

        render_ctx = self._build_render_context(skill, extra_context=args)
        rendered = self.render(skill, extra_context=args)
        # Parse TOOL: lines from the RAW skill body BEFORE Jinja rendering so
        # interpolated variables can never synthesize executable TOOL: lines.
        directives = _parse_raw_tool_directives(skill.body)
        steps: list[dict[str, Any]] = []
        unresolved_tools: list[str] = []

        for idx, directive in enumerate(directives):
            tool_name = directive.name
            if directive.error is not None or directive.args_template is None:
                res = await self._fail_step_and_abort(
                    trace_id=trace_id,
                    skill=skill,
                    idx=idx,
                    tool_name=tool_name,
                    tool_args={},
                    error=directive.error or "invalid TOOL: directive",
                    steps=steps,
                    rendered=rendered,
                    t_start=t_start,
                )
                self._record_usage(
                    skill.name, surface=trigger_hint, outcome="error", duration_ms=res.duration_ms
                )
                return res

            tool_args = self._render_args_tree(directive.args_template, render_ctx, skill.name)
            tool_obj = await self._resolve_tool(tool_name)
            allowed, reason = self._check_risk(skill, tool_name, tool_args, tool_obj=tool_obj)
            if not allowed:
                res = await self._fail_step_and_abort(
                    trace_id=trace_id,
                    skill=skill,
                    idx=idx,
                    tool_name=tool_name,
                    tool_args=tool_args,
                    error=f"risk_tier denied: {reason}",
                    steps=steps,
                    rendered=rendered,
                    t_start=t_start,
                )
                self._record_usage(
                    skill.name, surface=trigger_hint, outcome="denied", duration_ms=res.duration_ms
                )
                return res

            if tool_obj is None:
                unresolved_tools.append(tool_name)
                step = {
                    "tool": tool_name,
                    "args": tool_args,
                    "success": False,
                    "error": f"tool '{tool_name}' not found",
                }
                steps.append(step)
                await self._publish(
                    SkillStepExecuted(
                        trace_id=trace_id,
                        source_layer="skills",
                        skill_name=skill.name,
                        step_index=idx,
                        tool_name=tool_name,
                        success=False,
                        error=step["error"],
                    )
                )
                continue

            step_start = time.monotonic()
            step = await self._execute_bound_tool(
                skill=skill,
                tool_obj=tool_obj,
                tool_name=tool_name,
                tool_args=tool_args,
                args=args,
                trace_id=trace_id,
                trigger_hint=trigger_hint,
            )
            step_duration = int((time.monotonic() - step_start) * 1000)
            steps.append(step)
            await self._publish(
                SkillStepExecuted(
                    trace_id=trace_id,
                    source_layer="skills",
                    skill_name=skill.name,
                    step_index=idx,
                    tool_name=tool_name,
                    success=bool(step["success"]),
                    duration_ms=step_duration,
                    error=step.get("error"),
                )
            )

        duration_ms = int((time.monotonic() - t_start) * 1000)
        overall_success = all(s["success"] for s in steps) if steps else True
        failure_error: str | None = None
        if not overall_success:
            if unresolved_tools:
                failure_error = "unresolvable tools: " + ", ".join(unresolved_tools)
            else:
                failure_error = "step failure"
        if overall_success:
            await self._publish(
                SkillCompleted(
                    trace_id=trace_id,
                    source_layer="skills",
                    skill_name=skill.name,
                    duration_ms=duration_ms,
                    steps_count=len(steps),
                )
            )
        else:
            await self._publish(
                SkillFailed(
                    trace_id=trace_id,
                    source_layer="skills",
                    skill_name=skill.name,
                    error=failure_error or "one or more steps failed",
                )
            )
        self._record_usage(
            skill.name,
            surface=trigger_hint,
            outcome="ok" if overall_success else "error",
            duration_ms=duration_ms,
        )
        return SkillResult(
            skill_name=skill.name,
            success=overall_success,
            steps=tuple(steps),
            rendered_body=rendered,
            error=failure_error,
            duration_ms=duration_ms,
        )
