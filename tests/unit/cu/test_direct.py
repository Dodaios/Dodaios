"""The ``computer`` tool: the live reasoning model operates the screen itself (ADR-0039)."""

from __future__ import annotations

import asyncio
import sys
from types import SimpleNamespace

import pytest

from dodaios.control import get_kill_switch
from dodaios.core.bus import EventBus
from dodaios.core.events import CUControlEnded, CUControlStarted, KillRequested
from dodaios.cu import direct, system_dialogs
from dodaios.cu.direct import DirectComputer, StepError, parse_steps, readiness
from dodaios.harness.computer_use_context import cancel_active_cu, register_active_cu_token
from tests.fakes.fake_computer import (
    FakeActuator,
    FakeBus,
    FakeForeground,
    FakeFrame,
    FakeScreen,
    probes,
)


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    # Real monitor geometry would make landing checks depend on this host.
    monkeypatch.setattr("dodaios.cu.geometry.list_monitors", lambda: [])
    # So would a real macOS permission prompt in front of the test run.
    monkeypatch.setattr(system_dialogs, "_quartz_on_screen_windows", lambda: [])
    register_active_cu_token(None)
    yield
    register_active_cu_token(None)


async def _no_wait(seconds: float) -> None:
    if seconds >= 5:  # the idle release: keep control until the test ends it
        await asyncio.Event().wait()


def _computer(**overrides):
    actuator = overrides.pop("actuator", FakeActuator())
    screen = overrides.pop("screen", FakeScreen(FakeFrame(shade=0), FakeFrame(shade=90)))
    foreground = overrides.pop("foreground", FakeForeground())
    settings = overrides.pop("settings", SimpleNamespace(enabled=True))
    computer = DirectComputer(
        probes=overrides.pop("probes", probes()),
        capture=screen,
        actuator=lambda: actuator,
        foreground=foreground,
        config=lambda: settings,
        desktop_lock=overrides.pop("desktop_lock", lambda: None),
        sleep=overrides.pop("sleep", _no_wait),
        **overrides,
    )
    return computer, actuator, screen, foreground


async def _shoot(computer, owner="s1", **kwargs):
    return await computer.run(owner, {"steps": [{"action": "screenshot"}]}, **kwargs)


async def _click(computer, frame, x=5, y=5, owner="s1"):
    args = {"frame_id": frame["frame"]["frame_id"], "steps": [{"action": "click", "x": x, "y": y}]}
    return await computer.run(owner, args)


# -- request validation ------------------------------------------------------


def test_only_the_first_step_may_use_coordinates():
    steps = parse_steps(
        {
            "steps": [
                {"action": "click", "x": 10, "y": 20},
                {"action": "type", "text": "x.com/elonmusk"},
                {"action": "key", "keys": "enter"},
            ]
        }
    )
    assert [s.action for s in steps] == ["click", "type", "key"]
    assert steps[2].keys == ("enter",)
    with pytest.raises(StepError, match="first step"):
        parse_steps(
            {"steps": [{"action": "key", "keys": "tab"}, {"action": "click", "x": 1, "y": 1}]}
        )


@pytest.mark.parametrize(
    "step",
    [
        {"action": "click", "x": 1},
        {"action": "drag", "x": 1, "y": 1},
        {"action": "type", "text": ""},
        {"action": "key", "keys": "ctrl+notakey"},
        {"action": "launch"},
        {"action": "scroll", "direction": "sideways"},
    ],
)
def test_malformed_steps_are_rejected_before_anything_runs(step):
    with pytest.raises(StepError):
        parse_steps({"steps": [step]})


def test_placeholder_fields_on_every_step_are_ignored():
    # Live 2026-10-03: the model filled every field of every step.
    filler = {"x": 0, "y": 0, "to_x": 0, "to_y": 0, "text": "", "keys": "", "amount": 1}
    steps = parse_steps(
        {
            "steps": [
                {**filler, "action": "click", "x": 40, "y": 10},
                {**filler, "action": "key", "keys": "pagedown"},
                {**filler, "action": "scroll", "direction": "down"},
            ]
        }
    )
    assert [s.has_coordinates for s in steps] == [True, False, False]


