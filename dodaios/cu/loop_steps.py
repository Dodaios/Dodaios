"""Phase functions of the Computer-Use v2 mission loop.

``dodaios.cu.engine.run_cu_loop`` drives the user's real mouse and keyboard. It
used to be one 1,000-line function; it is now a thin orchestrator that calls the
phases below in a fixed order, one mission step at a time:

    perceive -> check_progress -> decide -> act_batch

The phases share one small mutable :class:`Mission` (the counters and history of
the run) and, per step, one :class:`Perception` (what the model saw). The split
changes no behavior: every await, check and side effect runs in the same order as
before, and every check that guards an action still runs directly before that
action (the order inside :func:`act_batch` is: cancel poll, one-pointer rule,
coordinate resolve, display-layout check, idempotency ledger, foreground check,
then the dispatch).

Two rules keep this module honest:

* Every name that tests (or the rig) replace on ``dodaios.cu.engine`` is read as
  ``eng.<name>`` at call time, never copied at import time. The seams are the
  capture and probe functions, ``_dispatch_tool``, the permission guard, the
  judge and the limits.
* A phase never ends the mission by itself. It sets ``Mission.flow``: ``FINISHED``
  after a final result was yielded (``Mission.final`` does that), ``NEXT_STEP``
  to skip the rest of the step, or leaves it at ``GO``. ``Batch.halt`` ends the
  action batch of this step early and goes back to perception.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

import dodaios.cu.engine as eng
from dodaios.core.protocols import CancelToken, HarnessResult, HarnessTask, ImageBlock
from dodaios.cu.capture import Frame
from dodaios.cu.geometry import CoordinateConvention, MonitorInfo

# The engine's logger, so records keep their name (``dodaios.cu.engine``).
log = logging.getLogger("dodaios.cu.engine")

#: ``Mission.flow`` values. ``GO``: carry on with the step. ``NEXT_STEP``: skip the
#: rest of this step (a ``continue`` of the old loop). ``FINISHED``: a final result
#: was yielded, the orchestrator returns.
GO = "go"
NEXT_STEP = "next_step"
FINISHED = "finished"

_POINTER_KINDS = ("click", "click_element", "drag", "scroll")
_INPUT_KINDS = ("click", "click_element", "drag", "scroll", "type", "key")


@dataclass(frozen=True)
class Settings:
    """Run knobs read once from the context after the start checks."""

    max_steps: int
    monitor_policy: str
    main_monitor: str
    capture_scope: str
    normalize_window: bool
    coordinate_space: str
    settle_scale: float
    strict_verify: bool
    image_cfg: eng._ImageCfg


@dataclass
class Perception:
    """What the model saw this step, plus the identity the actions are bound to."""

    frame: Frame
    monitor: MonitorInfo
    labels: list[str]
    field_hint: str
    handoff: str | None
    clickables: list[Any]
    topology: Any
    #: Re-baselined inside a batch after same-app churn that our own action caused.
    window_signature: tuple[Any, ...]
    window_title: str = ""


@dataclass
class Batch:
    """State of one model reply's action list."""

    pointer_used: bool = False
    batch_acted: bool = False  # any executed action invalidates the step frame
    #: An input action of THIS batch already ran: gates the same-app re-baseline.
    acted_since_capture: bool = False
    halt: bool = False  # stop the batch, go back to perception


@dataclass
class Mission:
    """Counters and history shared by the phases of one mission."""

    ctx: Any
    goal: str
    cancel_token: CancelToken | None
    t_start: int
    output_language: str | None
    trace_id: Any
    bus: Any
    profiler: eng._Profiler
    ledger: eng.ActionLedger
    prior_missions: str
    cfg: Settings = field(init=False)
    history: list[str] = field(default_factory=list)
    step_idx: int = 0
    consecutive_failures: int = 0
    llm_failures: int = 0
    done_rejects: int = 0
    guard_hits: int = 0
    observe_failures: int = 0
    prev_thumb: bytes | None = None
    fruitless_steps: int = 0  # steps with zero successful actions on an unchanged screen
    last_step_had_success: bool = False
    last_step_waited: bool = False  # the previous step deliberately waited
    stalled_waits: int = 0  # consecutive waits that changed nothing on screen
    total_wait_s: float = 0.0  # deliberate waiting spent so far (patience budget)
    need_normalize: bool = False
    flow: str = GO
    perception: Perception | None = None
    actions: list[dict[str, Any]] = field(default_factory=list)
    convention: CoordinateConvention | None = None
    local_only: bool = False
    last_reply_provider: str = ""
    last_reply_model: str | None = None

    def final(self, stdout: str = "", stderr: str = "", exit_code: int = 0) -> HarnessResult:
        """The one terminal result. Marks the mission finished."""
        profile = self.profiler.summary(self.step_idx, self.t_start)
        log.info(profile.rstrip())
        self.flow = FINISHED
        return HarnessResult(
            stdout=stdout,
            stderr=stderr + profile,
            exit_code=exit_code,
            duration_ms=(time.time_ns() - self.t_start) // 1_000_000,
            is_final=True,
        )

    @staticmethod
    def progress(msg: str) -> HarnessResult:
        return HarnessResult(stdout=msg + "\n", is_final=False)

    def note(self, msg: str) -> HarnessResult:
        """History line + log + progress chunk, in that order."""
        self.history.append(msg)
        log.info("[cu] %s", msg)
        return self.progress(f"[cu] {msg}")


def _recent_missions_context() -> str:
    # Follow-up context (BUG-105): a mission starts blind to the conversation,
    # so a corrective goal ("do it in my Chrome browser") used to launch an
    # operator that knew nothing about the task it was correcting — it opened
    # Chrome on a stale tab and declared success. The run registry records
    # every mission of this process regardless of launch route (voice fast
    # path, tool-brain, REST/CLI), so the recently finished tail is the
    # route-agnostic memory of "what we were just doing". Read once at
    # mission start (the live registry already lists THIS run as active and
    # is excluded); decide-prompt only — the done-judge keeps verifying
    # strictly against the goal, never against prior missions' outcomes.
    try:
        from dodaios.harness import cu_run_registry  # noqa: PLC0415

        return cu_run_registry.recent_runs_context()
    except Exception:  # noqa: BLE001 — context is best-effort, never mission-fatal
        return ""


