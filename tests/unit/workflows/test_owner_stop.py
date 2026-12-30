"""Stop everything halts workflows too: no new cron run, no further step."""

from __future__ import annotations

import asyncio
import shutil
import sys
import time
from pathlib import Path

import psutil
import pytest

from dodaios.control import get_kill_switch
from dodaios.core.bus import EventBus
from dodaios.core.events import AnnouncementRequested, KillRequested, WorkflowStepStarted
from dodaios.safety.stop_everything import stop_everything
from dodaios.safety.stop_hold import stop_holds
from dodaios.workflows.runner import WorkflowRunner
from dodaios.workflows.scheduler import WorkflowScheduler
from dodaios.workflows.schema import (
    CronTrigger,
    ManualTrigger,
    ShellCmdStep,
    SpeakStep,
    WorkflowDef,
)
from dodaios.workflows.store import WorkflowStore


@pytest.fixture
async def store(tmp_path: Path):
    s = WorkflowStore(tmp_path / "wf.sqlite")
    await s.init()
    yield s
    await s.close()


def _spoken(bus: EventBus) -> list[str]:
    said: list[str] = []

    async def _on(event: AnnouncementRequested) -> None:
        said.append(event.text)

    bus.subscribe(AnnouncementRequested, _on)
    return said


async def test_no_cron_workflow_starts_while_the_owner_stop_holds(store: WorkflowStore) -> None:
    bus = EventBus()
    said = _spoken(bus)
    step = SpeakStep(text="new-run-step")
    wid = await store.upsert_workflow(
        WorkflowDef(name="c", trigger=CronTrigger(expression="* * * * *"), steps=(step,))
    )
    await store.set_next_run(wid, time.time_ns() - 10**9)
    await stop_everything(bus=bus)
    await WorkflowScheduler(store, WorkflowRunner(store=store, bus=bus), bus)._tick()
    await asyncio.sleep(0.2)
    assert stop_holds().get("everything") is not None
    assert "new-run-step" not in said


async def test_a_running_workflow_ends_before_its_next_step(store: WorkflowStore) -> None:
    bus = EventBus()
    said = _spoken(bus)

    async def _owner_stops(event: WorkflowStepStarted) -> None:
        if event.step_index == 1:
            await stop_everything(bus=bus)

    bus.subscribe(WorkflowStepStarted, _owner_stops)
    steps = (SpeakStep(text="first-step"), SpeakStep(text="second-step"))
    wid = await store.upsert_workflow(
        WorkflowDef(name="r", trigger=ManualTrigger(), steps=steps)
    )
    await WorkflowRunner(store=store, bus=bus).trigger(wid, trigger_reason="cron")
    await asyncio.sleep(0.4)
    assert stop_holds().get("everything") is not None
    assert "second-step" not in said


async def test_the_emergency_stop_ends_a_step_the_person_started(
    store: WorkflowStore, tmp_path: Path
) -> None:
    bus = EventBus()
    get_kill_switch().bind(bus)
    said = _spoken(bus)
    script = tmp_path / "long.py"
    script.write_text("import time; time.sleep(60)", encoding="utf-8")
    running = asyncio.Event()

    async def _started(event: WorkflowStepStarted) -> None:
        running.set()

    bus.subscribe(WorkflowStepStarted, _started)
    steps = (ShellCmdStep(command=f'"{sys.executable}" "{script}"'), SpeakStep(text="after"))
    wid = await store.upsert_workflow(WorkflowDef(name="r", trigger=ManualTrigger(), steps=steps))
    run_id = await WorkflowRunner(store=store, bus=bus).trigger(wid)
    await running.wait()
    await asyncio.sleep(0.2)
    await bus.publish(KillRequested(source="tray"))
    for _ in range(100):
        run = await store.get_run(run_id)
        if run["state"] != "running":
            break
        await asyncio.sleep(0.05)
    assert run["state"] == "cancelled"
    assert said == [], "neither the next step nor a failure report"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX sh")
@pytest.mark.parametrize(
    ("job", "left_open"),
    [
        ('"$PY" work.py; true', False),
        ('"$PY" work.py & wait', False),
        pytest.param(
            'timeout 60 "$PY" work.py; true',
            False,
            marks=pytest.mark.skipif(not shutil.which("timeout"), reason="macOS has no timeout"),
        ),
        # The script has ended, its job still holds the output, as after opening a browser:
        # the owner's stop ends it, the time limit of the step does not.
        ('("$PY" work.py &)', True),
    ],
)
async def test_what_a_stopped_or_late_step_started_ends_with_it(
    store: WorkflowStore,
    tmp_path: Path,
    job: str,
    left_open: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PY", sys.executable)
    (tmp_path / "job.sh").write_text(job, encoding="utf-8")
    (tmp_path / "work.py").write_text(
        "import os, time\nopen('pid', 'w').write(str(os.getpid()))\ntime.sleep(60)\n",
        encoding="utf-8",
    )
    bus, pid = EventBus(), tmp_path / "pid"
    get_kill_switch().bind(bus)
    runner = WorkflowRunner(store=store, bus=bus)

    async def _child() -> psutil.Process:
        for _ in range(500):
            if pid.exists() and pid.read_text(encoding="utf-8"):
                break
            await asyncio.sleep(0.02)
        child = psutil.Process(int(pid.read_text(encoding="utf-8")))
        pid.unlink()
        return child

    step = ShellCmdStep(command="sh job.sh", cwd=str(tmp_path))
    wid = await store.upsert_workflow(WorkflowDef(name="r", trigger=ManualTrigger(), steps=(step,)))
    await runner.trigger(wid, trigger_reason="cron")
    stopped = await asyncio.wait_for(_child(), timeout=10)
    await stop_everything(bus=bus)

    late_step = ShellCmdStep(command="sh job.sh", cwd=str(tmp_path), timeout_s=2)
    running = asyncio.create_task(runner._run_shell_cmd(late_step, {}, {}))
    late = await asyncio.wait_for(_child(), timeout=10)
    with pytest.raises(RuntimeError, match="timed out"):
        await running
    _gone, alive = await asyncio.to_thread(psutil.wait_procs, [stopped, late], timeout=2)
    for process in alive:
        process.kill()
    assert alive == ([late] if left_open else [])


async def test_a_workflow_the_person_starts_runs_under_the_stop(store: WorkflowStore) -> None:
    bus = EventBus()
    said = _spoken(bus)
    await stop_everything(bus=bus)
    steps = (SpeakStep(text="asked for"),)
    wid = await store.upsert_workflow(WorkflowDef(name="r", trigger=ManualTrigger(), steps=steps))
    await WorkflowRunner(store=store, bus=bus).trigger(wid, trigger_reason="manual")
    for _ in range(100):
        if said:
            break
        await asyncio.sleep(0.02)
    assert said == ["asked for"]