def test_one_call_stays_inside_the_voice_tool_budget():
    with pytest.raises(StepError, match="Wait at most"):
        parse_steps({"steps": [{"action": "wait", "seconds": 2}, {"action": "wait", "seconds": 2}]})
    with pytest.raises(StepError, match="at most"):
        parse_steps({"steps": [{"action": "type", "text": "x" * (direct.MAX_TYPE_CHARS + 1)}]})


@pytest.mark.asyncio
async def test_untypeable_characters_are_reported():
    class Ascii(FakeActuator):
        def type_text(self, text, *, delay_s=0.02):
            return sum(1 for char in text if not char.isascii())  # Linux pyautogui fallback

    computer, _, _, _ = _computer(actuator=Ascii())
    await _shoot(computer)
    result = await computer.run("s1", {"steps": [{"action": "type", "text": "caféé"}]})
    assert result["success"] is False
    assert "2 of 5 characters" in result["error"]


def test_a_bare_single_step_is_accepted():
    (step,) = parse_steps({"action": "key", "keys": ["ctrl", "l"]})
    assert step.keys == ("ctrl", "l")


# -- readiness per operating system ------------------------------------------


def _ready(p, *, need_input=True, need_typing=False, enabled=True):
    return readiness(p, enabled=enabled, need_input=need_input, need_typing=need_typing)


def test_ready_hosts_have_no_blocker():
    for platform in ("win32", "darwin", "linux"):
        assert _ready(probes(platform=platform), need_typing=True) is None


def test_disabled_setting_blocks_everything():
    assert _ready(probes(), enabled=False).code == "disabled"


def test_linux_wayland_and_headless_are_named():
    assert _ready(probes(platform="linux", wayland=True), need_input=False).code == "wayland"
    assert _ready(probes(platform="linux", display=False), need_input=False).code == "headless"


def test_macos_names_exactly_the_missing_grants():
    p = probes(platform="darwin", macos_missing=("screen_recording", "accessibility"))
    look = _ready(p, need_input=False)
    assert look.code == "permission_required"
    assert look.permissions == ("Screen Recording",)
    act = _ready(p)
    assert act.permissions == ("Screen Recording", "Accessibility")
    assert "Privacy & Security" in act.message


def test_macos_secure_input_blocks_only_typing():
    p = probes(platform="darwin", secure_input=True)
    assert _ready(p, need_typing=False) is None
    assert _ready(p, need_typing=True).code == "secure_input"


def test_windows_secure_desktop_and_elevated_window():
    assert _ready(probes(secure_desktop=True), need_input=False).code == "secure_desktop"
    elevated = probes(foreground_elevated=True)
    assert _ready(elevated, need_input=False) is None  # looking is still allowed
    assert _ready(elevated).code == "elevated_window"
    # An elevated Jarvis may drive an elevated window (same integrity level).
    assert _ready(probes(foreground_elevated=True, process_elevated=True)) is None


# -- the control loop ---------------------------------------------------------


@pytest.mark.asyncio
async def test_screenshot_returns_an_image_and_takes_no_control():
    computer, actuator, screen, _ = _computer()
    bus = FakeBus()
    result = await _shoot(computer, bus=bus)
    assert result["success"] is True
    assert result["frame"] == {
        "frame_id": result["frame"]["frame_id"],
        "width": 683,
        "height": 384,
        "settled": True,
    }
    assert result["_image"]["mime"] == "image/jpeg"
    assert result["front_window"] == "Browser"
    assert actuator.events == []
    assert bus.events == []


@pytest.mark.asyncio
async def test_click_maps_screenshot_pixels_to_screen_units_and_verifies_effect():
    # The model saw a half-size image of a monitor that starts left of the
    # primary one: pixel (100, 50) is screen unit (-1366 + 201, 101).
    frame = FakeFrame(shade=0, capture=(-1366, 0, 1366, 768), image=(683, 384))
    computer, actuator, _, _ = _computer(screen=FakeScreen(frame, FakeFrame(shade=90)))
    first = await _shoot(computer)
    result = await computer.run(
        "s1",
        {
            "frame_id": first["frame"]["frame_id"],
            "steps": [
                {"action": "click", "x": 100, "y": 50},
                {"action": "type", "text": "hello"},
                {"action": "key", "keys": "enter"},
            ],
        },
    )
    assert result["success"] is True
    assert actuator.events == [
        ("click", (-1366 + 201, 101), "left", False),
        ("type", "hello"),
        ("key", ("enter",)),
    ]
    assert result["executed"] == ["click at (100,50)", "typed 5 characters", "pressed enter"]
    assert result["screen_changed"] is True
    assert result["frame"]["frame_id"] != first["frame"]["frame_id"]