def new_mission(
    task: HarnessTask,
    ctx: Any,
    cancel_token: CancelToken | None,
) -> Mission:
    """Start-of-mission state, read in the order the old loop read it."""
    t_start = time.time_ns()
    goal = task.prompt
    output_language = (getattr(task, "env", None) or {}).get(
        eng._OUTPUT_LANGUAGE_ENV_KEY,
    ) or None
    trace_id = uuid4()  # correlates every tool dispatch of this mission
    bus = getattr(ctx, "bus", None)
    profiler = eng._Profiler(bus)
    ledger = eng.ActionLedger()
    return Mission(
        ctx=ctx,
        goal=goal,
        cancel_token=cancel_token,
        t_start=t_start,
        output_language=output_language,
        trace_id=trace_id,
        bus=bus,
        profiler=profiler,
        ledger=ledger,
        prior_missions=_recent_missions_context(),
        local_only=eng._is_local_only_mission(task, ctx),
    )


def declare_dpi_awareness() -> None:
    """Windows: declare the process PER_MONITOR_AWARE_V2 before any geometry is read.

    Idempotent no-op elsewhere / on later calls. The thread pin in input_space()
    remains the per-call enforcement; the declaration keeps window rects and
    monitor metrics un-virtualized process-wide.
    """
    try:
        from dodaios.core.win32_dpi import ensure_dpi_awareness  # noqa: PLC0415

        ensure_dpi_awareness()
    except Exception:  # noqa: BLE001 — declaration is best-effort
        log.debug("[cu] DPI awareness declaration failed", exc_info=True)


def read_settings(ctx: Any, bus: Any) -> Settings:
    """The run knobs of the context (read once, after the wayland and DPI steps)."""
    max_steps = max(25, int(getattr(ctx, "step_budget", 100)))
    monitor_policy = str(getattr(ctx, "monitor", "primary") or "primary")
    main_monitor = str(getattr(ctx, "main_monitor", "primary") or "primary")
    capture_scope = str(getattr(ctx, "capture_scope", "window") or "window")
    # DEFAULT OFF: the restore/maximize animation visibly "zooms" open windows
    # and rearranges the user's layout uninvited (maintainer complaint
    # 2026-07-02); window-scoped capture covers the grounding need untouched.
    normalize_window = bool(getattr(ctx, "normalize_window", False))
    coordinate_space = str(getattr(ctx, "coordinate_space", "auto") or "auto")
    # NOTE: no `or 1.0` here — a configured 0 means "no settle waits" (tests,
    # speed runs) and must be honored, not silently coerced back to 1.0.
    raw_settle = getattr(ctx, "settle_scale", None)
    settle_scale = 1.0 if raw_settle is None else float(raw_settle)
    strict_verify = bool(getattr(ctx, "strict_verify", True))
    image_cfg = eng._ImageCfg(
        max_dimension=int(getattr(ctx, "image_max_dimension", 1366) or 1366),
        # A context without an EventBus has no flight-recorder consumer (unit
        # tests, isolated rigs, headless embeddings). Synchronously writing a
        # never-referenced JPEG there only adds disk/antivirus latency. Live
        # app contexts keep the exact existing recorder path and semantics.
        blob_dir=(eng.flight_recorder_dir() / "blobs" if bus is not None else None),
    )
    return Settings(
        max_steps=max_steps,
        monitor_policy=monitor_policy,
        main_monitor=main_monitor,
        capture_scope=capture_scope,
        normalize_window=normalize_window,
        coordinate_space=coordinate_space,
        settle_scale=settle_scale,
        strict_verify=strict_verify,
        image_cfg=image_cfg,
    )


# ---------------------------------------------------------------------------
# Phase 1: perceive
# ---------------------------------------------------------------------------


async def _normalize_target_window() -> None:
    # Normalize the work surface before the first frame and again after every
    # focus change (open_app / switch_window): professional computer-use
    # harnesses never pixel-ground on a small window floating in a big desktop
    # (see dodaios.platform.window_state.normalize_foreground_window).
    try:
        from dodaios.platform import window_state  # noqa: PLC0415

        normalized, norm_msg = await asyncio.to_thread(
            window_state.normalize_foreground_window,
        )
        if normalized:
            log.info("[cu] normalized target window: %s", norm_msg)
    except Exception:  # noqa: BLE001 — normalize is best-effort
        log.debug("[cu] window normalize failed", exc_info=True)


async def _observe_screen(m: Mission) -> Perception:
    """One stable frame plus the foreground identity it is bound to.

    Raises when the observation cannot be trusted (no display, display layout or
    foreground window changed mid-capture, no window identity): the caller counts
    that as a flaky capture.
    """
    cfg = m.cfg
    captured_displays = await asyncio.to_thread(eng.list_monitors)
    if not captured_displays:
        raise RuntimeError(
            "no physical displays are available for Computer-Use",
        )
    captured_topology = eng.monitor_topology_signature(captured_displays)
    pre_capture_target = await asyncio.to_thread(eng.read_foreground_target)
    pre_capture_window_signature = pre_capture_target.signature

    def capture_identity_guard(
        expected: tuple[Any, ...] = pre_capture_window_signature,
    ) -> bool:
        # Same-app tolerant: a dropdown/sheet flipping the frontmost
        # layer-0 window mid-grab (macOS) does not invalidate the
        # capture — the stability loop delivers the settled frame and
        # the ACTION baseline is re-read after capture anyway. Only a
        # cross-app takeover aborts the observation.
        return eng.foreground_matches_or_same_app(expected)

    monitor = await asyncio.to_thread(
        eng.select_capture_target,
        cfg.monitor_policy,
        main_monitor=cfg.main_monitor,
        scope=cfg.capture_scope,
    )
    frame_coro = asyncio.to_thread(
        eng.capture_stable_frame,
        monitor,
        max_dimension=cfg.image_cfg.max_dimension,
        blob_dir=cfg.image_cfg.blob_dir,
        capture_guard=capture_identity_guard,
    )
    snapshot_coro = eng.foreground_ui_snapshot(
        observation_guard=capture_identity_guard,
    )
    frame, (labels, field_hint, handoff, clickables) = await asyncio.wait_for(
        asyncio.gather(frame_coro, snapshot_coro),
        timeout=eng._OBSERVE_TIMEOUT_S,
    )
    if captured_topology:
        live_topology = eng.monitor_topology_signature(
            await asyncio.to_thread(eng.list_monitors),
        )
        if live_topology != captured_topology:
            raise RuntimeError(
                "display topology changed during capture; retrying with fresh geometry"
            )
    captured_target = await asyncio.to_thread(eng.read_foreground_target)
    captured_window = captured_target.window
    captured_window_rect = captured_target.rect
    captured_window_signature = captured_target.signature
    if captured_window_signature[0] == "none":
        raise RuntimeError(
            "foreground window identity is unavailable; refusing unbound Computer-Use input"
        )
    if captured_window_signature != pre_capture_window_signature and not (
        eng.signatures_same_app(
            pre_capture_window_signature,
            captured_window_signature,
        )
    ):
        raise RuntimeError("foreground window changed during capture; retrying with a fresh frame")
    if monitor.window_handle is not None and (
        captured_window is None
        or captured_window.handle != monitor.window_handle
        or captured_window_rect
        != (
            monitor.left,
            monitor.top,
            monitor.width,
            monitor.height,
        )
    ):
        raise RuntimeError("foreground window changed during capture; retrying with a fresh frame")
    return Perception(
        frame=frame,
        monitor=monitor,
        labels=labels,
        field_hint=field_hint,
        handoff=handoff,
        clickables=clickables,
        topology=captured_topology,
        window_signature=captured_window_signature,
    )


