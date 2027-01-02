"""The Windows checker loop: same matcher as the package, cheap idle tick.

Drives ``_fast_checker_run`` against the package's own ``HotkeyChecker`` with a
fake keyboard (``GetAsyncKeyState`` reads a set of held virtual keys), so the
press / hold / release / modifier-exclusion semantics are asserted on the real
matcher data and the idle fast path is asserted by counting key-state reads.
"""

from __future__ import annotations

import types

import pytest

from dodaios.trigger.backends import global_hotkeys as ghb

hk = pytest.importorskip("global_hotkeys.hotkey_checker")
if not hasattr(hk, "win32api"):  # pragma: no cover - package without Win32 binding
    pytest.skip("Win32 hotkey checker not available", allow_module_level=True)

VK = {"control": 0x11, "shift": 0x10, "alt": 0x12, "a": 0x41, "b": 0x42, "f1": 0x70}


class FakeKeyboard:
    def __init__(self) -> None:
        self.down: set[int] = set()
        self.reads = 0

    def GetAsyncKeyState(self, vk: int) -> int:  # noqa: N802 - mirrors win32api
        self.reads += 1
        return -32768 if vk in self.down else 0


def _drive(monkeypatch, bindings, script, actuate_on_partial_release=False):
    """Run the loop over ``script`` (one entry per tick: held keys + a check).

    Returns (events, keyboard, per-tick read counts).
    """
    keyboard = FakeKeyboard()
    monkeypatch.setattr(hk, "win32api", keyboard)
    checker = hk.HotkeyChecker()
    events: list[str] = []
    for combo in bindings:
        checker.register_hotkey(
            [combo.split(" + ")] if isinstance(combo, str) else combo,
            lambda c=combo: events.append(f"down:{c}"),
            lambda c=combo: events.append(f"up:{c}"),
            actuate_on_partial_release,
            None,
            None,
        )
    ticks = iter(script)
    reads: list[int] = []

    def sleep(_seconds: float) -> None:
        reads.append(keyboard.reads)
        keyboard.reads = 0
        try:
            keyboard.down = {VK[k] for k in next(ticks)}
        except StopIteration:
            checker.state.active = False

    monkeypatch.setattr(ghb, "time", types.SimpleNamespace(sleep=sleep))
    _prime = keyboard
    ghb._fast_checker_run(checker, hk)
    return events, _prime, reads[1:]


def test_press_hold_release_fire_once_each(monkeypatch) -> None:
    events, _, _ = _drive(
        monkeypatch,
        ["control + a"],
        [[], ["control", "a"], ["control", "a"], ["control", "a"], [], []],
    )
    assert events == ["down:control + a", "up:control + a"]


def test_partial_release_only_counts_when_enabled(monkeypatch) -> None:
    script = [["control", "a"], ["control"], ["control"]]
    held, _, _ = _drive(monkeypatch, ["control + a"], script)
    assert held == ["down:control + a"]
    partial, _, _ = _drive(monkeypatch, ["control + a"], script, actuate_on_partial_release=True)
    assert partial == ["down:control + a", "up:control + a"]


def test_extra_modifier_blocks_the_chord(monkeypatch) -> None:
    events, _, _ = _drive(
        monkeypatch,
        ["control + a"],
        [["control", "shift", "a"], ["control", "shift", "a"], []],
    )
    assert events == []


def test_single_key_chord_and_chord_with_modifier_are_independent(monkeypatch) -> None:
    events, _, _ = _drive(
        monkeypatch,
        ["f1", "control + a"],
        [["f1"], [], ["control", "a"], []],
    )
    assert events == ["down:f1", "up:f1", "down:control + a", "up:control + a"]


def test_idle_tick_reads_each_distinct_chord_key_once(monkeypatch) -> None:
    # Two bindings share ``ctrl``: three distinct keys -> three reads per idle tick.
    _, _, reads = _drive(
        monkeypatch,
        ["control + a", "control + b"],
        [[], [], [], [], []],
    )
    assert reads and set(reads) == {3}


def test_idle_tick_never_rebuilds_chords(monkeypatch) -> None:
    calls = {"n": 0}
    real = hk._to_virtualkey

    def counting(key):
        calls["n"] += 1
        return real(key)

    monkeypatch.setattr(hk, "_to_virtualkey", counting)
    _drive(monkeypatch, ["control + a", "f1"], [[]] * 20)
    # Resolved once per key at loop start, not once per tick (original: ~6 per tick).
    assert calls["n"] < 20


def test_install_falls_back_with_warning_when_internals_drift(caplog) -> None:
    checker = types.SimpleNamespace(hotkeys={}, hotkey_actions={}, state=None)
    gh = types.SimpleNamespace(hotkey_checker=checker)
    with caplog.at_level("WARNING"):
        assert ghb._install_fast_loop(gh) is False
    assert "internals changed" in caplog.text


def test_install_swaps_run_on_the_real_checker() -> None:
    import global_hotkeys as gh

    checker = gh.hotkey_checker
    original = checker.__dict__.pop("run", None)
    try:
        assert ghb._install_fast_loop(gh) is True
        assert "run" in checker.__dict__
    finally:
        checker.__dict__.pop("run", None)
        if original is not None:
            checker.run = original
