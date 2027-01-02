"""Decision-theoretic admission, scoring, wait-value lookahead, and cycle selection."""

from __future__ import annotations

import math
from collections.abc import Collection
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta, timezone
from typing import Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dodaios.proactive.extract import is_ooo_title
from dodaios.proactive.models import CalendarEvent, GateDecision, InsightCandidate
from dodaios.proactive.store import ProactiveStore

_URGENCY_BASE: Final[dict[str, float]] = {
    "critical": 1.45,
    "high": 1.10,
    "normal": 0.85,
    "low": 0.68,
}
_URGENCY_RANK: Final[dict[str, int]] = {
    "critical": 4,
    "high": 3,
    "normal": 2,
    "low": 1,
}
_DEFAULT_TOPICS: Final[frozenset[str]] = frozenset(
    {"mail", "calendar", "agents", "deadlines"}
)
_FP_COST_IMPORTANT: Final[float] = 0.30
_FP_COST_EVERYTHING: Final[float] = 0.18
_EMIT_THRESHOLD_IMPORTANT: Final[float] = 0.08
_EMIT_THRESHOLD_EVERYTHING: Final[float] = 0.02
_BUSY_BLOCK_COST: Final[float] = 0.40
_ACTIVE_TURN_COST: Final[float] = 0.35
_REFRACTORY_PEAK: Final[float] = 0.30
_REFRACTORY_TAU_MIN: Final[float] = 45.0
_NOVELTY_TAU_HOURS: Final[float] = 6.0
_LOOKAHEAD_MINUTES: Final[int] = 120
_WAIT_DISCOUNT_PER_30M: Final[float] = 0.96


@dataclass(frozen=True, slots=True)
class GateContext:
    """Runtime context needed to score and route proactive candidates."""

    now_utc: datetime
    local_tz: str = "UTC"
    level: str = "important"
    enabled_topics: Collection[str] = _DEFAULT_TOPICS
    from_hour: int = 8
    to_hour: int = 22
    stop_held: bool = False
    active_turn: bool = False
    calendar_events: tuple[CalendarEvent, ...] = ()
    quiet_start_hour: int | None = None
    quiet_end_hour: int | None = None
    extra_emitted_today: int = 0
    extra_critical_today: int = 0


def _to_utc(moment: datetime) -> datetime:
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def _resolve_tz(tz_name: str) -> ZoneInfo | timezone:
    name = (tz_name or "").strip()
    if not name or name.upper() == "UTC":
        return UTC
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):  # unknown tz falls back to UTC
        return UTC


def _epoch_ms(moment: datetime) -> int:
    return int(_to_utc(moment).timestamp() * 1000)


def _is_busy_event(ev: CalendarEvent) -> bool:
    if ev.all_day or ev.transparent or ev.is_ooo or is_ooo_title(ev.title):
        return False
    if ev.response_status.strip().lower() == "declined":
        return False
    return _to_utc(ev.end_utc) > _to_utc(ev.start_utc)


def _is_quiet_hour(ctx: GateContext, moment_utc: datetime) -> bool:
    local_dt = _to_utc(moment_utc).astimezone(_resolve_tz(ctx.local_tz))
    hour = local_dt.hour
    if ctx.quiet_start_hour is not None and ctx.quiet_end_hour is not None:
        start, end = ctx.quiet_start_hour % 24, ctx.quiet_end_hour % 24
        if start == end:
            return False
        if start < end:
            return start <= hour < end
        return hour >= start or hour < end
    return hour < ctx.from_hour or hour >= ctx.to_hour


def _next_quiet_end_utc(ctx: GateContext, moment_utc: datetime) -> datetime:
    local_tz = _resolve_tz(ctx.local_tz)
    local_dt = _to_utc(moment_utc).astimezone(local_tz)
    wake_hour = ctx.quiet_end_hour % 24 if ctx.quiet_end_hour is not None else ctx.from_hour
    target = datetime(
        local_dt.year, local_dt.month, local_dt.day, wake_hour, 0, tzinfo=local_tz
    )
    if target <= local_dt:
        target = target + timedelta(days=1)
    return target.astimezone(UTC)


# --------------------------------------------------- Bounded feature functions


