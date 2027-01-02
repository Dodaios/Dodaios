"""One approval and one final handoff even when a plan's writer has to go back."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from dodaios.agent_chat.events import make_event
from dodaios.core.coding_plan import planned_session
from dodaios.orchestrator import async_tools, jobs
from dodaios.orchestrator.verification import recorder
from dodaios.orchestrator.verification.store import VerificationStore
from dodaios.plugins.tool.verify_delegate import VerifyDelegateTool
from dodaios.rsi import harness_probe
from tests.contract import test_coding_plan as plans
from tests.fakes.canary_repository import git

rig = plans.rig
catalogs = plans.catalogs
project = plans.project
_TEST = "test_total.py"


def _commit(root: Path, skipped: bool) -> None:
    content = "def test_total():\n    assert 2 + 3 == 5\n"
    if skipped:
        content = "import pytest\n@pytest.mark.skip\n" + content
    (root / _TEST).write_text(content, encoding="utf-8")
    git(root, "add", _TEST)
    git(root, "commit", "-qm", "Check the total")


@pytest.fixture
async def checking(rig, tmp_path, monkeypatch):
    chat = rig.service
    chat.store.create_session(
        session_id="lead", surface="jarvis", provider="fake", model="demo", effort="", cwd="",
    )
    chat.store.set_lead_session_id("lead")
    store = VerificationStore(tmp_path / "verification.db")

    def probe(runner):
        return harness_probe.Harness(runner, "1.0", "1")

    monkeypatch.setattr(harness_probe, "for_runner", probe)
    worker = recorder.RunRecorder(store, chat, probe=probe)
    chat.add_event_listener(worker.on_event)
    previous = recorder.recorder()
    recorder.set_recorder(worker)
    worker.start()
    try:
        yield store
    finally:
        await asyncio.to_thread(worker.stop)
        recorder.set_recorder(previous)
        store.close()


async def test_writer_gets_a_bounded_repair_before_the_combined_review(
    checking, rig, project, monkeypatch,
):
    (project / _TEST).write_text("def test_total():\n    assert 1 + 1 == 2\n", encoding="utf-8")
    git(project, "add", _TEST)
    git(project, "commit", "-qm", "Start with a working check")
    create = rig.service.create_session
    retried = []

    def scripted(**kwargs):
        session = create(**kwargs)
        folder = Path(session.cwd)

        async def edit(_handle):
            await asyncio.to_thread(_commit, folder, True)

        async def fix(_handle):
            retried.append(planned_session.get())
            await asyncio.to_thread(_commit, folder, False)

        if session.title == plans._REVIEW["task"]:
            assert "@pytest.mark.skip" not in (folder / _TEST).read_text(encoding="utf-8")
            steps = [[
                make_event("tool_call", {
                    "name": "shell", "call_id": "t", "input": {"command": "pytest -q"},
                }),
                make_event("tool_result", {"call_id": "t", "output": "1 passed in 0.1s"}),
                plans._OK,
            ]]
        else:
            steps = [[edit, plans._DONE], [fix, plans._DONE + "\nRESULT: fixed"]]
        rig.service.steps[session.session_id] = steps
        return session

    monkeypatch.setattr(rig.service, "create_session", scripted)
    writer = dict(plans._UI, task="Add a total check", owns=[_TEST])
    job, work, ctx = await plans._start(rig, project, [writer, plans._REVIEW])
    result = await plans._finish(work)
    full = async_tools.read_result(job)
    assert result["status"] == "done", full
    member = checking.get(f"{job}.{writer['id']}")
    assert retried == [member["session_id"]]
    assert member["follow_ups"] == 1
    assert member["root_span_id"] == jobs.get_ledger().get(job).root_span_id
    notices = [
        e["payload"] for e in rig.service.store.list_events_of("lead", ("notice",))
        if e["payload"]["kind"] in {"follow_up_sent", "senior_handoff"}
    ]
    retry, card = notices
    assert retry["kind"] == "follow_up_sent" and retry["rules"] == ["C2"]
    assert retry["run_id"] == card["run_id"] == job
    assert card["verdict"] == "self_checked" and card["paths"] == [_TEST]
    assert card["interventions"][0]["rules"] == ["C2"]
    verified = await VerifyDelegateTool().execute({"job_id": job}, ctx)
    assert verified.output["verdict"] == "unverified"
    assert verified.output["handoff"]["run_id"] == job
    assert "1 + 1 == 2" in (project / _TEST).read_text(encoding="utf-8")
