"""Unit tests for proactive insight spine integration and REST/mobile routes."""

from __future__ import annotations

import asyncio
import importlib
import sys
import types
from datetime import datetime
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat import proactive, proactive_checks, proactive_voice, recall, runner_api
from dodaios.agent_chat.proactive_settings import ProactiveSettings
from dodaios.mobile import devices as devices_mod
from dodaios.mobile import notify as notify_mod
from dodaios.mobile import webpush as webpush_mod
from dodaios.mobile.devices import MobileDevices, PushSubscription
from dodaios.mobile.notify import MobilePushNotifier
from dodaios.mobile.timeline import fold_events
from dodaios.mobile.webpush import VapidKeys
from dodaios.ui.web import mobile_routes
from dodaios.ui.web.agent_chat_routes import router as agent_chat_router
from dodaios.ui.web.missions_auth import issue_token, reset_tokens
from dodaios.ui.web.surface_security import COOKIE_NAME, SurfaceSecurity

# ── helpers ──────────────────────────────────────────────────────────────────


def _ev(seq: int, event_kind: str, **payload: object) -> dict[str, Any]:
    return {"seq": seq, "ts_ms": 1_700_000_000_000 + seq, "kind": event_kind, "payload": payload}


def _install_fake_proactive(
    monkeypatch: pytest.MonkeyPatch,
    *,
    engine: Any = None,
    run_scan_now: Any = None,
    relevant_sources: Any = None,
) -> None:
    """Patch dodaios.proactive.engine/collectors cleanly whether or not files exist yet."""
    try:
        engine_mod = importlib.import_module("dodaios.proactive.engine")
        if engine is not None:
            monkeypatch.setattr(engine_mod, "get_engine", lambda: engine)
        if run_scan_now is not None:
            monkeypatch.setattr(engine_mod, "run_scan_now", run_scan_now)
    except ModuleNotFoundError:
        fake_engine_mod = types.ModuleType("dodaios.proactive.engine")
        fake_engine_mod.get_engine = lambda: engine  # type: ignore[attr-defined]
        fake_engine_mod.run_scan_now = run_scan_now  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "dodaios.proactive.engine", fake_engine_mod)

    if relevant_sources is not None:
        try:
            collectors_mod = importlib.import_module("dodaios.proactive.collectors")
            monkeypatch.setattr(collectors_mod, "relevant_connected_sources", relevant_sources)
        except ModuleNotFoundError:
            fake_collectors = types.ModuleType("dodaios.proactive.collectors")
            fake_collectors.relevant_connected_sources = relevant_sources  # type: ignore[attr-defined]
            monkeypatch.setitem(sys.modules, "dodaios.proactive.collectors", fake_collectors)


class _FakeEngine:
    def __init__(self) -> None:
        self.overview_calls: list[int] = []
        self.feedback_calls: list[dict[str, Any]] = []
        self.undo_calls: list[str] = []
        self.unmute_calls: list[str] = []
        self.known_ids: set[str] = {"ins_1"}
        self.muted_categories: list[str] = ["open_day_planner"]
        self.digest_text: str = ""

    def digest_context(self) -> str:
        return self.digest_text

    def overview(self, *, limit: int = 30) -> dict[str, Any]:
        self.overview_calls.append(limit)
        return {
            "available": True,
            "recent": [{"insight_id": "ins_1", "category": "open_day_planner"}],
            "muted_categories": list(self.muted_categories),
        }

    async def record_feedback(
        self,
        insight_id: str,
        *,
        outcome: str,
        option_id: str = "",
        option_label: str = "",
        snooze_minutes: int = 60,
        category: str = "",
        topic: str = "",
        emit_fn: Any = None,
    ) -> dict[str, Any] | None:
        self.feedback_calls.append(
            {
                "insight_id": insight_id,
                "outcome": outcome,
                "option_id": option_id,
                "option_label": option_label,
                "snooze_minutes": snooze_minutes,
                "category": category,
                "topic": topic,
                "has_emit": emit_fn is not None,
            }
        )
        if insight_id not in self.known_ids:
            return None
        if emit_fn is not None:
            await emit_fn(
                {
                    "kind": "proactive_insight_resolved",
                    "insight_id": insight_id,
                    "status": outcome,
                    "option_id": option_id,
                    "option_label": option_label,
                }
            )
        return {"ok": True, "insight_id": insight_id, "outcome": outcome}

    async def undo_feedback(
        self,
        insight_id: str,
        *,
        emit_fn: Any = None,
    ) -> dict[str, Any] | None:
        self.undo_calls.append(insight_id)
        if insight_id not in self.known_ids:
            return None
        if emit_fn is not None:
            await emit_fn(
                {
                    "kind": "proactive_insight_resolved",
                    "insight_id": insight_id,
                    "status": "reopened",
                    "option_label": "",
                }
            )
        return {"ok": True, "insight_id": insight_id, "status": "reopened"}

    def unmute_category(self, category: str) -> bool:
        self.unmute_calls.append(category)
        if category in self.muted_categories:
            self.muted_categories.remove(category)
            return True
        return False


