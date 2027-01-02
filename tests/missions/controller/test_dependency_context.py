"""Tests for persistent task dependency graph, prerequisite handoff, and runner capabilities."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agent_chat.runner_cli.plans import CLI_RUNNERS
from dodaios.missions.controller.dependency_context import (
    DEPENDENCY_GRAPH_FILENAME,
    DependencyCycleError,
    TaskDependencyGraph,
)
from dodaios.missions.controller.worker_prompt import compose_worker_prompt
from dodaios.missions.state_machine import MissionState
from dodaios.orchestrator.agent_capabilities import (
    ACP_RUNNERS,
    all_known_runners,
    capabilities_for_runner,
    missing_capabilities,
    pick_worker_runner,
    runner_satisfies,
    select_capable_runners,
)
from dodaios.ui.web.missions_routes import router as missions_router


def test_dag_persists_atomically_and_reloads(tmp_path: Path) -> None:
    graph = TaskDependencyGraph("mission-001")
    graph.register_task(
        "t1",
        title="Analyze schema",
        required_capabilities=["code_edit", "long_context"],
        assigned_runner="codex-cli",
    )
    graph.register_task(
        "t2",
        title="Implement migration",
        depends_on=["t1"],
        required_capabilities=["code_edit", "shell"],
    )
    graph.update_status(
        "t1",
        "completed",
        summary="Identified 3 tables requiring indexes.",
        artifacts=["docs/schema-analysis.md"],
        evidence={"tables": 3, "verified": True},
    )

    saved_path = graph.save(tmp_path)
    assert saved_path == tmp_path / DEPENDENCY_GRAPH_FILENAME
    raw = json.loads(saved_path.read_text(encoding="utf-8"))
    assert raw["mission_id"] == "mission-001"
    assert [t["task_id"] for t in raw["tasks"]] == ["t1", "t2"]

    reloaded = TaskDependencyGraph.load(tmp_path)
    assert reloaded is not None
    assert reloaded.mission_id == "mission-001"
    t1 = reloaded.get("t1")
    assert t1 is not None
    assert t1.status == "completed"
    assert t1.artifacts == ("docs/schema-analysis.md",)
    assert t1.evidence == {"tables": 3, "verified": True}
    assert [n.task_id for n in reloaded.ready_tasks()] == ["t2"]
    assert reloaded.blocked_tasks() == []


def test_dag_detects_direct_and_indirect_cycles_and_rolls_back() -> None:
    graph = TaskDependencyGraph("mission-cycle")
    graph.register_task("a")
    graph.register_task("b", depends_on=["a"])
    graph.register_task("c", depends_on=["b"])

    # Self-cycle rejected
    with pytest.raises(DependencyCycleError) as self_err:
        graph.register_task("self", depends_on=["self"])
    assert "self" in str(self_err.value)
    assert graph.get("self") is None

    # Indirect cycle a -> c -> b -> a rejected without mutating 'a'
    with pytest.raises(DependencyCycleError) as err:
        graph.register_task("a", depends_on=["c"])
    assert "a" in err.value.cycle
    assert "c" in err.value.cycle
    node_a = graph.get("a")
    assert node_a is not None
    assert node_a.depends_on == ()


def test_ready_blocked_and_prerequisite_handoff_truncation() -> None:
    graph = TaskDependencyGraph("mission-handoff")
    graph.register_task("fetch", title="Fetch baseline")
    graph.register_task("build", title="Build module", depends_on=["fetch"])
    graph.register_task("verify", title="Verify end-to-end", depends_on=["fetch", "build"])

    assert [n.task_id for n in graph.ready_tasks()] == ["fetch"]
    assert [n.task_id for n in graph.blocked_tasks()] == ["build", "verify"]
    assert graph.blocked_by("verify") == ["fetch", "build"]
    assert graph.build_prerequisite_context("build") == ""

    graph.update_status(
        "fetch",
        "completed",
        summary="Collected baseline metrics and fixture files.",
        artifacts=["artifacts/baseline.json", "artifacts/notes.md"],
        evidence={"rows": 120},
    )
    assert [n.task_id for n in graph.ready_tasks()] == ["build"]
    assert graph.blocked_by("verify") == ["build"]

    handoff = graph.build_prerequisite_context("build")
    assert "## Prerequisite Evidence Handoff" in handoff
    assert "Fetch baseline" in handoff
    assert "artifacts/baseline.json" in handoff
    assert "rows=120" in handoff

    # Bounded truncation honors max_chars strictly
    bounded = graph.build_prerequisite_context("build", max_chars=120)
    assert len(bounded) <= 120
    assert "truncated" in bounded

    # Injects cleanly into worker prompt
    prompt = compose_worker_prompt(
        prior_block="Fix lint warning.",
        step_prompt="Implement the feature.",
        preferences_block="",
        prerequisite_block=handoff,
    )
    assert handoff in prompt
    assert prompt.index("## Prerequisite Evidence Handoff") < prompt.index("Implement the feature.")


def test_corrupt_dag_file_returns_none_and_logs(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (tmp_path / DEPENDENCY_GRAPH_FILENAME).write_text("{broken json", encoding="utf-8")
    with caplog.at_level("WARNING"):
        assert TaskDependencyGraph.load(tmp_path) is None
    assert "unreadable DAG file" in caplog.text


def test_agent_capabilities_covers_all_cli_and_acp_runners() -> None:
    known = set(all_known_runners())
    assert set(CLI_RUNNERS).issubset(known)
    assert set(ACP_RUNNERS).issubset(known)
    for runner in CLI_RUNNERS:
        profile = capabilities_for_runner(runner)
        assert "code_edit" in profile.capabilities
        assert "shell" in profile.capabilities

    for acp_runner in ACP_RUNNERS:
        profile = capabilities_for_runner(acp_runner)
        assert profile.supports_acp is True
        assert "mcp_tools" in profile.capabilities


def test_select_and_pick_worker_runner_respects_capabilities_and_preference() -> None:
    # Vision + code_edit narrows out runners without vision (e.g. dsh-cli, hermes)
    candidates = select_capable_runners(
        ["code_edit", "shell", "vision"],
        available=["dsh-cli", "hermes", "codex-cli", "agy-cli"],
    )
    assert candidates == ["agy-cli", "codex-cli"]
    assert "dsh-cli" not in candidates
    assert missing_capabilities("dsh-cli", ["code_edit", "vision"]) == ("vision",)

    # Preferred capable runner wins without hardcoding any single CLI
    picked = pick_worker_runner(
        ["code_edit", "shell", "mcp_tools"],
        available=["dsh-cli", "opencode-cli", "hermes", "codex-cli"],
        preferred="hermes",
    )
    assert picked == "hermes"
    assert runner_satisfies("hermes", ["code_edit", "mcp_tools"])
    assert pick_worker_runner(["nonexistent_capability"], available=["codex-cli", "hermes"]) is None


def test_mission_dependencies_api_route(tmp_path: Path) -> None:
    mission_id = "019f0000-0001-7000-8000-000000000001"
    mission_dir = tmp_path / f"mission_{mission_id[:13]}"
    graph = TaskDependencyGraph(mission_id)
    graph.register_task("step-1", title="Prep")
    graph.register_task("step-2", title="Execute", depends_on=["step-1"])
    graph.update_status("step-1", "completed", summary="Prep complete", artifacts=["out/prep.txt"])
    graph.save(mission_dir)

    class _FakeManager:
        async def mission(self, mid: str):
            if mid == mission_id:
                return SimpleNamespace(state=MissionState.RUNNING)
            return None

    app = FastAPI()
    app.include_router(missions_router)
    app.state.mission_manager = _FakeManager()
    app.state.outputs_root = tmp_path

    client = TestClient(app)
    resp = client.get(f"/api/missions/{mission_id}/dependencies")
    assert resp.status_code == 200
    body = resp.json()
    assert body["mission_id"] == mission_id
    assert body["total"] == 2
    by_id = {task["task_id"]: task for task in body["tasks"]}
    assert by_id["step-1"]["status"] == "completed"
    assert by_id["step-2"]["is_ready"] is True
    assert "Prep complete" in by_id["step-2"]["prerequisite_handoff"]

    assert client.get("/api/missions/missing-id/dependencies").status_code == 404
