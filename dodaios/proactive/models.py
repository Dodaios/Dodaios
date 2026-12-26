"""Shared data models and canonical state hashing for proactive intelligence."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

PROACTIVE_INSIGHT_KIND: Final[str] = "proactive_insight"
PROACTIVE_INSIGHT_RESOLVED_KIND: Final[str] = "proactive_insight_resolved"

DETECTOR_IDS: Final[tuple[str, ...]] = (
    "open_day_planner",
    "imminent_meeting_prep_gap",
    "commitment_calendar_discrepancy",
    "unanswered_high_signal_thread",
    "stalled_goal_silent_blocker",
    "schedule_overload_fragmentation",
    "dev_workstream_blocker",
)

FEEDBACK_OUTCOMES: Final[tuple[str, ...]] = (
    "acted",
    "dismissed",
    "snoozed",
    "not_useful",
    "less_like_this",
    "ignored_expired",
)


def _iso_utc(moment: datetime | None) -> str | None:
    """Serialize a datetime to canonical UTC ISO-8601 text, or ``None``."""
    if moment is None:
        return None
    aware = moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)
    return aware.isoformat()


@dataclass(frozen=True, slots=True)
class CalendarEvent:
    """Normalized calendar entry from any connected calendar provider."""

    event_id: str
    source: str
    title: str
    start_utc: datetime
    end_utc: datetime
    all_day: bool = False
    transparent: bool = False
    response_status: str = "accepted"
    attendees: tuple[str, ...] = ()
    organizer: str = ""
    location: str = ""
    url: str = ""
    recurring: bool = False
    is_ooo: bool = False


@dataclass(frozen=True, slots=True)
class InboundMessage:
    """Normalized inbound message from email or chat connectors."""

    message_id: str
    source: str
    thread_key: str
    sender: str
    sender_name: str
    subject: str
    snippet: str
    received_utc: datetime
    direct_to_user: bool = True
    recipient_count: int = 1
    is_bot: bool = False
    is_promotional: bool = False
    unread: bool = True
    user_replied: bool = False
    has_question: bool = False
    extracted_dates: tuple[datetime, ...] = ()
    labels: tuple[str, ...] = ()
    url: str = ""
    is_booking: bool = False


@dataclass(frozen=True, slots=True)
class TrackedWorkItem:
    """Normalized goal, open loop, deadline, or development work item."""

    item_id: str
    source: str
    kind: str
    title: str
    due_utc: datetime | None = None
    updated_utc: datetime | None = None
    status: str = "open"
    checks: str = ""
    review_status: str = ""
    author: str = ""
    url: str = ""
    related_entities: tuple[str, ...] = ()
    blocked_on: str = ""


@dataclass(frozen=True, slots=True)
class ContactRecord:
    """Known correspondent record used for relationship salience."""

    name: str
    emails: tuple[str, ...] = ()
    relationship: str = "other"
    favorite: bool = False
    reply_count_90d: int = 0


@dataclass(frozen=True, slots=True)
class ConnectorSnapshot:
    """Point-in-time read-only snapshot across all connected data sources."""

    captured_utc: datetime
    local_tz: str = "UTC"
    connected_sources: tuple[str, ...] = ()
    calendar_events: tuple[CalendarEvent, ...] = ()
    messages: tuple[InboundMessage, ...] = ()
    work_items: tuple[TrackedWorkItem, ...] = ()
    contacts: tuple[ContactRecord, ...] = ()
    active_turn: bool = False
    last_brief_utc: datetime | None = None
    change_epoch: str = ""


@dataclass(frozen=True, slots=True)
class EvidenceRef:
    """Concrete source item backing a proactive insight."""

    ref_id: str
    source: str
    kind: str
    title: str
    timestamp_utc: datetime | None = None
    url: str = ""
    snippet: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ref_id": self.ref_id,
            "source": self.source,
            "kind": self.kind,
            "title": self.title,
            "timestamp_utc": _iso_utc(self.timestamp_utc),
            "url": self.url,
            "snippet": self.snippet,
        }


@dataclass(frozen=True, slots=True)
class ActionOption:
    """Safe, user-initiated follow-up action attached to an insight."""

    id: str
    label_key: str
    label: str
    action: str
    prompt: str = ""
    tier: int = 1
    primary: bool = False
    section: str = ""
    url: str = ""
    params: tuple[tuple[str, str], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label_key": self.label_key,
            "label": self.label,
            "action": self.action,
            "prompt": self.prompt,
            "tier": self.tier,
            "primary": self.primary,
            "section": self.section,
            "url": self.url,
            "params": dict(self.params),
        }


@dataclass(frozen=True, slots=True)
class InsightCandidate:
    """Unscored detector finding awaiting admission, scoring, and routing."""

    detector_id: str
    category: str
    topic: str
    urgency: str
    fingerprint: str
    material_state_hash: str
    title_key: str
    body_key: str
    template_params: tuple[tuple[str, str], ...] = ()
    evidence: tuple[EvidenceRef, ...] = ()
    corroborating_sources: tuple[str, ...] = ()
    entity_keys: tuple[str, ...] = ()
    event_time_utc: datetime | None = None
    origin_time_utc: datetime | None = None
    actionability: float = 0.8
    salience_hints: tuple[tuple[str, float], ...] = ()
    options: tuple[ActionOption, ...] = ()
    prep_eligible: bool = False
    default_title: str = ""
    default_text: str = ""
    draft: dict[str, Any] | None = None

    def params_dict(self) -> dict[str, str]:
        return dict(self.template_params)

    def salience_dict(self) -> dict[str, float]:
        return dict(self.salience_hints)


@dataclass(frozen=True, slots=True)
class GateDecision:
    """Decision-theoretic routing verdict for a single insight candidate."""

    mode: str
    advantage: float
    benefit: float
    p_accept: float
    interruption_cost: float
    pacing_penalty: float
    wait_value: float
    reason: str
    defer_until_utc: datetime | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "advantage": round(self.advantage, 4),
            "benefit": round(self.benefit, 4),
            "p_accept": round(self.p_accept, 4),
            "interruption_cost": round(self.interruption_cost, 4),
            "pacing_penalty": round(self.pacing_penalty, 4),
            "wait_value": round(self.wait_value, 4),
            "reason": self.reason,
            "defer_until_utc": _iso_utc(self.defer_until_utc),
        }


@dataclass(frozen=True, slots=True)
class ProactiveInsight:
    """Rendered proactive insight ready for persistence and lead delivery."""

    insight_id: str
    detector_id: str
    category: str
    topic: str
    urgency: str
    title: str
    text: str
    voice: str
    voice_by: str
    voice_lang: str
    push: bool
    expires_ms: int
    options: tuple[ActionOption, ...]
    evidence: tuple[EvidenceRef, ...]
    sources: tuple[str, ...]
    fingerprint: str
    material_state_hash: str
    score_summary: dict[str, float]
    draft: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "insight_id": self.insight_id,
            "detector_id": self.detector_id,
            "category": self.category,
            "topic": self.topic,
            "urgency": self.urgency,
            "title": self.title,
            "text": self.text,
            "voice": self.voice,
            "voice_by": self.voice_by,
            "voice_lang": self.voice_lang,
            "push": self.push,
            "expires_ms": self.expires_ms,
            "options": [opt.to_dict() for opt in self.options],
            "evidence": [ev.to_dict() for ev in self.evidence],
            "sources": list(self.sources),
            "fingerprint": self.fingerprint,
            "material_state_hash": self.material_state_hash,
            "score_summary": dict(self.score_summary),
        }
        if self.draft is not None:
            payload["draft"] = dict(self.draft)
        return payload

    def to_notice_payload(self) -> dict[str, Any]:
        payload = self.to_dict()
        payload["kind"] = PROACTIVE_INSIGHT_KIND
        return payload


@dataclass(frozen=True, slots=True)
class CycleReport:
    """Summary of one proactive scan and decision cycle."""

    scanned: bool
    emitted: tuple[ProactiveInsight, ...] = ()
    deferred: int = 0
    digest_queued: int = 0
    suppressed: int = 0
    prepared: int = 0
    connected_sources: tuple[str, ...] = ()
    skip_reason: str = ""
    decisions: tuple[tuple[str, GateDecision], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "scanned": self.scanned,
            "emitted": [item.to_dict() for item in self.emitted],
            "deferred": self.deferred,
            "digest_queued": self.digest_queued,
            "suppressed": self.suppressed,
            "prepared": self.prepared,
            "connected_sources": list(self.connected_sources),
            "skip_reason": self.skip_reason,
            "decisions": [
                {"fingerprint": fp, "decision": dec.to_dict()}
                for fp, dec in self.decisions
            ],
        }


def _normalize_event(ev: CalendarEvent) -> list[Any]:
    return [
        ev.source,
        ev.event_id,
        ev.title,
        _iso_utc(ev.start_utc),
        _iso_utc(ev.end_utc),
        ev.all_day,
        ev.transparent,
        ev.response_status,
        sorted(ev.attendees),
        ev.organizer,
        ev.location,
        ev.url,
        ev.recurring,
        ev.is_ooo,
    ]


def _normalize_message(msg: InboundMessage) -> list[Any]:
    return [
        msg.source,
        msg.message_id,
        msg.thread_key,
        msg.sender,
        msg.sender_name,
        msg.subject,
        msg.snippet,
        _iso_utc(msg.received_utc),
        msg.direct_to_user,
        msg.recipient_count,
        msg.is_bot,
        msg.is_promotional,
        msg.unread,
        msg.user_replied,
        msg.has_question,
        sorted(_iso_utc(dt) or "" for dt in msg.extracted_dates),
        sorted(msg.labels),
        msg.url,
        msg.is_booking,
    ]


def _normalize_work_item(item: TrackedWorkItem) -> list[Any]:
    return [
        item.source,
        item.item_id,
        item.kind,
        item.title,
        _iso_utc(item.due_utc),
        _iso_utc(item.updated_utc),
        item.status,
        item.checks,
        item.review_status,
        item.author,
        item.url,
        sorted(item.related_entities),
        item.blocked_on,
    ]


def compute_change_epoch(snapshot: ConnectorSnapshot) -> str:
    """Deterministic SHA-256 digest of connector state, ignoring capture metadata."""
    events = sorted((_normalize_event(ev) for ev in snapshot.calendar_events), key=str)
    messages = sorted((_normalize_message(msg) for msg in snapshot.messages), key=str)
    work_items = sorted((_normalize_work_item(item) for item in snapshot.work_items), key=str)
    canonical = {
        "connected_sources": sorted(set(snapshot.connected_sources)),
        "calendar_events": events,
        "messages": messages,
        "work_items": work_items,
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


__all__ = [
    "DETECTOR_IDS",
    "FEEDBACK_OUTCOMES",
    "PROACTIVE_INSIGHT_KIND",
    "PROACTIVE_INSIGHT_RESOLVED_KIND",
    "ActionOption",
    "CalendarEvent",
    "ConnectorSnapshot",
    "ContactRecord",
    "CycleReport",
    "EvidenceRef",
    "GateDecision",
    "InboundMessage",
    "InsightCandidate",
    "ProactiveInsight",
    "TrackedWorkItem",
    "compute_change_epoch",
]