def timeliness_factor(candidate: InsightCandidate, at_utc: datetime) -> float:
    """Dual-regime timeliness multiplier in ``[0.40, 1.35]``."""
    now = _to_utc(at_utc)
    if candidate.event_time_utc is not None:
        tau_h = (_to_utc(candidate.event_time_utc) - now).total_seconds() / 3600.0
        if tau_h < -0.25:
            return 0.40
        if tau_h <= 1.5:
            return 1.35
        if tau_h <= 6.0:
            return 1.35 - 0.25 * ((tau_h - 1.5) / 4.5)
        if tau_h <= 48.0:
            return 1.10 - 0.20 * ((tau_h - 6.0) / 42.0)
        if tau_h <= 168.0:
            return 0.90 - 0.15 * ((tau_h - 48.0) / 120.0)
        return max(0.55, 0.75 - 0.002 * (tau_h - 168.0))

    if candidate.origin_time_utc is not None:
        age_h = max(0.0, (now - _to_utc(candidate.origin_time_utc)).total_seconds() / 3600.0)
        if age_h < 4.0:
            return 0.80 + 0.15 * (age_h / 4.0)
        if age_h <= 48.0:
            return 0.95 + 0.25 * ((age_h - 4.0) / 44.0)
        if age_h <= 120.0:
            return 1.20 - 0.20 * ((age_h - 48.0) / 72.0)
        return max(0.65, 1.00 - 0.005 * (age_h - 120.0))

    return 1.00


def corroboration_multiplier(candidate: InsightCandidate) -> float:
    """Cross-source corroboration multiplier in ``[1.00, 1.45]``."""
    count = len({s.strip() for s in candidate.corroborating_sources if s.strip()})
    if count <= 1:
        return 1.00
    if count == 2:
        return 1.22
    if count == 3:
        return 1.36
    return 1.45


def actionability_score(candidate: InsightCandidate) -> float:
    """Bounded actionability factor in ``[0.0, 1.0]``."""
    raw = max(0.0, min(1.0, float(candidate.actionability)))
    if raw <= 0.0:
        return 0.0
    if not candidate.options:
        return min(raw, 0.40)
    return raw


def novelty_factor(category: str, now_ms: int, store: ProactiveStore) -> float:
    """Recovering recency multiplier in ``[0.45, 1.00]`` for a category."""
    last_ms = store.last_emitted_ms_for_category(category)
    if last_ms <= 0:
        return 1.00
    delta_h = max(0.0, (now_ms - last_ms) / 3_600_000.0)
    return 0.45 + 0.55 * (1.0 - math.exp(-delta_h / _NOVELTY_TAU_HOURS))


def salience_multiplier(candidate: InsightCandidate) -> float:
    """Personal salience multiplier clamped to ``[0.50, 1.35]``."""
    delta = sum(float(v) for _, v in candidate.salience_hints)
    return max(0.50, min(1.35, 1.00 + delta))


def compute_benefit(
    candidate: InsightCandidate,
    at_utc: datetime,
    *,
    novelty: float,
) -> float:
    """Expected benefit ``B(c, t)`` from bounded feature multipliers."""
    base = _URGENCY_BASE.get(candidate.urgency, 0.85)
    return (
        base
        * timeliness_factor(candidate, at_utc)
        * corroboration_multiplier(candidate)
        * actionability_score(candidate)
        * novelty
        * salience_multiplier(candidate)
    )


# ----------------------------------------- Interruption, pacing, & wait value


def _in_busy_block(events: tuple[CalendarEvent, ...], at_utc: datetime) -> bool:
    moment = _to_utc(at_utc)
    return any(
        _is_busy_event(ev) and _to_utc(ev.start_utc) <= moment < _to_utc(ev.end_utc)
        for ev in events
    )


def compute_interruption_cost(
    ctx: GateContext,
    at_utc: datetime,
    store: ProactiveStore,
    *,
    include_active_turn: bool = True,
) -> float:
    """Estimate interruption cost ``C_int(t)`` at ``at_utc``."""
    moment = _to_utc(at_utc)
    cost = 0.0
    if _in_busy_block(ctx.calendar_events, moment):
        cost += _BUSY_BLOCK_COST
    if include_active_turn and ctx.active_turn:
        cost += _ACTIVE_TURN_COST
    last_global = store.last_emitted_ms_global()
    if last_global > 0:
        delta_min = max(0.0, (_epoch_ms(moment) - last_global) / 60_000.0)
        cost += _REFRACTORY_PEAK * math.exp(-delta_min / _REFRACTORY_TAU_MIN)
    local_hour = moment.astimezone(_resolve_tz(ctx.local_tz)).hour
    cost += store.hourly_snooze_cost(local_hour)
    return cost


