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
from dodaios.ui.web.surface_security import (
    COOKIE_NAME,
    MOBILE_COOKIE_NAME,
    MOBILE_COOKIE_PATH,
    SurfaceSecurity,
)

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


def test_insight_replay_and_messages_from_events_include_options() -> None:
    payload: dict[str, Any] = {
        "kind": recall.PROACTIVE_INSIGHT_KIND,
        "insight_id": "ins_42",
        "category": "open_day_planner",
        "title": "Unplanned day",
        "voice": "Your calendar is completely open today and two threads mention plans.",
        "text": "Fallback body text.",
        "options": [
            {"id": "opt_1", "label": "Find plans in my emails", "action": "send_prompt"},
            {"id": "opt_2", "label": "Draft a plan for today", "action": "send_prompt"},
        ],
    }

    with_id = recall.insight_replay(7, payload, with_id=True)
    assert "[ev:7]" in with_id
    assert "open_day_planner" in with_id
    assert "Unplanned day" in with_id
    assert "completely open today" in with_id
    assert 'Options offered: "Find plans in my emails", "Draft a plan for today"' in with_id

    without_id = recall.insight_replay(7, payload, with_id=False)
    assert "[ev:7]" not in without_id
    assert "completely open today" in without_id

    events = [
        _ev(7, "notice", **payload),
        _ev(8, "user_message", text="Do the first one"),
    ]
    messages = runner_api.messages_from_events(events, recall_ids=True)
    assert len(messages) == 2
    assert messages[0].role == "assistant"
    assert "[ev:7]" in str(messages[0].content)
    assert '"Find plans in my emails"' in str(messages[0].content)
    assert messages[1].role == "user" and messages[1].content == "Do the first one"

    assert recall.rendered_notice_chars(events, spill=True) == len(with_id)
    assert recall.rendered_notice_chars(events, spill=False) == len(without_id)


def test_insight_replay_handles_empty_payload_and_text_fallback() -> None:
    assert recall.insight_replay(1, {"kind": recall.PROACTIVE_INSIGHT_KIND}) == ""
    text_only = recall.insight_replay(
        2,
        {"kind": recall.PROACTIVE_INSIGHT_KIND, "text": "PR checks failed on main."},
        with_id=False,
    )
    assert "PR checks failed on main." in text_only
    assert "Options offered" not in text_only


# ── proactive_voice ──────────────────────────────────────────────────────────


def test_proactive_voice_includes_proactive_insight_and_respects_existing_voice() -> None:
    assert "proactive_insight" in proactive_voice.VOICED_KINDS
    assert proactive_voice.wants_voice({"kind": "proactive_insight", "text": "Check your mail."})
    assert not proactive_voice.wants_voice(
        {"kind": "proactive_insight", "text": "Raw", "voice": "Already framed."}
    )

    stored: list[dict[str, Any]] = []
    prompts: list[str] = []

    async def write(prompt: str) -> str:
        prompts.append(prompt)
        return "You have an unread reply from Maya before your 2pm call."

    async def emit(payload: dict[str, Any]) -> None:
        stored.append(payload)

    def situation(_svc: Any, _sid: str, _extra: list[str]) -> proactive_voice.Situation:
        return proactive_voice.Situation(
            now=datetime(2026, 11, 18, 13, 0, tzinfo=ZoneInfo("UTC")),
            language="en",
            assistant_name="Dodaios",
        )

    desk = proactive_voice.VoiceDesk(write=write, situation=situation, settle_s=0.0, timeout_s=1.0)
    asyncio.run(
        desk.tell(
            None,
            "s1",
            {
                "kind": "proactive_insight",
                "title": "Unread email before meeting",
                "text": "Maya sent an updated agenda.",
            },
            emit,
        )
    )
    assert len(prompts) == 1 and "Maya sent an updated agenda." in prompts[0]
    assert stored[0]["voice"] == "You have an unread reply from Maya before your 2pm call."
    assert stored[0]["voice_by"] == "model"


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