class _FakeLeadService:
    def __init__(self, session_id: str = "lead-1") -> None:
        self._session_id = session_id
        self.notices: list[tuple[str, dict[str, Any]]] = []
        self.listeners: list[Any] = []
        self.store = SimpleNamespace(
            lead_session_id=lambda: session_id,
            get_session=lambda sid: (
                SimpleNamespace(session_id=session_id, surface="jarvis", title="Lead")
                if sid == session_id
                else None
            ),
            list_sessions=lambda limit=1, surface="": [
                SimpleNamespace(session_id=session_id, surface="jarvis", title="Lead")
            ],
            list_events=lambda sid, after_seq=0, tail=None: [],
            finished_turn_count=lambda since_ms, exclude_session="": 0,
        )

    def is_running(self, session_id: str) -> bool:
        return False

    def add_event_listener(self, fn: Any) -> None:
        self.listeners.append(fn)

    async def post_notice(self, session_id: str, payload: dict[str, Any]) -> None:
        self.notices.append((session_id, dict(payload)))


# ── recall + runner_api ──────────────────────────────────────────────────────


# ── proactive_voice ──────────────────────────────────────────────────────────


# ── mobile timeline ──────────────────────────────────────────────────────────


def test_mobile_timeline_folds_proactive_insight_and_patches_resolution_and_undo() -> None:
    events = [
        _ev(
            1,
            "notice",
            kind="proactive_insight",
            insight_id="ins_1",
            category="imminent_meeting_prep_gap",
            urgency="high",
            title="Prep for sync",
            voice="Your sync with Maya starts in 30 minutes and she emailed new slides.",
            sources=["google_calendar", "gmail", "a", "b", "c", "d", "extra_dropped"],
            options=[
                {
                    "id": "opt_1",
                    "label": "Summarize her slides",
                    "action": "send_prompt",
                    "prompt": "Summarize Maya's slides",
                    "primary": True,
                },
                {
                    "id": "opt_2",
                    "label": "Draft talking points",
                    "action": "prefill",
                    "prompt": "Draft talking points",
                    "primary": False,
                },
                {"id": "opt_3", "label": "Third", "action": "send_prompt"},
                {"id": "opt_4", "label": "Fourth", "action": "send_prompt"},
                {"id": "opt_5", "label": "Fifth dropped", "action": "send_prompt"},
            ],
        )
    ]

    open_view = fold_events(events)
    assert len(open_view["rows"]) == 1
    row = open_view["rows"][0]
    assert row["kind"] == "notice"
    assert row["notice_kind"] == "proactive_insight"
    assert row["insight_id"] == "ins_1"
    assert row["category"] == "imminent_meeting_prep_gap"
    assert row["urgency"] == "high"
    assert row["title"] == "Prep for sync"
    assert row["sources"] == ["google_calendar", "gmail", "a", "b", "c", "d"]
    assert len(row["options"]) == 4
    assert row["options"][0] == {
        "id": "opt_1",
        "label": "Summarize her slides",
        "action": "send_prompt",
        "prompt": "Summarize Maya's slides",
        "primary": True,
    }
    assert row["resolved"] == "" and row["chosen_option_label"] == ""

    # Settling patches the row in place and never appends a second row.
    events.append(
        _ev(
            2,
            "notice",
            kind="proactive_insight_resolved",
            insight_id="ins_1",
            status="acted",
            option_label="Summarize her slides",
        )
    )
    settled_view = fold_events(events)
    assert len(settled_view["rows"]) == 1
    settled = settled_view["rows"][0]
    assert settled["resolved"] == "acted"
    assert settled["status"] == "acted"
    assert settled["chosen_option_label"] == "Summarize her slides"

    # Reopening via undo clears resolved and option label in place.
    events.append(
        _ev(
            3,
            "notice",
            kind="proactive_insight_resolved",
            insight_id="ins_1",
            status="reopened",
            option_label="",
        )
    )
    reopened_view = fold_events(events)
    assert len(reopened_view["rows"]) == 1
    reopened = reopened_view["rows"][0]
    assert reopened["resolved"] == ""
    assert reopened["status"] == "reopened"
    assert reopened["chosen_option_label"] == ""

    # Unmatched settlement events are ignored cleanly.
    events.append(
        _ev(
            4,
            "notice",
            kind="proactive_insight_resolved",
            insight_id="ins_unknown",
            status="dismissed",
        )
    )
    assert len(fold_events(events)["rows"]) == 1