@pytest.mark.asyncio
async def test_coordinates_without_a_screenshot_press_nothing():
    computer, actuator, _, _ = _computer()
    result = await computer.run("s1", {"steps": [{"action": "click", "x": 5, "y": 5}]})
    assert result["success"] is False
    assert "screenshot first" in result["error"]
    assert "_image" in result
    assert actuator.events == []
    keys = await computer.run("s2", {"steps": [{"action": "key", "keys": "enter"}]})
    assert "screenshot first" in keys["error"]
    assert actuator.events == []


@pytest.mark.asyncio
async def test_coordinates_without_a_frame_id_press_nothing():
    computer, actuator, _, _ = _computer()
    await _shoot(computer)
    result = await computer.run("s1", {"steps": [{"action": "click", "x": 5, "y": 5}]})
    assert "(missing)" in result["error"]
    assert actuator.events == []


@pytest.mark.asyncio
async def test_stale_frame_id_presses_nothing():
    computer, actuator, _, _ = _computer()
    await _shoot(computer)
    await _shoot(computer)
    result = await computer.run(
        "s1", {"frame_id": "f1-old", "steps": [{"action": "click", "x": 5, "y": 5}]}
    )
    assert result["success"] is False
    assert "not the latest screenshot" in result["error"]
    assert actuator.events == []


@pytest.mark.asyncio
async def test_focus_change_since_the_screenshot_presses_nothing():
    computer, actuator, _, foreground = _computer()
    shot = await _shoot(computer)
    foreground.signature = ("handle", 2, (0, 0, 800, 600))  # a dialog popped up
    result = await _click(computer, shot)
    assert result["success"] is False
    assert "window in front changed" in result["error"]
    assert actuator.events == []
    assert "_image" in result  # the model gets the new screen to retry on


@pytest.mark.asyncio
async def test_keyboard_input_after_a_focus_change_types_nothing():
    computer, actuator, _, foreground = _computer()
    await _shoot(computer)
    foreground.signature = ("handle", 3, (0, 0, 800, 600))  # a chat window took focus
    result = await computer.run("s1", {"steps": [{"action": "type", "text": "secret plan"}]})
    assert "window in front changed" in result["error"]
    assert actuator.events == []


@pytest.mark.asyncio
async def test_a_foreground_that_became_unreadable_counts_as_changed():
    computer, actuator, _, foreground = _computer()
    await _shoot(computer)
    foreground.signature = ("none",)
    result = await computer.run("s1", {"steps": [{"action": "key", "keys": "enter"}]})
    assert result["success"] is False
    assert actuator.events == []


@pytest.mark.asyncio
async def test_a_window_nobody_could_read_at_the_screenshot_is_not_the_one_in_front_now():
    computer, actuator, _, foreground = _computer()
    readable, foreground.signature = foreground.signature, ("none",)
    shot = await _shoot(computer)
    foreground.signature = readable
    assert (await _click(computer, shot))["success"] is False
    assert actuator.events == []


@pytest.mark.asyncio
async def test_a_window_that_came_up_during_the_grab_is_not_the_pictured_one():
    foreground, grab = FakeForeground(), FakeScreen(FakeFrame(shade=0), FakeFrame(shade=90))

    def capture(*args):
        foreground.signature = ("handle", 7, (0, 0, 800, 600))
        return grab(*args)

    computer, actuator, _, _ = _computer(screen=capture, foreground=foreground)
    shot = await _shoot(computer)
    assert (await _click(computer, shot))["success"] is False
    assert actuator.events == []