async def _handle_observe_failure(m: Mission, exc: Exception) -> AsyncIterator[HarnessResult]:
    # A Screen Recording refusal (ScreenCaptureRefused, "[permission_needed:..."
    # agent text) is not flaky capture: retrying it only re-asks the OS and
    # burns the budget. It ends the mission as blocked_permission, exactly
    # like a dispatch-time refusal, so the person gets the sentence and a
    # Retry instead of "I couldn't see the screen".
    blocked_sentence = eng._permission_block(str(exc))
    if blocked_sentence is not None:
        log.info(
            "[cu] step %d: perception refused (%s)",
            m.step_idx,
            eng.CU_REASON_BLOCKED_PERMISSION,
        )
        yield m.final(
            stderr=(
                f"[cu] {eng.CU_REASON_BLOCKED_PERMISSION} at step-{m.step_idx}: "
                f"{blocked_sentence}\n"
            ),
            exit_code=eng._EXIT_TOOL,
        )
        return
    m.observe_failures += 1
    log.warning("[cu] observe failed (step %d): %s", m.step_idx, exc)
    if m.observe_failures > eng._MAX_OBSERVE_FAILURES:
        yield m.final(
            stderr=f"[cu] cannot see the screen: {exc}\n",
            exit_code=eng._EXIT_OBSERVE,
        )
        return
    # A busy desktop is the common cause (the foreground flips while a
    # page finishes loading or an installer opens its next window).
    # Give it a beat instead of re-probing straight back into the same
    # churn — an instant retry burns the whole budget in ~2 s (AU-16).
    await asyncio.sleep(eng._OBSERVE_RETRY_BACKOFF_S * m.cfg.settle_scale)
    m.flow = NEXT_STEP


async def perceive(m: Mission) -> AsyncIterator[HarnessResult]:
    """Capture the screen. Sets ``m.perception``; ends or skips the step on failure."""
    t0 = time.monotonic()
    if m.need_normalize:
        m.need_normalize = False
        await _normalize_target_window()
    try:
        p = await _observe_screen(m)
    except Exception as exc:  # noqa: BLE001 — capture is inherently flaky
        async for chunk in _handle_observe_failure(m, exc):
            yield chunk
        return
    m.observe_failures = 0
    p.window_title = eng._foreground_title()
    await eng._publish_observation(m.bus, p.frame, p.window_title)
    m.profiler.add("observe", t0, m.step_idx)
    m.perception = p

    # Human-handoff screens (login / 2FA / CAPTCHA): the agent must never
    # type a secret it does not hold — stop with a speakable reason.
    if p.handoff is not None:
        yield m.final(
            stderr=(
                f"[cu] fail at step-{m.step_idx}: the screen is asking for "
                f"{p.handoff} — please complete that yourself, then ask me "
                "again.\n"
            ),
            exit_code=eng._EXIT_FAIL,
        )


# ---------------------------------------------------------------------------
# Phase 2: no-progress guard
# ---------------------------------------------------------------------------


async def check_progress(m: Mission, p: Perception) -> AsyncIterator[HarnessResult]:
    """Stop when several steps in a row achieved nothing on a screen that never changed.

    The goal may in fact be met, so the judge looks once before the verdict.

    A step that DELIBERATELY waited is exempt (AU-16). Waiting for a page
    to load, a download to finish or an installer to run looks EXACTLY
    like being stuck, so counting it here killed patient, correct work
    after three steps. Patience still has to terminate, so no-change
    waits accumulate on their own counter (and on the time budget spent
    in the wait action itself); any visible change resets both.
    """
    screen_unchanged = m.prev_thumb is not None and eng.thumbs_similar(m.prev_thumb, p.frame.thumb)
    if screen_unchanged and not m.last_step_had_success and not m.last_step_waited:
        m.fruitless_steps += 1
    else:
        m.fruitless_steps = 0
    if not screen_unchanged:
        m.stalled_waits = 0
    elif m.last_step_waited:
        m.stalled_waits += 1
    m.prev_thumb = p.frame.thumb
    m.last_step_had_success = False
    m.last_step_waited = False
    if m.fruitless_steps < eng._STUCK_FRAMES and m.stalled_waits < eng._MAX_STALLED_WAITS:
        return
    done, proof = await eng._judge_done(
        m.ctx,
        m.goal,
        p.monitor,
        m.cfg.image_cfg,
        m.output_language,
        frame=p.frame,  # captured this step; the screen is unchanged
        history=m.history,
        labels=p.labels,
        window_title=p.window_title,
        field_hint=p.field_hint,
        local_only=m.local_only,
    )
    if done:
        yield m.final(
            stdout=f"[cu] done (verified: {proof})\n",
            exit_code=eng._EXIT_OK,
        )
        return
    # Name the last real attempts: a bare "no progress" invites
    # the voice layer to invent a cause (live run 2026-07-18:
    # "the unsubscribe link did not work" was never attempted —
    # the mission died scrolling).
    recent = "; ".join(h[:140] for h in m.history[-2:])
    cause = (
        f"I waited {m.stalled_waits} times in a row and nothing on screen moved"
        if m.stalled_waits >= eng._MAX_STALLED_WAITS
        else "the screen has not changed despite my actions"
    )
    yield m.final(
        stderr=(
            f"[cu] fail at step-{m.step_idx}: no progress — {cause}."
            + (f" Last attempts: {recent}" if recent else "")
            + "\n"
        ),
        exit_code=eng._EXIT_FAIL,
    )