def compute_pacing_penalty(
    ctx: GateContext,
    total_today: int,
    b_max: int,
    urgency: str,
) -> float:
    """Daily budget pacing shadow price ``eta_pace(t)``."""
    if urgency == "critical" or b_max <= 0:
        return 0.0
    local_dt = _to_utc(ctx.now_utc).astimezone(_resolve_tz(ctx.local_tz))
    active_span = max(1.0, float(ctx.to_hour - ctx.from_hour))
    local_hours = local_dt.hour + local_dt.minute / 60.0
    elapsed_hours = max(0.0, min(active_span, local_hours - ctx.from_hour))
    elapsed_frac = elapsed_hours / active_span
    used_frac = min(1.0, total_today / float(b_max))
    overshoot = max(0.0, used_frac - elapsed_frac)
    tail_guard = 0.08 if total_today >= b_max - 1 else 0.0
    cycle_crowd = 0.10 * max(0, ctx.extra_emitted_today)
    return 0.22 * overshoot + tail_guard + cycle_crowd


def _candidate_breakpoints(ctx: GateContext) -> list[datetime]:
    now = _to_utc(ctx.now_utc)
    horizon = now + timedelta(minutes=_LOOKAHEAD_MINUTES)
    points: set[datetime] = set()

    if ctx.active_turn:
        points.add(now + timedelta(minutes=5))

    busy = sorted(
        (
            (_to_utc(ev.start_utc), _to_utc(ev.end_utc))
            for ev in ctx.calendar_events
            if _is_busy_event(ev)
        ),
        key=lambda pair: pair[0],
    )
    if _in_busy_block(ctx.calendar_events, now):
        chain_end = now
        for start, end in busy:
            if start <= chain_end + timedelta(minutes=5):
                chain_end = max(chain_end, end)
        if now < chain_end <= horizon:
            points.add(chain_end)

    if _is_quiet_hour(ctx, now):
        wake = _next_quiet_end_utc(ctx, now)
        if now < wake <= horizon:
            points.add(wake)

    return sorted(points)


def _compute_wait_option(
    candidate: InsightCandidate,
    ctx: GateContext,
    store: ProactiveStore,
    *,
    p_accept: float,
    fp_cost: float,
    novelty: float,
    pacing_penalty: float,
    u_now: float,
) -> tuple[float, float, datetime | None]:
    now = _to_utc(ctx.now_utc)
    best_wait = 0.0
    best_later = u_now
    best_at: datetime | None = None

    for bp in _candidate_breakpoints(ctx):
        if _is_quiet_hour(ctx, bp) and candidate.urgency != "critical":
            continue
        future_b = compute_benefit(candidate, bp, novelty=novelty)
        future_c_int = compute_interruption_cost(
            ctx, bp, store, include_active_turn=False
        )
        wait_mins = max(1.0, (bp - now).total_seconds() / 60.0)
        discount = _WAIT_DISCOUNT_PER_30M ** (wait_mins / 30.0)
        u_later = discount * (
            p_accept * future_b
            - (1.0 - p_accept) * fp_cost
            - future_c_int
            - pacing_penalty
        )
        gain = u_later - u_now
        if gain > best_wait:
            best_wait = gain
            best_later = u_later
            best_at = bp
    return best_wait, best_later, best_at


# -------------------------------------------------------- Core Gate Evaluation


