"""The real local verifier can request one repair on an unpushed checkout."""

from __future__ import annotations

import asyncio

from dodaios.orchestrator import jobs
from tests.contract import test_senior_dev_lead_flow as flow
from tests.fakes import cache_project

lead = flow.lead
workspace = flow.workspace


async def test_failing_local_test_stays_open_until_the_fix_and_recheck(lead):
    await lead.remember()
    retry = asyncio.Event()

    async def break_cache(_handle):
        await asyncio.to_thread(
            (lead.folder / cache_project.TEST).write_text,
            cache_project.BASE + cache_project.MISS, encoding="utf-8",
        )

    _, fix = cache_project.repair_steps(lead.folder, retry)
    sid, job = await lead.dispatch([[break_cache, "Original report."], fix])
    intervention = await lead.notice("follow_up_sent")
    assert intervention["template"] == "T1" and "pytest" in intervention["checks"][0]
    assert intervention["run_id"] == job and lead.rig.service.is_running(sid)
    assert "gh run" not in lead.rig.service.prompts[1][1]
    result = await jobs.probe_for(job)()
    assert result["status"] == "running"
    retry.set()
    card = await lead.notice("senior_handoff")
    await lead.rig.settle()
    assert card["verdict"] == "local_verified"
    assert card["outcome"] == "A missing cache key now returns None."
    first, second = [
        s for s in lead.store.steps(job) if s["step"] == "local_checks"
    ]
    assert [s["detail"]["checks"][0]["exit_code"] for s in (first, second)] == [1, 0]
    assert first["detail"]["tree_id"] != second["detail"]["tree_id"]
    result = await jobs.probe_for(job)()
    assert result["detail"] == "local_verified"
    assert result["report"] == card["outcome"]
    assert len(lead.rig.service.prompts) == 2