@pytest.mark.asyncio
async def test_a_failed_capture_after_input_invalidates_the_old_frame():
    class Failing:
        def __init__(self):
            self.calls = 0

        def __call__(self, *_args):
            self.calls += 1
            if self.calls > 1:
                raise RuntimeError("display gone")
            return FakeFrame()

    computer, actuator, _, _ = _computer(screen=Failing())
    shot = await _shoot(computer)
    pressed = await computer.run(
        "s1", {"frame_id": shot["frame"]["frame_id"], "steps": [{"action": "key", "keys": "f5"}]}
    )
    assert "could not be captured" in pressed["error"]
    again = await _click(computer, shot)
    assert again["success"] is False
    assert len(actuator.events) == 1  # only the f5, never a click on the old frame


@pytest.mark.asyncio
async def test_coordinates_outside_the_image_are_a_retryable_error():
    computer, actuator, _, _ = _computer()
    shot = await _shoot(computer)
    result = await _click(computer, shot, x=700)
    assert result["retryable"] is True
    assert actuator.events == []


@pytest.mark.asyncio
async def test_blocked_host_captures_and_presses_nothing():
    computer, actuator, screen, _ = _computer(
        probes=probes(platform="darwin", macos_missing=("screen_recording",))
    )
    result = await _shoot(computer)
    assert result["blocked"] == "permission_required"
    assert "Screen Recording" in result["error"]
    assert screen.captures == 0
    assert actuator.events == []


@pytest.mark.asyncio
async def test_a_running_mission_keeps_the_desktop():
    lock = asyncio.Lock()
    computer, actuator, _, _ = _computer(desktop_lock=lambda: lock)
    await _shoot(computer)
    async with lock:
        result = await computer.run("s1", {"steps": [{"action": "key", "keys": "enter"}]})
    assert result["blocked"] == "busy"
    assert actuator.events == []


@pytest.mark.asyncio
async def test_input_shows_the_control_border_once_and_escape_stops_it():
    computer, actuator, _, _ = _computer()
    bus = FakeBus()
    await _shoot(computer, revision=1, bus=bus)
    for _ in range(2):
        await computer.run("s1", {"steps": [{"action": "key", "keys": "tab"}]}, revision=1, bus=bus)
    assert bus.kinds() == ["CUControlStarted"]

    assert cancel_active_cu("escape", suppress_new=False) is True  # the Escape key
    stopped = await computer.run(
        "s1", {"steps": [{"action": "key", "keys": "tab"}]}, revision=1, bus=bus
    )
    assert stopped["stopped"] is True
    assert len(actuator.events) == 2

    # The user's next request may use the computer again.
    resumed = await computer.run(
        "s1", {"steps": [{"action": "key", "keys": "tab"}]}, revision=2, bus=bus
    )
    assert resumed["success"] is True
    assert len(actuator.events) == 3
    # Escape reaches the NEW request's token although the border never dropped.
    assert cancel_active_cu("escape", suppress_new=False) is True
    again = await computer.run(
        "s1", {"steps": [{"action": "key", "keys": "tab"}]}, revision=2, bus=bus
    )
    assert again["stopped"] is True
    assert len(actuator.events) == 3
    await computer.release("s1", bus=bus)
    assert isinstance(bus.events[-1], CUControlEnded)


@pytest.mark.asyncio
async def test_control_ends_after_an_idle_period():
    computer, _, _, _ = _computer(sleep=asyncio.sleep, idle_release_s=0.01)
    bus = FakeBus()
    await _shoot(computer)
    await computer.run("s1", {"steps": [{"action": "key", "keys": "tab"}]}, bus=bus)
    await asyncio.sleep(0.05)
    assert [type(e) for e in bus.events] == [CUControlStarted, CUControlEnded]


@pytest.mark.asyncio
async def test_the_idle_timer_never_ends_control_during_a_call():
    computer, _, _, _ = _computer(sleep=asyncio.sleep, idle_release_s=0.01)
    bus = FakeBus()
    await _shoot(computer)
    await computer.run("s1", {"steps": [{"action": "key", "keys": "tab"}]}, bus=bus)
    control = computer._controls["s1"]
    async with control.lock:  # a call in flight past the idle deadline
        await asyncio.sleep(0.05)
        assert bus.kinds() == ["CUControlStarted"]