def _check_admissibility(
    candidate: InsightCandidate,
    store: ProactiveStore,
    ctx: GateContext,
    *,
    now_ms: int,
    local_day: str,
) -> tuple[GateDecision | None, float, int, int]:
    level = ctx.level.strip().lower()
    if level == "off":
        return _silent("level_off"), 0.0, 0, 0
    if ctx.stop_held:
        return _silent("stop_held"), 0.0, 0, 0
    if candidate.topic not in {str(t).strip().lower() for t in ctx.enabled_topics}:
        return _silent("topic_disabled"), 0.0, 0, 0
    if actionability_score(candidate) <= 0.0:
        return _silent("not_actionable"), 0.0, 0, 0

    sig = "+".join(sorted({s.strip() for s in candidate.corroborating_sources if s.strip()}))
    _, _, p_lcb, _, backoff_until_ms, muted = store.get_category_posterior(
        candidate.category, sig
    )
    if muted:
        return _silent("category_muted", p_accept=p_lcb), p_lcb, 0, 0
    if backoff_until_ms > now_ms and candidate.urgency != "critical":
        return _silent("category_backoff", p_accept=p_lcb), p_lcb, 0, 0

    escalated = candidate.urgency in {"high", "critical"}
    allowed, dedup_reason = store.can_reenter(
        candidate.fingerprint, candidate.material_state_hash, now_ms, escalated=escalated
    )
    if not allowed:
        return _silent(f"dedup:{dedup_reason}", p_accept=p_lcb), p_lcb, 0, 0

    b_max = 6 if level == "everything" else 3
    emitted_today, critical_today = store.daily_counts(local_day)
    total_today = emitted_today + ctx.extra_emitted_today
    crit_today = critical_today + ctx.extra_critical_today
    if _is_daily_capped(candidate.urgency, total_today, crit_today, b_max):
        return (
            GateDecision(
                mode="digest_note",
                advantage=0.0,
                benefit=0.0,
                p_accept=p_lcb,
                interruption_cost=0.0,
                pacing_penalty=0.0,
                wait_value=0.0,
                reason="daily_cap_digest",
            ),
            p_lcb,
            total_today,
            b_max,
        )

    if _is_quiet_hour(ctx, ctx.now_utc) and candidate.urgency != "critical":
        wake_utc = _next_quiet_end_utc(ctx, ctx.now_utc)
        if candidate.event_time_utc is not None and wake_utc >= _to_utc(candidate.event_time_utc):
            return (
                GateDecision(
                    mode="digest_note",
                    advantage=0.0,
                    benefit=0.0,
                    p_accept=p_lcb,
                    interruption_cost=0.0,
                    pacing_penalty=0.0,
                    wait_value=0.0,
                    reason="quiet_hours_before_wake",
                ),
                p_lcb,
                total_today,
                b_max,
            )
        return (
            GateDecision(
                mode="defer_to_breakpoint",
                advantage=0.0,
                benefit=0.0,
                p_accept=p_lcb,
                interruption_cost=0.0,
                pacing_penalty=0.0,
                wait_value=0.0,
                reason="quiet_hours",
                defer_until_utc=wake_utc,
            ),
            p_lcb,
            total_today,
            b_max,
        )
    return None, p_lcb, total_today, b_max


def _is_daily_capped(urgency: str, total_today: int, crit_today: int, b_max: int) -> bool:
    if urgency == "critical":
        return total_today >= b_max + 1 or (total_today >= b_max and crit_today >= 1)
    return total_today >= b_max


def _silent(reason: str, *, p_accept: float = 0.0) -> GateDecision:
    return GateDecision(
        mode="silent",
        advantage=-1.0,
        benefit=0.0,
        p_accept=p_accept,
        interruption_cost=0.0,
        pacing_penalty=0.0,
        wait_value=0.0,
        reason=reason,
    )