# ---------------------------------------------------------------------------
# Phase 3: decide
# ---------------------------------------------------------------------------


def _prompt_builder(
    m: Mission,
    p: Perception,
    conventions_used: dict[str, CoordinateConvention],
) -> Any:
    """The ``build_prompt`` callback of the vision brain, bound to THIS step's perception."""

    def build_prompt(provider: str, brain: Any) -> tuple[str, str]:
        convention = eng.conv_mod.resolve_convention(
            provider,
            brain,
            config_override=m.cfg.coordinate_space,
        )
        conventions_used[provider] = convention
        system = (
            eng._SYSTEM_BASE
            + eng.conv_mod.coordinate_prompt_block(
                convention,
                p.frame.image_width,
                p.frame.image_height,
            )
            + "\n\n"
            + eng.conv_mod.action_grammar_block()
        )
        lines = [f"GOAL: {m.goal}"]
        if m.prior_missions:
            lines.append(
                "EARLIER DESKTOP MISSIONS of this conversation (context "
                "only — they already finished; use them to resolve what "
                "an elliptical GOAL refers to, do NOT redo them):\n" + m.prior_missions,
            )
        if p.window_title:
            from dodaios.cu.text_sanitize import sanitize_window_title  # noqa: PLC0415

            safe_title = sanitize_window_title(p.window_title)
            if safe_title:
                lines.append(f"FOREGROUND WINDOW: {safe_title}")
        if p.labels:
            lines.append("CLICKABLE ELEMENTS: " + ", ".join(p.labels))
        if p.field_hint:
            lines.append(p.field_hint.strip())
        tail = m.history[-eng._HISTORY_TAIL :]
        lines.append(
            "PREVIOUS STEPS:\n" + ("\n".join(tail) if tail else "(none)"),
        )
        if not p.frame.stable:
            lines.append(
                "NOTE: the screen was still changing when this screenshot "
                "was captured — verify carefully before acting.",
            )
        lines.append("Reply with the JSON action(s) only.")
        return system, "\n\n".join(lines)

    return build_prompt


async def decide(m: Mission, p: Perception) -> AsyncIterator[HarnessResult]:
    """Ask the model for the next action(s). Sets ``m.actions`` and ``m.convention``."""
    t0 = time.monotonic()
    conventions_used: dict[str, CoordinateConvention] = {}
    image = ImageBlock(
        mime="image/jpeg",
        data_b64=base64.b64encode(p.frame.jpeg).decode("ascii"),
        source_hash=p.frame.sha256,
    )
    try:
        reply = await eng.call_vision_brain(
            m.ctx.brain_manager,
            build_prompt=_prompt_builder(m, p, conventions_used),
            images=[image],
            max_tokens=eng._DECIDE_MAX_TOKENS,
            early_stop_json=True,
            local_only=m.local_only,
        )
        m.last_reply_provider = reply.provider
        m.last_reply_model = reply.model
        log.info(
            "[cu] step %d decide brain=%s(%s) local_only=%s",
            m.step_idx,
            reply.provider,
            reply.model or "provider default",
            m.local_only,
        )
    except eng.CUNoVisionProviderError as exc:
        yield m.final(
            stderr=f"[cu] no screen-capable model reachable: {exc}\n",
            exit_code=eng._EXIT_NO_PROVIDER,
        )
        return
    except Exception as exc:  # noqa: BLE001 — transient brain failure
        m.llm_failures += 1
        log.warning("[cu] brain call failed (step %d): %s", m.step_idx, exc)
        if m.llm_failures >= eng._MAX_LLM_FAILURES:
            yield m.final(
                stderr=f"[cu] the screen-control model kept failing: {exc}\n",
                exit_code=eng._EXIT_PARSE,
            )
            return
        m.history.append(f"step {m.step_idx}: (model call failed — retrying)")
        m.flow = NEXT_STEP
        return
    m.profiler.add("think", t0, m.step_idx)

    try:
        actions = eng.conv_mod.parse_actions(reply.text)
    except eng.conv_mod.ActionParseError as exc:
        m.llm_failures += 1
        log.info("[cu] unparseable model reply (step %d): %s", m.step_idx, exc)
        if m.llm_failures >= eng._MAX_LLM_FAILURES:
            yield m.final(
                stderr=(
                    f"[cu] could not get a valid screen-control response from the model: {exc}\n"
                ),
                exit_code=eng._EXIT_PARSE,
            )
            return
        m.history.append(
            f"step {m.step_idx}: (reply was not a valid action — reply with "
            "the JSON action object only)",
        )
        m.flow = NEXT_STEP
        return
    m.llm_failures = 0
    m.actions = actions
    m.convention = conventions_used.get(
        reply.provider,
        eng.conv_mod.resolve_convention(
            reply.provider,
            None,
            config_override=m.cfg.coordinate_space,
        ),
    )


# ---------------------------------------------------------------------------
# Phase 4: act + verify
# ---------------------------------------------------------------------------


async def _judge_claimed_done(m: Mission, p: Perception, b: Batch) -> AsyncIterator[HarnessResult]:
    """The model said ``done``: only a verified goal ends the mission as success."""
    done, proof = await eng._judge_done(
        m.ctx,
        m.goal,
        p.monitor,
        m.cfg.image_cfg,
        m.output_language,
        # No action ran since perception -> the screen IS the
        # frame the model called done on; judge that evidence
        # directly instead of paying a second stability capture.
        frame=None if b.batch_acted else p.frame,
        history=m.history,
        labels=p.labels,
        window_title=p.window_title,
        field_hint=p.field_hint,
        local_only=m.local_only,
    )
    log.info(
        "[cu] step %d judge done=%s proof=%s window=%s labels=%d",
        m.step_idx,
        done,
        eng._redact_proof(proof),
        eng._redact_proof(p.window_title or "", 80),
        len(p.labels or []),
    )
    if done:
        yield m.final(
            stdout=f"[cu] done (verified: {proof})\n",
            exit_code=eng._EXIT_OK,
        )
        return
    m.done_rejects += 1
    if m.done_rejects >= eng._MAX_DONE_REJECTS:
        yield m.final(
            stderr=(
                f"[cu] fail at step-{m.step_idx}: the goal could not "
                "be verified as achieved on screen" + (f" ({proof})" if proof else "") + ".\n"
            ),
            exit_code=eng._EXIT_FAIL,
        )
        return
    yield m.note(
        f"step {m.step_idx}: done REJECTED by the verifier"
        + (f" — {proof}" if proof else "")
        + " — keep working toward visible proof"
    )


