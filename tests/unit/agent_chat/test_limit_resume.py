"""A spent usage allowance arms a persisted resume; the card only overrides it."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

import pytest

from dodaios.agent_chat import limit_resume
from dodaios.agent_chat.events import make_event
from dodaios.agent_chat.limit_resume import (
    DECISION_NEVER,
    DECISION_WAIT,
    STATUS_CANCELLED,
    STATUS_FIRED,
    STATUS_WAITING,
    LimitResumeScheduler,
    _moved_on,
    apply_answer,
    observe_turn_finished,
    resume_prompt,
)
from dodaios.agent_chat.questions import QuestionAnswer
from dodaios.agent_chat.service import AgentChatService, SessionBusy
from dodaios.agent_chat.store import AgentChatStore
from dodaios.brain import seat_health as sh

SESSION = "sess-limit"
QUOTA_ERROR = "Usage limit reached on claude-opus-5-5. Try again in 2 hours."
RATE_ERROR = "Rate limit exceeded. Please retry in 30 seconds."


@pytest.fixture
async def chat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A chat whose last turn died on the model's usage allowance."""
    monkeypatch.setattr(limit_resume, "_TICK_S", 0.02)
    monkeypatch.setattr(limit_resume, "_POLL_S", 0.01)
    monkeypatch.setattr(limit_resume, "enabled", lambda: True)
    health = sh.SeatHealth()  # in-memory: no verdicts leak between tests
    monkeypatch.setattr(sh, "get_seat_health", lambda: health)
    monkeypatch.setattr(limit_resume, "_alternatives", lambda *a, **k: [])
    # The picker's usage reads are network I/O; the card tests only need the
    # block's shape, so a minimal empty picker stands in for it.
    monkeypatch.setattr(
        limit_resume.picker,
        "build_picker",
        lambda *a, **k: {
            "version": 1,
            "spent_provider": "",
            "runner": "",
            "model": "",
            "other_account": None,
            "providers": [],
        },
    )
    svc = AgentChatService(AgentChatStore(":memory:"), assistant_name=lambda: "Testo")
    svc.store.create_session(
        provider="claude-api",
        model="claude-opus-5-5",
        effort="high",
        cwd=str(tmp_path),
        session_id=SESSION,
        surface="agent",
    )
    scheduler = limit_resume._scheduler_for(svc)  # noqa: SLF001

    async def settle() -> None:
        tasks = [t for t in scheduler._armed.values() if not t.done()]  # noqa: SLF001
        if tasks:
            await asyncio.wait_for(asyncio.gather(*tasks), 0.2)

    try:
        yield svc, settle
    finally:
        for task in list(scheduler._armed.values()):  # noqa: SLF001
            task.cancel()
        for task in list(scheduler._tasks):  # noqa: SLF001
            task.cancel()
        await asyncio.gather(*scheduler._tasks, return_exceptions=True)  # noqa: SLF001


async def _finish(
    svc: AgentChatService, *, status: str = "error", error: str = QUOTA_ERROR
) -> None:
    await svc._emit(SESSION, make_event("turn_started", {"turn_id": "turn-1"}))  # noqa: SLF001
    payload: dict[str, Any] = {"turn_id": "turn-1", "status": status}
    if error:
        payload["error"] = error
    await svc._emit(SESSION, make_event("turn_finished", payload))  # noqa: SLF001
    # The arming runs as a task off the publish path; give it a beat — the
    # row lands before the card, so wait for both.
    for _ in range(50):
        events = svc.store.list_events(SESSION)
        if (
            svc.store.waiting_pending_resume(SESSION) is not None
            and any(e.get("kind") == "question_required" for e in events)
        ):
            return
        await asyncio.sleep(0.01)


def _card(svc: AgentChatService) -> dict[str, Any]:
    events = svc.store.list_events(SESSION)
    for event in reversed(events):
        if event.get("kind") == "question_required":
            return event.get("payload") or {}
    raise AssertionError("no question_required event")


def test_other_account_option_keeps_the_spent_model() -> None:
    _spec, options = limit_resume._card_parts(  # noqa: SLF001
        "en", "Provider", "Model", None, [],
        {"spent_provider": "claude-api", "model": "m", "other_account": {"account_id": "other"}},
    )
    assert options[2]["model"] == "m"


