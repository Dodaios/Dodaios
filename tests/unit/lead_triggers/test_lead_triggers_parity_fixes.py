"""Regression tests for lead_triggers fixes (#17.2, #17.9, #17.15)."""

from __future__ import annotations

import json
import logging
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.lead_triggers import Policy, TriggerEvent, TriggerService, TriggerSettings, wiring
from dodaios.lead_triggers.prepare import PrepareDeps, Preparer
from dodaios.lead_triggers.prepared import PreparedStore
from dodaios.lead_triggers.producers.base import Api
from dodaios.lead_triggers.producers.calendar import CalendarProducer
from dodaios.lead_triggers.subscriptions import SubscriptionStore


@pytest.mark.asyncio
async def test_start_job_and_agent_json_use_seat_for_checks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#17.2: _start_job and _agent_json select their seat via _seat_for_checks."""
    built_specs: list[Any] = []
    seat_calls: list[str] = []

    async def fake_seat_for_checks(runtime: Any, lead: Any) -> dict[str, Any]:
        seat_calls.append(lead.agent_id)
        return {
            "provider": "claude-code",
            "model": "sonnet",
            "effort": "medium",
            "account_id": "acct-1",
        }

    class _FakeRoster:
        async def get(self, agent_id: str) -> Any:
            return SimpleNamespace(
                agent_id=agent_id,
                name="Lead",
                title="",
                description="",
                focus=[],
                provider="openai",
                model="gpt-4o",
                effort="low",
                account_id="",
                session_id="society:jarvis",
                model_provider="openai",
                model_name="gpt-4o",
            )

    class _FakeTaskStore:
        async def get(self, task_id: str) -> dict[str, Any]:
            return {"id": task_id, "state": "completed"}

        async def latest_agent_results(
            self, ids: list[str], max_chars: int = 30_000
        ) -> dict[str, str]:
            return {ids[0]: '{"ok": true}'}

    class _FakeRuntime:
        roster = _FakeRoster()

        def task_services(self) -> tuple[Any, Any]:
            return _FakeTaskStore(), SimpleNamespace()

    async def fake_create_routine(store: Any, scheduler: Any, spec: Any) -> str:
        built_specs.append(spec)
        return "task-42"

    monkeypatch.setattr(wiring, "_runtime", lambda: _FakeRuntime())
    monkeypatch.setattr(wiring, "_POLL_S", 0.0)
    monkeypatch.setattr(
        "dodaios.agent_chat.proactive_checks._seat_for_checks", fake_seat_for_checks
    )
    monkeypatch.setattr("dodaios.society.routines.create_routine", fake_create_routine)

    ev = TriggerEvent(source="mail", sender="a@client.com", summary="Invoice")
    tid = await wiring._start_job(ev, Policy("p1", "Handle invoices"), "matched")
    assert tid == "task-42"
    assert built_specs[-1].action.provider == "claude-code"
    assert built_specs[-1].action.model == "sonnet"
    assert built_specs[-1].action.effort == "medium"
    assert built_specs[-1].action.account_id == "acct-1"

    ans = await wiring._agent_json("Prepare", "Read mail", budget_s=5.0)
    assert ans == {"ok": True}
    assert built_specs[-1].action.provider == "claude-code"
    assert wiring.PREPARE_TAG in built_specs[-1].tags
    assert len(seat_calls) == 2