def _resolve_target(
    m: Mission,
    p: Perception,
    action: dict[str, Any],
    kind: str,
) -> tuple[dict[str, Any], tuple[int, int] | None]:
    """Map the model's coordinates through THIS frame's mapper (no awaits)."""
    assert m.convention is not None
    convention = m.convention
    monitor = p.monitor
    resolved_xy: tuple[int, int] | None = None
    if kind == "click":
        resolved_xy = p.frame.mapper.model_to_screen(
            action["x"],
            action["y"],
            convention,
        )
        # Element anchoring: a point INSIDE a clickable element snaps
        # to that element's center (smallest containing rect, capped
        # against container traps) — the model only has to point
        # anywhere inside the right control, its residual 1-3%
        # pointing error stops mattering. Zero added latency: the
        # rects ride the snapshot already captured in parallel.
        snapped = eng.snap_point_to_element(
            resolved_xy[0],
            resolved_xy[1],
            p.clickables,
            capture_area=monitor.width * monitor.height,
            capture_rect=(
                monitor.left,
                monitor.top,
                monitor.width,
                monitor.height,
            ),
        )
        if snapped is not None:
            sx2, sy2, snap_label = snapped
            if (sx2, sy2) != resolved_xy:
                log.info(
                    "[cu] click (%d,%d) anchored to element center (%d,%d)%s",
                    resolved_xy[0],
                    resolved_xy[1],
                    sx2,
                    sy2,
                    f" '{snap_label[:40]}'" if snap_label else "",
                )
            resolved_xy = (sx2, sy2)
    elif kind == "drag":
        resolved_xy = p.frame.mapper.model_to_screen(
            action["x"],
            action["y"],
            convention,
        )
    elif kind == "scroll":
        if "x" in action:
            sx, sy = p.frame.mapper.model_to_screen(
                action["x"],
                action["y"],
                convention,
            )
        else:
            # A stale cursor can sit on a different monitor. Ground a
            # coordinate-less scroll in the center of the window or
            # monitor that THIS screenshot represents.
            sx = monitor.left + max(0, monitor.width) // 2
            sy = monitor.top + max(0, monitor.height) // 2
        action = {**action, "x": sx, "y": sy}
    return action, resolved_xy


async def _pre_action_checks(
    m: Mission,
    p: Perception,
    b: Batch,
    action: dict[str, Any],
    kind: str,
    resolved_xy: tuple[int, int] | None,
) -> AsyncIterator[HarnessResult]:
    """The guards that run directly before the dispatch of ``action``.

    Order: display layout (pointer actions), idempotency ledger, foreground window
    (every input action). A refusal sets ``b.halt`` (or finishes the mission).
    """
    # -- idempotency ledger -----------------------------------------
    if kind in _POINTER_KINDS and p.topology:
        live_topology = eng.monitor_topology_signature(
            await asyncio.to_thread(eng.list_monitors),
        )
        if live_topology != p.topology:
            yield m.note(
                f"step {m.step_idx}: {eng._summarize_action(action)} REFUSED — "
                "the display layout changed after the screenshot; "
                "capturing fresh geometry before any pointer action."
            )
            b.halt = True
            return

    if m.ledger.is_duplicate(action, p.frame.thumb, resolved_xy=resolved_xy):
        m.guard_hits += 1
        yield m.note(
            f"step {m.step_idx}: {eng._summarize_action(action)} REFUSED — "
            "this exact action already ran on this unchanged screen; "
            "the screen did not react. Choose a DIFFERENT action."
        )
        if m.guard_hits >= eng._MAX_GUARD_HITS:
            yield m.final(
                stderr=(
                    f"[cu] fail at step-{m.step_idx}: I kept trying the "
                    "same action without any effect on screen.\n"
                ),
                exit_code=eng._EXIT_FAIL,
            )
            return
        b.halt = True  # re-perceive
        return

    if kind in _INPUT_KINDS:
        live_signature = await eng._live_window_state_signature()
        if live_signature != p.window_signature:
            if b.acted_since_capture and eng.signatures_same_app(
                p.window_signature,
                live_signature,
            ):
                # Same app, different frontmost window, AFTER one of
                # our own actions: the expected consequence of that
                # action (macOS: a click into the address bar makes
                # the suggestions dropdown the frontmost layer-0
                # window). Refusing here broke every click->type
                # batch (live incident 2026-07-20). Re-baseline so
                # the rest of the batch lands where the model
                # intended; a CROSS-APP steal still breaks the batch,
                # and before the FIRST action the check stays strict.
                log.debug(
                    "[cu] same-app foreground churn after own action "
                    "— re-baselining window signature",
                )
                p.window_signature = live_signature
            else:
                yield m.note(
                    f"step {m.step_idx}: {eng._summarize_action(action)} REFUSED — "
                    "the foreground window changed after the screenshot; "
                    "capturing a fresh frame before acting."
                )
                b.halt = True