def evaluate_candidate(
    candidate: InsightCandidate, store: ProactiveStore, ctx: GateContext
) -> GateDecision:
    """Evaluate admissibility, benefit, costs, wait value, and routing mode."""
    now = _to_utc(ctx.now_utc)
    now_ms = _epoch_ms(now)
    local_day = now.astimezone(_resolve_tz(ctx.local_tz)).strftime("%Y-%m-%d")

    blocked, p_accept, total_today, b_max = _check_admissibility(
        candidate, store, ctx, now_ms=now_ms, local_day=local_day
    )
    if blocked is not None:
        return blocked

    novelty = novelty_factor(candidate.category, now_ms, store)
    benefit = compute_benefit(candidate, now, novelty=novelty)
    is_everything = ctx.level.strip().lower() == "everything"
    fp_cost = _FP_COST_EVERYTHING if is_everything else _FP_COST_IMPORTANT
    emit_threshold = _EMIT_THRESHOLD_EVERYTHING if is_everything else _EMIT_THRESHOLD_IMPORTANT

    c_int = compute_interruption_cost(ctx, now, store)
    eta_pace = compute_pacing_penalty(ctx, total_today, b_max, candidate.urgency)
    base_net = p_accept * benefit - (1.0 - p_accept) * fp_cost
    u_now = base_net - c_int - eta_pace
    wait_value, best_later, defer_until = _compute_wait_option(
        candidate,
        ctx,
        store,
        p_accept=p_accept,
        fp_cost=fp_cost,
        novelty=novelty,
        pacing_penalty=eta_pace,
        u_now=u_now,
    )
    advantage = u_now - wait_value

    if advantage >= emit_threshold:
        return GateDecision(
            mode="emit_insight",
            advantage=advantage,
            benefit=benefit,
            p_accept=p_accept,
            interruption_cost=c_int,
            pacing_penalty=eta_pace,
            wait_value=wait_value,
            reason="positive_advantage",
        )
    if candidate.prep_eligible and (
        (defer_until is not None and best_later >= emit_threshold)
        or (base_net >= 0.05 and (c_int > 0.0 or eta_pace > 0.0))
    ):
        return GateDecision(
            mode="prepare_silent",
            advantage=advantage,
            benefit=benefit,
            p_accept=p_accept,
            interruption_cost=c_int,
            pacing_penalty=eta_pace,
            wait_value=wait_value,
            reason="prep_during_busy_window",
            defer_until_utc=defer_until,
        )
    if defer_until is not None and wait_value > 0.02 and best_later >= emit_threshold:
        return GateDecision(
            mode="defer_to_breakpoint",
            advantage=advantage,
            benefit=benefit,
            p_accept=p_accept,
            interruption_cost=c_int,
            pacing_penalty=eta_pace,
            wait_value=wait_value,
            reason="better_breakpoint_ahead",
            defer_until_utc=defer_until,
        )
    if base_net >= -0.02:
        return GateDecision(
            mode="digest_note",
            advantage=advantage,
            benefit=benefit,
            p_accept=p_accept,
            interruption_cost=c_int,
            pacing_penalty=eta_pace,
            wait_value=wait_value,
            reason="below_interrupt_threshold",
        )
    return GateDecision(
        mode="silent",
        advantage=advantage,
        benefit=benefit,
        p_accept=p_accept,
        interruption_cost=c_int,
        pacing_penalty=eta_pace,
        wait_value=wait_value,
        reason="negative_expected_value",
    )


def select_cycle_decisions(
    candidates: list[InsightCandidate] | tuple[InsightCandidate, ...],
    store: ProactiveStore,
    ctx: GateContext,
    *,
    max_emit_per_cycle: int = 2,
) -> list[tuple[InsightCandidate, GateDecision]]:
    """Rank candidates by advantage and enforce per-cycle category and emission caps."""
    initial = [(cand, evaluate_candidate(cand, store, ctx)) for cand in candidates]
    ordered = sorted(
        initial,
        key=lambda item: (item[1].advantage, _URGENCY_RANK.get(item[0].urgency, 0)),
        reverse=True,
    )

    results: list[tuple[InsightCandidate, GateDecision]] = []
    emitted_categories: set[str] = set()
    emitted_count = 0
    critical_emitted_count = 0

    for cand, _ in ordered:
        step_ctx = replace(
            ctx,
            extra_emitted_today=ctx.extra_emitted_today + emitted_count,
            extra_critical_today=ctx.extra_critical_today + critical_emitted_count,
        )
        decision = evaluate_candidate(cand, store, step_ctx)
        if decision.mode == "emit_insight":
            if cand.category in emitted_categories:
                decision = replace(
                    decision,
                    mode="digest_note",
                    reason="category_cycle_cap",
                )
            elif emitted_count >= max_emit_per_cycle:
                fallback_mode = (
                    "defer_to_breakpoint" if cand.urgency in {"high", "critical"} else "digest_note"
                )
                defer_at = (
                    _to_utc(ctx.now_utc) + timedelta(minutes=30)
                    if fallback_mode == "defer_to_breakpoint"
                    else None
                )
                decision = replace(
                    decision,
                    mode=fallback_mode,
                    reason="cycle_emit_cap",
                    defer_until_utc=defer_at,
                )
            else:
                emitted_categories.add(cand.category)
                emitted_count += 1
                if cand.urgency == "critical":
                    critical_emitted_count += 1
        results.append((cand, decision))
    return results


__all__ = [
    "GateContext",
    "actionability_score",
    "compute_benefit",
    "compute_interruption_cost",
    "compute_pacing_penalty",
    "corroboration_multiplier",
    "evaluate_candidate",
    "novelty_factor",
    "salience_multiplier",
    "select_cycle_decisions",
    "timeliness_factor",
]
