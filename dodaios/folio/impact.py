"""Repeat a project's existing measured scenario against the baseline and landed trees."""

from __future__ import annotations

import math
import re
import tempfile
from pathlib import Path
from typing import Any

from loguru import logger

from dodaios.self_build.code import gitcmd, judge

from . import checks
from .context import Deps
from .store import Project, Run

_SCENARIO = re.compile(r"(tests/(?:[A-Za-z0-9_-]+/)*test_[A-Za-z0-9_]+\.py)::(test_\w+)")
_SHA = re.compile(r"[0-9a-f]{40,64}")


def landed_revision(deps: Deps, project: Project, run: Run) -> str:
    if run.data.get("host") != "github":
        return str(run.data.get("merged_revision") or "")
    host = deps.host()
    if host is None:
        return ""
    number = (run.data.get("pr") or {}).get("number")
    if not number:
        return ""
    pull = host.get(project.repo, number)
    head = pull.merge_oid
    if pull.state != "MERGED" or not _SHA.fullmatch(head):
        return ""
    if not gitcmd.git(["cat-file", "-e", head], project.folder).ok:
        fetched = gitcmd.git(
            ["fetch", "--no-tags", "--no-write-fetch-head", "origin", head], project.folder
        )
        if not fetched.ok:
            return ""
    return head


def sample(folder: str, rev: str, node: str, key: str) -> float | None:
    with tempfile.TemporaryDirectory(prefix="dodaios-measure-") as temp:
        tree = Path(temp) / "tree"
        added = gitcmd.git(["worktree", "add", "--detach", "--no-checkout", str(tree), rev], folder)
        if not added.ok:
            return None
        try:
            if not gitcmd.git(["read-tree", "-m", "-u", "HEAD"], tree).ok:
                return None
            argv = checks.resolve(["python", "-m", "pytest", "-q", "-s", node], tree)
            run = gitcmd.run(argv, tree, timeout=60, env=judge._env(tree))
            values = re.findall(rf"(?m)^MEASURE {re.escape(key)}=(-?\d+(?:\.\d+)?)$", run.out)
            if not run.ok or len(values) != 1:
                return None
            value = float(values[0])
            return value if math.isfinite(value) else None
        finally:
            removed = gitcmd.git(["worktree", "remove", "--force", str(tree)], folder)
            if not removed.ok:
                logger.warning("folio: measurement checkout cleanup failed: {}", removed.err[:200])


def compare_scenario(
    project: Project, baseline: str, landed: str, metric: dict[str, Any]
) -> tuple[float | None, float | None]:
    """The same committed test and output key on both commits. No model-supplied command."""
    node = metric.get("scenario")
    key = metric.get("key")
    if (
        not isinstance(node, str)
        or not isinstance(key, str)
        or not re.fullmatch(r"[\w.-]{1,60}", key)
    ):
        return None, None
    match = _SCENARIO.fullmatch(node)
    if not match or not _SHA.fullmatch(baseline) or not _SHA.fullmatch(landed):
        return None, None
    if metric.get("direction") not in ("more", "less"):
        return None, None
    path = match[1]
    old = gitcmd.out(["rev-parse", "--verify", f"{baseline}:{path}"], project.folder)
    new = gitcmd.out(["rev-parse", "--verify", f"{landed}:{path}"], project.folder)
    if not old or old != new:
        return None, None
    return sample(project.folder, baseline, node, key), sample(project.folder, landed, node, key)
