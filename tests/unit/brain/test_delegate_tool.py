"""``delegate``: one typed front door over the specialised hand-off tools."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from dodaios.brain.delegate_tool import DelegateTool, parse_target
from dodaios.brain.spawn_gate import is_spawn_vehicle_call
from dodaios.core.protocols import ExecutionContext, ToolResult
from dodaios.orchestrator import jobs


@pytest.fixture(autouse=True)
def _ledger():
    ledger = jobs.JobLedger(":memory:")
    jobs.set_ledger(ledger)
    yield ledger
    jobs.set_ledger(None)


def _ctx(utterance: str = "hand this off") -> ExecutionContext:
    return ExecutionContext(
        trace_id=uuid4(), user_utterance=utterance, config={}, memory_read=None
    )


class Fake:
    """A stand-in for one specialised tool; records what it was called with."""

    def __init__(self, name: str, replies: list[ToolResult] | ToolResult) -> None:
        self.name = name
        self.calls: list[dict[str, Any]] = []
        self._replies = replies if isinstance(replies, list) else [replies]

    async def execute(self, args: dict[str, Any], ctx: Any) -> ToolResult:
        self.calls.append(args)
        index = min(len(self.calls) - 1, len(self._replies) - 1)
        return self._replies[index]


def _tool(*fakes: Fake, store: Any = None) -> DelegateTool:
    tools = {f.name: f for f in fakes}
    return DelegateTool(lambda: tools, store_resolver=(lambda: store) if store else None)


# ---- target parsing -----------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("agent:Scout", ("agent", "Scout")),
        ("Agent: Scout ", ("agent", "Scout")),
        ("agent", ("agent", "")),
        ("pane:T2", ("pane", "T2")),
        ("coding_agent", ("coding_agent", "")),
        ("coding-agent: Claude Code", ("coding_agent", "Claude Code")),
        ("team_thread", ("team_thread", "")),
        ("team-thread", ("team_thread", "")),
        ("mission", ("mission", "")),
        ("routine", ("routine", "")),
        ("skill:daily-standup", ("skill", "daily-standup")),
    ],
)
def test_parse_target_accepts_every_typed_target(raw, expected) -> None:
    assert parse_target(raw) == expected


@pytest.mark.parametrize(
    "raw", ["", None, "pane", "pane:", "skill:", "skill:../x", "mission:now", "robot:R2", "T2"]
)
def test_parse_target_rejects_what_is_not_a_target(raw) -> None:
    assert isinstance(parse_target(raw), str)


async def test_invalid_arguments_are_rejected_before_anything_runs() -> None:
    agent = Fake("delegate_to_agent", ToolResult(True, {"job_id": "job_a"}))
    tool = _tool(agent)
    for args in (
        {"target": "robot:R2", "task": "x"},
        {"target": "agent:Scout", "task": "  "},
        {"target": "agent:Scout", "task": "x", "wait": "forever"},
        {"target": "agent:Scout", "task": "x", "wait_timeout_s": "soon"},
        {"target": "agent:Scout", "task": "x", "options": "nope"},
    ):
        result = await tool.execute(args, _ctx())
        assert not result.success and result.error
    assert agent.calls == []


# ---- routing to each implementation ------------------------------------------------


async def test_agent_target_routes_to_delegate_to_agent_with_the_reply_policy() -> None:
    agent = Fake(
        "delegate_to_agent",
        ToolResult(True, {"job_id": "job_agent1", "state": "running", "agent_name": "Scout"}),
    )
    result = await _tool(agent).execute(
        {
            "target": "agent:Scout",
            "task": "compare note apps",
            "reply": "always",
            "context": "for the Q3 review",
            "completion_criteria": "a table",
            "options": {"refs": ["notes.md"]},
        },
        _ctx(),
    )
    assert result.success
    assert result.output["job_id"] == "job_agent1"
    assert result.output["target"] == "agent:Scout"
    assert result.output["state"] == "running"
    assert agent.calls == [
        {
            "agent": "Scout",
            "task": "compare note apps",
            "context": "for the Q3 review",
            "completion_criteria": "a table",
            "reply_policy": "always",
            "refs": ["notes.md"],
        }
    ]


async def test_agent_name_clarification_is_passed_through_without_a_job() -> None:
    question = {"status": "needs_clarification", "question": "Scout or Scott?"}
    agent = Fake("delegate_to_agent", ToolResult(False, question, "target_ambiguous"))
    result = await _tool(agent).execute({"target": "agent:Skaut", "task": "x"}, _ctx())
    assert not result.success
    assert result.output["state"] == "needs_clarification"
    assert result.output["job_id"] is None
    assert result.output["detail"]["question"] == "Scout or Scott?"


async def test_bare_agent_target_lets_the_lead_pick() -> None:
    agent = Fake("delegate_to_agent", ToolResult(True, {"job_id": "job_pick"}))
    result = await _tool(agent).execute({"target": "agent", "task": "research espresso"}, _ctx())
    assert result.output["job_id"] == "job_pick"
    assert agent.calls[0]["agent"] == ""


async def test_coding_agent_target_creates_a_new_agent_with_the_model_asked_for(tmp_path) -> None:
    folder = str(tmp_path / "web Chip")
    workspace = Fake(
        "workspace-orchestrate",
        ToolResult(
            True,
            {
                "status": "created",
                "mode": "chat",
                "agents": [{"terminal_id": "thread:abc", "name": "Codex"}],
                "deliveries": [{"status": "accepted", "job_id": "job_thread1"}],
            },
        ),
    )
    result = await _tool(workspace).execute(
        {
            "target": "coding_agent:Codex",
            "task": "design a chip",
            "completion_criteria": "the testbench passes",
            "options": {
                "model": "GPT 6.2 Astra", "effort": "medium", "speed": "Fast", "folder": folder,
            },
        },
        _ctx(),
    )
    assert result.success and result.output["job_id"] == "job_thread1"
    assert result.output["state"] == "queued"
    assert result.output["target"] == "coding_agent:Codex"
    [call] = workspace.calls
    assert call["action"] == "create" and call["cli"] == "Codex"
    assert call["model"] == "GPT 6.2 Astra" and call["effort"] == "medium"
    assert call["speed"] == "Fast"
    assert call["folder"] == folder
    assert "design a chip" in call["prompt"] and "the testbench passes" in call["prompt"]
    # Chat is the default: the grid is asked for, never assumed.
    assert "mode" not in call


async def test_coding_agent_target_preserves_explicit_empty_image_refs() -> None:
    """Explicit options.image_refs=[] reaches workspace-orchestrate without being dropped."""
    workspace = Fake(
        "workspace-orchestrate",
        ToolResult(
            True,
            {
                "status": "created",
                "mode": "chat",
                "agents": [{"terminal_id": "thread:img0", "name": "Codex"}],
                "deliveries": [{"status": "accepted", "job_id": "job_img0"}],
            },
        ),
    )
    result = await _tool(workspace).execute(
        {
            "target": "coding_agent:Codex",
            "task": "Fix unrelated backend bug",
            "options": {"image_refs": []},
        },
        _ctx(),
    )
    assert result.success and result.output["job_id"] == "job_img0"
    assert "image_refs" in workspace.calls[0]
    assert workspace.calls[0]["image_refs"] == []


async def test_pane_target_resolves_then_sends_under_the_request_id() -> None:
    pane = Fake(
        "workspace-orchestrate",
        [
            ToolResult(
                True,
                {
                    "status": "resolved",
                    "request_id": "11111111-1111-1111-1111-111111111111",
                    "target": {"project_id": "p", "workspace_id": "w", "terminal_id": "T2"},
                },
            ),
            ToolResult(True, {"status": "accepted", "results": [{"job_id": "job_pane1"}]}),
        ],
    )
    result = await _tool(pane).execute(
        {"target": "pane:T2", "task": "rebase", "completion_criteria": "tests green"}, _ctx()
    )
    assert result.output["job_id"] == "job_pane1"
    assert result.output["target"] == "pane:T2"
    resolve, send = pane.calls
    assert resolve["action"] == "resolve" and resolve["terminal_id"] == "T2"
    assert send["action"] == "send"
    assert send["terminal_id"] == "T2" and send["workspace_id"] == "w"
    assert send["request_id"] == "11111111-1111-1111-1111-111111111111"
    assert "rebase" in send["prompt"] and "tests green" in send["prompt"]


async def test_unknown_pane_returns_the_clarification_and_sends_nothing() -> None:
    pane = Fake(
        "workspace-orchestrate",
        ToolResult(True, {"status": "needs_clarification", "reason": "No such agent."}),
    )
    result = await _tool(pane).execute({"target": "pane:T9", "task": "x"}, _ctx())
    assert not result.success
    assert result.output["state"] == "needs_clarification"
    assert result.output["job_id"] is None
    assert [c["action"] for c in pane.calls] == ["resolve"]


async def test_team_thread_target_starts_a_thread_and_asks_first() -> None:
    team = Fake("team_thread", ToolResult(True, {"team_id": "t1", "job_id": "job_team1"}))
    tool = _tool(team)
    args = {
        "target": "team_thread",
        "task": "plan the billing module",
        "options": {"cwd": "C:/repo", "mode": "peers", "ignored": 1},
    }
    result = await tool.execute(args, _ctx())
    assert result.output["job_id"] == "job_team1"
    assert team.calls == [
        {"action": "start", "task": "plan the billing module", "cwd": "C:/repo", "mode": "peers"}
    ]
    assert tool.risk_tier_for_args(args) == "ask"
    assert tool.risk_tier_for_args({"target": "agent:Scout"}) == "monitor"


@pytest.mark.parametrize(("args", "asks"), [
    ({"target": "agent:Scout"}, False),
    ({"target": "skill:brief"}, False),
    ({"target": "pane:p1"}, True),
    ({"target": "coding_agent"}, True),
    ({"target": "mission"}, True),
    ({"target": "routine"}, True),
    ({"target": "agent:Scout", "tasks": []}, True),
    ({"target": "no such kind"}, True),
])
def test_without_the_owner_a_hand_off_is_judged_like_the_tool_behind_it(args, asks) -> None:
    from dodaios.safety.reversibility import reversibility_of

    assert (reversibility_of(DelegateTool(dict), args, tier="monitor") != "reversible") is asks


async def test_mission_target_routes_to_spawn_worker_and_reads_the_job_from_artifacts() -> None:
    worker = Fake(
        "spawn_worker",
        ToolResult(
            True,
            "On it.",
            artifacts=({"background_task": True, "job_id": "job_mission1"},),  # type: ignore[arg-type]
        ),
    )
    result = await _tool(worker).execute(
        {"target": "mission", "task": "build a photo renamer", "context": "python"}, _ctx()
    )
    assert result.output["job_id"] == "job_mission1"
    assert worker.calls[0]["utterance"] == "build a photo renamer"
    assert worker.calls[0]["context_hints"] == ["python"]


async def test_mission_job_id_is_read_from_the_text_result_too() -> None:
    worker = Fake("spawn_worker", ToolResult(True, "On it.\n(job_id: job_abc123; check it)"))
    result = await _tool(worker).execute({"target": "mission", "task": "x"}, _ctx())
    assert result.output["job_id"] == "job_abc123"


async def test_routine_target_needs_an_agent_and_a_schedule() -> None:
    routine = Fake("society-create-routine", ToolResult(True, {"next_run": "tomorrow"}))
    tool = _tool(routine)
    result = await tool.execute({"target": "routine", "task": "weekly report"}, _ctx())
    assert result.output["state"] == "needs_clarification"
    assert result.output["job_id"] is None
    assert routine.calls == []
    schedule = {"kind": "calendar", "local_time": "08:00"}
    result = await tool.execute(
        {
            "target": "routine",
            "task": "weekly report",
            "options": {"agent": "Scout", "schedule": schedule, "title": "Weekly"},
        },
        _ctx(),
    )
    assert result.success and result.output["job_id"]
    assert result.output["state"] == "done"
    assert routine.calls[0]["agent_id"] == "Scout"
    assert routine.calls[0]["schedule"] == schedule


async def test_a_routine_that_cannot_run_yet_comes_back_blocked_not_done() -> None:
    readiness = {
        "status": "blocked",
        "blockers": [{"kind": "plugin", "id": "x", "missing": "X is not connected"}],
        "instruction": "NOT READY: connect X first.",
    }
    routine = Fake(
        "society-create-routine",
        ToolResult(True, {"response": {"id": "t1", "readiness": readiness}}),
    )
    result = await _tool(routine).execute(
        {
            "target": "routine",
            "task": "post every day",
            "options": {
                "agent": "Herald",
                "schedule": {"kind": "calendar", "local_time": "16:30"},
                "services": ["x"],
            },
        },
        _ctx(),
    )
    assert routine.calls[0]["services"] == ["x"]
    assert result.success and result.output["state"] == "blocked"
    assert result.output["readiness"] == readiness
    assert result.output["next_step"] == "NOT READY: connect X first."


async def test_skill_target_loads_the_skill_by_slug() -> None:
    skill = Fake("run-skill", ToolResult(True, "instructions"))
    result = await _tool(skill).execute({"target": "skill:daily-standup", "task": "go"}, _ctx())
    assert skill.calls[0]["skill_name"] == "daily-standup"
    assert result.success and result.output["job_id"]


# ---- the job id is always there ------------------------------------------------------


@pytest.mark.parametrize(
    ("target", "fake_name"),
    [
        ("agent:Scout", "delegate_to_agent"),
        ("mission", "spawn_worker"),
        ("team_thread", "team_thread"),
        ("skill:x", "run-skill"),
    ],
)
async def test_a_hand_off_without_its_own_job_gets_a_ledger_row(
    target, fake_name, _ledger
) -> None:
    fake = Fake(fake_name, ToolResult(True, {"acknowledged": True}))
    result = await _tool(fake).execute({"target": target, "task": "do it"}, _ctx())
    assert result.success
    job_id = result.output["job_id"]
    assert job_id and _ledger.get(job_id) is not None
    assert result.output["target"] == target


async def test_a_pane_send_without_a_job_is_recorded_as_blocked_not_done(_ledger) -> None:
    resolved = {"status": "resolved", "request_id": "r", "target": {"terminal_id": "T1"}}
    pane = Fake(
        "workspace-orchestrate",
        [ToolResult(True, resolved), ToolResult(True, {"status": "accepted"})],
    )
    result = await _tool(pane).execute({"target": "pane:T1", "task": "x"}, _ctx())
    job = _ledger.get(result.output["job_id"])
    assert job is not None and job.state == "blocked"


async def test_a_missing_implementation_is_a_failed_result_with_the_shape() -> None:
    result = await _tool().execute({"target": "mission", "task": "x"}, _ctx())
    assert not result.success
    assert set(result.output) >= {"job_id", "target", "state"}
    assert result.output["state"] == "failed" and result.output["job_id"] is None


async def test_an_implementation_that_raises_is_a_failed_result() -> None:
    class Boom(Fake):
        async def execute(self, args: dict[str, Any], ctx: Any) -> ToolResult:
            raise RuntimeError("no runner")

    result = await _tool(Boom("spawn_worker", ToolResult(True, ""))).execute(
        {"target": "mission", "task": "x"}, _ctx()
    )
    assert not result.success and result.output["state"] == "failed"
    assert "no runner" in result.output["error"]


# ---- idempotency is preserved -----------------------------------------------------------


class MemoryStore:
    def __init__(self) -> None:
        self.meta: dict[str, str] = {}
        self.conn = SimpleNamespace(commit=self._commit)

    async def _commit(self) -> None:
        return None

    async def get_meta(self, key: str) -> str:
        return self.meta.get(key, "")

    async def set_meta(self, key: str, value: str) -> None:
        self.meta[key] = value


async def test_the_same_hand_off_twice_in_one_turn_sends_once() -> None:
    worker = Fake("spawn_worker", ToolResult(True, {"job_id": "job_once"}))
    tool = _tool(worker, store=MemoryStore())
    ctx = _ctx()
    args = {"target": "mission", "task": "build it"}
    first = await tool.execute(args, ctx)
    second = await tool.execute(dict(args), ctx)
    assert len(worker.calls) == 1
    assert first.output["job_id"] == second.output["job_id"] == "job_once"
    assert second.output["idempotent_replay"] is True


async def test_a_failed_first_attempt_can_be_retried() -> None:
    worker = Fake(
        "spawn_worker",
        [ToolResult(False, None, "no runner"), ToolResult(True, {"job_id": "job_retry"})],
    )
    tool = _tool(worker, store=MemoryStore())
    ctx = _ctx()
    args = {"target": "mission", "task": "build it"}
    assert not (await tool.execute(args, ctx)).success
    assert (await tool.execute(args, ctx)).output["job_id"] == "job_retry"


# ---- wait: until_done uses await_jobs --------------------------------------------------------


async def test_wait_until_done_reports_the_job_record(_ledger) -> None:
    job_id = jobs.start("mission", target="mission", title="t", state="running")
    jobs.finish(job_id, "done", summary="built it")
    worker = Fake("spawn_worker", ToolResult(True, {"job_id": job_id}))
    result = await _tool(worker).execute(
        {"target": "mission", "task": "x", "wait": "until_done", "wait_timeout_s": 5}, _ctx()
    )
    assert result.output["state"] == "done"
    assert result.output["summary"] == "built it"
    assert result.output["wait"]["timed_out"] is False


async def test_a_wait_that_runs_out_says_still_running(_ledger) -> None:
    job_id = jobs.start("mission", target="mission", title="t", state="running")
    worker = Fake("spawn_worker", ToolResult(True, {"job_id": job_id}))
    result = await _tool(worker).execute(
        {"target": "mission", "task": "x", "wait": "until_done", "wait_timeout_s": 1}, _ctx()
    )
    assert result.output["state"] == "running"
    assert result.output["wait"]["timed_out"] is True


async def test_wait_for_a_coding_launch_returns_its_startup_error(_ledger) -> None:
    job_id = jobs.start("ide_submission", target="thread:abc", title="t", state="queued")
    reason = "The account rejected the selected model."
    jobs.finish(job_id, "failed", error=reason)
    workspace = Fake("workspace-orchestrate", ToolResult(True, {
        "status": "created", "deliveries": [{"status": "accepted", "job_id": job_id}],
    }))
    result = await _tool(workspace).execute(
        {"target": "coding_agent", "task": "x", "wait": "until_done"}, _ctx()
    )
    assert not result.success and result.error == reason
    assert result.output["state"] == "failed"
    assert "next_step" not in result.output


# ---- the spawn gate follows the target -------------------------------------------------------


def test_only_the_mission_target_is_a_spawn_vehicle() -> None:
    assert is_spawn_vehicle_call("spawn_worker", {})
    assert is_spawn_vehicle_call("delegate", {"target": "mission"})
    assert not is_spawn_vehicle_call("delegate", {"target": "agent:Scout"})
    assert not is_spawn_vehicle_call("delegate", {"target": "pane:T2"})
    assert not is_spawn_vehicle_call("delegate", {})
    assert is_spawn_vehicle_call("multi_spawn", {})


# ---- image_refs forwarding -------------------------------------------------------------------


async def test_coding_agent_forwards_selected_and_empty_image_refs() -> None:
    workspace = Fake(
        "workspace-orchestrate",
        ToolResult(
            True,
            {
                "status": "created",
                "mode": "chat",
                "agents": [{"terminal_id": "thread:abc", "name": "Codex"}],
                "deliveries": [{"status": "accepted", "job_id": "job_img1"}],
            },
        ),
    )
    tool = _tool(workspace)
    assert "image_refs" in tool.schema["properties"]

    # Top-level image_refs forwards selected IDs.
    first = await tool.execute(
        {
            "target": "coding_agent:Codex",
            "task": "fix the pictured layout",
            "image_refs": ["img_aaa"],
        },
        _ctx(),
    )
    assert first.success
    assert workspace.calls[0]["image_refs"] == ["img_aaa"]

    # Explicit empty list in options MUST NOT be dropped (otherwise workspace-orchestrate rejects).
    second = await tool.execute(
        {
            "target": "coding_agent:Codex",
            "task": "refactor helper without screenshots",
            "options": {"image_refs": []},
        },
        _ctx(),
    )
    assert second.success
    assert "image_refs" in workspace.calls[1] and workspace.calls[1]["image_refs"] == []

    # Explicit top-level empty list is also preserved.
    third = await tool.execute(
        {
            "target": "coding_agent:Codex",
            "task": "rename test helper",
            "image_refs": [],
        },
        _ctx(),
    )
    assert third.success
    assert "image_refs" in workspace.calls[2] and workspace.calls[2]["image_refs"] == []

    # Malformed image_refs is rejected before routing.
    bad = await tool.execute(
        {"target": "coding_agent:Codex", "task": "x", "image_refs": "img_aaa"},
        _ctx(),
    )
    assert not bad.success and "image_refs" in (bad.error or "")
    assert len(workspace.calls) == 3


async def test_pane_target_forwards_top_level_and_empty_image_refs() -> None:
    resolved = ToolResult(
        True,
        {
            "status": "resolved",
            "request_id": "11111111-1111-1111-1111-111111111111",
            "target": {"project_id": "p", "workspace_id": "w", "terminal_id": "thread:t1"},
        },
    )
    accepted = ToolResult(True, {"status": "accepted", "job_id": "job_p1"})
    pane = Fake("workspace-orchestrate", [resolved, accepted, resolved, accepted])
    tool = _tool(pane)

    first = await tool.execute(
        {"target": "pane:thread:t1", "task": "check screenshot", "image_refs": ["img_1"]},
        _ctx(),
    )
    assert first.success
    assert pane.calls[1]["image_refs"] == ["img_1"]

    second = await tool.execute(
        {
            "target": "pane:thread:t1",
            "task": "run unit tests",
            "options": {"image_refs": []},
        },
        _ctx(),
    )
    assert second.success
    assert "image_refs" in pane.calls[3] and pane.calls[3]["image_refs"] == []


async def test_image_selection_required_surfaces_available_ids_and_retry_hint() -> None:
    workspace = Fake(
        "workspace-orchestrate",
        ToolResult(
            False,
            {
                "status": "image_selection_required",
                "available_images": [{"id": "img_123", "source": "upload #1 (bug.png)"}],
                "reason": "Select the image_refs used by this work order; use [] only if this "
                          "task does not use any images. No task has been sent.",
            },
        ),
    )
    result = await _tool(workspace).execute(
        {"target": "coding_agent", "task": "fix header"},
        _ctx(),
    )
    assert not result.success
    assert result.output["state"] == "image_selection_required"
    assert "img_123" in (result.error or "")
    assert "image_refs=[]" in result.output["next_step"]


@pytest.mark.parametrize(("tier", "runs"), [("monitor", 1), ("ask", 0), ("block", 0)])
async def test_the_target_keeps_its_own_gate(tier: str, runs: int) -> None:
    from dodaios.core.bus import EventBus
    from dodaios.core.config import SafetyConfig
    from dodaios.safety import ApprovalWorkflow, RiskTierEvaluator, ToolExecutor
    from dodaios.trust.audit import audit_log

    bus = EventBus()
    executor = ToolExecutor(
        bus, RiskTierEvaluator(SafetyConfig(approval_mode="ask")), ApprovalWorkflow(bus)
    )
    routine = Fake("society-create-routine", ToolResult(True, {"ok": True}))
    routine.risk_tier = tier  # what the person chose for this action
    args = {
        "target": "routine", "task": "send the report daily",
        "options": {"agent": "a1", "schedule": {"kind": "daily", "time": "08:00"}},
    }
    await executor.execute(_tool(routine), args, config_snapshot={"approval_surface": "unattended"})
    assert len(routine.calls) == runs
    assert "society-create-routine" in {r["tool"] for r in audit_log().query()["entries"]}


@pytest.mark.parametrize(
    ("target", "options", "asks"),
    [
        ("team_thread", {}, ["delegate"]),
        ("team_thread", {"cwd": "~"}, ["delegate"]),
        ("coding_agent", {"folder": "~"}, ["delegate"]),
        ("coding_agent", {"folder": "~/projects/a"}, []),
    ],
)
async def test_what_the_person_approved_on_the_hand_off_is_not_asked_twice(
    own_settings: Any, target: str, options: dict[str, Any], asks: list[str]
) -> None:
    """Also where the folder holds the settings coding agents take their access mode from."""
    from dodaios.core.bus import EventBus
    from dodaios.core.config import SafetyConfig
    from dodaios.core.events import ActionApprovalRequired, ActionApproved
    from dodaios.safety import ApprovalWorkflow, RiskTierEvaluator, ToolExecutor

    bus, asked = EventBus(), []

    async def click(event: ActionApprovalRequired) -> None:
        asked.append(event.tool_name)
        await bus.publish(
            ActionApproved(trace_id=event.trace_id, tool_name=event.tool_name, approved_by="user")
        )

    bus.subscribe(ActionApprovalRequired, click)
    executor = ToolExecutor(
        bus, RiskTierEvaluator(SafetyConfig(approval_mode="ask")), ApprovalWorkflow(bus)
    )
    own_settings(".claude/settings.json", "{}")
    team = Fake("team_thread", ToolResult(True, {"job_id": "job_1"}))
    team.risk_tier = "ask"
    coding = Fake("workspace-orchestrate", ToolResult(True, {"status": "created"}))
    await executor.execute(
        _tool(team, coding), {"target": target, "task": "build it", "options": options},
        config_snapshot={"approval_surface": "interactive"},
    )
    assert asked == asks and len(team.calls + coding.calls) == 1