async def _retry_refined_click(
    m: Mission,
    p: Perception,
    b: Batch,
    action: dict[str, Any],
    xy: tuple[int, int],
    ok: bool,
    detail: str,
) -> tuple[bool, str]:
    """Coarse-to-fine rescue (miss path only): ONE retry at a zoom-refined point.

    Re-grounds the target inside a native-resolution zoom crop. This is the step
    behind the ScreenSpot-Pro zoom gains; the happy path never pays for it. Sets
    ``b.halt`` (and returns early) when the foreground window or the display layout
    changed since the first click.
    """
    refined = await eng._zoom_refine_point(
        m.ctx,
        p.frame,
        *xy,
        goal=m.goal,
        target=str(action.get("target", "")),
        expected_window_signature=p.window_signature,
        local_only=m.local_only,
    )
    if not (refined is not None and (abs(refined[0] - xy[0]) > 12 or abs(refined[1] - xy[1]) > 12)):
        return ok, detail
    log.info(
        "[cu] zoom refine: retrying click at (%d,%d) after miss at (%d,%d)",
        refined[0],
        refined[1],
        *xy,
    )
    pre2 = await asyncio.to_thread(
        eng.grab_visual_probe,
        p.monitor.bbox,
        point=refined,
        radius=eng._EFFECT_CROP_RADIUS,
    )
    if (
        not eng._signature_still_valid(
            await eng._live_window_state_signature(),
            p.window_signature,
        )
        or eng.monitor_topology_signature(
            await asyncio.to_thread(eng.list_monitors),
        )
        != p.topology
    ):
        m.history.append(
            f"step {m.step_idx}: zoom-refined click REFUSED — "
            "the foreground window or display layout changed; "
            "capturing a fresh frame before retrying."
        )
        b.halt = True
        return ok, detail
    ok2, detail2 = await eng._dispatch_tool(
        m.ctx,
        "click",
        {
            "x": refined[0],
            "y": refined[1],
            "button": action["button"],
            "double": action["double"],
            "_expected_window_signature": (p.window_signature),
        },
        m.trace_id,
    )
    if not ok2 and eng._permission_block(detail2) is not None:
        # The retry was refused by the permission or
        # consent guard (a dialog opened after the first
        # click): end the mission now instead of paying
        # another model call to find out.
        ok = False
        detail = detail2
    if ok2:
        m.ledger.record(action, p.frame.thumb, resolved_xy=refined)
        (
            _post2,
            _local_same2,
            _global_changed2,
            effect_confirmed2,
        ) = await eng._wait_for_visual_effect(
            pre2,
            p.monitor,
            timeout_s=(eng._EFFECT_SETTLE_S * m.cfg.settle_scale),
            point=refined,
        )
        if effect_confirmed2 is True:
            ok = True
            detail = f"{detail2} (zoom-refined retry after a verified miss)"
    return ok, detail


async def _exec_click(
    m: Mission,
    p: Perception,
    b: Batch,
    action: dict[str, Any],
    resolved_xy: tuple[int, int] | None,
    t0: float,
) -> tuple[bool, str]:
    assert resolved_xy is not None
    b.pointer_used = True
    pre = await asyncio.to_thread(
        eng.grab_visual_probe,
        p.monitor.bbox,
        point=resolved_xy,
        radius=eng._EFFECT_CROP_RADIUS,
    )
    ok, detail = await eng._dispatch_tool(
        m.ctx,
        "click",
        {
            "x": resolved_xy[0],
            "y": resolved_xy[1],
            "button": action["button"],
            "double": action["double"],
            "_expected_window_signature": p.window_signature,
        },
        m.trace_id,
    )
    m.profiler.add("act", t0, m.step_idx)
    t0 = time.monotonic()
    if ok:
        m.ledger.record(action, p.frame.thumb, resolved_xy=resolved_xy)
        (
            _post,
            _local_same,
            _global_changed,
            effect_confirmed,
        ) = await eng._wait_for_visual_effect(
            pre,
            p.monitor,
            timeout_s=eng._EFFECT_SETTLE_S * m.cfg.settle_scale,
            point=resolved_xy,
        )
        if effect_confirmed is False:
            if (
                await eng.verify_click_focus_point(
                    *resolved_xy,
                    capture_area=p.monitor.width * p.monitor.height,
                )
                is True
            ):
                # Zero pixel change because the target was
                # ALREADY in the desired state: the click point
                # sits inside the control that holds keyboard
                # focus (a default-focused address bar changes
                # nothing when clicked). Failing this click
                # beheads the batched type behind it and stalls
                # the mission AT its goal (live incident
                # 2026-07-02 19:06).
                detail = (
                    detail + " — no visible change, but the click "
                    "landed in the focused control (already in "
                    "the desired state)"
                ).strip(" —")
            else:
                ok = False
                detail = (
                    "the click produced NO visible change — it "
                    "likely missed the target. Re-locate the "
                    "element on the fresh screenshot (or use "
                    "click_element with its exact label)."
                )
                ok, detail = await _retry_refined_click(m, p, b, action, resolved_xy, ok, detail)
                if b.halt:
                    return ok, detail
    m.profiler.add("verify", t0, m.step_idx)
    return ok, detail


async def _exec_type(
    m: Mission,
    p: Perception,
    action: dict[str, Any],
    t0: float,
) -> tuple[bool, str]:
    ok = False
    detail = ""
    if action.get("clear_first"):
        clear_ok, clear_detail = await eng._dispatch_tool(
            m.ctx,
            "hotkey",
            {
                "keys": eng._select_all_keys(),
                "_expected_window_signature": p.window_signature,
            },
            m.trace_id,
        )
        if not clear_ok:
            ok = False
            detail = (
                "could not select existing text before replacement: "
                f"{clear_detail}; refusing to append new text"
            )
        else:
            ok, detail = await eng._dispatch_tool(
                m.ctx,
                "type_text",
                {
                    "text": action["text"],
                    "_expected_window_signature": (p.window_signature),
                },
                m.trace_id,
            )
    else:
        ok, detail = await eng._dispatch_tool(
            m.ctx,
            "type_text",
            {
                "text": action["text"],
                "_expected_window_signature": p.window_signature,
            },
            m.trace_id,
        )
    m.profiler.add("act", t0, m.step_idx)
    t0 = time.monotonic()
    if ok:
        m.ledger.record(action, p.frame.thumb)
        if m.cfg.strict_verify:
            landed = await eng.verify_typed_text(action["text"])
            if landed is False:
                # One settle + re-check before failing: async UI
                # surfaces (UWP flyouts, start menu) commit the
                # typed value AFTER the injection returns, so an
                # immediate read-back sees stale state (live
                # incident 2026-07-02 18:00).
                await asyncio.sleep(0.3 * m.cfg.settle_scale)
                landed = await eng.verify_typed_text(action["text"])
            if landed is False:
                ok = False
                detail = (
                    f"typed {action['text'][:40]!r} but it did NOT "
                    "land in any editable field — the input is not "
                    "focused. Click the target field first, then "
                    "type again."
                )
            elif landed is True:
                detail = f"typed {action['text'][:40]!r} — confirmed in the field"
    m.profiler.add("verify", t0, m.step_idx)
    return ok, detail


