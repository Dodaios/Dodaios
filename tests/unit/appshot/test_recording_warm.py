"""Warm recording lifecycle, shutdown, and startup ownership regression coverage."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from dodaios.appshot import recording


class FakeInput:
    def __init__(self, process):
        self.process = process
        self.closed = False

    def write(self, data):
        self.process.commands.append(data)
        if data == b"stop\n":
            self.process.finish("saved")
        else:
            assert json.loads(data)["cmd"] == "start"

    async def drain(self):
        pass

    def close(self):
        self.closed = True
        if self.process.returncode is None:
            self.process.finish("cancelled")


class FakeProcess:
    def __init__(self):
        self.stdout = asyncio.StreamReader()
        self.stdin = FakeInput(self)
        self.returncode = None
        self.exited = asyncio.Event()
        self.commands = []
        self.stdout.feed_data(b'{"phase":"ready"}\n')

    def finish(self, phase, message=""):
        self.stdout.feed_data((json.dumps({"phase": phase, "message": message}) + "\n").encode())
        self.stdout.feed_eof()
        self.returncode = 0
        self.exited.set()

    async def wait(self):
        await self.exited.wait()
        return self.returncode

    def kill(self):
        self.finish("error")
        self.returncode = -9


@pytest.fixture
def setup_service(monkeypatch, tmp_path):
    from dodaios.core import config
    from tests.fakes.fake_permission_service import FakePermissionService

    gate = FakePermissionService()
    monkeypatch.setattr("dodaios.platform.screen_access.permission_gate", lambda: gate)
    monkeypatch.setattr(recording, "recording_dir", lambda: tmp_path)
    monkeypatch.setattr(recording, "capability", lambda: {"available": True})
    monkeypatch.setattr(
        config,
        "load_config",
        lambda: SimpleNamespace(
            screen_context=SimpleNamespace(enabled=True),
            ui=SimpleNamespace(language="en"),
        ),
    )
    processes = []

    async def spawn(*args, **kwargs):
        assert "dodaios.appshot.recording_worker" in args
        assert "creationflags" in kwargs
        process = FakeProcess()
        processes.append(process)
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    return recording.RecordingService(), processes


async def test_standby_takes_no_pixels_or_file_and_start_reuses_it(setup_service, tmp_path):
    service, processes = setup_service
    await service.set_warm(True)
    await service._warm_task
    assert service.status()["phase"] == "idle"
    assert len(processes) == 1 and not processes[0].commands
    assert not list(tmp_path.iterdir())
    first = processes[0]
    try:
        started = await service.start()
        assert service._process is first and len(processes) == 1
        command = json.loads(first.commands[0])
        assert command["output"].endswith(started["id"] + ".mp4")
        assert command["language"] == "en"
        await service.stop()
        await service._warm_task
        assert len(processes) == 2 and not processes[1].commands
        assert service.status()["phase"] == "saved"
    finally:
        await service.close()
    assert all(process.stdin.closed and process.returncode is not None for process in processes)


async def test_disabling_warmup_preserves_active_recording_and_prevents_replacement(setup_service):
    service, processes = setup_service
    await service.set_warm(True)
    await service._warm_task
    await service.start()
    await service.set_warm(False)
    assert processes[0].returncode is None
    assert len(processes[0].commands) == 1
    await service.stop()
    assert len(processes) == 1 and service._warm_task is None


async def test_dead_standby_is_replaced_on_next_press(setup_service):
    service, processes = setup_service
    await service.set_warm(True)
    await service._warm_task
    processes[0].finish("error")
    try:
        await service.start()
        assert service._process is processes[1]
    finally:
        await service.close()


async def test_standby_does_not_bypass_permission_checks(setup_service, monkeypatch):
    service, processes = setup_service
    await service.set_warm(True)
    await service._warm_task
    monkeypatch.setattr(
        recording, "capability", lambda: {"available": False, "detail": "Permission revoked"}
    )
    try:
        with pytest.raises(ValueError, match="Permission revoked"):
            await service.start()
        assert not processes[0].commands
    finally:
        await service.close()


async def test_headless_prewarm_does_not_spawn(setup_service, monkeypatch):
    service, processes = setup_service
    monkeypatch.setattr(recording, "capability", lambda: {"available": False})
    await service.set_warm(True)
    await service._warm_task
    await service.close()
    assert not processes


async def test_slow_warmup_and_start_share_one_child(setup_service, monkeypatch):
    service, processes = setup_service
    original = asyncio.create_subprocess_exec
    entered, proceed = asyncio.Event(), asyncio.Event()

    async def spawn(*args, **kwargs):
        entered.set()
        await proceed.wait()
        return await original(*args, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    await service.set_warm(True)
    await entered.wait()
    start = asyncio.create_task(service.start())
    proceed.set()
    try:
        await start
        await service._warm_task
        assert len(processes) == 1
    finally:
        await service.close()


async def test_cancelled_warmup_reaps_a_late_spawn(setup_service, monkeypatch):
    service, processes = setup_service
    original = asyncio.create_subprocess_exec
    entered, proceed = asyncio.Event(), asyncio.Event()

    async def spawn(*args, **kwargs):
        entered.set()
        await proceed.wait()
        return await original(*args, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    await service.set_warm(True)
    await entered.wait()
    close = asyncio.create_task(service.close())
    await asyncio.sleep(0)
    proceed.set()
    await close
    assert len(processes) == 1 and processes[0].stdin.closed
    assert processes[0].returncode is not None


async def test_standby_timeout_reaps_worker_and_allows_retry(setup_service, monkeypatch):
    from dodaios.appshot import recording_runtime

    service, processes = setup_service
    original = asyncio.create_subprocess_exec

    async def spawn(*args, **kwargs):
        process = await original(*args, **kwargs)
        if len(processes) == 1:
            await process.stdout.readline()  # Simulate a worker that never announces readiness.
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(recording_runtime, "_READY_TIMEOUT_S", 0.02)
    await service.set_warm(True)
    await service._warm_task
    assert processes[0].stdin.closed
    try:
        await service.start()
        assert service._process is processes[1]
    finally:
        await service.close()




async def test_picker_visible_log_uses_the_recorder_clock(setup_service, caplog):
    """A busy loop reads selection_ready late; the logged time must not grow with it."""
    import logging
    import time

    service, processes = setup_service
    await service.set_warm(True)
    await service._warm_task
    try:
        with caplog.at_level(logging.INFO, logger=recording.log.name):
            await service.start()
            at = service._requested_wall + 0.05
            processes[0].stdout.feed_data(
                (json.dumps({"phase": "selection_ready", "at": at}) + "\n").encode()
            )
            time.sleep(0.3)  # noqa: ASYNC251 - the loop is "busy" before it reads the line
            processes[0].finish("cancelled")
            await service._reader
        line = next(r.getMessage() for r in caplog.records if "picker visible" in r.getMessage())
        total = int(line.split("visible ")[1].split(" ms")[0])
        assert total < 250, line
        assert "recorder 50 ms" in line, line
    finally:
        await service.close()


async def test_back_to_back_toggles_reuse_only_the_clean_worker(setup_service, monkeypatch):
    """Reuse from both cancel and save, even while the first preview is still blocked."""
    service, processes = setup_service
    await service.set_warm(True)
    await service._warm_task
    worker = processes[0]
    previews = []
    release = asyncio.Event()

    async def preview(recording_id, metadata):
        previews.append(recording_id)
        await release.wait()

    monkeypatch.setattr("dodaios.appshot.recording_cards.show_recording_preview", preview)
    ids = []
    try:
        for index in range(12):
            state = await service.toggle()
            assert state["phase"] == "selecting" and service._process is worker
            assert state["id"] not in ids
            ids.append(state["id"])
            if index % 2:
                worker.stdout.feed_data(b'{"phase":"cancelled"}\n')
            else:
                worker.stdout.feed_data(b'{"phase":"saved","preview":true}\n')
            await asyncio.sleep(0)
            # A second press during teardown must wait for clean standby,
            # never start a second worker or send a late stop.
            assert service._process is worker and not service._reader.done()
            worker.stdout.feed_data(b'{"phase":"ready"}\n')
        await asyncio.wait_for(service._reader, 1)
        assert len(processes) == 1 and len(worker.commands) == len(ids)
        assert previews == ids[::2]
        assert service._runtime._process is worker and not worker.stdin.closed
    finally:
        release.set()
        await service.close()
    assert worker.stdin.closed


async def test_standby_rechecks_enablement_and_recording_options(setup_service, monkeypatch):
    from dodaios.core import config

    service, processes = setup_service
    await service.set_warm(True)
    await service._warm_task
    worker = processes[0]
    settings = SimpleNamespace(
        screen_context=SimpleNamespace(enabled=False), ui=SimpleNamespace(language="de"),
        appshot=SimpleNamespace(recording_bitrate_mbps=35),
    )
    monkeypatch.setattr(config, "load_config", lambda: settings)
    try:
        with pytest.raises(ValueError, match="Enable AppShots"):
            await service.start()
        assert not worker.commands
        settings.screen_context.enabled = True
        await service.start()
        command = json.loads(worker.commands[0])
        assert command["language"] == "de" and command["options"]["bitrate_mbps"] == 35
        await service.set_warm(False)
        worker.stdout.feed_data(b'{"phase":"cancelled"}\n{"phase":"ready"}\n')
        await asyncio.wait_for(service._reader, 1)
        assert worker.stdin.closed and service._runtime._process is None
    finally:
        await service.close()


@pytest.mark.parametrize("platform", ["win32", "linux", "darwin"])
async def test_start_checks_bypass_busy_default_executor(setup_service, monkeypatch, platform):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    service, processes = setup_service
    monkeypatch.setattr(recording, "sys", SimpleNamespace(platform=platform))
    loop = asyncio.get_running_loop()
    release = threading.Event()
    entered = asyncio.Event()

    def hold():
        loop.call_soon_threadsafe(entered.set)
        release.wait(10)

    with ThreadPoolExecutor(max_workers=1) as pool:
        original = loop.run_in_executor

        def submit(executor, fn, *args):
            return original(pool if executor is None else executor, fn, *args)

        monkeypatch.setattr(loop, "run_in_executor", submit)
        blocked = loop.run_in_executor(None, hold)
        try:
            await entered.wait()
            await service.set_warm(True)
            await asyncio.wait_for(service._warm_task, 2)
            result = await asyncio.wait_for(service.start(), 2)
            assert result["phase"] == "selecting" and service._process is processes[0]
            assert not blocked.done()
        finally:
            release.set()
            await blocked
            await service.close()


async def test_revoked_mac_grant_prevents_starting_a_warmed_worker(setup_service, monkeypatch):
    from dodaios.platform import screen_access
    from dodaios.platform.permissions import PermissionId

    service, processes = setup_service
    monkeypatch.setattr(recording, "sys", SimpleNamespace(platform="darwin"))
    await service.set_warm(True)
    await service._warm_task
    gate = screen_access.permission_gate()
    gate.script(PermissionId.SCREEN_RECORDING, "denied")
    try:
        with pytest.raises(ValueError):
            await service.start()
        assert not processes[0].commands
        assert len(gate.ensure_calls(PermissionId.SCREEN_RECORDING)) == 1
    finally:
        await service.close()
