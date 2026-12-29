"""Pure cross-connector detectors producing structured proactive candidates."""

from __future__ import annotations

import re
from collections.abc import Collection
from datetime import UTC, date, datetime, time, timedelta, timezone
from typing import Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dodaios.proactive.extract import (
    extract_explicit_datetimes,
    has_direct_question,
    is_booking_or_travel,
    is_bot_sender,
    is_ooo_title,
    normalize_email,
    stable_hash,
    tokenize_topic,
)
from dodaios.proactive.models import (
    ActionOption,
    CalendarEvent,
    ConnectorSnapshot,
    ContactRecord,
    EvidenceRef,
    InboundMessage,
    InsightCandidate,
    TrackedWorkItem,
)

_OPEN_STATUSES: Final[frozenset[str]] = frozenset(
    {"open", "active", "pending", "in_progress", "blocked", "stalled", "failing", "conflict"}
)
_GOAL_KINDS: Final[frozenset[str]] = frozenset(
    {"goal", "open_loop", "deadline", "milestone", "task"}
)
_COMMITMENT_KINDS: Final[frozenset[str]] = frozenset(
    {"open_loop", "commitment", "appointment", "booking", "event"}
)
_DEV_KINDS: Final[frozenset[str]] = frozenset(
    {"pr", "pull_request", "merge_request", "ci", "issue", "build", "deployment"}
)
_FAILING_CHECKS: Final[frozenset[str]] = frozenset({"failing", "failed", "failure", "error", "red"})
_REVIEW_WAITING: Final[frozenset[str]] = frozenset(
    {"review_requested", "changes_requested", "pending_review", "awaiting_review", "requested"}
)
_VIP_RELATIONSHIPS: Final[frozenset[str]] = frozenset(
    {"vip", "family", "partner", "manager", "boss", "client", "close"}
)
_ROUTINE_STANDUP_TOKENS: Final[frozenset[str]] = frozenset(
    {"standup", "daily", "scrum", "checkin", "sync"}
)
_DOC_URL_HINTS: Final[tuple[str, ...]] = (
    "docs.google.com", "drive.google.com", "github.com", "gitlab.com",
    "figma.com", "confluence", "miro.com", "airtable.com",
)
_VIDEO_URL_HINTS: Final[tuple[str, ...]] = (
    "meet.google.com", "zoom.us", "teams.microsoft.com", "webex.com",
)
_WORKDAY_MINUTES: Final[float] = 480.0


def _opt(
    opt_id: str, label: str, action: str, prompt: str,
    *, tier: int = 1, primary: bool = False, url: str = "",
) -> ActionOption:
    return ActionOption(
        opt_id, f"proactive.option.{opt_id}", label, action, prompt, tier, primary, "", url
    )


def _about(ref: EvidenceRef) -> str:
    """An item of the card for a one-click prompt: named by its id, never by its title.

    A ``send_prompt`` goes out as the person's own words on one click, and a title is text
    somebody else wrote.
    """
    what = f"the {ref.source} {ref.kind.replace('_', ' ')}"
    if re.fullmatch(r"[\w.:@#/+=-]{1,200}", ref.ref_id):
        return f"{what} {ref.ref_id}"
    return f"{what} on this card"


def _msg_ev(msg: InboundMessage) -> EvidenceRef:
    return EvidenceRef(
        msg.message_id, msg.source, "message", msg.subject or msg.sender_name or msg.sender,
        _to_utc(msg.received_utc), msg.url, msg.snippet[:160],
    )


def _item_ev(item: TrackedWorkItem, *, snippet: str = "") -> EvidenceRef:
    raw = item.due_utc if item.due_utc is not None else item.updated_utc
    return EvidenceRef(
        item.item_id, item.source, item.kind, item.title, _to_utc(raw) if raw else None,
        item.url, snippet,
    )


def _cal_ev(ev: CalendarEvent) -> EvidenceRef:
    return EvidenceRef(
        ev.event_id, ev.source, "calendar_event", ev.title, _to_utc(ev.start_utc), ev.url
    )


def _to_utc(moment: datetime) -> datetime:
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def _local_utc(day: date, hour: int, minute: int, tz: ZoneInfo | timezone) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz).astimezone(UTC)


def _resolve_tz(tz_name: str) -> ZoneInfo | timezone:
    name = (tz_name or "").strip()
    if not name or name.upper() == "UTC":
        return UTC
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):  # invalid tz falls back safely to UTC
        return UTC


def _is_active_opaque_event(ev: CalendarEvent) -> bool:
    if ev.all_day or ev.transparent or ev.is_ooo or is_ooo_title(ev.title):
        return False
    return (
        ev.response_status.strip().lower() != "declined"
        and _to_utc(ev.end_utc) > _to_utc(ev.start_utc)
    )


def _calendar_sources(snapshot: ConnectorSnapshot) -> tuple[str, ...]:
    cal_conn = {s for s in snapshot.connected_sources if "cal" in s.lower()}
    return tuple(sorted(cal_conn | {ev.source for ev in snapshot.calendar_events if ev.source}))


def _events_on_local_day(
    events: tuple[CalendarEvent, ...], local_day: str, local_tz: ZoneInfo | timezone,
    *, include_all_day: bool = False,
) -> list[CalendarEvent]:
    result: list[CalendarEvent] = []
    for ev in events:
        if ev.response_status.strip().lower() == "declined":
            continue
        if not include_all_day and not _is_active_opaque_event(ev):
            continue
        s_loc = _to_utc(ev.start_utc).astimezone(local_tz)
        e_loc = _to_utc(ev.end_utc).astimezone(local_tz)
        if s_loc.strftime("%Y-%m-%d") == local_day or (
            e_loc.strftime("%Y-%m-%d") == local_day and e_loc.time() != time(0, 0)
        ):
            result.append(ev)
    return sorted(result, key=lambda e: _to_utc(e.start_utc))