async def _exec_key(
    m: Mission,
    p: Perception,
    action: dict[str, Any],
    t0: float,
) -> tuple[bool, str]:
    ok, detail = await eng._dispatch_tool(
        m.ctx,
        "hotkey",
        {
            "keys": action["keys"],
            "_expected_window_signature": p.window_signature,
        },
        m.trace_id,
    )
    if ok:
        m.ledger.record(action, p.frame.thumb)
    m.profiler.add("act", t0, m.step_idx)
    return ok, detail


async def _exec_scroll(
    m: Mission,
    p: Perception,
    b: Batch,
    action: dict[str, Any],
    t0: float,
) -> tuple[bool, str]:
    args: dict[str, Any] = {
        "direction": action["direction"],
        "amount": action["amount"],
        "x": int(action["x"]),
        "y": int(action["y"]),
        "_expected_window_signature": p.window_signature,
    }
    b.pointer_used = True
    pre = await asyncio.to_thread(
        eng.grab_visual_probe,
        p.monitor.bbox,
    )
    ok, detail = await eng._dispatch_tool(m.ctx, "scroll", args, m.trace_id)
    m.profiler.add("act", t0, m.step_idx)
    t0 = time.monotonic()
    if ok:
        # Effect-check, same contract as clicks: a wheel event the
        # OS accepted but the app visibly ignored is a FAILED
        # action, not a success. Recording it as "ok" fed the
        # model a phantom scroll; its identical retry was then
        # silently refused by the ledger and the mission died as
        # an opaque "no progress" (live run 2026-07-18 07:47,
        # Gmail reading pane never moved).
        (
            _post,
            _local_same,
            _global_changed,
            effect_confirmed,
        ) = await eng._wait_for_visual_effect(
            pre,
            p.monitor,
            timeout_s=eng._EFFECT_SETTLE_S * m.cfg.settle_scale,
        )
        if effect_confirmed is False:
            ok = False
            detail = (
                "the scroll had NO visible effect — the surface "
                "under the pointer did not move. Do NOT repeat "
                "the same scroll. Click once inside the content "
                "area to give it scroll focus, or scroll by "
                'keyboard: key(["pagedown"]) or key(["end"]).'
            )
    m.profiler.add("verify", t0, m.step_idx)
    return ok, detail


async def _exec_drag(
    m: Mission,
    p: Perception,
    b: Batch,
    action: dict[str, Any],
    resolved_xy: tuple[int, int] | None,
    t0: float,
) -> tuple[bool, str]:
    assert resolved_xy is not None
    assert m.convention is not None
    b.pointer_used = True
    end_xy = p.frame.mapper.model_to_screen(
        action["x2"],
        action["y2"],
        m.convention,
    )
    ok, detail = await eng._dispatch_tool(
        m.ctx,
        "drag",
        {
            "x1": resolved_xy[0],
            "y1": resolved_xy[1],
            "x2": end_xy[0],
            "y2": end_xy[1],
            "duration_ms": action["duration_ms"],
            "_expected_window_signature": p.window_signature,
        },
        m.trace_id,
    )
    if ok:
        m.ledger.record(action, p.frame.thumb)
    m.profiler.add("act", t0, m.step_idx)
    return ok, detail


async def _exec_open_app(
    m: Mission,
    p: Perception,
    action: dict[str, Any],
    t0: float,
) -> tuple[bool, str]:
    ok, detail = await eng._dispatch_tool(
        m.ctx,
        "open_app",
        {"app_name": action["name"]},
        m.trace_id,
    )
    if ok:
        m.ledger.record(action, p.frame.thumb)
        # The freshly focused window gets normalized before the
        # next perception (maximize on its own monitor).
        m.need_normalize = m.cfg.normalize_window
        await eng._wait_for_foreground_transition(
            p.window_signature,
            timeout_s=1.0 * m.cfg.settle_scale,
        )
    m.profiler.add("act", t0, m.step_idx)
    return ok, detail


async def _exec_switch_window(
    m: Mission,
    p: Perception,
    action: dict[str, Any],
    t0: float,
) -> tuple[bool, str]:
    ok, detail = await eng._dispatch_tool(
        m.ctx,
        "switch_window",
        {"title_contains": action["name"]},
        m.trace_id,
    )
    if ok:
        m.ledger.record(action, p.frame.thumb)
        m.need_normalize = m.cfg.normalize_window
    m.profiler.add("act", t0, m.step_idx)
    return ok, detail


async def _exec_click_element(
    m: Mission,
    p: Perception,
    b: Batch,
    action: dict[str, Any],
    t0: float,
) -> tuple[bool, str]:
    b.pointer_used = True
    ok, detail = await eng._dispatch_tool(
        m.ctx,
        "click_element",
        {
            "name": action["name"],
            "_expected_window_signature": p.window_signature,
        },
        m.trace_id,
    )
    if ok:
        m.ledger.record(action, p.frame.thumb)
    m.profiler.add("act", t0, m.step_idx)
    return ok, detail


async def _exec_wait(m: Mission, action: dict[str, Any], t0: float) -> tuple[bool, str]:
    # Deliberate patience, bounded by a per-mission time budget.
    # While budget remains the step is marked as a wait, which
    # exempts it from the no-progress guard above; once the budget
    # is spent a wait shrinks to a beat, loses the exemption and
    # the model is told so in plain words.
    remaining_wait_s = eng._MAX_TOTAL_WAIT_S - m.total_wait_s
    if remaining_wait_s > 0:
        wait_ms = min(int(action["ms"]), int(remaining_wait_s * 1000))
        m.last_step_waited = True
        detail = f"waited {wait_ms} ms"
    else:
        wait_ms = min(int(action["ms"]), eng._WAIT_EXHAUSTED_MS)
        detail = (
            f"waited {wait_ms} ms — the {eng._MAX_TOTAL_WAIT_S:.0f}s "
            "patience budget of this mission is spent; act "
            "differently now or stop with fail"
        )
    m.total_wait_s += wait_ms / 1000.0
    await asyncio.sleep(wait_ms / 1000.0)
    m.profiler.add("settle", t0, m.step_idx)
    return True, detail


