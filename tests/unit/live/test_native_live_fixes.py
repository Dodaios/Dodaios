"""Plan 4.4 fixes in ``dodaios/live/native.py``, each on Gemini- and local-voice-like wires.

``NativeLiveVoiceSession`` serves Gemini Live and the Jarvis-owned local voice
engine, so every behaviour here is pinned on both connection shapes from
``tests/fakes/fake_native_voice.py``.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from dodaios.core.protocols import SupervisorToolDescriptor, ToolResult
from dodaios.cu.direct import tool_schema
from dodaios.live import native, runtime
from dodaios.live.coordination import NAMED_TOOLS
from dodaios.live.native import NativeLiveVoiceSession
from dodaios.live.state import LiveLedger
from dodaios.live.tools import LiveTools
from dodaios.realtime.protocol import RealtimeEvent, RealtimeUnavailableError
from tests.fakes.fake_native_voice import (
    FakeNativeConnection,
    FakeToolGateway,
    catalog_of,
    gemini_like_provider,
    local_voice_like_provider,
)
from tests.fakes.fake_subscription_session import ApprovalSubscriptionGateway

PROVIDERS = {
    "gemini-like": gemini_like_provider,
    "local-voice-like": local_voice_like_provider,
}
both_providers = pytest.mark.parametrize("make_provider", PROVIDERS.values(), ids=PROVIDERS)
_LOCAL_REASON = "The local voice is still loading (stt, 40 %)."


def _config(*, providers=None, realtime=None, budget=0, reply_language="auto"):
    return SimpleNamespace(
        brain=SimpleNamespace(
            reply_language=reply_language,
            providers=providers or {},
            realtime=realtime,
        ),
        voice=SimpleNamespace(realtime_tool_declaration_budget_tokens=budget),
    )


class _Call:
    """A session driven through the real ``_start`` with fake provider and tools."""

    def __init__(self, provider, config, gateway):
        self.provider = provider
        self.frames: list[dict] = []

        async def send_json(frame):
            self.frames.append(frame)

        async def send_binary(_data):
            return None

        self.session = NativeLiveVoiceSession(
            session_id="native-test",
            send_json=send_json,
            send_binary=send_binary,
            providers=[provider],
            config=config,
        )

    async def start(self) -> None:
        await self.session.handle_control({"type": "audio_start", "sample_rate": 48000})

    def sent(self, kind: str) -> list[dict]:
        return [frame for frame in self.frames if frame.get("type") == kind]


@pytest.fixture
def call(monkeypatch, tmp_path):
    monkeypatch.setattr(runtime, "_active", {})
    monkeypatch.setattr(runtime, "_opening", set())
    monkeypatch.setattr(native, "user_data_dir", lambda: tmp_path)

    def _build(provider, config=None, gateway=None):
        gateway = gateway or FakeToolGateway()
        monkeypatch.setattr(native, "get_supervisor_tool_gateway", lambda: gateway)
        return _Call(provider, config or _config(), gateway)

    return _build


def _in_call(provider, tmp_path, *, gateway=None):
    """A session already in a call: connection, ledger and tools in place."""
    frames: list[dict] = []

    async def send_json(frame):
        frames.append(frame)

    async def send_binary(_data):
        return None

    session = NativeLiveVoiceSession(
        session_id="native-live",
        send_json=send_json,
        send_binary=send_binary,
        providers=[provider],
        config=_config(),
    )
    connection = FakeNativeConnection(creates_responses_automatically=provider._creates, model="m")
    ledger = LiveLedger(tmp_path / f"{provider.name}.sqlite3")
    session._connection = connection
    session._ledger = ledger
    session._tools = LiveTools(
        gateway or FakeToolGateway(), ledger, "native-live", language="en", backend_model=""
    )
    return session, connection, frames


async def _settle(session) -> None:
    """Let the response/language tasks the session spawned run to completion."""
    for _ in range(5):
        await asyncio.sleep(0)
    await asyncio.gather(*session._control_tasks, return_exceptions=True)


# 1. Readiness probe before open_session ---------------------------------------

# Hang guard only, never the measured quantity: a loaded CI runner can stretch
# the session setup before the probe (data dir, ledger, prompt) past a second.
_HANG_GUARD_S = 30.0


def test_the_refusal_budget_keeps_the_one_second_release_slo():
    """The SLO is pinned on the budget constant; the tests below prove it is used."""
    assert 0 < native._DUPLEX_PROBE_BUDGET_S <= 1.0


@both_providers
@pytest.mark.asyncio
async def test_not_ready_provider_is_refused_in_its_own_words(call, make_provider):
    live = call(make_provider(ready=False))
    with pytest.raises(RealtimeUnavailableError) as refused:
        await asyncio.wait_for(live.start(), _HANG_GUARD_S)
    assert live.provider.probes == 1
    assert live.provider.opened_with == []  # nothing opened, nothing billed
    expected = (
        _LOCAL_REASON if live.provider.name == "local-voice" else native._DUPLEX_REFUSAL_FALLBACK
    )
    assert str(refused.value) == expected
    assert live.session.failure_detail == expected
    spoken = live.sent("error_spoken")
    assert [frame["text"] for frame in spoken] == [expected]
    assert spoken[0]["provider"] == live.provider.name
    assert live.sent("audio_ready") == []


@both_providers
@pytest.mark.asyncio
async def test_slow_readiness_probe_is_refused_within_a_second(call, make_provider, monkeypatch):
    # A probe that never answers within the test is refused by the budget alone:
    # without the budget ``start`` would wait the full hour and hit the guard.
    # The budget is shrunk so the proof does not race a wall clock on a loaded
    # runner; its production value is pinned by the SLO test above.
    monkeypatch.setattr(native, "_DUPLEX_PROBE_BUDGET_S", 0.05)
    live = call(make_provider(probe_delay_s=3600.0))
    with pytest.raises(RealtimeUnavailableError):
        await asyncio.wait_for(live.start(), _HANG_GUARD_S)
    assert live.provider.probes == 1
    assert live.provider.opened_with == []
    assert len(live.sent("error_spoken")) == 1


@both_providers
@pytest.mark.asyncio
async def test_ready_provider_opens_after_one_probe(call, make_provider):
    live = call(make_provider())
    await live.start()
    try:
        assert live.provider.probes == 1
        assert len(live.provider.opened_with) == 1
        assert live.sent("error_spoken") == []
        assert len(live.sent("audio_ready")) == 1
        assert live.sent("audio_ready")[0]["sound_effects"] is True
    finally:
        await live.session.end()


@both_providers
@pytest.mark.asyncio
async def test_readiness_cue_respects_the_shared_sound_effects_switch(call, make_provider):
    config = _config()
    config.ui = SimpleNamespace(sound_effects=False)
    live = call(make_provider(), config)
    await live.start()
    try:
        assert live.sent("audio_ready")[0]["sound_effects"] is False
    finally:
        await live.session.end()


# 2. The active provider's own model --------------------------------------------


@both_providers
@pytest.mark.asyncio
async def test_model_comes_from_the_active_provider_never_the_realtime_tier(call, make_provider):
    provider = make_provider()
    # The OpenAI Live card wrote [brain.realtime]; a switch kept its model.
    tier = SimpleNamespace(provider=provider.name, model="gpt-realtime")
    own = SimpleNamespace(model="own-model", voice="")
    live = call(provider, _config(providers={provider.name: own}, realtime=tier))
    await live.start()
    try:
        assert provider.opened_with[0].model == "own-model"
        assert live.sent("audio_ready")[0]["model"] == "own-model"
    finally:
        await live.session.end()


@both_providers
@pytest.mark.asyncio
async def test_no_own_model_means_the_adapter_default_not_another_providers(call, make_provider):
    provider = make_provider()
    tier = SimpleNamespace(provider="openai-live", model="gpt-realtime")
    live = call(provider, _config(realtime=tier))
    await live.start()
    try:
        assert provider.opened_with[0].model == ""
        assert live.sent("audio_ready")[0]["model"] == "provider-default"
    finally:
        await live.session.end()


# 3. Barge-in -------------------------------------------------------------------


@both_providers
@pytest.mark.asyncio
async def test_speech_while_jarvis_speaks_interrupts_and_flushes_playback(tmp_path, make_provider):
    session, connection, frames = _in_call(make_provider(), tmp_path)
    try:
        session._speaking = True
        await session._native_event(RealtimeEvent(type="speech_started"))
        assert connection.names() == ["interrupt"]
        kinds = [frame["type"] for frame in frames]
        assert "audio_clear" in kinds and "tts_cancel" in kinds
        assert kinds.index("audio_clear") < kinds.index("tts_cancel")
        assert not session._speaking and not session.playback_active
    finally:
        session._ledger.close()


@both_providers
@pytest.mark.asyncio
async def test_browser_still_playing_counts_as_speaking(tmp_path, make_provider):
    session, connection, frames = _in_call(make_provider(), tmp_path)
    try:
        session.playback_active = True  # model finished, browser still plays
        await session._native_event(RealtimeEvent(type="speech_started"))
        assert connection.names() == ["interrupt"]
        assert any(frame["type"] == "audio_clear" for frame in frames)
    finally:
        session._ledger.close()


@both_providers
@pytest.mark.asyncio
async def test_speech_while_silent_does_not_interrupt(tmp_path, make_provider):
    session, connection, frames = _in_call(make_provider(), tmp_path)
    try:
        await session._native_event(RealtimeEvent(type="speech_started"))
        await session._native_event(RealtimeEvent(type="interrupted"))
        assert "interrupt" not in connection.names()
        assert all(frame["type"] != "audio_clear" for frame in frames)
    finally:
        session._ledger.close()


# 4. Tool deadline ----------------------------------------------------------------


@both_providers
@pytest.mark.asyncio
async def test_slow_tool_releases_the_model_with_an_honest_pending_result(
    tmp_path, monkeypatch, make_provider
):
    monkeypatch.setattr(native, "_TOOL_DEADLINE_S", 0.05)
    gateway = FakeToolGateway()
    release = gateway.hold("search_web")
    session, connection, _frames = _in_call(make_provider(), tmp_path, gateway=gateway)
    try:
        await session._native_event(
            RealtimeEvent(
                type="tool_call",
                call_id="c1",
                tool_name="call_tool",
                tool_args={"name": "search_web", "arguments_json": "{}"},
            )
        )
        await asyncio.wait_for(connection.tool_result_sent.wait(), _HANG_GUARD_S)
        _, _, result = connection.tool_results[0]
        assert result["pending"] is True and result["success"] is False
        assert "still running" in result["error"]
        assert result["task_id"] == "task-1"
        assert gateway.finished == []  # the tool itself was not cancelled
        assert session._background_work  # it runs on as a background task
        assert not session._has_pending_work()  # and holds no other report up
        release.set()
        # Await the released work itself instead of polling a wall clock: its
        # receipt lands after the tool body returns, which a loaded Windows CI
        # runner can stretch past half a second.
        await asyncio.wait_for(asyncio.gather(*session._background_work), _HANG_GUARD_S)
        assert gateway.finished == ["search_web"]
        assert not session._background_work
        assert len(connection.tool_results) == 1  # the late result is not re-sent
    finally:
        session._ledger.close()


@both_providers
@pytest.mark.asyncio
async def test_fast_tool_answers_with_its_real_result(tmp_path, monkeypatch, make_provider):
    # "Fast" means "finishes before the deadline": the deadline is raised so a
    # loaded runner, where the receipt write alone can take seconds, cannot
    # turn the real result into a pending one.
    monkeypatch.setattr(native, "_TOOL_DEADLINE_S", _HANG_GUARD_S)
    session, connection, _frames = _in_call(make_provider(), tmp_path)
    try:
        await session._native_event(
            RealtimeEvent(
                type="tool_call",
                call_id="c1",
                tool_name="call_tool",
                tool_args={"name": "search_web", "arguments_json": "{}"},
            )
        )
        await asyncio.wait_for(connection.tool_result_sent.wait(), _HANG_GUARD_S)
        _, _, result = connection.tool_results[0]
        assert result["success"] is True and "pending" not in result
    finally:
        session._ledger.close()


def _screen_gateway(*, success=True):
    gateway = FakeToolGateway((
        SupervisorToolDescriptor("computer", "Operate the screen", tool_schema(), "monitor"),
    ))
    gateway.results["computer"] = ToolResult(
        success,
        {"executed": ["click at (20,30)"] if success else [],
         "frame": {"frame_id": "fresh-frame"},
         "_image": {"mime": "image/jpeg", "data": "ZnJlc2gtc2NyZWVu"}},
        None if success else "The foreground window changed; nothing was pressed.",
    )
    return gateway


def _screen_call():
    return RealtimeEvent(type="tool_call", call_id="screen-call", tool_name="computer",
                         tool_args={"steps": [{"action": "screenshot"}]})


@both_providers
@pytest.mark.parametrize("entry", ["speech", "text"])
@pytest.mark.asyncio
async def test_new_user_input_does_not_open_a_report_pause_during_reasoning(
    tmp_path, make_provider, entry,
):
    session, _, _ = _in_call(make_provider(), tmp_path)
    try:
        await session._native_event(RealtimeEvent(type="turn_complete"))
        if entry == "speech":
            await session._native_event(RealtimeEvent(
                type="input_transcript", text="Check the current screen", is_final=True,
            ))
        else:
            await session.handle_control({"type": "text_input", "text": "Check the screen"})
        await session._note_thinking()
        session._notify_pause()
        assert not session.ready_for_report
        await _settle(session)
    finally:
        session._ledger.close()


@both_providers
@pytest.mark.parametrize("success", [True, False])
@pytest.mark.asyncio
async def test_late_computer_receipt_and_image_reach_the_model_at_a_pause(
    tmp_path, monkeypatch, make_provider, success,
):
    monkeypatch.setattr(native, "_TOOL_DEADLINE_S", 0.01)
    gateway = _screen_gateway(success=success)
    release = gateway.hold("computer")
    session, connection, _ = _in_call(make_provider(), tmp_path, gateway=gateway)
    try:
        await session._native_event(_screen_call())
        await asyncio.wait_for(connection.tool_result_sent.wait(), _HANG_GUARD_S)
        assert connection.tool_results[0][2]["pending"] is True
        # The pending spoken answer must finish before its final result interrupts it.
        release.set()
        await asyncio.wait_for(
            asyncio.gather(*session._jobs, *session._background_work), _HANG_GUARD_S
        )
        assert "send_image" not in connection.names()
        assert "send_text" not in connection.names()
        await session._native_event(RealtimeEvent(type="turn_complete"))
        await _settle(session)
        assert connection.names()[-2:] == ["send_image", "send_text"]
        report = connection.calls[-1][1]
        assert '"success": ' + str(success).lower() in report
        assert "fresh-frame" in report
        assert ("click at (20,30)" if success else "nothing was pressed") in report
        assert gateway.calls == [("computer", {"steps": [{"action": "screenshot"}]})]
        assert len(connection.tool_results) == 1  # No duplicate function response.
        session._notify_pause()
        await _settle(session)
        assert connection.names().count("send_text") == 1
    finally:
        session._cancel_report_timeout()
        session._ledger.close()


@both_providers
@pytest.mark.asyncio
async def test_computer_finishing_after_pending_speech_wakes_its_report(
    tmp_path, monkeypatch, make_provider,
):
    monkeypatch.setattr(native, "_TOOL_DEADLINE_S", 0.01)
    gateway = _screen_gateway()
    release = gateway.hold("computer")
    session, connection, _ = _in_call(make_provider(), tmp_path, gateway=gateway)
    try:
        await session._native_event(_screen_call())
        await asyncio.wait_for(connection.tool_result_sent.wait(), _HANG_GUARD_S)
        await session._native_event(RealtimeEvent(type="turn_complete"))
        session._input_active = True
        release.set()
        await asyncio.wait_for(
            asyncio.gather(*session._jobs, *session._background_work), _HANG_GUARD_S
        )
        await _settle(session)
        assert "send_text" not in connection.names()  # The person is speaking.
        session._input_active = False
        session._notify_pause()
        await _settle(session)
        assert connection.names().count("send_text") == 1
    finally:
        session._cancel_report_timeout()
        session._ledger.close()


@both_providers
@pytest.mark.asyncio
async def test_late_computer_report_waits_for_other_pending_work(
    tmp_path, monkeypatch, make_provider,
):
    monkeypatch.setattr(native, "_TOOL_DEADLINE_S", 0.01)
    gateway = _screen_gateway()
    release = gateway.hold("computer")
    session, connection, _ = _in_call(make_provider(), tmp_path, gateway=gateway)
    other_done = asyncio.Event()
    other = asyncio.create_task(other_done.wait())
    session._track_job(other)
    try:
        await session._call(_screen_call(), 0)
        await session._native_event(RealtimeEvent(type="turn_complete"))
        work = tuple(session._background_work)
        release.set()
        await asyncio.wait_for(asyncio.gather(*work), _HANG_GUARD_S)
        assert "send_text" not in connection.names()
        other_done.set()
        await other
        await _settle(session)
        assert connection.names().count("send_text") == 1
    finally:
        other.cancel()
        await asyncio.gather(other, return_exceptions=True)
        session._cancel_report_timeout()
        session._ledger.close()


@both_providers
@pytest.mark.parametrize("change", ["request", "connection", "stop", "close"])
@pytest.mark.asyncio
async def test_late_computer_never_revives_an_obsolete_request(
    tmp_path, monkeypatch, make_provider, change,
):
    monkeypatch.setattr(native, "_TOOL_DEADLINE_S", 0.01)
    gateway = _screen_gateway()
    release = gateway.hold("computer")
    session, connection, _ = _in_call(make_provider(), tmp_path, gateway=gateway)
    try:
        await session._native_event(_screen_call())
        await asyncio.wait_for(connection.tool_result_sent.wait(), _HANG_GUARD_S)
        # Receipt I/O can outlive the short deadline on a loaded host. This
        # case stops an action already running, not one still being claimed.
        await asyncio.wait_for(gateway.execution_started.wait(), _HANG_GUARD_S)
        await session._native_event(RealtimeEvent(type="turn_complete"))
        if change == "request":
            session._tools.revision += 1
        elif change == "connection":
            session._wire_epoch += 1
        elif change == "stop":
            session._tools.cancel_token.cancel("escape")
        else:
            session._closing = True
        release.set()
        await asyncio.wait_for(
            asyncio.gather(*session._jobs, *session._background_work), _HANG_GUARD_S
        )
        await _settle(session)
        assert "send_image" not in connection.names()
        assert "send_text" not in connection.names()
        assert gateway.finished == ["computer"]
        assert session._ledger.operation("native-live", "0:screen-call")["success"] is True
    finally:
        session._cancel_report_timeout()
        session._ledger.close()


@both_providers
@pytest.mark.parametrize("image_support", ["missing", "fails"])
@pytest.mark.asyncio
async def test_image_delivery_failure_still_answers_with_the_execution_receipt(
    tmp_path, monkeypatch, make_provider, image_support,
):
    monkeypatch.setattr(native, "_TOOL_DEADLINE_S", _HANG_GUARD_S)
    session, connection, _ = _in_call(make_provider(), tmp_path, gateway=_screen_gateway())

    async def failed_image(*_args):
        raise OSError("Image transport failed")

    connection.send_image = None if image_support == "missing" else failed_image
    try:
        await session._call(_screen_call(), 0)
        assert len(connection.tool_results) == 1
        result = connection.tool_results[0][2]
        assert result["success"] is False and result["verified"] is False
        assert result["output"]["executed"] == ["click at (20,30)"]
        assert "Do not claim visual success" in result["error"]
    finally:
        session._ledger.close()


# 5. Declaration budget -------------------------------------------------------------


@both_providers
@pytest.mark.asyncio
async def test_declarations_respect_the_providers_budget(call, make_provider):
    provider = make_provider()
    gateway = FakeToolGateway(catalog_of(30))
    live = call(provider, gateway=gateway)
    await live.start()
    try:
        tools = provider.opened_with[0].tools
        names = [tool["name"] for tool in tools]
        builtins = (
            "end_call", "discover_tools", "call_tool", "confirm_action",
            "today_brief", "task_status",
        )
        for builtin in builtins:
            assert builtin in names
        described = [tool["description"].split(": ", 1)[0] for tool in tools[len(builtins):]]
        if provider.tool_declaration_budget_tokens:
            assert len(json.dumps(tools)) <= provider.tool_declaration_budget_tokens * 4
            assert len(described) <= native._DIRECT_TOOL_LIMIT
            # The curated frequent tools come first, in preference order.
            assert described[:4] == [
                "workspace-orchestrate",
                "search_web",
                "google_calendar",
                "youtube_music",
            ]
        else:
            # Gemini keeps the whole catalog LiveTools declares.
            assert len(described) == 34
    finally:
        await live.session.end()


@both_providers
@pytest.mark.asyncio
async def test_tools_the_rules_name_stay_direct_under_a_budget(call, make_provider):
    # A crowded install: every preferred tool is there, so the direct limit bites.
    names = {*native._DIRECT_TOOL_PREFERENCE, *NAMED_TOOLS} - native._SESSION_TOOLS
    named = tuple(
        SupervisorToolDescriptor(
            name,
            f"Does {name}. " + "x" * 200,
            {"type": "object", "properties": {"value": {"type": "string"}}},
            "safe",
        )
        for name in sorted(names)
    )
    provider = make_provider()
    live = call(provider, gateway=FakeToolGateway(catalog_of(30) + named))
    await live.start()
    try:
        tools = provider.opened_with[0].tools
        described = {tool["description"].split(": ", 1)[0] for tool in tools}
        described |= {tool["name"] for tool in tools}
        assert set(NAMED_TOOLS) <= described
    finally:
        await live.session.end()


def _real_named_tools() -> tuple[SupervisorToolDescriptor, ...]:
    """The tools the rules name, with the descriptions and schemas they ship with."""
    from dodaios.brain.workspace_git_tool import WorkspaceGitTool
    from dodaios.brain.workspace_tool import WorkspaceOrchestrationTool
    from dodaios.commands.registry import get_command
    from dodaios.plugins.tool.app_command import RegistryCommandTool
    from dodaios.plugins.tool.ask_agent import AskAgentTool
    from dodaios.plugins.tool.navigate import NavigateTool
    from dodaios.plugins.tool.show_on_screen import ShowOnScreenTool

    amend = RegistryCommandTool(get_command("mission-amend"), runtime=None)
    tools = (
        WorkspaceOrchestrationTool, WorkspaceGitTool, ShowOnScreenTool, NavigateTool,
        AskAgentTool, amend,
    )
    return tuple(
        SupervisorToolDescriptor(tool.name, tool.description, tool.schema, "monitor")
        for tool in tools
    )


@both_providers
@pytest.mark.asyncio
async def test_every_named_tool_fits_a_small_models_budget_as_it_ships(call, make_provider):
    # workspace-orchestrate alone is larger than the local voice's whole budget,
    # so a small model never saw it and could neither check nor watch an agent.
    real = _real_named_tools()
    assert {tool.name for tool in real} | {"task_status"} == set(NAMED_TOOLS)
    provider = make_provider()
    live = call(provider, gateway=FakeToolGateway(catalog_of(30) + real))
    await live.start()
    try:
        tools = provider.opened_with[0].tools
        described = {tool["description"].split(": ", 1)[0]: tool for tool in tools}
        assert set(NAMED_TOOLS) - {"task_status"} <= set(described)
        assert "task_status" in {tool["name"] for tool in tools}
        orchestrate = described["workspace-orchestrate"]["parameters"]
        assert {"status", "watch"} <= set(orchestrate["properties"]["action"]["enum"])
        if provider.tool_declaration_budget_tokens:
            assert len(json.dumps(tools)) <= provider.tool_declaration_budget_tokens * 4
    finally:
        await live.session.end()


def test_a_short_declaration_keeps_every_argument_and_drops_only_prose():
    declaration = {
        "name": "jarvis_show_on_screen",
        "description": "show_on_screen: Shows content. " + "More words here. " * 60,
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Heading."},
                "description": {"type": "string", "title": "Body"},
                "kind": {"type": "string", "enum": ["a", "b"], "description": "Which."},
                "items": {
                    "type": "array",
                    "items": {"type": "object", "properties": {"x": {"type": "integer",
                              "description": "An x."}}},
                },
            },
            "required": ["title"],
            "description": "Arguments.",
        },
    }
    short = native._compact(declaration)
    params = short["parameters"]
    assert set(params["properties"]) == {"title", "description", "kind", "items"}
    assert params["required"] == ["title"] and params["properties"]["kind"]["enum"] == ["a", "b"]
    assert "description" not in params and "description" not in params["properties"]["title"]
    assert "title" not in params["properties"]["description"]
    assert params["properties"]["items"]["items"]["properties"]["x"] == {"type": "integer"}
    assert short["description"].startswith("show_on_screen: Shows content.")
    assert short["description"].endswith("Full schema: discover_tools.")
    assert len(short["description"]) < len(declaration["description"])
    # A short description stays as it is.
    tiny = {"name": "t", "description": "t: Does t.", "parameters": {"type": "object"}}
    assert native._compact(tiny)["description"] == "t: Does t."


@both_providers
@pytest.mark.asyncio
async def test_free_direct_slots_go_only_to_safe_tools(call, make_provider):
    # A sparse install left slots free, and catalog order handed one to app-restart.
    def tool(name, risk):
        schema = {"type": "object", "properties": {"value": {"type": "string"}}}
        return SupervisorToolDescriptor(name, f"Does {name}.", schema, risk)

    catalog = (
        tool("app-restart", "ask"),
        tool("a-delete-all", "monitor"),
        tool("b-safe-lookup", "safe"),
        tool("search_web", "safe"),
    )
    provider = make_provider()
    live = call(provider, gateway=FakeToolGateway(catalog))
    await live.start()
    try:
        tools = provider.opened_with[0].tools
        described = {tool["description"].split(": ", 1)[0] for tool in tools}
        if provider.tool_declaration_budget_tokens:
            assert {"search_web", "b-safe-lookup"} <= described
            assert not {"app-restart", "a-delete-all"} & described
        else:
            # Without a budget every tool is declared; nothing is trimmed.
            assert {"app-restart", "a-delete-all", "b-safe-lookup"} <= described
    finally:
        await live.session.end()


@both_providers
@pytest.mark.asyncio
async def test_config_budget_bounds_a_provider_without_its_own(call, make_provider):
    provider = make_provider(tool_declaration_budget_tokens=0)
    live = call(provider, _config(budget=1_000), gateway=FakeToolGateway(catalog_of(30)))
    await live.start()
    try:
        assert len(json.dumps(provider.opened_with[0].tools)) <= 4_000
    finally:
        await live.session.end()


# 6. Per-turn language ----------------------------------------------------------------


@both_providers
@pytest.mark.asyncio
async def test_turn_language_reaches_the_provider_before_the_response(tmp_path, make_provider):
    provider = make_provider()
    session, connection, _frames = _in_call(provider, tmp_path)
    try:
        await session._native_event(
            RealtimeEvent(
                type="input_transcript",
                text="Wie wird das Wetter morgen in Berlin?",  # i18n-allow: German speech fixture
                is_final=True,
            )
        )
        await _settle(session)
        assert session._language == "de"
        if connection.creates_responses_automatically:
            # Gemini answers on its own; no extra steering turn is injected.
            assert connection.names() == []
        else:
            assert connection.calls == [
                ("update_session", {"language": "de"}),
                ("request_response", None),
            ]
    finally:
        session._ledger.close()


# 7. Generalized word-sync & live user transcript stitching ---------------------


@both_providers
@pytest.mark.asyncio
async def test_native_live_emits_timed_audio_and_contiguous_speech_cues(tmp_path, make_provider):
    import struct

    session, _connection, frames = _in_call(make_provider(), tmp_path)
    sent_pcm: list[bytes] = []

    async def capture_pcm(data: bytes) -> None:
        sent_pcm.append(data)

    session._send_binary = capture_pcm
    try:
        pcm = struct.pack("<12000h", *([4000] * 12000))  # 500 ms at 24 kHz
        await session._native_event(
            RealtimeEvent(
                type="audio_delta",
                audio=SimpleNamespace(pcm=pcm, sample_rate=24_000),
            )
        )
        await session._native_event(
            RealtimeEvent(type="output_transcript_delta", text="Hello ")
        )
        await session._native_event(
            RealtimeEvent(type="output_transcript_delta", text="world today.")
        )
        await session._native_event(RealtimeEvent(type="turn_complete"))

        cue_frames = [f for f in frames if f.get("type") == "speech_timing"]
        assert sent_pcm == [pcm]
        assert session._output_transport() == "timed_pcm"
        assert cue_frames
        assert cue_frames[0]["char_start"] == 0
        assert max(c["char_end"] for c in cue_frames) == len("Hello world today.")
        assert cue_frames[-1]["end_ms"] <= 500.0 + 1e-6
    finally:
        session._ledger.close()


@both_providers
@pytest.mark.asyncio
async def test_native_user_spelling_is_applied_after_assembly(tmp_path, make_provider, monkeypatch):
    from dodaios.core.bus import EventBus
    from dodaios.core.events import VoiceTranscriptUpdated
    from dodaios.speech import stt_dictionary

    monkeypatch.setattr(stt_dictionary, "stt_dictionary_path", lambda: tmp_path / "empty.json")
    published = []

    async def record(event):
        published.append(event)

    session, connection, _frames = _in_call(make_provider(), tmp_path)
    session._bus = EventBus()
    session._bus.subscribe(VoiceTranscriptUpdated, record)
    try:
        chunks = (
            ["Open Git", "Hub please"] if connection.creates_responses_automatically
            else ["Open Git", "Open Git Hub please"]
        )
        for i, text in enumerate(chunks):
            await session._native_event(RealtimeEvent(
                type="input_transcript", text=text,
                is_final=connection.creates_responses_automatically or i == 1,
            ))
        await _settle(session)
        assert published[-1].text == "Open GitHub please"
        assert session._transcript._current["user"].text == "Open Git Hub please"
    finally:
        session._ledger.close()


@both_providers
@pytest.mark.asyncio
async def test_native_live_keeps_long_user_paragraph_in_one_segment(tmp_path, make_provider):
    published = []

    class _Bus:
        async def publish(self, event):
            published.append(event)

    session, connection, _frames = _in_call(make_provider(), tmp_path)
    session._bus = _Bus()
    try:
        if connection.creates_responses_automatically:
            # Incremental chunk shape (e.g. Gemini Live / Vertex Live).
            await session._native_event(
                RealtimeEvent(
                    type="input_transcript",
                    text="First sentence of the paragraph",
                    is_final=True,
                )
            )
            await session._native_event(
                RealtimeEvent(
                    type="input_transcript",
                    text="and the second part continues here.",
                    is_final=True,
                )
            )
        else:
            # Cumulative interim shape (e.g. Local Voice / Grok Realtime).
            await session._native_event(
                RealtimeEvent(
                    type="input_transcript",
                    text="First sentence of the paragraph",
                    is_final=False,
                )
            )
            await session._native_event(
                RealtimeEvent(
                    type="input_transcript",
                    text="First sentence of the paragraph and the second part continues here.",
                    is_final=True,
                )
            )
        await _settle(session)
        user_events = [e for e in published if getattr(e, "role", None) == "user"]
        assert user_events
        assert len({e.segment_id for e in user_events}) == 1
        assert user_events[-1].text == (
            "First sentence of the paragraph and the second part continues here."
        )
    finally:
        session._ledger.close()


# 8. A yes to an approval is the whole answer -----------------------------------


def test_the_voices_that_report_the_start_of_speech_are_known():
    """The others need the longer wait after a yes."""
    from dodaios.plugins.realtime.gemini_live import _GeminiLiveSession
    from dodaios.plugins.realtime.grok_realtime import GrokRealtimeSession
    from dodaios.plugins.realtime.local_voice import LocalVoiceSession

    assert GrokRealtimeSession.reports_speech_start and LocalVoiceSession.reports_speech_start
    assert not getattr(_GeminiLiveSession, "reports_speech_start", False)


@pytest.mark.parametrize(("rest", "ran"), [(" but only tomorrow", False), ("", True)])
@pytest.mark.asyncio
async def test_a_yes_to_gemini_waits_for_the_pieces_that_may_follow(
    tmp_path, monkeypatch, rest, ran,
):
    monkeypatch.setattr("dodaios.live.session.ANSWER_SILENCE_S", 0.02)
    monkeypatch.setattr(native, "_UTTERANCE_GAP_MS", 200)
    gateway = ApprovalSubscriptionGateway()
    session, _, _ = _in_call(gemini_like_provider(), tmp_path, gateway=gateway)

    async def event(kind, **fields):
        await session._native_event(RealtimeEvent(type=kind, **fields))

    await event("input_transcript", text="Inspect the state.", is_final=True)
    tools = session._tools
    approval_id = (await tools.execute("c1", "inspect-state", {}, tools.revision))["approval_id"]
    await event("output_transcript_delta", text="Shall I inspect it?")
    await event("turn_complete")
    await event("input_transcript", text="Yes,", is_final=True)
    confirming = asyncio.create_task(tools.execute(
        "c2", "confirm_action", {"approval_id": approval_id}, tools.revision))
    await asyncio.sleep(0.1)
    if rest:
        await event("input_transcript", text=rest, is_final=True)
    assert (await confirming)["success"] is ran and len(gateway.confirmed) == ran


@both_providers
@pytest.mark.asyncio
async def test_a_yes_whose_second_piece_follows_the_tool_call_is_one_answer(
    tmp_path, monkeypatch, make_provider,
):
    def silence(seconds):
        monkeypatch.setattr("dodaios.live.session.ANSWER_SILENCE_S", seconds)
        monkeypatch.setattr(native, "_UTTERANCE_GAP_MS", seconds * 1000)

    silence(_HANG_GUARD_S)
    gateway = ApprovalSubscriptionGateway()
    session, connection, _ = _in_call(make_provider(), tmp_path, gateway=gateway)
    connection.reports_speech_start = not connection.creates_responses_automatically

    async def event(kind, **fields):
        await session._native_event(RealtimeEvent(type=kind, **fields))

    try:
        await event("input_transcript", text="Inspect the state.", is_final=True)
        tools = session._tools
        offer = await tools.execute("c1", "inspect-state", {}, tools.revision)
        await event("output_transcript_delta", text="Shall I inspect it?")
        await event("turn_complete")
        await event("input_transcript", text="Yes", is_final=True)
        await event("tool_call", call_id="c2", tool_name="confirm_action",
                    tool_args={"approval_id": offer["approval_id"]})
        for _ in range(20_000):  # a hang guard, not a measured time
            if tools._waiting_for_more:
                break
            await asyncio.sleep(0.001)
        assert gateway.confirmed == []
        silence(0.05)
        await event("input_transcript", text=" send it", is_final=True)
        await asyncio.wait_for(connection.tool_result_sent.wait(), _HANG_GUARD_S)
        assert len(gateway.confirmed) == 1
        await _settle(session)
    finally:
        session._ledger.close()