def _merge_intervals(
    intervals: list[tuple[datetime, datetime]], gap_minutes: int = 0
) -> list[tuple[datetime, datetime]]:
    if not intervals:
        return []
    ordered = sorted(intervals, key=lambda pair: pair[0])
    merged: list[tuple[datetime, datetime]] = [ordered[0]]
    gap = timedelta(minutes=gap_minutes)
    for start, end in ordered[1:]:
        p_start, p_end = merged[-1]
        if start <= p_end + gap:
            merged[-1] = (p_start, max(p_end, end))
        else:
            merged.append((start, end))
    return merged


def _clip_intervals(
    events: list[CalendarEvent], window_start: datetime, window_end: datetime
) -> list[tuple[datetime, datetime]]:
    clipped = [
        (max(_to_utc(ev.start_utc), window_start), min(_to_utc(ev.end_utc), window_end))
        for ev in events
    ]
    return _merge_intervals([(s, e) for s, e in clipped if e > s], gap_minutes=0)


def _longest_free_minutes(
    busy: list[tuple[datetime, datetime]], window_start: datetime, window_end: datetime
) -> int:
    if window_end <= window_start:
        return 0
    cursor, best = window_start, 0.0
    for start, end in busy:
        if start > cursor:
            best = max(best, (start - cursor).total_seconds() / 60.0)
        cursor = max(cursor, end)
    return int(max(best, max(0.0, (window_end - cursor).total_seconds() / 60.0)))


def _busy_minutes(intervals: list[tuple[datetime, datetime]]) -> int:
    return int(sum((end - start).total_seconds() / 60.0 for start, end in intervals))


def _match_contact(
    sender: str, sender_name: str, contacts: tuple[ContactRecord, ...]
) -> ContactRecord | None:
    norm_sender, norm_name = normalize_email(sender), (sender_name or "").strip().lower()
    for contact in contacts:
        if norm_sender and any(normalize_email(e) == norm_sender for e in contact.emails):
            return contact
    if norm_name:
        for contact in contacts:
            if contact.name.strip().lower() == norm_name:
                return contact
    return None


def _is_vip_contact(contact: ContactRecord | None) -> bool:
    return contact is not None and (
        contact.favorite or contact.relationship.strip().lower() in _VIP_RELATIONSHIPS
    )


def detect_open_day_planner(
    snapshot: ConnectorSnapshot, *, now_utc: datetime | None = None,
    from_hour: int = 8, to_hour: int = 22,
) -> list[InsightCandidate]:
    """Surface a morning planning prompt when the calendar is wide open and tasks/mail wait."""
    now, local_tz = _to_utc(now_utc or snapshot.captured_utc), _resolve_tz(snapshot.local_tz)
    local_now = now.astimezone(local_tz)
    if not (from_hour * 60 <= local_now.hour * 60 + local_now.minute <= 11 * 60 + 30):
        return []
    cal_sources = _calendar_sources(snapshot)
    if not cal_sources:
        return []
    if snapshot.last_brief_utc is not None:
        if abs((now - _to_utc(snapshot.last_brief_utc)).total_seconds()) < 90 * 60:
            return []
    local_day = local_now.strftime("%Y-%m-%d")
    all_today = _events_on_local_day(
        snapshot.calendar_events, local_day, local_tz, include_all_day=True
    )
    if any(ev.is_ooo or is_ooo_title(ev.title) for ev in all_today):
        return []
    open_items = [w for w in snapshot.work_items if w.status.strip().lower() in _OPEN_STATUSES]
    due_today = any(
        w.due_utc is not None
        and _to_utc(w.due_utc).astimezone(local_tz).strftime("%Y-%m-%d") == local_day
        for w in open_items
    )
    if local_now.weekday() >= 5 and not due_today:
        return []
    return _build_open_day_candidate(
        snapshot, now, local_now, local_day, local_tz, cal_sources, open_items, from_hour, to_hour
    )


def _build_open_day_candidate(
    snapshot: ConnectorSnapshot, now: datetime, local_now: datetime, local_day: str,
    local_tz: ZoneInfo | timezone, cal_sources: tuple[str, ...],
    open_items: list[TrackedWorkItem], from_hour: int, to_hour: int,
) -> list[InsightCandidate]:
    opaque_today = _events_on_local_day(snapshot.calendar_events, local_day, local_tz)
    day_start = _local_utc(local_now.date(), from_hour, 0, local_tz)
    end_h = min(to_hour, 18) if to_hour >= 14 else to_hour
    day_end = _local_utc(local_now.date(), end_h, 0, local_tz)
    busy_mins = _busy_minutes(_clip_intervals(opaque_today, day_start, day_end))
    free_start = max(now, day_start)
    free_mins = _longest_free_minutes(
        _clip_intervals(opaque_today, free_start, day_end), free_start, day_end
    )
    if busy_mins > 60 and free_mins < 180:
        return []
    unread = [
        m for m in snapshot.messages
        if m.unread and not m.is_bot and not m.is_promotional and not is_bot_sender(m.sender)
    ]
    if not unread and not open_items:
        return []

    sources = set(cal_sources) | {m.source for m in unread[:2]} | {w.source for w in open_items[:2]}
    evidence = ([_msg_ev(m) for m in unread[:2]] + [_item_ev(w) for w in open_items[:2]])[:3]
    free_h = f"{free_mins / 60.0:.1f}"
    options = (
        _opt("find_plans_in_emails", "Find plans in my emails", "send_prompt",
             "Check recent emails and open tasks for plans or commitments today.", primary=True),
        _opt("build_day_plan", "Draft a plan for today", "send_prompt",
             "Draft a realistic plan for today using open slots, unread messages, and open tasks."),
        _opt("block_focus_time", "Block a 2-hour focus slot", "prefill",
             "Block a 2-hour focus session on my calendar today for my top priority.", tier=2),
    )
    state_hash = stable_hash(
        local_day, str(busy_mins), str(len(unread)), str(len(open_items)),
        *sorted(m.message_id for m in unread[:5]), *sorted(w.item_id for w in open_items[:5]),
    )
    return [InsightCandidate(
        "open_day_planner", "open_day_planner", "calendar", "normal",
        f"open_day_planner:{local_day}", state_hash,
        "proactive.open_day_planner.title", "proactive.open_day_planner.body",
        (("busy_minutes", str(busy_mins)), ("free_hours", free_h),
         ("unread_count", str(len(unread))), ("open_items_count", str(len(open_items)))),
        tuple(evidence), tuple(sorted(sources)), (local_day,), None, None, 0.85, (), options, False,
        "Your calendar is open today",
        f"You have {busy_mins} min scheduled today with a {free_h}h open window, "
        f"plus {len(unread)} unread message(s) and {len(open_items)} open item(s).",
    )]