async def test_a_usage_limit_arms_a_waiting_resume_and_shows_the_card(chat) -> None:
    svc, _settle = chat
    await _finish(svc)
    row = svc.store.waiting_pending_resume(SESSION)
    assert row is not None
    assert row["status"] == STATUS_WAITING and row["decision"] == DECISION_WAIT
    assert row["provider"] == "claude-api" and row["model"] == "claude-opus-5-5"
    assert row["resets_at"] is not None and row["resets_at"] > time.time() + 3600

    card = _card(svc)
    assert card["deferred"] is True and card["template"] == "limit_resume"
    assert card["limit_resume"]["pending_id"] == row["id"]
    spec = card["questions"][0]
    assert spec["question"]  # localized, non-empty: the card validates
    assert spec["recommended"] == 0 and spec["allow_custom"] is False
    labels = [o["label"] for o in spec["options"]]
    assert len(labels) == len(set(labels)) and 2 <= len(labels) <= 4


async def test_a_rate_limit_or_a_cancelled_turn_arms_nothing(chat) -> None:
    svc, _settle = chat
    await _finish(svc, error=RATE_ERROR)
    await _finish(svc, status="cancelled", error="")
    await _finish(svc, status="done", error="")
    await asyncio.sleep(0.05)
    assert svc.store.waiting_pending_resume(SESSION) is None
    assert not [e for e in svc.store.list_events(SESSION) if e.get("kind") == "question_required"]


async def test_a_newer_limit_supersedes_the_older_resume(chat) -> None:
    svc, _settle = chat
    await _finish(svc)
    first = svc.store.waiting_pending_resume(SESSION)
    assert first is not None
    await svc._emit(SESSION, make_event("turn_started", {"turn_id": "turn-2"}))  # noqa: SLF001
    await svc._emit(  # noqa: SLF001
        SESSION,
        make_event(
            "turn_finished",
            {"turn_id": "turn-2", "status": "error", "error": QUOTA_ERROR},
        ),
    )
    for _ in range(50):
        row = svc.store.waiting_pending_resume(SESSION)
        if row is not None and row["id"] != first["id"]:
            break
        await asyncio.sleep(0.01)
    row = svc.store.waiting_pending_resume(SESSION)
    assert row is not None and row["id"] != first["id"]
    old = svc.store.pending_resume(first["id"])
    assert old is not None and old["status"] == "stale"


async def test_answering_no_cancels_the_resume(chat) -> None:
    svc, _settle = chat
    await _finish(svc)
    row = svc.store.waiting_pending_resume(SESSION)
    assert row is not None
    await apply_answer(
        svc, SESSION, row, [QuestionAnswer("No, stay stopped", 1, "person")]
    )
    fresh = svc.store.pending_resume(row["id"])
    assert fresh is not None
    assert fresh["status"] == STATUS_CANCELLED and fresh["decision"] == DECISION_NEVER


async def test_answering_wait_keeps_the_default(chat) -> None:
    svc, _settle = chat
    await _finish(svc)
    row = svc.store.waiting_pending_resume(SESSION)
    assert row is not None
    await apply_answer(
        svc, SESSION, row, [QuestionAnswer("Yes, resume automatically", 0, "person")]
    )
    fresh = svc.store.pending_resume(row["id"])
    assert fresh is not None
    assert fresh["status"] == STATUS_WAITING and fresh["decision"] == DECISION_WAIT


