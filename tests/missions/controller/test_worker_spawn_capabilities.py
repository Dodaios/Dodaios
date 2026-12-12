from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.missions.controller.decomposer import Step
from dodaios.missions.controller.orchestrator_parts.worker_spawn import _WorkerSpawnMixin


@pytest.mark.asyncio
async def test_missing_required_broker_tool_fails_before_worker_start(
    tmp_path: Path,
) -> None:
    class Binding:
        tool_names = ("drive/search",)
        closed = False

        async def aclose(self) -> None:
            self.closed = True

    binding = Binding()

    class Inventory:
        def bind_broker(self, **_kwargs: Any) -> Binding:
            return binding

    class Worker:
        capability_inventory = Inventory()
        started = False

        async def spawn(self, *_args: Any, **_kwargs: Any):
            self.started = True
            yield None

    worker = Worker()

    class Host(_WorkerSpawnMixin):
        def __init__(self) -> None:
            self._job_factory = lambda: SimpleNamespace()

    result = await Host()._spawn_worker_collect(
        worker=worker,  # type: ignore[arg-type]
        worker_prompt="use the required tool",
        worktree=tmp_path,
        mission_dir=tmp_path,
        log_dir=tmp_path / "logs",
        mission_id="mission-id",
        step=Step(
            slug="required-tool",
            prompt="use it",
            capability_requirements=("calendar/read",),
        ),
        iteration=0,
        resume_session_id=None,
    )

    assert "calendar/read" in result.worker_error
    assert worker.started is False
    assert binding.closed is True