def _is_multi_attendee_meeting(ev: CalendarEvent) -> bool:
    return len(ev.attendees) >= 2 or (
        len(ev.attendees) == 1
        and bool(ev.organizer)
        and normalize_email(ev.attendees[0]) != normalize_email(ev.organizer)
    )


def _match_meeting_messages(
    attendees: set[str], title_tokens: frozenset[str],
    messages: tuple[InboundMessage, ...], now: datetime,
) -> list[InboundMessage]:
    cutoff = now - timedelta(days=7)
    out: list[InboundMessage] = []
    for msg in messages:
        if not msg.unread or msg.is_bot or msg.is_promotional or is_bot_sender(msg.sender):
            continue
        if _to_utc(msg.received_utc) < cutoff:
            continue
        if normalize_email(msg.sender) in attendees or len(
            title_tokens & tokenize_topic(f"{msg.subject} {msg.snippet}")
        ) >= 2:
            out.append(msg)
    return out


def _match_meeting_items(
    attendees: set[str], title_tokens: frozenset[str], items: tuple[TrackedWorkItem, ...]
) -> list[TrackedWorkItem]:
    out: list[TrackedWorkItem] = []
    for item in items:
        if item.status.strip().lower() not in _OPEN_STATUSES:
            continue
        ent_emails = {normalize_email(e) for e in item.related_entities}
        ent_tokens = {e.strip().lower() for e in item.related_entities if e.strip()}
        overlap = len(title_tokens & tokenize_topic(item.title))
        if (ent_emails & attendees) or (ent_tokens & title_tokens) or overlap >= 2 or (
            overlap >= 1 and len(title_tokens) <= 2
        ):
            out.append(item)
    return out


def _is_routine_and_doc(ev: CalendarEvent) -> tuple[bool, bool]:
    low = ev.title.lower()
    routine = ev.recurring and (
        bool(tokenize_topic(ev.title) & _ROUTINE_STANDUP_TOKENS)
        or any(p in low for p in ("stand-up", "check-in", "team sync", "weekly sync"))
    )
    url = (ev.url or "").strip().lower()
    has_doc = bool(url) and (
        any(h in url for h in _DOC_URL_HINTS)
        or (not routine and not any(h in url for h in _VIDEO_URL_HINTS))
    )
    return routine, has_doc


def detect_imminent_meeting_prep_gap(
    snapshot: ConnectorSnapshot, *, now_utc: datetime | None = None
) -> list[InsightCandidate]:
    """Detect imminent multi-attendee meetings that have unread context or prep gaps."""
    now = _to_utc(now_utc or snapshot.captured_utc)
    candidates: list[InsightCandidate] = []
    for ev in snapshot.calendar_events:
        if not _is_active_opaque_event(ev) or not _is_multi_attendee_meeting(ev):
            continue
        start = _to_utc(ev.start_utc)
        mins_until = (start - now).total_seconds() / 60.0
        if not (20.0 <= mins_until <= 90.0):
            continue
        attendees = {normalize_email(a) for a in ev.attendees if normalize_email(a)}
        if ev.organizer:
            attendees.add(normalize_email(ev.organizer))
        title_tokens = tokenize_topic(ev.title)
        msgs = _match_meeting_messages(attendees, title_tokens, snapshot.messages, now)
        items = _match_meeting_items(attendees, title_tokens, snapshot.work_items)
        routine, has_doc = _is_routine_and_doc(ev)
        if (routine and not msgs and not items) or (not msgs and not items and not has_doc):
            continue
        candidates.append(
            _build_meeting_prep_candidate(ev, start, int(round(mins_until)), msgs, items, snapshot)
        )
    return candidates


def _build_meeting_prep_candidate(
    ev: CalendarEvent, start: datetime, mins_until: int,
    matched_msgs: list[InboundMessage], matched_items: list[TrackedWorkItem],
    snapshot: ConnectorSnapshot,
) -> InsightCandidate:
    sources = (
        {ev.source} | {m.source for m in matched_msgs[:2]} | {w.source for w in matched_items[:2]}
    )
    if ev.url and len(sources) == 1:
        sources.add("meeting_doc")
    evidence = (
        _cal_ev(ev), *(_msg_ev(m) for m in matched_msgs[:2]),
        *(_item_ev(w) for w in matched_items[:2]),
    )[:4]
    has_vip = any(
        _is_vip_contact(_match_contact(att, "", snapshot.contacts)) for att in ev.attendees
    )
    options = (
        _opt("build_prep_brief", "Build meeting prep brief", "send_prompt",
             f"Prepare a concise briefing for {_about(_cal_ev(ev))} from attendee messages "
             "and open items.", primary=True),
        _opt("summarize_attendee_context", "Summarize attendee context", "send_prompt",
             "Summarize recent messages and open threads with the attendees of "
             f"{_about(_cal_ev(ev))}."),
        _opt("draft_talking_points", "Draft talking points", "send_prompt",
             f"Draft 3 to 5 focused talking points and questions for {_about(_cal_ev(ev))}."),
    )
    return InsightCandidate(
        "imminent_meeting_prep_gap", "imminent_meeting_prep_gap", "calendar",
        "high" if mins_until <= 35 else "normal",
        f"imminent_meeting_prep_gap:{ev.event_id}:{start.strftime('%Y%m%dT%H%M')}",
        stable_hash(
            ev.event_id, start.isoformat(), ev.title, ev.url,
            *sorted(m.message_id for m in matched_msgs),
            *sorted(w.item_id for w in matched_items),
        ),
        "proactive.imminent_meeting_prep_gap.title", "proactive.imminent_meeting_prep_gap.body",
        (("title", ev.title), ("minutes_until", str(mins_until)),
         ("unread_count", str(len(matched_msgs))),
         ("open_items_count", str(len(matched_items)))),
        evidence, tuple(sorted(sources)),
        tuple(sorted({normalize_email(a) for a in ev.attendees if a})[:5]),
        start, None, 0.90, (("vip_attendee", 0.20),) if has_vip else (), options, True,
        f"Prep gap before {ev.title}",
        f"'{ev.title}' starts in {mins_until} min with {len(matched_msgs)} unread "
        f"attendee message(s) and {len(matched_items)} related open item(s).",
    )


