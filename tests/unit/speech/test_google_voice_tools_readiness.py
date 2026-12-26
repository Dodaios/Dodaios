"""Regression tests ensuring Google voice calls always receive Dodaios tools."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.core import runtime_refs
from dodaios.core.events import BrainToolsChanged
from dodaios.core.google_access import CallOptions
from dodaios.core.protocols import SupervisorToolDescriptor
from dodaios.speech import google_call_standby as gcs
from dodaios.speech import google_subscription_call
from dodaios.speech import pipeline as pl
from dodaios.speech.google_voice_tools import (
    GoogleVoiceTools,
    ToolsUnavailableError,
    tool_catalog,
)
from tests.fakes.fake_call_audio import FakeCallPipe


class _FakeBus:
    def __init__(self) -> None:
        self.handlers: dict[type, list[Any]] = {}

    def subscribe(self, kind: type, handler: Any) -> None:
        self.handlers.setdefault(kind, []).append(handler)

    def unsubscribe(self, kind: type, handler: Any) -> None:
        if kind in self.handlers and handler in self.handlers[kind]:
            self.handlers[kind].remove(handler)

    async def emit(self, event: Any) -> None:
        for handler in list(self.handlers.get(type(event), ())):
            await handler(event)


class _FakePipe(FakeCallPipe):
    def __init__(self, cfg: Any) -> None:
        super().__init__()
        self._config = cfg
        self._brain: Any = None
        self._bus = _FakeBus()
        self._hangup_event = asyncio.Event()
        self._current_voice_session_id = "call-ready-1"
        self._active_realtime_provider = ""
        self._active_realtime_model = ""
        self._voice_engine_transitioning = True
        self._last_realtime_start_error: dict[str, Any] | None = None
        self.is_speaker_muted = False
        self._tts_volume = 1.0
        self.language = "de"
        self.transitions: list[str] = []
        self.turn_states: list[Any] = []
        self.published: list[Any] = []

    def _start_listening_cue(self) -> None:
        return None

    async def _publish_event(self, event: Any) -> None:
        self.published.append(event)

    async def _sound_disconnect(self) -> None:
        return None

    @property
    def is_muted(self) -> bool:
        return self._muted

    def _output_language(self, *_a: Any) -> str:
        return self.language

    def get_tts_volume(self) -> float:
        return self._tts_volume

    async def _transition(self, state: str) -> None:
        self.transitions.append(state)

    async def _set_turn_state(self, state: Any) -> None:
        self.turn_states.append(state)


def _subscription_config() -> SimpleNamespace:
    return SimpleNamespace(
        brain=SimpleNamespace(
            realtime=SimpleNamespace(provider="gemini-live"),
            reply_language="de",
        ),
        google=SimpleNamespace(live_access="subscription"),
    )


def _stub_gateway(tool_names: tuple[str, ...]) -> Any:
    descriptors = tuple(
        SupervisorToolDescriptor(
            name=name,
            description=f"Run {name}.",
            input_schema={"type": "object", "properties": {"q": {"type": "string"}}},
            risk_tier="safe",
        )
        for name in tool_names
    )

    class _Gateway:
        def catalog(self) -> tuple[Any, ...]:
            return descriptors

        def voice_catalog(self) -> tuple[Any, ...]:
            return descriptors

    return _Gateway()


async def test_standby_defers_until_tools_are_ready_and_wakes_on_gateway_registration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Boot race regression: standby must never prepare a 0-tool client before the
    SupervisorToolGateway is registered, and must wake up as soon as it is."""
    runtime_refs.set_supervisor_tool_gateway(None)
    monkeypatch.setattr(gcs, "FIRST_S", 0.01)
    monkeypatch.setattr(gcs, "TOOLS_RETRY_S", 60.0)
    monkeypatch.setattr(gcs, "CHECK_EVERY_S", 60.0)
    monkeypatch.setattr(gcs, "_forget_left_behind", lambda: asyncio.sleep(0))
    monkeypatch.setattr("dodaios.core.google_access.client_path", lambda: "/usr/bin/agy")
    monkeypatch.setattr("dodaios.live.antigravity_handoff.environment_bridge", lambda: "")

    made: list[str] = []
    prepared_event = asyncio.Event()
    keeper = gcs.Standby()

    async def _noop_close(_record: Any = None) -> None:
        return None

    async def fake_make(_cfg: Any, _exe: str, terms: gcs.Terms) -> Any:
        made.append(terms.tools_fingerprint)
        ready = gcs.ReadyClient(terms)
        ready.client = SimpleNamespace(
            alive=True, opened=asyncio.Event(), prepared=True, workspace=None, close=_noop_close,
        )
        ready.harness = SimpleNamespace(has_tools=True, declarations=({"name": "spawn_worker"},))
        keeper._ready = ready
        prepared_event.set()
        return ready

    monkeypatch.setattr(keeper, "_make", fake_make)
    pipe = _FakePipe(_subscription_config())
    try:
        keeper.keep(pipe)
        await asyncio.sleep(0.08)
        assert made == []
        assert keeper._awaiting_tools is True

        runtime_refs.set_supervisor_tool_gateway(
            _stub_gateway(("spawn_worker", "delegate_to_agent"))
        )
        await asyncio.wait_for(prepared_event.wait(), timeout=2.0)
        assert len(made) == 1 and made[0] != ""
        assert keeper._awaiting_tools is False
    finally:
        await keeper.close()
        runtime_refs.set_supervisor_tool_gateway(None)