@pytest.mark.asyncio
async def test_wiring_permission_mode_and_open_card_gating(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """#17.2: lead-prepare and lead-trigger require ask mode and gate open cards properly."""
    assert await wiring.permission_mode(("society", "agent:jarvis")) == ""
    assert await wiring.permission_mode((wiring.TRIGGER_TAG, wiring.PREPARE_TAG)) == "ask"
    assert await wiring.permission_mode((wiring.TRIGGER_TAG,)) == "ask"

    monkeypatch.setattr(
        "dodaios.agent_chat.service.resolve_runner", lambda provider, **_: "agy-cli"
    )
    monkeypatch.setattr(
        "dodaios.agent_chat.permissions.society_mode_supported", lambda runner, mode: False
    )
    with pytest.raises(RuntimeError, match="cannot ask for approval"):
        await wiring.permission_mode((wiring.PREPARE_TAG,), provider="gemini")

    folder = tmp_path / "ws"
    folder.mkdir()

    class _Chat:
        def __init__(self, calls: dict[str, tuple[str, dict[str, Any]]]) -> None:
            self._approval_call = calls
            self.decisions: dict[str, str] = {}
            self.store = SimpleNamespace(get_session=lambda _sid: SimpleNamespace(cwd=str(folder)))

        def pending_approvals(self, session_id: str) -> list[str]:
            return [aid for aid in self._approval_call if aid not in self.decisions]

        def resolve_approval(self, session_id, approval_id, decision, *, feedback="") -> bool:
            self.decisions[approval_id] = decision
            return True

    calls = {
        "search": ("mcp__dodaios__search_web", {"query": "x"}),
        "draft": ("Write", {"file_path": str(folder / "draft.md")}),
        "send": ("mcp__dodaios__gmail", {"action": "send_message"}),
        "shell": ("Bash", {"command": "rm -rf /"}),
    }

    # lead-prepare: strictly read-only (even in-folder Write is refused).
    chat_prep = _Chat(dict(calls))
    assert wiring.answer_open_cards(chat_prep, "s1", (wiring.TRIGGER_TAG, wiring.PREPARE_TAG)) == 3
    assert {k for k, v in chat_prep.decisions.items() if v == "allow"} == {"search"}

    # lead-trigger: reads + in-folder draft allowed; external send and shell refused.
    chat_trig = _Chat(dict(calls))
    assert wiring.answer_open_cards(chat_trig, "s1", (wiring.TRIGGER_TAG,)) == 2
    assert {k for k, v in chat_trig.decisions.items() if v == "allow"} == {"search", "draft"}


@pytest.mark.asyncio
async def test_owns_pr_passes_no_window_flags_and_utf8(monkeypatch: pytest.MonkeyPatch) -> None:
    """#17.9: _owns_pr passes creationflags=NO_WINDOW_CREATIONFLAGS and UTF-8 encoding."""
    seen_kwargs: list[dict[str, Any]] = []

    def fake_run(argv: list[str], **kwargs: Any) -> Any:
        seen_kwargs.append(kwargs)
        return SimpleNamespace(returncode=0, stdout="alice\n")

    monkeypatch.setattr(subprocess, "run", fake_run)
    ev = TriggerEvent(source="github", scope="alice/repo", thread_key="pr#17")
    assert await wiring._owns_pr(ev) is True
    assert len(seen_kwargs) == 2
    for kw in seen_kwargs:
        assert kw["creationflags"] == NO_WINDOW_CREATIONFLAGS
        assert kw["encoding"] == "utf-8"
        assert kw["errors"] == "replace"


@pytest.mark.asyncio
async def test_calendar_producer_url_encodes_calendar_id_with_hash() -> None:
    """#17.9: calendar IDs containing '#' must be percent-encoded so URLs do not truncate."""
    seen_raw_paths: list[bytes] = []
    cal_id = "en.german#holiday@group.v.calendar.google.com"

    def handler(request: httpx.Request) -> httpx.Response:
        seen_raw_paths.append(request.url.raw_path)
        if request.url.path.endswith("/calendarList"):
            return httpx.Response(
                200,
                json={"items": [{"id": cal_id, "summary": "Holidays", "selected": True}]},
            )
        if "/calendars/en.german%23holiday" in request.url.raw_path.decode("ascii"):
            return httpx.Response(200, json={"items": []})
        return httpx.Response(404, json={})

    async def tokens() -> Any:
        return SimpleNamespace(access="tok", needs_reauth=False)

    api = Api("google_calendar", transport=httpx.MockTransport(handler), tokens=tokens)
    producer = CalendarProducer(api)
    poll = await producer.poll(
        {"updated_min": "2026-01-01T00:00:00Z", "soon_seen": []}, 1_800_000_000.0
    )
    assert poll.events == []
    event_paths = [p.decode("ascii") for p in seen_raw_paths if b"/calendars/" in p]
    assert len(event_paths) == 2
    for raw_path in event_paths:
        assert "en.german%23holiday%40group.v.calendar.google.com" in raw_path
        assert "#" not in raw_path


@pytest.mark.asyncio
async def test_handback_passes_owner_and_reason_into_build_prompt(tmp_path: Path) -> None:
    """#17.15: handed_back_by and handback_reason reach the stage-2 triage prompt."""
    class _MetaStore:
        def __init__(self) -> None:
            self.meta: dict[str, str] = {}

        async def get_meta(self, key: str, default: str = "") -> str:
            return self.meta.get(key, default)

        async def set_meta(self, key: str, value: str) -> None:
            self.meta[key] = value

    prompts: list[str] = []

    async def seat(prompt: str) -> str:
        prompts.append(prompt)
        return json.dumps({"decisions": []})

    subs = SubscriptionStore(tmp_path / "subs.db")
    ev = TriggerEvent(
        source="mail", scope="inbox", sender="bob@example.com", thread_key="t-9",
        summary="New question", ids=("ev-9",),
    )
    subs.record_delivery(ev, "job-77")

    svc = TriggerService(
        _MetaStore(),
        seat=seat,
        starter=lambda *_a: None,  # type: ignore[arg-type]
        notifier=lambda *_a: None,  # type: ignore[arg-type]
        subscriptions=subs,
        batch_window_s=3600,
    )
    await svc.save_settings(
        TriggerSettings.from_dict(
            {
                "accept": "observe",
                "sources": {"mail": {"mode": "candidate"}},
                "policies": [{"id": "p1", "text": "Triage mail", "sources": ["mail"]}],
            }
        )
    )
    res = await svc.handback(
        ev.event_id, reason="out of scope for billing job", job_id="job-77"
    )
    assert res == "handed_back"
    await svc.process()
    assert len(prompts) == 1
    assert 'handed_back_by="job-77"' in prompts[0]
    assert 'handback_reason="out of scope for billing job"' in prompts[0]
    subs.close()


@pytest.mark.asyncio
async def test_vault_notes_bare_angle_addr_and_style_non_english_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#17.15: _vault_notes handles bare <addr>; _style falls back for non-English prefs."""
    asked_about: list[str] = []

    class _FakeVault:
        def about(self, name: str, *, include_closed: bool = False) -> list[Any]:
            asked_about.append(name)
            return [SimpleNamespace(text=f"Knows {name}")]

        def search(self, query: str, *, limit: int = 6, kinds: tuple[str, ...] = ()) -> list[Any]:
            return []  # Simulates non-English preferences not matching English FTS5 terms.

        def list(self, *, kind: str | None = None, limit: int | None = None) -> list[Any]:
            if kind == "preference":
                return [SimpleNamespace(text="Responder siempre de forma breve y clara.")]
            return []

    monkeypatch.setattr("dodaios.memory.vault.runtime.active", lambda: _FakeVault())
    notes = await wiring._vault_notes(["<alice@example.com>"])
    assert asked_about == ["alice@example.com"]
    assert notes == ["Knows alice@example.com"]

    style = await wiring._style()
    assert "Responder siempre de forma breve y clara." in style


@pytest.mark.asyncio
async def test_corrupt_trigger_and_prepared_json_logs_warnings(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """#17.15: corrupt stored JSON logs warnings rather than failing silently."""
    class _CorruptMetaStore:
        async def get_meta(self, key: str, default: str = "") -> str:
            return "{corrupt"

        async def set_meta(self, key: str, value: str) -> None:
            pass

    svc = TriggerService(
        _CorruptMetaStore(),
        seat=lambda _: None,  # type: ignore[arg-type]
        starter=lambda *_a: None,  # type: ignore[arg-type]
        notifier=lambda *_a: None,  # type: ignore[arg-type]
    )
    with caplog.at_level(logging.WARNING, logger="dodaios.lead_triggers"):
        await svc.settings()
        await svc._load()

        prep_store = PreparedStore(tmp_path / "prep.db")
        prep_store._conn.execute(
            "INSERT INTO prepared_items VALUES "
            "('p1','mail_reply','e1','mail','t1','Subj','{bad','prepared','pol1',1,0)"
        )
        prep_store._conn.commit()
        item = prep_store.get("p1")
        assert item is not None and item.body == {}

        noop: Any = lambda *_a, **_kw: None  # noqa: E731
        preparer = Preparer(
            _CorruptMetaStore(),
            prep_store,
            PrepareDeps(
                seat=noop,
                seat_ready=noop,
                style=noop,
                meeting=noop,
                mail_history=noop,
                owns_pr=noop,
                repro=noop,
            ),
        )
        await preparer.settings()
        prep_store.close()

    messages = [r.message for r in caplog.records]
    assert any("corrupt stored settings" in m for m in messages)
    assert any("corrupt stored state" in m for m in messages)
    assert any("unreadable body JSON" in m for m in messages)