def _commitment_calendar_match(
    commit_dt: datetime, commit_tokens: frozenset[str], events: tuple[CalendarEvent, ...]
) -> tuple[bool, CalendarEvent | None]:
    commit_end = commit_dt + timedelta(hours=1)
    clash: CalendarEvent | None = None
    for ev in events:
        if not _is_active_opaque_event(ev):
            continue
        ev_start, ev_end = _to_utc(ev.start_utc), _to_utc(ev.end_utc)
        near = abs((ev_start - commit_dt).total_seconds()) <= 90 * 60
        overlaps = ev_start < commit_end and ev_end > commit_dt
        if not (near or overlaps):
            continue
        if commit_tokens & tokenize_topic(f"{ev.title} {ev.location}"):
            return True, None
        if overlaps and clash is None:
            clash = ev
    return False, clash


def _make_discrepancy_candidate(
    *, ref_id: str, source: str, kind: str, title: str, snippet: str, url: str,
    commit_dt: datetime, clash_event: CalendarEvent | None,
    cal_sources: tuple[str, ...], now: datetime,
) -> InsightCandidate:
    is_clash = clash_event is not None
    hours_until = (commit_dt - now).total_seconds() / 3600.0
    urgency = (
        ("critical" if hours_until <= 24.0 else "high")
        if is_clash
        else ("high" if hours_until <= 48.0 else "normal")
    )
    sources = {source} | set(cal_sources or ("calendar",))
    evidence = [EvidenceRef(ref_id, source, kind, title, commit_dt, url, snippet[:160])]
    if clash_event is not None:
        sources.add(clash_event.source)
        evidence.append(_cal_ev(clash_event))

    when_str = commit_dt.strftime("%Y-%m-%d %H:%M UTC")
    inspect_opt = _opt(
        "inspect_source_email", "Inspect source details", "send_prompt",
        f"Show the full booking or commitment details from {_about(evidence[0])}.", url=url,
    )
    if is_clash and clash_event is not None:
        options = (
            _opt("resolve_calendar_clash", "Resolve calendar clash", "prefill",
                 f"Resolve the conflict between '{title}' ({when_str}) and '{clash_event.title}'.",
                 tier=2, primary=True),
            inspect_opt,
        )
        default_title = f"Calendar clash with {title}"
        default_text = (
            f"'{title}' ({when_str}) overlaps with '{clash_event.title}' on your calendar."
        )
        mode_tag = f"clash:{clash_event.event_id}"
        key_prefix = "proactive.commitment_calendar_clash"
    else:
        options = (
            _opt("draft_calendar_event", "Draft calendar event", "prefill",
                 f"Create a calendar event for '{title}' on {when_str}.", tier=2, primary=True),
            inspect_opt,
        )
        default_title = f"Missing from calendar: {title}"
        default_text = f"'{title}' is scheduled for {when_str} but is not on your calendar."
        mode_tag, key_prefix = "missing", "proactive.commitment_calendar_missing"

    return InsightCandidate(
        "commitment_calendar_discrepancy", "commitment_calendar_discrepancy", "calendar", urgency,
        f"commitment_calendar_discrepancy:{ref_id}:{commit_dt.strftime('%Y%m%dT%H%M')}",
        stable_hash(ref_id, mode_tag, commit_dt.isoformat()),
        f"{key_prefix}.title", f"{key_prefix}.body",
        (("title", title), ("when", when_str),
         ("clash_title", clash_event.title if clash_event else "")),
        tuple(evidence), tuple(sorted(sources)), (ref_id,), commit_dt, None, 0.90,
        (("calendar_clash", 0.15),) if is_clash else (), options, False,
        default_title, default_text,
    )


def _message_discrepancies(
    snapshot: ConnectorSnapshot, cal_sources: tuple[str, ...],
    now: datetime, low: datetime, high: datetime,
) -> list[InsightCandidate]:
    out: list[InsightCandidate] = []
    for msg in snapshot.messages:
        if msg.is_promotional:
            continue
        booking = msg.is_booking or is_booking_or_travel(msg.subject, msg.snippet)
        if not booking and (msg.is_bot or is_bot_sender(msg.sender)):
            continue
        dates = msg.extracted_dates or extract_explicit_datetimes(
            f"{msg.subject} {msg.snippet}", reference_utc=now, tz_name=snapshot.local_tz
        )
        upcoming = sorted(_to_utc(dt) for dt in dates if low <= _to_utc(dt) <= high)
        if not upcoming:
            continue
        matched, clash = _commitment_calendar_match(
            upcoming[0], tokenize_topic(f"{msg.subject} {msg.snippet}"), snapshot.calendar_events
        )
        if not matched:
            out.append(_make_discrepancy_candidate(
                ref_id=msg.message_id, source=msg.source, kind="booking" if booking else "message",
                title=msg.subject or msg.sender_name or "Dated commitment", snippet=msg.snippet,
                url=msg.url, commit_dt=upcoming[0], clash_event=clash,
                cal_sources=cal_sources, now=now,
            ))
    return out


