"""Guards shared by the kernel tests."""

from __future__ import annotations

import subprocess
from typing import Any

import pytest

from dodaios.core import process_utils
from dodaios.rsi import night as nights


@pytest.fixture
def real_past_work() -> None:
    """Ask for this to let a night read coding records (from folders the test names)."""


@pytest.fixture(autouse=True)
def no_real_plan_usage(monkeypatch: pytest.MonkeyPatch) -> None:
    """A replay world under test never asks a real plan how full it is."""
    from dodaios.rsi.bench import lead_world

    monkeypatch.setattr(lead_world, "plan_usage", lambda account: None)


@pytest.fixture(autouse=True)
def no_real_coding_records(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> None:
    """A night under test never reads this machine's own coding records."""
    if "real_past_work" not in request.fixturenames:
        monkeypatch.setattr(nights, "_past_work", lambda bench, homes=None, folders=None: {})


@pytest.fixture(autouse=True)
def children_run_at_normal_priority(monkeypatch: pytest.MonkeyPatch) -> None:
    """A child under test gets CPU time, whatever priority the kernel asked for.

    A round starts the git processes of its intake below normal priority on
    Windows (a replay and its checks start at normal priority). On a machine
    at 100 % CPU such a child may get no time at all: a Python that only imports
    two modules took 1.3 s at normal priority and was not done after 90 s below
    it (2026-11-30). Every time limit in these tests would then measure the
    machine. The flag is dropped only when the process really starts, so a test
    that records what the kernel asked for still sees it (``test_round_light``).
    """
    real = subprocess.Popen.__init__

    def start(self: Any, *args: Any, **kwargs: Any) -> None:
        if kwargs.get("creationflags"):
            kwargs["creationflags"] &= ~process_utils._BELOW_NORMAL_PRIORITY_CLASS  # noqa: SLF001
        real(self, *args, **kwargs)

    monkeypatch.setattr(subprocess.Popen, "__init__", start)