@pytest.mark.asyncio
async def test_run_context_appends_proactive_digest_for_brief_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _FakeEngine()
    engine.digest_text = "Cross-connector digest:\n- Two PRs await review."
    _install_fake_proactive(monkeypatch, engine=engine)

    # Isolate from unrelated life_admin / standing / ritual state.
    async def empty_parts(_tags: tuple[str, ...]) -> list[str]:
        return []

    monkeypatch.setattr(proactive_checks, "_life_admin_parts", empty_parts)
    monkeypatch.setattr(proactive_checks, "_standing_parts", empty_parts)
    monkeypatch.setattr(proactive_checks, "_ritual_parts", empty_parts)

    brief_ctx = await proactive_checks.run_context(None, "task-1", (proactive.BRIEF_TAG,))
    assert "Two PRs await review." in brief_ctx

    non_brief_ctx = await proactive_checks.run_context(None, "task-1", ("society",))
    assert "Two PRs await review." not in non_brief_ctx


@pytest.mark.asyncio
async def test_precheck_skip_uses_relevant_sources_and_skips_when_insights_delivered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = ProactiveSettings(level="important", topics=("mail", "calendar"), interval_hours=3)
    svc = _FakeLeadService()
    runtime = SimpleNamespace(store=None)

    async def fake_load_settings(_store: Any = None) -> ProactiveSettings:
        return settings

    async def fake_urgent() -> int:
        return 0

    monkeypatch.setattr(proactive_checks, "load_settings", fake_load_settings)
    monkeypatch.setattr("dodaios.agent_chat.open_loops.due_loops", lambda: [])
    monkeypatch.setattr("dodaios.memory.vault.runtime.upcoming", lambda days=0: [])
    monkeypatch.setattr("dodaios.agent_chat.attention.attention_of", lambda _svc: None)
    monkeypatch.setattr("dodaios.life_admin.service.peek_urgent_count", fake_urgent)

    # Case 1: scan delivers >= 1 structured insight and nothing else is pending -> skip prose run.
    async def scan_emits(*, service: Any = None, settings: Any = None) -> dict[str, Any]:
        return {"scanned": True, "emitted": [{"insight_id": "ins_1"}]}

    _install_fake_proactive(
        monkeypatch,
        run_scan_now=scan_emits,
        relevant_sources=lambda topics: ["gmail"],
    )
    reason = await proactive_checks.precheck_skip(runtime, svc, (proactive_checks.CHECK_TAG,))
    assert reason == "cross-connector proactive insights already delivered"

    # Case 2: scan emits, but a due open loop still needs the prose routine -> do NOT skip.
    monkeypatch.setattr(
        "dodaios.agent_chat.open_loops.due_loops",
        lambda: [SimpleNamespace(id="loop-1", text="Call Maya")],
    )
    reason_with_loop = await proactive_checks.precheck_skip(
        runtime, svc, (proactive_checks.CHECK_TAG,)
    )
    assert reason_with_loop == ""

    # Case 3: scan emits 0 insights, unrelated plugin (e.g. Spotify) connected,
    # relevant_connected_sources returns [] -> skips cleanly!
    monkeypatch.setattr("dodaios.agent_chat.open_loops.due_loops", lambda: [])

    async def scan_empty(*, service: Any = None, settings: Any = None) -> dict[str, Any]:
        return {"scanned": True, "emitted": []}

    seen_topics: list[tuple[str, ...]] = []

    def relevant_none(topics: tuple[str, ...]) -> list[str]:
        seen_topics.append(tuple(topics))
        return []

    _install_fake_proactive(
        monkeypatch,
        run_scan_now=scan_empty,
        relevant_sources=relevant_none,
    )
    reason_no_sources = await proactive_checks.precheck_skip(
        runtime, svc, (proactive_checks.CHECK_TAG,)
    )
    assert seen_topics == [("mail", "calendar")]
    assert "no mail or calendar connected" in reason_no_sources

    # Case 4: scan raises -> caught gracefully; relevant_connected_sources finds gmail -> runs.
    async def scan_broken(*, service: Any = None, settings: Any = None) -> dict[str, Any]:
        raise RuntimeError("engine boom")

    _install_fake_proactive(
        monkeypatch,
        run_scan_now=scan_broken,
        relevant_sources=lambda topics: ["gmail"],
    )
    reason_with_gmail = await proactive_checks.precheck_skip(
        runtime, svc, (proactive_checks.CHECK_TAG,)
    )
    assert reason_with_gmail == ""