def _work_item_discrepancies(
    snapshot: ConnectorSnapshot, cal_sources: tuple[str, ...],
    now: datetime, low: datetime, high: datetime,
) -> list[InsightCandidate]:
    out: list[InsightCandidate] = []
    for item in snapshot.work_items:
        if (
            item.status.strip().lower() not in _OPEN_STATUSES
            or item.kind.strip().lower() not in _COMMITMENT_KINDS
            or item.due_utc is None
        ):
            continue
        commit_dt = _to_utc(item.due_utc)
        if not (low <= commit_dt <= high):
            continue
        matched, clash = _commitment_calendar_match(
            commit_dt, tokenize_topic(item.title), snapshot.calendar_events
        )
        if not matched:
            out.append(_make_discrepancy_candidate(
                ref_id=item.item_id, source=item.source, kind=item.kind, title=item.title,
                snippet="", url=item.url, commit_dt=commit_dt, clash_event=clash,
                cal_sources=cal_sources, now=now,
            ))
    return out


def detect_commitment_calendar_discrepancy(
    snapshot: ConnectorSnapshot, *, now_utc: datetime | None = None
) -> list[InsightCandidate]:
    """Detect bookings or dated commitments missing from or clashing with the calendar."""
    now = _to_utc(now_utc or snapshot.captured_utc)
    cal_sources = _calendar_sources(snapshot)
    if not cal_sources:
        return []
    low, high = now - timedelta(hours=1), now + timedelta(days=14)
    return _message_discrepancies(snapshot, cal_sources, now, low, high) + _work_item_discrepancies(
        snapshot, cal_sources, now, low, high
    )


def detect_unanswered_high_signal_thread(
    snapshot: ConnectorSnapshot, *, now_utc: datetime | None = None
) -> list[InsightCandidate]:
    """Detect direct questions from known contacts waiting past the reply grace period."""
    now = _to_utc(now_utc or snapshot.captured_utc)
    threads: dict[str, list[InboundMessage]] = {}
    for msg in snapshot.messages:
        threads.setdefault(msg.thread_key or msg.message_id, []).append(msg)
    out: list[InsightCandidate] = []
    for thread_key, msgs in threads.items():
        if any(m.user_replied for m in msgs):
            continue
        latest = max(msgs, key=lambda m: _to_utc(m.received_utc))
        cand = _evaluate_unanswered_message(latest, thread_key, snapshot, now)
        if cand is not None:
            out.append(cand)
    return out


def _evaluate_unanswered_message(
    msg: InboundMessage, thread_key: str, snapshot: ConnectorSnapshot, now: datetime
) -> InsightCandidate | None:
    if msg.is_bot or msg.is_promotional or is_bot_sender(msg.sender):
        return None
    if not msg.direct_to_user or msg.recipient_count > 8:
        return None
    if not (msg.has_question or has_direct_question(msg.subject, msg.snippet)):
        return None
    contact = _match_contact(msg.sender, msg.sender_name, snapshot.contacts)
    if contact is None:
        return None
    vip = _is_vip_contact(contact)
    age_hours = (now - _to_utc(msg.received_utc)).total_seconds() / 3600.0
    if age_hours < (4.0 if vip else 18.0) or age_hours > 168.0:
        return None

    sender_label = msg.sender_name or contact.name or msg.sender
    salience: list[tuple[str, float]] = []
    if vip:
        salience.append(("vip_contact", 0.25))
    if contact.reply_count_90d >= 2:
        salience.append(("reciprocal_contact", 0.12))
    hours_rounded = int(round(age_hours))
    options = (
        _opt("draft_concise_reply", "Draft a concise reply", "prefill",
             f"Draft a concise reply to {sender_label} regarding '{msg.subject}'.",
             tier=2, primary=True),
        _opt("summarize_thread_questions", "Summarize the open questions", "send_prompt",
             f"Summarize the questions in {_about(_msg_ev(msg))} and suggest answers."),
        _opt("remind_tomorrow_morning", "Remind me tomorrow morning", "prefill",
             f"Remind me tomorrow at 09:00 to reply to {sender_label} about '{msg.subject}'.",
             tier=2),
    )
    return InsightCandidate(
        "unanswered_high_signal_thread", "unanswered_high_signal_thread", "mail",
        "high" if vip or age_hours >= 48.0 else "normal",
        f"unanswered_high_signal_thread:{msg.source}:{thread_key}",
        stable_hash(msg.message_id, _to_utc(msg.received_utc).isoformat(), str(msg.unread)),
        "proactive.unanswered_thread.title", "proactive.unanswered_thread.body",
        (("sender", sender_label), ("subject", msg.subject), ("age_hours", str(hours_rounded))),
        (_msg_ev(msg),), tuple(sorted({msg.source, "contacts"})),
        (normalize_email(msg.sender) or sender_label.lower(),), None, _to_utc(msg.received_utc),
        0.88, tuple(salience), options, False, f"Waiting on your reply: {sender_label}",
        f"{sender_label} asked a direct question in '{msg.subject}' "
        f"{hours_rounded}h ago and has not received a reply.",
    )


# ------------------------------------ Detector 5: Stalled Goal / Silent Blocker


