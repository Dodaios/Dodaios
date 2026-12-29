"""Every test file a workflow names must exist.

The macOS lane lists its files one by one and runs only in the merge queue, so a
deleted test turned a green pull request red there.
"""

from __future__ import annotations

import re
from pathlib import Path

_REPO = Path(__file__).resolve().parents[3]
_NAMED = re.compile(r"\btests/[\w./*-]+\.py\b")


def test_every_test_file_a_workflow_names_exists() -> None:
    named = {
        (workflow.name, path)
        for workflow in (_REPO / ".github" / "workflows").glob("*.yml")
        for path in _NAMED.findall(workflow.read_text(encoding="utf-8"))
    }
    assert named
    assert [entry for entry in sorted(named) if not any(_REPO.glob(entry[1]))] == []