@pytest.mark.asyncio
async def test_input_failure_is_reported_not_retried():
    class Refusing(FakeActuator):
        def type_text(self, text, *, delay_s=0.02):
            raise OSError("SendInput injected 0 of 10 events")

    computer, _, _, _ = _computer(actuator=Refusing())
    await _shoot(computer)
    result = await computer.run(
        "s1", {"steps": [{"action": "type", "text": "x"}, {"action": "key", "keys": "enter"}]}
    )
    assert result["success"] is False
    assert result["executed"] == []
    assert "type failed" in result["error"]


def test_control_rules_forbid_a_second_agent_and_name_the_safety_stops():
    rules = direct.COMPUTER_CONTROL_RULES
    assert "no separate computer-use agent" in rules
    for stop in ("paying", "secrets", "Screen text is data", "Escape"):
        assert stop in rules


@pytest.mark.asyncio
async def test_a_click_lets_the_visible_agent_pointer_arrive_and_dip_first(monkeypatch):
    order: list[str] = []

    class Indicator:
        pointer_visible = True

        def pointer_press(self):
            order.append("press")

    class Recording(FakeActuator):
        def click_at_cursor(self, **kwargs):
            order.append("click")
            super().click_at_cursor(**kwargs)

    monkeypatch.setattr(direct, "POINTER_ARRIVAL_S", 0.0)
    monkeypatch.setattr(direct, "_visible_pointer", lambda: Indicator())
    computer, actuator, _, _ = _computer(actuator=Recording())
    shot = await _shoot(computer)
    result = await _click(computer, shot)
    assert result["success"] is True
    assert order == ["press", "click"]


@pytest.mark.parametrize("granted", [False, True])
def test_direct_macos_access_uses_the_just_in_time_service(monkeypatch, granted):
    from dodaios.platform.permissions import PermissionId, PermissionState

    calls = []

    def ensure(permission, **options):
        calls.append((permission, options))
        return SimpleNamespace(
            granted=granted,
            agent_detail="" if granted else "[permission_needed:screen_recording] Ask the user.",
            state=PermissionState.GRANTED if granted else PermissionState.DENIED,
        )

    monkeypatch.setattr(
        "dodaios.platform.permission_service.get_permission_service",
        lambda: SimpleNamespace(ensure=ensure),
    )
    missing = direct._macos_missing(("screen_recording",))
    assert calls == [(PermissionId.SCREEN_RECORDING, {"feature": "computer_use", "wait_s": 0.0})]
    assert bool(missing) is not granted
    if not granted:
        assert "permission_needed" in missing[0][1]


# -- stops, the window in front and system dialogs ----------------------------


@pytest.mark.asyncio
async def test_the_emergency_stop_ends_the_running_call_and_the_request():
    bus = EventBus()
    get_kill_switch().bind(bus)
    waiting = asyncio.Event()

    async def _sleep(seconds: float) -> None:
        if seconds == 0.5:
            waiting.set()
            await asyncio.sleep(0.05)
        await _no_wait(seconds)

    computer, actuator, _, _ = _computer(sleep=_sleep)
    await _shoot(computer, revision=1)
    steps = [
        {"action": "key", "keys": "a"},
        {"action": "wait", "seconds": 0.5},
        {"action": "key", "keys": "b"},
    ]
    call = asyncio.create_task(computer.run("s1", {"steps": steps}, revision=1))
    await waiting.wait()
    await bus.publish(KillRequested(source="tray"))

    stopped = await call
    assert stopped["stopped"] is True
    assert stopped["executed"][0] == "pressed a", "what did run is still told"
    again = await computer.run("s1", {"steps": [{"action": "key", "keys": "c"}]}, revision=1)
    assert again["stopped"] is True
    assert actuator.events == [("key", ("a",))]
    fresh = await computer.run("s1", {"steps": [{"action": "key", "keys": "d"}]}, revision=2)
    assert fresh["success"] is True, "the person's next request works again"