def _calendar_load_ratio(
    snapshot: ConnectorSnapshot, now: datetime, due_utc: datetime,
    local_tz: ZoneInfo | timezone, from_hour: int, to_hour: int,
) -> float:
    local_now = now.astimezone(local_tz)
    horizon_days = max(1, min(3, int(((due_utc - now).total_seconds() / 86400.0) + 0.99)))
    denom = min(_WORKDAY_MINUTES, max(60.0, float((to_hour - from_hour) * 60)))
    best_ratio, total_busy = 0.0, 0
    for offset in range(horizon_days):
        day_dt = local_now.date() + timedelta(days=offset)
        day_events = _events_on_local_day(
            snapshot.calendar_events, day_dt.strftime("%Y-%m-%d"), local_tz
        )
        busy = _busy_minutes(_clip_intervals(
            day_events, _local_utc(day_dt, from_hour, 0, local_tz),
            _local_utc(day_dt, to_hour, 0, local_tz),
        ))
        total_busy += busy
        best_ratio = max(best_ratio, busy / denom)
    return max(best_ratio, total_busy / (denom * horizon_days))


def _has_scheduled_work_block(
    item: TrackedWorkItem, events: tuple[CalendarEvent, ...], now: datetime, due_utc: datetime
) -> bool:
    goal_tokens = tokenize_topic(item.title)
    entities = {e.strip().lower() for e in item.related_entities if e.strip()}
    for ev in events:
        if ev.response_status.strip().lower() == "declined":
            continue
        if not (now <= _to_utc(ev.start_utc) <= due_utc):
            continue
        if (goal_tokens & tokenize_topic(ev.title)) or any(e in ev.title.lower() for e in entities):
            return True
    return False


def _is_stalled_due_goal(item: TrackedWorkItem, now: datetime) -> datetime | None:
    if (
        item.status.strip().lower() not in _OPEN_STATUSES
        or item.kind.strip().lower() not in _GOAL_KINDS
        or item.due_utc is None
    ):
        return None
    due = _to_utc(item.due_utc)
    if not (24 * 3600 <= (due - now).total_seconds() <= 7 * 86400):
        return None
    if item.updated_utc is not None:
        if (now - _to_utc(item.updated_utc)).total_seconds() < 48 * 3600:
            return None
    return due


def _evaluate_stalled_goal(
    item: TrackedWorkItem, snapshot: ConnectorSnapshot, now: datetime,
    local_tz: ZoneInfo | timezone, cal_sources: tuple[str, ...], from_hour: int, to_hour: int,
) -> InsightCandidate | None:
    due = _is_stalled_due_goal(item, now)
    if due is None or _has_scheduled_work_block(item, snapshot.calendar_events, now, due):
        return None
    load_ratio = _calendar_load_ratio(snapshot, now, due, local_tz, from_hour, to_hour)
    blocker = item.blocked_on.strip()
    if load_ratio < 0.65 and not blocker:
        return None

    sources = {item.source}
    if load_ratio >= 0.65:
        sources.update(cal_sources or ("calendar",))
    if blocker:
        sources.add("blocker")

    days_left = max(1, int(round((due - now).total_seconds() / 86400.0)))
    nudge_suffix = f" (waiting on {blocker})." if blocker else "."
    reason_tail = (
        f" and is blocked on {blocker}." if blocker else " while your calendar is heavily booked."
    )
    options = (
        _opt("reserve_focus_slot", "Reserve a focus slot", "prefill",
             f"Find an open 90-minute slot before the deadline for '{item.title}'.",
             tier=2, primary=True),
        _opt("break_into_first_step", "Break into a 20-minute first step", "send_prompt",
             f"Break {_about(_item_ev(item))} into a 20-minute first step I can finish next."),
        _opt("draft_blocker_nudge", "Draft a blocker follow-up", "prefill",
             f"Draft a short follow-up message to unblock '{item.title}'{nudge_suffix}", tier=2),
    )
    updated_tag = _to_utc(item.updated_utc).isoformat() if item.updated_utc else "none"
    state_hash = stable_hash(
        item.item_id, item.status, blocker, due.isoformat(), updated_tag, f"{load_ratio:.2f}"
    )
    return InsightCandidate(
        "stalled_goal_silent_blocker", "stalled_goal_silent_blocker", "deadlines",
        "high" if days_left <= 2 or bool(blocker) else "normal",
        f"stalled_goal_silent_blocker:{item.source}:{item.item_id}", state_hash,
        "proactive.stalled_goal.title", "proactive.stalled_goal.body",
        (("title", item.title), ("days_left", str(days_left)),
         ("blocked_on", blocker), ("load_pct", str(int(round(load_ratio * 100))))),
        (_item_ev(item, snippet=f"Blocked on {blocker}" if blocker else ""),),
        tuple(sorted(sources)), (item.item_id, *item.related_entities[:3]), due,
        _to_utc(item.updated_utc) if item.updated_utc else None, 0.85, (), options, False,
        f"At risk before deadline: {item.title}",
        f"'{item.title}' is due in {days_left} day(s) with no progress{reason_tail}",
    )


def detect_stalled_goal_silent_blocker(
    snapshot: ConnectorSnapshot, *, now_utc: datetime | None = None,
    from_hour: int = 8, to_hour: int = 22,
) -> list[InsightCandidate]:
    """Detect stalled goals approaching deadline under heavy calendar load or blockers."""
    now = _to_utc(now_utc or snapshot.captured_utc)
    tz, cal = _resolve_tz(snapshot.local_tz), _calendar_sources(snapshot)
    return [
        c for item in snapshot.work_items
        if (c := _evaluate_stalled_goal(item, snapshot, now, tz, cal, from_hour, to_hour))
    ]


def _overload_options(subject: str, about: str = "") -> tuple[ActionOption, ...]:
    """``about``: the subject by id, for the one-click prompt, when it names titles."""
    return (
        _opt("find_alternative_slots", "Find alternative slots", "send_prompt",
             f"Find open alternative time slots to resolve {about or subject}.", primary=True),
        _opt("draft_reschedule_note", "Draft a reschedule note", "prefill",
             f"Draft a polite note proposing a new time to resolve {subject}.", tier=2),
        _opt("add_buffer_block", "Add a buffer block", "prefill",
             f"Draft a 30-minute break or buffer block around {subject}.", tier=2),
    )


