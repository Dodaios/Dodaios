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


async def test_green_local_checks_do_not_override_a_grounded_objection(lead, monkeypatch):
    from dodaios.orchestrator.verification import review

    await lead.remember()
    retry = asyncio.Event()
    calls = []

    async def wrong(_handle):
        await asyncio.to_thread(
            (lead.folder / "cache.py").write_text,
            "def read(cache):\n    return cache.get('key', 0)\n", encoding="utf-8",
        )

    async def reviewer(seat, prompt):
        calls.append(prompt)
        if "return cache.get('key', 0)" in prompt:
            return (
                '{"verdict":"object","findings":['
                '{"file":"cache.py","line":2,"problem":"Returns zero on a miss"},'
                '{"file":"cache.py","line":200,"problem":"Unsupported guess"}]}'
            )
        return await cache_project.review(seat, prompt)

    monkeypatch.setattr(review, "_ask", reviewer)
    _, fix = cache_project.repair_steps(lead.folder, retry)
    _, job = await lead.dispatch([[wrong, "Changed the default."], fix])
    objection = await lead.notice("follow_up_sent")
    assert objection["template"] == "T3" and len(objection["findings"]) == 1
    assert "cache.py:2: Returns zero on a miss" in lead.rig.service.prompts[1][1]
    assert "Unsupported guess" not in lead.rig.service.prompts[1][1]
    retry.set()
    card = await lead.notice("senior_handoff")
    await lead.rig.settle()
    assert len(calls) == 2 and "Never use Redis" in calls[0] and "pytest" in calls[0]
    assert card["verdict"] == "local_verified" and card["run_id"] == job
    assert card["interventions"][0]["findings"] == objection["findings"]
    assert not card["findings"] and card["review_status"] == "approve"


async def test_invented_line_gives_an_unverified_card_with_no_retry(lead, monkeypatch):
    from dodaios.orchestrator.verification import review

    await lead.remember()

    async def ungrounded(_seat, _prompt):
        return '{"verdict":"object","findings":[{"file":"cache.py","line":99,"problem":"Guess"}]}'

    monkeypatch.setattr(review, "_ask", ungrounded)
    ready = asyncio.Event()
    ready.set()
    _, fix = cache_project.repair_steps(lead.folder, ready)
    await lead.dispatch([fix])
    card = await lead.notice("senior_handoff")
    await lead.rig.settle()
    assert card["verdict"] == "unverified" and card["reason_code"] == "review_ungrounded"
    assert card["reviewed_lines"] == []
    assert card["local_checks"][0]["status"] == "passed"
    assert len(lead.rig.service.prompts) == 1
    assert not card["findings"] and not card["interventions"]