async def _execute_action(
    m: Mission,
    p: Perception,
    b: Batch,
    action: dict[str, Any],
    kind: str,
    resolved_xy: tuple[int, int] | None,
) -> tuple[bool, str]:
    """Dispatch ONE action to the tool layer and verify its effect.

    Returns ``(ok, detail)``. Sets ``b.halt`` when the action was abandoned before
    its bookkeeping (a refused zoom-refined retry).
    """
    t0 = time.monotonic()
    if kind == "click":
        return await _exec_click(m, p, b, action, resolved_xy, t0)
    if kind == "type":
        return await _exec_type(m, p, action, t0)
    if kind == "key":
        return await _exec_key(m, p, action, t0)
    if kind == "scroll":
        return await _exec_scroll(m, p, b, action, t0)
    if kind == "drag":
        return await _exec_drag(m, p, b, action, resolved_xy, t0)
    if kind == "open_app":
        return await _exec_open_app(m, p, action, t0)
    if kind == "switch_window":
        return await _exec_switch_window(m, p, action, t0)
    if kind == "click_element":
        return await _exec_click_element(m, p, b, action, t0)
    if kind == "wait":
        return await _exec_wait(m, action, t0)
    return False, ""


async def _record_outcome(
    m: Mission,
    p: Perception,
    b: Batch,
    action: dict[str, Any],
    kind: str,
    ok: bool,
    detail: str,
) -> AsyncIterator[HarnessResult]:
    """History, counters and the failure exits of one executed action."""
    b.batch_acted = True
    summary = eng._summarize_action(action)
    log.info(
        "[cu] step %d diag: brain=%s(%s) action=%s detail=%s window=%s",
        m.step_idx,
        m.last_reply_provider or "unknown",
        m.last_reply_model or "default",
        summary,
        eng._redact_proof(detail, 180),
        eng._redact_proof(str(p.window_signature), 120),
    )
    if ok:
        if kind != "wait":
            b.acted_since_capture = True
            # A wait changed nothing in the world, so it must not
            # claim "the screen moved because of me" — its exemption
            # from the no-progress guard rides on last_step_waited,
            # which is bounded, instead of on this unbounded reset.
            m.last_step_had_success = True
        m.consecutive_failures = 0
        m.history.append(
            f"step {m.step_idx}: {summary} -> OK" + (f" ({detail[:120]})" if detail else ""),
        )
        # Also INFO-log each step: the progress chunks live only in
        # the harness stdout, which made live per-step forensics
        # impossible (2026-07-02 x.com run: 15 opaque steps).
        log.info("[cu] step %d: %s -> OK %s", m.step_idx, summary, detail[:120] if detail else "")
        yield m.progress(f"[cu] step {m.step_idx}: {summary} ok")
        return
    blocked_sentence = eng._permission_block(detail)
    if blocked_sentence is not None:
        # A permission refusal is a terminal state with a stable
        # reason code, never a failure the model may retry around.
        log.info(
            "[cu] step %d: %s -> %s (a permission or a system dialog)",
            m.step_idx,
            summary,
            eng.CU_REASON_BLOCKED_PERMISSION,
        )
        yield m.final(
            stderr=(
                f"[cu] {eng.CU_REASON_BLOCKED_PERMISSION} at step-{m.step_idx}: "
                f"{blocked_sentence}\n"
            ),
            exit_code=eng._EXIT_TOOL,
        )
        return
    m.consecutive_failures += 1
    m.history.append(
        f"step {m.step_idx}: {summary} -> FAILED: {detail[:180]}",
    )
    log.info("[cu] step %d: %s -> FAILED: %s", m.step_idx, summary, detail[:180])
    yield m.progress(f"[cu] step {m.step_idx}: {summary} FAILED")
    if m.consecutive_failures >= eng._MAX_CONSECUTIVE_FAILURES:
        reason = detail or "the last actions kept failing"
        yield m.final(
            stderr=f"[cu] fail at step-{m.step_idx}: {reason}\n",
            exit_code=eng._EXIT_TOOL,
        )
        return
    b.halt = True  # a failed action truncates the batch -> re-perceive


async def _run_one_action(
    m: Mission,
    p: Perception,
    b: Batch,
    action: dict[str, Any],
) -> AsyncIterator[HarnessResult]:
    """One non-terminal action: guards, dispatch, verification, bookkeeping."""
    kind = action["action"]
    # -- pointer staleness rule -----------------------------------
    # Scrolling always targets the pointer's current surface. Treat it
    # as a pointer action even when the model omitted coordinates; the
    # omission is resolved to this frame's capture center below.
    if kind in _POINTER_KINDS and b.pointer_used:
        yield m.note(
            f"step {m.step_idx}: {eng._summarize_action(action)} SKIPPED — "
            "only one pointer action per screenshot; the screen may "
            "have changed"
        )
        b.halt = True  # re-perceive before the next pointer action
        return

    action, resolved_xy = _resolve_target(m, p, action, kind)
    async for chunk in _pre_action_checks(m, p, b, action, kind, resolved_xy):
        yield chunk
    if b.halt or m.flow == FINISHED:
        return

    ok, detail = await _execute_action(m, p, b, action, kind, resolved_xy)
    if b.halt:
        return
    async for chunk in _record_outcome(m, p, b, action, kind, ok, detail):
        yield chunk


async def act_batch(m: Mission, p: Perception) -> AsyncIterator[HarnessResult]:
    """Run the model's actions in order, stopping at the first reason to re-perceive."""
    b = Batch()
    previous = ""
    for action in m.actions:
        if eng._is_cancelled(m.cancel_token):
            yield m.final(stderr="[cu] cancelled\n", exit_code=eng._EXIT_CANCEL)
            return
        kind = action["action"]

        if kind == "done":
            async for chunk in _judge_claimed_done(m, p, b):
                yield chunk
            if m.flow == FINISHED:
                return
            break  # re-perceive

        if kind == "fail":
            reason = action.get("reason") or "the model gave up"
            yield m.final(
                stderr=f"[cu] fail at step-{m.step_idx}: {reason}\n",
                exit_code=eng._EXIT_FAIL,
            )
            return

        if kind in {"type", "key"} and previous:
            # The action before can have opened a login: look before typing into it.
            # The next step then hands it to the person.
            if (await eng.foreground_ui_snapshot())[2] is not None:
                break

        async for chunk in _run_one_action(m, p, b, action):
            yield chunk
        # Typing opens nothing, unless a line break in the text sends the form.
        previous = "" if kind == "type" and "\n" not in action["text"] else kind
        if m.flow == FINISHED:
            return
        if b.halt:
            break