# ── mobile notify ────────────────────────────────────────────────────────────


class _PushSender:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict[str, Any]]] = []

    async def send(
        self,
        subscription: Any,
        payload: dict[str, Any],
        *,
        ttl_s: int = 0,
        urgency: str = "normal",
    ) -> str:
        self.sent.append((subscription.endpoint, {**payload, "urgency": urgency}))
        return "sent"


@pytest.mark.asyncio
async def test_mobile_push_only_pushes_high_urgency_insights_and_never_resolved(
    tmp_path: Any,
) -> None:
    store = MobileDevices(tmp_path / "devices.json")
    device, _ = store.redeem(store.issue_code()["code"], "Phone")
    store.set_push(
        device.id,
        PushSubscription(endpoint="https://push.test/phone", p256dh="k" * 32, auth="a" * 16),
    )
    sender = _PushSender()
    notifier = MobilePushNotifier(
        devices=store,
        sender=sender,
        lead_session_id=lambda: "lead-1",
        assistant_name=lambda: "Dodaios",
    )

    # Low/normal insight with push=False stays quiet in pocket.
    notifier.listener(
        "lead-1",
        _ev(
            1,
            "notice",
            kind="proactive_insight",
            insight_id="ins_quiet",
            urgency="normal",
            push=False,
            title="Open day",
            voice="Your calendar is open today.",
        ),
    )
    # Resolved settlement event never pushes, even if push=True is erroneously set.
    notifier.listener(
        "lead-1",
        _ev(
            2,
            "notice",
            kind="proactive_insight_resolved",
            insight_id="ins_quiet",
            status="dismissed",
            push=True,
            text="Dismissed",
        ),
    )
    # High-urgency insight with push=True reaches the phone.
    notifier.listener(
        "lead-1",
        _ev(
            3,
            "notice",
            kind="proactive_insight",
            insight_id="ins_urgent",
            urgency="high",
            push=True,
            title="Flight gate changed",
            voice="Your gate changed to B14 and boarding starts in 25 minutes.",
        ),
    )
    await asyncio.sleep(0.05)

    assert len(sender.sent) == 1
    _endpoint, pushed = sender.sent[0]
    assert pushed["tag"] == "notice-3"
    assert pushed["title"] == "Flight gate changed"
    assert "B14" in pushed["body"]
    assert pushed["kind"] == "proactive_insight"
    assert pushed["urgency"] == "high"


# ── proactive_checks spine ───────────────────────────────────────────────────


# ── desktop lead REST routes ─────────────────────────────────────────────────


# ── mobile REST route ────────────────────────────────────────────────────────


