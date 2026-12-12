"""Prerequisite evidence is bounded and scoped to the approved task set."""
from pathlib import Path

from dodaios.missions.controller.decomposer import Step
from dodaios.missions.controller.dependency_context import (
    MAX_CONTEXT_CHARS,
    save_task_answer,
    with_dependency_context,
)


def test_context_bounds_text_and_preserves_binary_references(tmp_path: Path) -> None:
    mission_id = "01234567-abcd-0000"
    mission_dir = tmp_path / f"mission_{mission_id[:13]}"
    archive = mission_dir / "tasks/source/artifacts/files"
    archive.mkdir(parents=True)
    (archive / "report.md").write_text("a" * 100_000, encoding="utf-8")
    (archive / "image.png").write_bytes(b"\x89PNG")
    step = Step(slug="next", prompt="Use findings", dependencies=("source",))
    result = with_dependency_context(step, mission_id=mission_id,
                                     mission_dir=mission_dir, task_id_by_slug={"source": "source"})
    assert "image.png" in result.prompt
    assert '"truncated": true' in result.prompt
    assert len(result.prompt) < MAX_CONTEXT_CHARS + 2500
    assert step.prompt == "Use findings"


def test_approved_text_answer_is_available_without_deliverable_files(tmp_path: Path) -> None:
    mission_id = "01234567-abcd-0000"
    mission_dir = tmp_path / f"mission_{mission_id[:13]}"
    save_task_answer(mission_dir, "source", "Read-only research result")
    step = Step(slug="next", prompt="Use findings", dependencies=("source",))
    result = with_dependency_context(step, mission_id=mission_id,
                                     mission_dir=mission_dir, task_id_by_slug={"source": "source"})
    assert "Read-only research result" in result.prompt
    assert "tasks/source/answer.txt" in result.prompt


def test_unrelated_outputs_do_not_consume_prerequisite_file_limit(tmp_path: Path) -> None:
    mission_id = "01234567-abcd-0000"
    mission_dir = tmp_path / f"mission_{mission_id[:13]}"
    for task_id in ("aaa-unrelated", "source"):
        archive = mission_dir / "tasks" / task_id / "artifacts/files"
        archive.mkdir(parents=True)
        for index in range(20):
            (archive / f"{index:02}.md").write_text(task_id, encoding="utf-8")
    step = Step(slug="next", prompt="Use findings", dependencies=("source",))
    result = with_dependency_context(step, mission_id=mission_id,
                                     mission_dir=mission_dir, task_id_by_slug={"source": "source"})
    assert "aaa-unrelated" not in result.prompt
    assert '"content": "source"' in result.prompt


def test_oversized_answer_reports_truncation(tmp_path: Path) -> None:
    mission_id = "01234567-abcd-0000"
    mission_dir = tmp_path / f"mission_{mission_id[:13]}"
    save_task_answer(mission_dir, "source", "a" * (MAX_CONTEXT_CHARS * 2))
    assert (mission_dir / "tasks/source/answer.txt").stat().st_size == MAX_CONTEXT_CHARS + 1
    step = Step(slug="next", prompt="Use findings", dependencies=("source",))
    result = with_dependency_context(step, mission_id=mission_id,
                                     mission_dir=mission_dir, task_id_by_slug={"source": "source"})
    assert '"truncated": true' in result.prompt


def test_answer_sidecar_rejects_path_escape(tmp_path: Path) -> None:
    mission_dir = tmp_path / "mission"
    save_task_answer(mission_dir, "../../escape", "must not be written")
    assert not list(tmp_path.rglob("answer.txt"))