def _detect_double_bookings(events: list[CalendarEvent], now: datetime) -> list[InsightCandidate]:
    horizon, candidates, seen_pairs = now + timedelta(hours=48), [], set()
    for idx, first in enumerate(events):
        s1, e1 = _to_utc(first.start_utc), _to_utc(first.end_utc)
        for second in events[idx + 1 :]:
            s2, e2 = _to_utc(second.start_utc), _to_utc(second.end_utc)
            if s2 >= e1:
                break
            ov_start, ov_end = max(s1, s2), min(e1, e2)
            ov_mins = (ov_end - ov_start).total_seconds() / 60.0
            if ov_mins < 15.0 or ov_end <= now or ov_start > horizon:
                continue
            pair = (min(first.event_id, second.event_id), max(first.event_id, second.event_id))
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            urgency = "critical" if ov_start <= now + timedelta(minutes=45) else "high"
            clash_subj = f"the overlap between '{first.title}' and '{second.title}'"
            clash_ids = (
                f"the overlap between {_about(_cal_ev(first))} and {_about(_cal_ev(second))}"
            )
            candidates.append(InsightCandidate(
                "schedule_overload_fragmentation", "schedule_overload_fragmentation", "calendar",
                urgency,
                f"schedule_overload_clash:{pair[0]}:{pair[1]}:{ov_start.strftime('%Y%m%dT%H%M')}",
                stable_hash(pair[0], pair[1], ov_start.isoformat(), ov_end.isoformat()),
                "proactive.schedule_clash.title", "proactive.schedule_clash.body",
                (("first_title", first.title), ("second_title", second.title),
                 ("overlap_minutes", str(int(round(ov_mins))))),
                (_cal_ev(first), _cal_ev(second)), tuple(sorted({first.source, second.source})),
                pair, ov_start, None, 0.95, (("hard_clash", 0.20),),
                _overload_options(clash_subj, clash_ids), False,
                f"Double-booked: {first.title} and {second.title}",
                f"'{first.title}' and '{second.title}' overlap by "
                f"{int(round(ov_mins))} min starting {ov_start.strftime('%H:%M UTC')}.",
            ))
    return candidates


def _detect_marathon_day(
    snapshot: ConnectorSnapshot, now: datetime, local_tz: ZoneInfo | timezone,
    from_hour: int, to_hour: int,
) -> list[InsightCandidate]:
    local_now = now.astimezone(local_tz)
    local_mins = local_now.hour * 60 + local_now.minute
    if from_hour * 60 <= local_mins <= 11 * 60 + 30:
        target_date = local_now.date()
    elif 18 * 60 <= local_mins <= to_hour * 60:
        target_date = local_now.date() + timedelta(days=1)
    else:
        return []
    target_day = target_date.strftime("%Y-%m-%d")
    day_events = _events_on_local_day(snapshot.calendar_events, target_day, local_tz)
    if not day_events:
        return []
    intervals = [(_to_utc(ev.start_utc), _to_utc(ev.end_utc)) for ev in day_events]
    chains = _merge_intervals(intervals, gap_minutes=5)
    longest_chain = max(chains, key=lambda pair: (pair[1] - pair[0]).total_seconds())
    longest_mins = int((longest_chain[1] - longest_chain[0]).total_seconds() / 60.0)
    total_mins = _busy_minutes(_merge_intervals(intervals, gap_minutes=0))
    lunch_s = _local_utc(target_date, 11, 30, local_tz)
    lunch_e = _local_utc(target_date, 14, 30, local_tz)
    lunch_free = _longest_free_minutes(
        _clip_intervals(day_events, lunch_s, lunch_e), lunch_s, lunch_e
    )
    if longest_mins < 270 and not (total_mins >= 390 and lunch_free < 30):
        return []
    ev_ids = sorted(ev.event_id for ev in day_events)
    ev_sources = tuple(sorted({ev.source for ev in day_events}))
    return [InsightCandidate(
        "schedule_overload_fragmentation", "schedule_overload_fragmentation", "calendar",
        "high" if longest_mins >= 330 or total_mins >= 450 else "normal",
        f"schedule_overload_day:{target_day}",
        stable_hash(target_day, str(longest_mins), str(total_mins), *ev_ids),
        "proactive.schedule_overload.title", "proactive.schedule_overload.body",
        (("day", target_day), ("contiguous_hours", f"{longest_mins / 60.0:.1f}"),
         ("total_hours", f"{total_mins / 60.0:.1f}")),
        tuple(_cal_ev(ev) for ev in day_events[:3]), ev_sources,
        (target_day,), longest_chain[0], None, 0.85, (),
        _overload_options(f"your packed schedule on {target_day}"), False,
        f"Packed schedule on {target_day}",
        f"You have {total_mins / 60.0:.1f}h of meetings on {target_day} "
        f"with a {longest_mins / 60.0:.1f}h unbroken stretch.",
    )]


def detect_schedule_overload_fragmentation(
    snapshot: ConnectorSnapshot, *, now_utc: datetime | None = None,
    from_hour: int = 8, to_hour: int = 22,
) -> list[InsightCandidate]:
    """Detect hard double-bookings and zero-break meeting marathons."""
    now, local_tz = _to_utc(now_utc or snapshot.captured_utc), _resolve_tz(snapshot.local_tz)
    opaque = sorted(
        (ev for ev in snapshot.calendar_events if _is_active_opaque_event(ev)),
        key=lambda ev: _to_utc(ev.start_utc),
    )
    return _detect_double_bookings(opaque, now) + _detect_marathon_day(
        snapshot, now, local_tz, from_hour, to_hour
    )