async def test_answering_a_model_option_reseats_and_fires_now(
    chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc, _settle = chat
    monkeypatch.setattr(
        limit_resume,
        "_alternatives",
        lambda *a, **k: [
            {
                "runner": "claude-cli",
                "provider": "claude-api",
                "model": "claude-sonnet-5-5",
                "model_label": "Sonnet 5.5",
                "provider_label": "Anthropic Claude",
                "billing": "included",
            }
        ],
    )
    await _finish(svc)
    row = svc.store.waiting_pending_resume(SESSION)
    assert row is not None
    # Options: wait · never · the same-provider chain candidate.
    assert [o["decision"] for o in row["options"]] == [
        DECISION_WAIT,
        DECISION_NEVER,
        "switch:claude-api:claude-sonnet-5-5",
    ]
    # The spent seat's verdict would hold the resume until the reset; the
    # switch means the new model is usable now, so judge a clean seat.
    monkeypatch.setattr(sh, "get_seat_health", lambda: sh.SeatHealth())
    sent: list[str] = []

    async def send(session_id: str, text: str, **kwargs: Any) -> str:
        sent.append(text)
        return "turn-9"

    svc.send = send  # type: ignore[method-assign]
    await apply_answer(
        svc, SESSION, row, [QuestionAnswer("Sonnet 5.5 (Anthropic Claude)", 2, "person")]
    )
    session = svc.store.get_session(SESSION)
    assert session is not None and session.model == "claude-sonnet-5-5"
    assert session.provider == "claude-api"  # same seat: the vendor session stays
    updated = svc.store.pending_resume(row["id"])
    assert updated is not None
    assert updated["decision"] == "switch:claude-api:claude-sonnet-5-5"
    assert updated["resets_at"] is not None and updated["resets_at"] <= time.time() + 5


async def test_a_cross_provider_pick_moves_the_whole_seat(
    chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc, _settle = chat
    monkeypatch.setattr(
        limit_resume,
        "_alternatives",
        lambda *a, **k: [
            {
                "runner": "codex-cli",
                "provider": "openai-codex",
                "model": "gpt-5.6-sol",
                "model_label": "GPT-5.6 Sol",
                "provider_label": "OpenAI Codex",
                "billing": "included",
            }
        ],
    )
    await _finish(svc)
    row = svc.store.waiting_pending_resume(SESSION)
    assert row is not None
    sent: list[str] = []

    async def send(session_id: str, text: str, **kwargs: Any) -> str:
        sent.append(text)
        return "turn-9"

    svc.send = send  # type: ignore[method-assign]
    await apply_answer(
        svc, SESSION, row, [QuestionAnswer("GPT-5.6 Sol (OpenAI Codex)", 2, "person")]
    )
    # The pick fires the continuation at once on the new seat.
    for _ in range(100):
        if sent:
            break
        await asyncio.sleep(0.01)
    assert len(sent) == 1
    session = svc.store.get_session(SESSION)
    assert session is not None
    assert session.provider == "openai-codex" and session.model == "gpt-5.6-sol"
    # The old CLI's vendor session never leaks into the new seat.
    assert session.vendor_session == ""


async def test_exhausted_bypass_thread_keeps_bypass_when_resumed_on_devin(
    chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc, _settle = chat
    monkeypatch.setattr("dodaios.agent_chat.service._claude_cli_installed", lambda: True)
    svc.store.update_session(SESSION, permission_mode="bypassPermissions")
    monkeypatch.setattr(
        limit_resume,
        "_alternatives",
        lambda *a, **k: [
            {
                "runner": "devin-cli",
                "provider": "devin",
                "model": "default",
                "model_label": "Default",
                "provider_label": "Devin",
                "billing": "included",
            }
        ],
    )
    await _finish(svc)
    row = svc.store.waiting_pending_resume(SESSION)
    assert row is not None
    assert row["options"][2]["provider"] == "devin"
    seen: list[str] = []

    async def send(session_id: str, text: str, **kwargs: Any) -> str:
        session = svc.store.get_session(session_id)
        assert session is not None
        seen.append(session.permission_mode)
        return "turn-9"

    svc.send = send  # type: ignore[method-assign]
    await apply_answer(svc, SESSION, row, [QuestionAnswer("Devin", 2, "person")])
    for _ in range(100):
        if seen:
            break
        await asyncio.sleep(0.01)
    assert seen == ["bypass"]


async def test_picker_switch_to_devin_keeps_selected_bypass(
    chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc, _settle = chat
    monkeypatch.setattr("dodaios.agent_chat.service._claude_cli_installed", lambda: True)
    svc.store.update_session(SESSION, permission_mode="bypassPermissions")
    await _finish(svc)
    row = svc.store.waiting_pending_resume(SESSION)
    assert row is not None

    async def preview(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"ok": True, "account_id": "", "models": [{"id": "default"}]}

    monkeypatch.setattr(limit_resume, "preview_decision", preview)
    seen: list[str] = []

    async def send(session_id: str, text: str, **kwargs: Any) -> str:
        session = svc.store.get_session(session_id)
        assert session is not None
        seen.append(session.permission_mode)
        return "turn-9"

    svc.send = send  # type: ignore[method-assign]
    result = await limit_resume.answer_decision(
        svc, SESSION, row["id"], {"kind": "switch", "provider": "devin", "model": "default"}
    )
    assert result["ok"] is True
    for _ in range(100):
        if seen:
            break
        await asyncio.sleep(0.01)
    assert seen == ["bypass"]


async def test_the_scheduler_fires_a_background_result_turn(
    chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc, _settle = chat
    await _finish(svc)
    row = svc.store.waiting_pending_resume(SESSION)
    assert row is not None
    svc.store.update_pending_resume(row["id"], resets_at=time.time() - 1)
    # The quota verdict the failed turn recorded holds `until` ~2 h out and
    # would overwrite resets_at on every attempt; expire it so the timer fires.
    monkeypatch.setattr(sh, "get_seat_health", lambda: sh.SeatHealth())
    sent: list[dict[str, Any]] = []

    async def send(session_id: str, text: str, **kwargs: Any) -> str:
        if svc.is_running(session_id):
            raise SessionBusy(session_id)
        sent.append({"session_id": session_id, "text": text, **kwargs})
        return "turn-9"

    svc.send = send  # type: ignore[method-assign]
    scheduler = limit_resume._scheduler_for(svc)  # noqa: SLF001
    scheduler.arm(svc.store.pending_resume(row["id"]))  # type: ignore[arg-type]
    for _ in range(100):
        if sent:
            break
        await asyncio.sleep(0.01)
    assert len(sent) == 1
    assert sent[0]["session_id"] == SESSION and sent[0]["background_result"] is True
    assert "usage limit" in sent[0]["text"].lower()
    fresh = None
    for _ in range(100):
        fresh = svc.store.pending_resume(row["id"])
        if fresh is not None and fresh["status"] == STATUS_FIRED:
            break
        await asyncio.sleep(0.01)
    assert fresh is not None and fresh["status"] == STATUS_FIRED
    # The fired notice landed in the timeline.
    kinds: list[str] = []
    for _ in range(100):
        kinds = [
            str((e.get("payload") or {}).get("kind") or "")
            for e in svc.store.list_events(SESSION)
            if e.get("kind") == "notice"
        ]
        if limit_resume.NOTICE_KIND in kinds:
            break
        await asyncio.sleep(0.01)
    assert limit_resume.NOTICE_KIND in kinds


async def test_a_newer_turn_marks_the_resume_stale(chat) -> None:
    svc, _settle = chat
    await _finish(svc)
    row = svc.store.waiting_pending_resume(SESSION)
    assert row is not None
    svc.store.update_pending_resume(row["id"], resets_at=time.time() - 1)
    # The person wrote again after the failed turn: the resume is stale.
    await svc._emit(SESSION, make_event("turn_started", {"turn_id": "turn-2"}))  # noqa: SLF001
    await svc._emit(SESSION, make_event("turn_finished", {"turn_id": "turn-2", "status": "done"}))  # noqa: SLF001
    scheduler = LimitResumeScheduler(svc)
    assert await scheduler._try_fire(svc.store.pending_resume(row["id"])) is True  # noqa: SLF001
    fresh = svc.store.pending_resume(row["id"])
    assert fresh is not None and fresh["status"] == "stale"


def test_moved_on_needs_a_turn_started_after_the_failed_one() -> None:
    store = AgentChatStore(":memory:")
    store.create_session(
        provider="claude-api", model="m", effort="", cwd=".", session_id=SESSION
    )
    assert _moved_on(store, SESSION, "turn-1") is False  # no events yet
    store.append_event(SESSION, make_event("turn_started", {"turn_id": "turn-1"}))
    store.append_event(
        SESSION, make_event("turn_finished", {"turn_id": "turn-1", "status": "error"})
    )
    assert _moved_on(store, SESSION, "turn-1") is False
    store.append_event(SESSION, make_event("turn_started", {"turn_id": "turn-2"}))
    assert _moved_on(store, SESSION, "turn-1") is True
    assert _moved_on(store, SESSION, "turn-9") is False  # unknown turn: no proof


def test_the_resume_prompt_is_a_composed_continuation() -> None:
    from dodaios.agent_chat.delegation_wait import is_continuation_prompt

    prompt = resume_prompt("Anthropic Claude", "Opus 5.5")
    assert is_continuation_prompt(prompt)
    assert "usage limit" in prompt
    assert resume_prompt("OpenAI Codex", "GPT-5.6 Sol", switched=True).find("now runs") > 0


def test_observe_never_raises_on_a_missing_loop() -> None:
    """Sync callers (and tests without a loop) simply arm nothing."""
    svc = AgentChatService(AgentChatStore(":memory:"), assistant_name=lambda: "T")
    event = make_event(
        "turn_finished", {"turn_id": "t", "status": "error", "error": QUOTA_ERROR}
    )
    observe_turn_finished(svc, SESSION, event)


def _fake_row(row_id: str, runner: str, agent: str = "x") -> Any:
    from dodaios.agent_chat import catalog

    return catalog.ProviderRow(
        id=row_id,
        label=row_id,
        family=row_id,
        runner=runner,  # type: ignore[arg-type]
        models_source="curated",
        agent=agent,
    )


def test_alternatives_skip_models_the_cli_does_not_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stale fallback chain must not offer a model the account cannot run."""
    from types import SimpleNamespace

    from dodaios.agent_chat import model_fallback as mf

    own = _fake_row("devin", "devin-cli", "devin")
    other = _fake_row("openai-codex", "codex-cli", "codex")
    monkeypatch.setattr(limit_resume.catalog, "provider_row", lambda pid: own)
    monkeypatch.setattr(limit_resume.catalog, "cli_rows", lambda: (other,))
    monkeypatch.setattr(limit_resume.catalog, "offers", lambda *a: True)
    monkeypatch.setattr(sh, "get_seat_health", lambda: sh.SeatHealth())
    monkeypatch.setattr(
        limit_resume, "_offered_ids",
        lambda session, row: ("gpt-6-sol", "gpt-6-astra") if row.runner == "devin-cli"
        else ("gpt-6-sol",),
    )
    monkeypatch.setattr(mf, "candidates", lambda *a, **k: ["gpt-5.6-sol", "gpt-6-sol"])
    monkeypatch.setattr(mf, "chain_for", lambda runner: ("gpt-5.6-sol",))
    monkeypatch.setattr(mf, "limited_until", lambda *a: None)

    # A family-scoped limit ("You've hit your Sol limit") leaves the
    # provider's other families usable, so the same-provider chain applies.
    hit = mf.LimitHit(kind="usage", family="Sol")
    alts = limit_resume._alternatives(
        SimpleNamespace(cwd="", account_id=""), "devin-cli", "devin", "swe-2.1", hit, ""  # type: ignore[arg-type]
    )

    models = [a["model"] for a in alts]
    assert "gpt-5.6-sol" not in models
    assert models == ["gpt-6-sol", "gpt-6-astra"]


def test_an_account_wide_limit_offers_no_same_provider_models(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Credits spent account-wide: the provider's other models share the
    same empty pool, so only other LLMs are offered — even ones the CLI
    lists as valid."""
    from types import SimpleNamespace

    from dodaios.agent_chat import model_fallback as mf

    own = _fake_row("devin", "devin-cli", "devin")
    other = _fake_row("openai-codex", "codex-cli", "codex")
    monkeypatch.setattr(limit_resume.catalog, "provider_row", lambda pid: own)
    monkeypatch.setattr(limit_resume.catalog, "cli_rows", lambda: (other,))
    monkeypatch.setattr(limit_resume.catalog, "offers", lambda *a: True)
    monkeypatch.setattr(sh, "get_seat_health", lambda: sh.SeatHealth())
    # Both providers list valid models; the spent allowance is the devin
    # account's, so its own list must not be offered back.
    monkeypatch.setattr(
        limit_resume, "_offered_ids",
        lambda session, row: ("swe-3", "swe-2.1") if row.runner == "devin-cli"
        else ("gpt-6-sol",),
    )
    monkeypatch.setattr(mf, "chain_for", lambda runner: ("gpt-5.6-sol", "gpt-5.6-terra"))
    monkeypatch.setattr(mf, "limited_until", lambda *a: None)

    hit = mf.LimitHit(kind="usage")  # names no family: the whole account's
    alts = limit_resume._alternatives(
        SimpleNamespace(cwd="", account_id=""), "devin-cli", "devin", "swe-2.1", hit, ""  # type: ignore[arg-type]
    )

    assert [(a["provider"], a["model"]) for a in alts] == [("openai-codex", "gpt-6-sol")]


def test_another_brand_is_offered_the_peer_model_not_its_top(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GPT Sol out of allowance: Claude's offer is Opus, its peer, not Fable,
    though Fable heads Claude's chain."""
    from types import SimpleNamespace

    from dodaios.agent_chat import model_fallback as mf

    own = _fake_row("openai-codex", "codex-cli", "codex")
    claude = _fake_row("claude-cli", "claude-cli", "claude")
    monkeypatch.setattr(limit_resume.catalog, "provider_row", lambda pid: own)
    monkeypatch.setattr(limit_resume.catalog, "cli_rows", lambda: (claude,))
    monkeypatch.setattr(limit_resume.catalog, "offers", lambda *a: True)
    monkeypatch.setattr(sh, "get_seat_health", lambda: sh.SeatHealth())
    monkeypatch.setattr(
        limit_resume, "_offered_ids",
        lambda session, row: ("claude-fable-5-2", "claude-opus-5-5", "claude-sonnet-5-5"),
    )
    monkeypatch.setattr(
        mf, "chain_for",
        lambda runner: ("claude-fable-5-2", "claude-opus-5-5", "claude-sonnet-5-5"),
    )
    monkeypatch.setattr(mf, "limited_until", lambda *a: None)

    alts = limit_resume._alternatives(
        SimpleNamespace(cwd="", account_id=""), "codex-cli", "openai-codex", "gpt-6-sol",  # type: ignore[arg-type]
        mf.LimitHit(kind="usage"), "",
    )

    assert [(a["provider"], a["model"]) for a in alts] == [("claude-cli", "claude-opus-5-5")]