# ── desktop lead REST routes ─────────────────────────────────────────────────


def test_lead_proactive_insight_routes_end_to_end(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _FakeEngine()
    svc = _FakeLeadService()
    scan_calls: list[dict[str, Any]] = []

    async def fake_scan(*, service: Any = None, force: bool = False) -> dict[str, Any]:
        scan_calls.append({"service": service, "force": force})
        return {"scanned": True, "emitted": [{"insight_id": "ins_1"}], "deferred": 0}

    _install_fake_proactive(monkeypatch, engine=engine, run_scan_now=fake_scan)

    app = FastAPI()
    app.include_router(agent_chat_router)
    app.state.agent_chat = svc

    with TestClient(app) as client:
        # 1. POST /lead/proactive/scan
        scan_res = client.post("/api/agent-chat/lead/proactive/scan", json={"force": True})
        assert scan_res.status_code == 200
        body = scan_res.json()
        assert body["scanned"] is True and body["count"] == 1
        assert scan_calls == [{"service": svc, "force": True}]

        # 2. GET /lead/insights
        insights_res = client.get("/api/agent-chat/lead/insights?limit=15")
        assert insights_res.status_code == 200
        assert insights_res.json()["muted_categories"] == ["open_day_planner"]
        assert engine.overview_calls == [15]

        # 3. POST /lead/insights/{id}/feedback (known -> 200 + settlement notice posted)
        fb_res = client.post(
            "/api/agent-chat/lead/insights/ins_1/feedback",
            json={
                "outcome": "acted",
                "option_id": "opt_1",
                "option_label": "Draft a plan",
                "category": "open_day_planner",
                "topic": "calendar",
            },
        )
        assert fb_res.status_code == 200
        assert engine.feedback_calls[-1]["option_label"] == "Draft a plan"
        assert engine.feedback_calls[-1]["has_emit"] is True
        assert svc.notices[-1] == (
            "lead-1",
            {
                "kind": "proactive_insight_resolved",
                "insight_id": "ins_1",
                "status": "acted",
                "option_id": "opt_1",
                "option_label": "Draft a plan",
            },
        )

        # Unknown insight -> 404
        missing_fb = client.post(
            "/api/agent-chat/lead/insights/ins_missing/feedback",
            json={"outcome": "dismissed"},
        )
        assert missing_fb.status_code == 404

        # Invalid outcome -> 422
        bad_fb = client.post(
            "/api/agent-chat/lead/insights/ins_1/feedback",
            json={"outcome": "invalid_outcome"},
        )
        assert bad_fb.status_code == 422

        # 4. POST /lead/insights/{id}/undo (known -> 200 + reopened notice)
        undo_res = client.post("/api/agent-chat/lead/insights/ins_1/undo")
        assert undo_res.status_code == 200
        assert undo_res.json()["status"] == "reopened"
        assert svc.notices[-1][1]["status"] == "reopened"

        assert client.post("/api/agent-chat/lead/insights/ins_missing/undo").status_code == 404

        # 5. POST /lead/insights/categories/{category}/unmute
        unmute_res = client.post(
            "/api/agent-chat/lead/insights/categories/open_day_planner/unmute"
        )
        assert unmute_res.status_code == 200
        assert unmute_res.json()["unmuted"] is True
        assert engine.unmute_calls == ["open_day_planner"]


def test_lead_insight_routes_work_without_agent_chat_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _FakeEngine()

    async def fake_scan(*, service: Any = None, force: bool = False) -> dict[str, Any]:
        return {"scanned": True, "emitted": [], "service_present": service is not None}

    _install_fake_proactive(monkeypatch, engine=engine, run_scan_now=fake_scan)

    app = FastAPI()
    app.include_router(agent_chat_router)
    with TestClient(app) as client:
        scan_res = client.post("/api/agent-chat/lead/proactive/scan")
        assert scan_res.status_code == 200 and scan_res.json()["service_present"] is False

        fb_res = client.post(
            "/api/agent-chat/lead/insights/ins_1/feedback",
            json={"outcome": "snoozed", "snooze_minutes": 180},
        )
        assert fb_res.status_code == 200
        assert engine.feedback_calls[-1]["has_emit"] is False
        assert engine.feedback_calls[-1]["snooze_minutes"] == 180


# ── mobile REST route ────────────────────────────────────────────────────────


@pytest.mark.no_auto_web_auth
def test_mobile_insight_feedback_requires_device_and_posts_settlement_notice(
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _FakeEngine()
    svc = _FakeLeadService()
    _install_fake_proactive(monkeypatch, engine=engine)

    devices = MobileDevices(tmp_path / "devices.json")
    devices_mod.set_devices(devices)
    webpush_mod.set_vapid(VapidKeys(tmp_path / "vapid.json"))
    notify_mod.set_notifier(None)
    monkeypatch.setenv("JARVIS_BIND_HOST", "0.0.0.0")  # noqa: S104 - LAN pairing test
    monkeypatch.setattr(mobile_routes, "lan_addresses", lambda: ["192.168.1.20"])

    app = FastAPI()
    app.include_router(mobile_routes.router)
    app.state.agent_chat = svc
    app.state.config = None
    secured = SurfaceSecurity(app, control_key_validator=lambda value: value == "owner-key")

    desktop = TestClient(
        secured,
        base_url="http://127.0.0.1:47821",
        headers={"origin": "http://127.0.0.1:47821"},
    )
    desktop.cookies.set(COOKIE_NAME, issue_token())
    phone = TestClient(
        secured,
        base_url="http://192.168.1.20:47821",
        client=("192.168.1.55", 5000),
        headers={"origin": "http://192.168.1.20:47821"},
    )

    try:
        # Unauthenticated phone is rejected with 401.
        unauth = phone.post(
            "/api/mobile/app/lead/insights/ins_1/feedback",
            json={"outcome": "dismissed"},
        )
        assert unauth.status_code == 401

        code = desktop.post("/api/mobile/pair/code").json()["code"]
        redeemed = phone.post("/api/mobile/pair/redeem", json={"code": code, "name": "Test Phone"})
        assert redeemed.status_code == 200, redeemed.text
        assert phone.cookies.get(MOBILE_COOKIE_NAME, path=MOBILE_COOKIE_PATH)
        headers: dict[str, str] = {}

        ok_res = phone.post(
            "/api/mobile/app/lead/insights/ins_1/feedback",
            json={
                "outcome": "acted",
                "option_id": "opt_1",
                "option_label": "Draft a plan",
                "category": "open_day_planner",
            },
            headers=headers,
        )
        assert ok_res.status_code == 200
        assert ok_res.json()["outcome"] == "acted"
        assert svc.notices[-1] == (
            "lead-1",
            {
                "kind": "proactive_insight_resolved",
                "insight_id": "ins_1",
                "status": "acted",
                "option_id": "opt_1",
                "option_label": "Draft a plan",
            },
        )

        not_found = phone.post(
            "/api/mobile/app/lead/insights/ins_missing/feedback",
            json={"outcome": "dismissed"},
            headers=headers,
        )
        assert not_found.status_code == 404

        invalid = phone.post(
            "/api/mobile/app/lead/insights/ins_1/feedback",
            json={"outcome": "bogus"},
            headers=headers,
        )
        assert invalid.status_code == 422
    finally:
        devices_mod.set_devices(None)
        webpush_mod.set_vapid(None)
        notify_mod.set_notifier(None)
        reset_tokens()


def test_real_proactive_engine_routes_and_brief_digest(
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise the live ProactiveEngine + ProactiveStore through routes and brief context."""
    from dodaios.proactive import engine as engine_mod
    from dodaios.proactive.models import ActionOption, InsightCandidate, ProactiveInsight
    from dodaios.proactive.store import ProactiveStore

    store = ProactiveStore(tmp_path / "proactive.db")
    real_engine = engine_mod.ProactiveEngine(store=store, use_default_writer=False)
    monkeypatch.setattr(engine_mod, "get_engine", lambda: real_engine)

    insight = ProactiveInsight(
        insight_id="ins_real_1",
        detector_id="open_day_planner",
        category="open_day_planner",
        topic="calendar",
        urgency="normal",
        title="Open day",
        text="Your calendar is completely open today.",
        voice="Your calendar is completely open today.",
        voice_by="phrase",
        voice_lang="en",
        push=False,
        expires_ms=9_999_999_999_000,
        options=(
            ActionOption(
                id="plan",
                label_key="plan",
                label="Draft a plan",
                action="send_prompt",
                prompt="Draft a plan for today",
                primary=True,
            ),
        ),
        evidence=(),
        sources=("google_calendar",),
        fingerprint="fp_real_1",
        material_state_hash="hash_real_1",
        score_summary={"advantage": 0.4},
    )
    now_ms = 1_760_000_000_000
    assert store.record_emission(insight, now_ms, "2026-11-18") is True

    digest_cand = InsightCandidate(
        detector_id="dev_workstream_blocker",
        category="dev_workstream_blocker",
        topic="agents",
        urgency="low",
        fingerprint="fp_digest_1",
        material_state_hash="hash_digest_1",
        title_key="dev_blocker",
        body_key="dev_blocker",
        default_title="PR waiting",
        default_text="PR #12 has been waiting for review for 2 days.",
    )
    store.record_digest(digest_cand, "PR #12 has been waiting for review for 2 days.", now_ms)

    svc = _FakeLeadService()
    app = FastAPI()
    app.include_router(agent_chat_router)
    app.state.agent_chat = svc

    try:
        with TestClient(app) as client:
            overview = client.get("/api/agent-chat/lead/insights?limit=10")
            assert overview.status_code == 200
            assert overview.json()["available"] is True
            assert overview.json()["recent"][0]["insight_id"] == "ins_real_1"

            fb = client.post(
                "/api/agent-chat/lead/insights/ins_real_1/feedback",
                json={
                    "outcome": "less_like_this",
                    "category": "open_day_planner",
                    "topic": "calendar",
                },
            )
            assert fb.status_code == 200
            assert svc.notices[-1][1]["kind"] == "proactive_insight_resolved"
            assert svc.notices[-1][1]["status"] == "less_like_this"

            # Verify timeline folds emitted insight + real settlement notice + undo reopen.
            undo = client.post("/api/agent-chat/lead/insights/ins_real_1/undo")
            assert undo.status_code == 200
            assert svc.notices[-1][1]["status"] == "reopened"

            events = [
                _ev(1, "notice", **insight.to_notice_payload()),
                _ev(2, "notice", **svc.notices[0][1]),
                _ev(3, "notice", **svc.notices[1][1]),
            ]
            folded = fold_events(events)
            assert len(folded["rows"]) == 1
            assert folded["rows"][0]["resolved"] == ""
            assert folded["rows"][0]["status"] == "reopened"

            # Re-mute and unmute via the unmute endpoint.
            client.post(
                "/api/agent-chat/lead/insights/ins_real_1/feedback",
                json={"outcome": "less_like_this", "category": "open_day_planner"},
            )
            unmute = client.post(
                "/api/agent-chat/lead/insights/categories/open_day_planner/unmute"
            )
            assert unmute.status_code == 200
            assert unmute.json()["unmuted"] is True
            assert unmute.json()["muted_categories"] == []

        # Morning brief run_context consumes queued digest notes from the real engine.
        async def empty_parts(_tags: tuple[str, ...]) -> list[str]:
            return []

        monkeypatch.setattr(proactive_checks, "_life_admin_parts", empty_parts)
        monkeypatch.setattr(proactive_checks, "_standing_parts", empty_parts)
        monkeypatch.setattr(proactive_checks, "_ritual_parts", empty_parts)
        brief_text = asyncio.run(
            proactive_checks.run_context(None, "task-brief", (proactive.BRIEF_TAG,))
        )
        assert "PR #12 has been waiting for review" in brief_text
    finally:
        real_engine.close()
