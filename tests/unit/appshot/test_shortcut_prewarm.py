"""Only the ambient owner prepares Appshot surfaces, outside shortcut arming."""

import asyncio
from types import SimpleNamespace

import pytest

from dodaios.appshot.hotkey import AppshotShortcut, ShortcutStatus


@pytest.mark.parametrize(("enabled", "owns"), [(True, True), (False, True), (True, False)])
async def test_prewarm_is_deferred_and_scoped_to_enabled_primary_instance(
    monkeypatch, enabled, owns
):
    config = SimpleNamespace(
        screen_context=SimpleNamespace(enabled=enabled),
        appshot=SimpleNamespace(hotkey="", region_hotkey="", recording_hotkey="", effect=True),
    )
    monkeypatch.setattr("dodaios.core.config.load_config", lambda: config)
    monkeypatch.setattr(
        "dodaios.core.instance.current_instance", lambda: SimpleNamespace(owns_ambient_duties=owns)
    )
    monkeypatch.setattr("dodaios.cu.indicator.controller.get_indicator_controller", lambda: None)
    entered = asyncio.Event()
    stopped = asyncio.Event()

    async def warm(_effect):
        entered.set()
        try:
            await asyncio.Future()
        finally:
            stopped.set()

    owner = AppshotShortcut(object())
    monkeypatch.setattr(owner, "_warm_surfaces", warm)
    await asyncio.wait_for(owner.reload(), 1)
    if enabled and owns:
        await asyncio.wait_for(entered.wait(), 1)
        assert owner._warm_task is not None and not owner._warm_task.done()
    else:
        assert not entered.is_set() and owner._warm_task is None
    await owner.stop()
    assert stopped.is_set() == (enabled and owns)


@pytest.mark.parametrize(
    ("mode", "enabled", "owns", "area", "video", "expected"),
    [
        (None, True, True, "ctrl+x", "ctrl+y", {"region", "recording"}),
        (None, True, True, "shift+shift", "", {"region"}),
        (None, True, True, "", "ctrl+y", {"recording"}),
        (None, True, True, "ctrl+x", "ctrl+x", {"region"}),
        (None, True, True, "", "", set()),
        ("0", True, True, "ctrl+x", "ctrl+y", set()),
        ("1", True, True, "", "", {"region", "recording"}),
        ("1", False, True, "ctrl+x", "ctrl+y", set()),
        ("1", True, False, "ctrl+x", "ctrl+y", set()),
    ],
)
async def test_standby_matches_configured_shortcuts_and_survives_quality_changes(
    monkeypatch, mode, enabled, owns, area, video, expected
):
    from dodaios.appshot import picker_host, recording

    if mode is None:
        monkeypatch.delenv("JARVIS_APPSHOT_BOOT_PREWARM", raising=False)
    else:
        monkeypatch.setenv("JARVIS_APPSHOT_BOOT_PREWARM", mode)
    config = SimpleNamespace(
        screen_context=SimpleNamespace(enabled=enabled),
        appshot=SimpleNamespace(
            hotkey="", region_hotkey=area, recording_hotkey=video, effect=False
        ),
    )
    monkeypatch.setattr("dodaios.core.config.load_config", lambda: config)
    monkeypatch.setattr(
        "dodaios.core.instance.current_instance", lambda: SimpleNamespace(owns_ambient_duties=owns)
    )
    monkeypatch.setattr("dodaios.cu.indicator.controller.get_indicator_controller", lambda: None)
    prepared = []
    callbacks = []
    owner = AppshotShortcut(SimpleNamespace(subscribe=lambda _, cb: callbacks.append(cb)))

    async def arm(_scope, chord):
        return ShortcutStatus(chord, True)

    async def listen(_combos):
        await asyncio.Future()

    async def prepare_video(active):
        if active:
            prepared.append("recording")

    async def prepare_area(self, *, keep_ready):
        assert keep_ready
        prepared.append("region")

    monkeypatch.setattr(owner, "_arm_gesture", arm)
    monkeypatch.setattr(owner, "_check_combo", lambda chord: ShortcutStatus(chord, True))
    monkeypatch.setattr(owner, "_run_combos", listen)
    monkeypatch.setattr(recording, "warm_recording_service", prepare_video)
    monkeypatch.setattr(picker_host.PickerHost, "prewarm", prepare_area)
    try:
        await owner.start()
        if owner._warm_task:
            await owner._warm_task
        assert set(prepared) == expected
        listener = owner._trigger_task
        host = picker_host._host
        config.appshot.region_keep_area = True
        for field in ("recording_fps", "target", "region_keep_area", "library"):
            await callbacks[0](SimpleNamespace(changed_keys=(f"appshot.{field}",)))
        assert owner._trigger_task is listener
        assert picker_host._host is host
        if host is not None:
            assert host._keep_area
        assert len(prepared) == len(expected)
    finally:
        await owner.stop()


async def test_area_press_opens_the_warm_picker_before_the_loop_runs(monkeypatch):
    from dodaios.appshot import picker_host

    opened: list[str] = []
    discarded: list[bool] = []

    class Host:
        def open_now(self):
            opened.append("open")
            return True

        async def discard_opened(self, *, before):
            assert before > 0
            discarded.append(True)

    monkeypatch.setattr(picker_host, "_host", Host())
    owner = AppshotShortcut(object())
    fired: list[str] = []
    monkeypatch.setattr(owner, "_fire_threadsafe", fired.append)
    owner._press("window")
    assert opened == [] and fired == ["window"]
    owner._press("region")  # straight from the listener thread
    assert opened == ["open"] and fired == ["window", "region"]

    async def refused(**_kwargs):
        return SimpleNamespace(ok=False, reason_code="disabled", message="off")

    monkeypatch.setattr("dodaios.appshot.service.take_appshot", refused)
    monkeypatch.setattr(owner, "_publish_refusal", lambda _message: asyncio.sleep(0))
    await owner._take("region")
    assert discarded == [True]  # the refusal closes the picker the press opened


async def test_finishing_a_shot_leaves_a_later_press_open(monkeypatch):
    import time

    from dodaios.appshot import picker_host

    host = picker_host.PickerHost()
    monkeypatch.setattr(picker_host, "_host", host)
    monkeypatch.setattr(picker_host, "FAST_OPEN", True)
    monkeypatch.setattr(host, "_proc", SimpleNamespace(poll=lambda: None))
    monkeypatch.setattr(host, "_send", lambda *_args: None)
    owner = AppshotShortcut(object())
    opened = []

    async def finishing(**_kwargs):
        await asyncio.sleep(0)
        assert host.open_now()
        opened.append(time.perf_counter())
        return SimpleNamespace(ok=True)

    monkeypatch.setattr("dodaios.appshot.service.take_appshot", finishing)
    await owner._take("region")
    assert host._opened_at is not None and host._opened_at <= opened[0]