async def test_standby_refreshes_on_brain_tools_changed_and_never_hands_out_toolless_or_stale(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 0-tool or stale-toolset standby client must never be handed to a voice call,
    and BrainToolsChanged must trigger a debounced standby refresh."""
    closed: list[str] = []

    class _TrackedReady(gcs.ReadyClient):
        def __init__(
            self, terms: gcs.Terms, label: str, *, declarations: tuple[Any, ...],
        ) -> None:
            super().__init__(terms)
            self._label = label
            self.harness = SimpleNamespace(declarations=declarations)

        @property
        def alive(self) -> bool:
            return True

        async def close(self, record: Any = None) -> None:
            closed.append(self._label)

    terms_v1 = gcs.Terms("de", "spoken", CallOptions(), tools_fingerprint="fp-v1")
    terms_v2 = gcs.Terms("de", "spoken", CallOptions(), tools_fingerprint="fp-v2")
    keeper = gcs.Standby()

    keeper._ready = _TrackedReady(terms_v1, "zero-tools", declarations=())
    assert await keeper.take(terms_v1) is None
    keeper.after_call()

    keeper._ready = _TrackedReady(
        terms_v1, "stale-tools", declarations=({"name": "spawn_worker"},),
    )
    assert await keeper.take(terms_v2) is None
    keeper.after_call()
    await asyncio.sleep(0)
    await keeper.close()
    assert closed == ["zero-tools", "stale-tools"]

    monkeypatch.setattr(gcs, "FIRST_S", 0.01)
    monkeypatch.setattr(gcs, "TOOLS_CHANGE_DEBOUNCE_S", 0.05)
    monkeypatch.setattr(gcs, "CHECK_EVERY_S", 60.0)
    monkeypatch.setattr(gcs, "_forget_left_behind", lambda: asyncio.sleep(0))
    monkeypatch.setattr("dodaios.core.google_access.client_path", lambda: "/usr/bin/agy")
    monkeypatch.setattr("dodaios.live.antigravity_handoff.environment_bridge", lambda: "")

    seen_fps: list[str] = []
    first_ready = asyncio.Event()
    second_ready = asyncio.Event()
    live_keeper = gcs.Standby()

    async def fake_make(_cfg: Any, _exe: str, terms: gcs.Terms) -> Any:
        seen_fps.append(terms.tools_fingerprint)
        ready = _TrackedReady(terms, terms.tools_fingerprint, declarations=({"name": "a"},))
        live_keeper._ready = ready
        if len(seen_fps) == 1:
            first_ready.set()
        else:
            second_ready.set()
        return ready

    monkeypatch.setattr(live_keeper, "_make", fake_make)
    pipe = _FakePipe(_subscription_config())
    runtime_refs.set_supervisor_tool_gateway(_stub_gateway(("spawn_worker",)))
    try:
        live_keeper.keep(pipe)
        await asyncio.wait_for(first_ready.wait(), timeout=2.0)

        runtime_refs.set_supervisor_tool_gateway(
            _stub_gateway(("spawn_worker", "github/list_issues", "linear/save_issue"))
        )
        await pipe._bus.emit(BrainToolsChanged(reason="plugin_connected:github"))
        await pipe._bus.emit(BrainToolsChanged(reason="plugin_connected:linear"))
        await asyncio.wait_for(second_ready.wait(), timeout=2.0)
        assert len(seen_fps) == 2
        assert seen_fps[0] != seen_fps[1]
    finally:
        await live_keeper.close()
        runtime_refs.set_supervisor_tool_gateway(None)


async def test_google_voice_tools_open_waits_for_gateway_and_refuses_tool_less_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A fresh call started during boot waits for the supervisor gateway to appear
    and refuses with ToolsUnavailableError instead of opening a tool-less call."""
    runtime_refs.set_supervisor_tool_gateway(None)

    with pytest.raises(ToolsUnavailableError):
        async with GoogleVoiceTools.open(
            _subscription_config(), "boot-timeout", "de", wait_for_tools_s=0.05,
        ):
            pytest.fail("must not yield a tool-less GoogleVoiceTools")

    async def register_soon() -> None:
        await asyncio.sleep(0.05)
        runtime_refs.set_supervisor_tool_gateway(
            _stub_gateway(("delegate_to_agent", "spawn_worker"))
        )

    setter = asyncio.create_task(register_soon())
    try:
        async with GoogleVoiceTools.open(
            _subscription_config(), "boot-wait", "de", wait_for_tools_s=2.0,
        ) as tools:
            assert tools.has_tools is True
            names = {d["name"] for d in tools.declarations}
            assert {"delegate_to_agent", "spawn_worker"} <= names
    finally:
        await setter
        runtime_refs.set_supervisor_tool_gateway(None)

    pipe = _FakePipe(_subscription_config())
    monkeypatch.setattr(google_subscription_call, "client_path", lambda: "/usr/bin/agy")

    @asynccontextmanager
    async def unavailable_open(*_a: Any, **_kw: Any):
        raise ToolsUnavailableError("Dodaios tools are not ready yet.")
        yield  # pragma: no cover

    monkeypatch.setattr(google_subscription_call.GoogleVoiceTools, "open", unavailable_open)
    reason = await google_subscription_call.run_subscription_call(pipe)
    assert reason == pl.HANGUP_ERROR
    assert pipe._last_realtime_start_error is not None
    assert "Tools" in pipe._last_realtime_start_error["message"]


def test_tool_catalog_prioritizes_core_dodaios_tools_over_external_plugins() -> None:
    """Alphabetical plugin tools (agentmail/*, atlassian/*) must never crowd core
    Dodaios tools (delegate_to_agent, spawn_worker, workspace-orchestrate) out."""
    declarations: list[dict[str, Any]] = []
    catalog_names: dict[str, str] = {}
    for index in range(50):
        wire = f"agentmail_action_{index:02d}_deadbeef00"
        declarations.append({
            "name": wire,
            "description": "External agentmail plugin tool.",
            "parameters": {
                "type": "object",
                "properties": {
                    "inboxId": {"type": "string"},
                    "messageId": {"type": "string"},
                    "subject": {"type": "string"},
                },
                "required": ["inboxId"],
            },
        })
        catalog_names[wire] = f"agentmail/action_{index:02d}"
    for index in range(35):
        wire = f"atlassian_issue_{index:02d}_cafebabe00"
        declarations.append({
            "name": wire,
            "description": "External atlassian plugin tool.",
            "parameters": {
                "type": "object",
                "properties": {"cloudId": {"type": "string"}, "issueKey": {"type": "string"}},
                "required": ["cloudId"],
            },
        })
        catalog_names[wire] = f"atlassian/issue_{index:02d}"

    core_pairs = (
        ("delegate_to_agent", "delegate_to_agent"),
        ("spawn_worker", "spawn_worker"),
        ("workspace_orchestrate_6d0ee49f68", "workspace-orchestrate"),
        ("computer", "computer"),
        ("gmail", "gmail"),
        ("search_web", "search_web"),
        ("run_shell", "run_shell"),
    )
    for wire, orig in core_pairs:
        declarations.append({
            "name": wire,
            "description": f"Core Dodaios tool {orig}.",
            "parameters": {"type": "object", "properties": {"task": {"type": "string"}}},
        })
        catalog_names[wire] = orig

    rendered = tool_catalog(declarations, room=1800, catalog_names=catalog_names)
    assert len(rendered.encode("utf-8")) <= 1800
    for wire, _orig in core_pairs:
        assert f"- {wire}(" in rendered
    assert "agentmail" in rendered and "atlassian" in rendered
    assert "more tools are not listed here" in rendered