def _dev_blocker_kind(item: TrackedWorkItem, now: datetime) -> tuple[str, float]:
    status_low, checks_low = item.status.strip().lower(), item.checks.strip().lower()
    review_low, blocked_low = item.review_status.strip().lower(), item.blocked_on.strip().lower()
    wait_hours = (
        (now - _to_utc(item.updated_utc)).total_seconds() / 3600.0 if item.updated_utc else 0.0
    )
    if (
        status_low in {"conflict", "conflicting"}
        or checks_low in {"conflict", "conflicting"}
        or "conflict" in blocked_low
        or "conflict" in review_low
    ):
        return "conflict", wait_hours
    if checks_low in _FAILING_CHECKS:
        return "ci_failure", wait_hours
    if review_low in _REVIEW_WAITING and wait_hours >= 6.0:
        return "review_wait", wait_hours
    return "", wait_hours


def _evaluate_dev_item(
    item: TrackedWorkItem, snapshot: ConnectorSnapshot, now: datetime
) -> InsightCandidate | None:
    if item.status.strip().lower() not in _OPEN_STATUSES:
        return None
    if item.kind.strip().lower() not in _DEV_KINDS and not item.checks and not item.review_status:
        return None
    if item.author and is_bot_sender(item.author):
        return None
    blocker_kind, wait_hours = _dev_blocker_kind(item, now)
    if not blocker_kind:
        return None
    sources = {item.source}
    item_tokens = tokenize_topic(item.title)
    for msg in snapshot.messages:
        if msg.unread and item_tokens and (item_tokens & tokenize_topic(msg.subject)):
            sources.add(msg.source)
            break

    if blocker_kind in {"ci_failure", "conflict"}:
        reason = "merge conflict" if blocker_kind == "conflict" else "failing CI checks"
        urgency, key_prefix = "high", "proactive.dev_ci_blocker"
        options = (
            _opt("diagnose_ci_failure", "Diagnose the failure", "send_prompt",
                 f"Inspect {_about(_item_ev(item))} and diagnose its {reason}.",
                 primary=True, url=item.url),
            _opt("draft_fix_plan", "Draft a fix plan", "send_prompt",
                 f"Outline a concise fix plan for {_about(_item_ev(item))} ({reason})."),
        )
        default_title = f"Blocked workstream: {item.title}"
        default_text = f"'{item.title}' has {reason} blocking progress."
    else:
        urgency = "high" if wait_hours >= 24.0 else "normal"
        key_prefix = "proactive.dev_review_waiting"
        options = (
            _opt("summarize_pr_review", "Summarize PR for review", "send_prompt",
                 f"Summarize the changes and review areas for {_about(_item_ev(item))}.",
                 primary=True, url=item.url),
            _opt("draft_fix_plan", "Draft review notes", "send_prompt",
                 f"Draft concise review feedback points for {_about(_item_ev(item))}."),
        )
        default_title = f"Review waiting: {item.title}"
        default_text = f"'{item.title}' has been waiting for review for {int(round(wait_hours))}h."

    return InsightCandidate(
        "dev_workstream_blocker", "dev_workstream_blocker", "agents", urgency,
        f"dev_workstream_blocker:{item.source}:{item.item_id}",
        stable_hash(
            item.item_id, item.status.strip().lower(), item.checks.strip().lower(),
            item.review_status.strip().lower(), item.blocked_on.strip().lower(),
        ),
        f"{key_prefix}.title", f"{key_prefix}.body",
        (("title", item.title), ("checks", item.checks.strip().lower()),
         ("review_status", item.review_status.strip().lower()),
         ("wait_hours", str(int(round(wait_hours))))),
        (_item_ev(item),), tuple(sorted(sources)), (item.item_id, *item.related_entities[:3]),
        None, _to_utc(item.updated_utc) if item.updated_utc else None, 0.90, (), options, False,
        default_title, default_text,
    )


def detect_dev_workstream_blocker(
    snapshot: ConnectorSnapshot, *, now_utc: datetime | None = None
) -> list[InsightCandidate]:
    """Detect failing CI checks, merge conflicts, or stale PR review requests."""
    now = _to_utc(now_utc or snapshot.captured_utc)
    return [c for item in snapshot.work_items if (c := _evaluate_dev_item(item, snapshot, now))]


def run_detectors(
    snapshot: ConnectorSnapshot, *, now_utc: datetime | None = None,
    enabled_topics: Collection[str] | None = None, from_hour: int = 8, to_hour: int = 22,
) -> list[InsightCandidate]:
    """Run all enabled detectors against ``snapshot`` and return raw candidates."""
    now = _to_utc(now_utc or snapshot.captured_utc)
    allowed = None if enabled_topics is None else {str(t).strip().lower() for t in enabled_topics}
    out: list[InsightCandidate] = []
    if allowed is None or "calendar" in allowed:
        out.extend(
            detect_open_day_planner(snapshot, now_utc=now, from_hour=from_hour, to_hour=to_hour)
        )
        out.extend(detect_imminent_meeting_prep_gap(snapshot, now_utc=now))
        out.extend(detect_commitment_calendar_discrepancy(snapshot, now_utc=now))
        out.extend(detect_schedule_overload_fragmentation(
            snapshot, now_utc=now, from_hour=from_hour, to_hour=to_hour
        ))
    if allowed is None or "mail" in allowed:
        out.extend(detect_unanswered_high_signal_thread(snapshot, now_utc=now))
    if allowed is None or "deadlines" in allowed:
        out.extend(detect_stalled_goal_silent_blocker(
            snapshot, now_utc=now, from_hour=from_hour, to_hour=to_hour
        ))
    if allowed is None or "agents" in allowed:
        out.extend(detect_dev_workstream_blocker(snapshot, now_utc=now))
    return out


__all__ = [
    "detect_commitment_calendar_discrepancy", "detect_dev_workstream_blocker",
    "detect_imminent_meeting_prep_gap", "detect_open_day_planner",
    "detect_schedule_overload_fragmentation", "detect_stalled_goal_silent_blocker",
    "detect_unanswered_high_signal_thread", "run_detectors",
]