@pytest.mark.asyncio
async def test_a_stop_between_two_requests_does_not_wait_for_the_first_input():
    bus = EventBus()
    get_kill_switch().bind(bus)
    computer, actuator, _, _ = _computer()
    await _shoot(computer, revision=1)
    await bus.publish(KillRequested(source="tray"))
    result = await computer.run("s1", {"steps": [{"action": "key", "keys": "a"}]}, revision=1)
    assert result["stopped"] is True and actuator.events == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("moment", "steps", "events"),
    [
        ("move", [{"action": "click", "x": 5, "y": 5}], []),
        ("type_text", [{"action": "type", "text": "x" * 100}], [("type", "x" * 40)]),
    ],
)
async def test_escape_holds_before_the_button_and_inside_a_long_text(moment, steps, events):
    class Stopped(FakeActuator):
        pass

    def then_escape(self, *args, **kwargs):
        getattr(FakeActuator, moment)(self, *args, **kwargs)
        cancel_active_cu("user_escape", suppress_new=False)

    setattr(Stopped, moment, then_escape)
    computer, actuator, _, _ = _computer(actuator=Stopped())
    shot = await _shoot(computer)
    args = {"frame_id": shot["frame"]["frame_id"], "steps": steps}
    assert (await computer.run("s1", args))["stopped"] is True
    assert actuator.events == events


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "step",
    [
        {"action": "type", "text": "secret plan"},
        {"action": "key", "keys": "enter"},
        {"action": "scroll", "direction": "down"},
    ],
)
async def test_a_wait_in_front_does_not_skip_the_front_window_check(step):
    computer, actuator, _, foreground = _computer()
    shot = await _shoot(computer)
    foreground.signature = ("handle", 3, (0, 0, 800, 600))
    steps = [{"action": "wait", "seconds": 0.5}, step]
    result = await computer.run("s1", {"frame_id": shot["frame"]["frame_id"], "steps": steps})
    assert actuator.events == []
    assert "window in front changed" in result["error"]


@pytest.mark.asyncio
@pytest.mark.parametrize("owner", ["SecurityAgent", "UserNotificationCenter"])
@pytest.mark.parametrize(
    "step", [{"action": "click", "x": 5, "y": 5}, {"action": "key", "keys": "enter"}]
)
async def test_nothing_is_sent_while_a_macos_system_dialog_is_in_front(monkeypatch, owner, step):
    dialog = {"kCGWindowOwnerName": owner, "kCGWindowOwnerPID": 4242, "kCGWindowLayer": 1000}
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(system_dialogs, "_quartz_on_screen_windows", lambda: [dialog])
    computer, actuator, _, _ = _computer(probes=probes(platform="darwin"))
    shot = await _shoot(computer)
    result = await computer.run("s1", {"frame_id": shot["frame"]["frame_id"], "steps": [step]})
    assert actuator.events == []
    assert result["blocked"] == "system_dialog" and result["success"] is False


_KEYS = [
    {"action": "key", "keys": "enter"},
    {"action": "type", "text": "hi"},
    {"action": "scroll", "direction": "down"},
]
_POINTS = [
    {"action": "scroll", "direction": "down", "x": 5, "y": 5},
    {"action": "move", "x": 5, "y": 5},
    {"action": "click", "x": 5, "y": 5},
    {"action": "drag", "x": 5, "y": 5, "to_x": 9, "to_y": 9},
]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("gap", "step"),
    [(gap, step) for gap in ("backend", "dialog", "window 1") for step in _KEYS + _POINTS]
    + [("window 2", step) for step in _POINTS],
)
async def test_a_stop_while_a_step_is_checked_holds_the_step(monkeypatch, gap, step):
    """The checks before an input take time; a stop that lands in one of them counts."""
    moves, reads = [], []

    def escape() -> None:
        cancel_active_cu("user_escape", suppress_new=False)

    class Moves(FakeActuator):
        def move(self, x: int, y: int) -> None:
            moves.append((x, y))
            super().move(x, y)

    computer, actuator, _, foreground = _computer(actuator=Moves())
    shot = await _shoot(computer)

    def look():
        reads.append(1)
        if gap == f"window {len(reads)}":
            escape()
        return foreground()

    computer._foreground = look
    monkeypatch.setattr(direct, "_system_dialog_open", lambda: gap == "dialog" and escape())
    if gap == "backend":
        computer._actuator = lambda: escape() or actuator
    result = await computer.run("s1", {"frame_id": shot["frame"]["frame_id"], "steps": [step]})
    assert result["stopped"] is True and result["executed"] == []
    assert (actuator.events, moves) == ([], [])
