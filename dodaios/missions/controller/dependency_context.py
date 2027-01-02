"""Persistent task dependency graph (DAG) and bounded prerequisite evidence handoff.

Persists per-mission task dependencies, statuses, produced artifact paths, and
concise prerequisite summaries atomically inside the mission directory. Detects
dependency cycles immediately (fail-fast :class:`DependencyCycleError`), computes
ready/blocked tasks deterministically, and renders bounded prerequisite context
blocks for downstream mission worker prompts.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from collections import deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Literal, cast

log = logging.getLogger(__name__)

DEPENDENCY_GRAPH_FILENAME: Final[str] = "task_dependencies.json"
DEPENDENCY_GRAPH_VERSION: Final[int] = 1
DEFAULT_PREREQUISITE_MAX_CHARS: Final[int] = 4_000

TaskStatus = Literal["pending", "running", "completed", "failed", "cancelled"]
_VALID_STATUSES: Final[frozenset[str]] = frozenset(
    {"pending", "running", "completed", "failed", "cancelled"}
)


class DependencyCycleError(ValueError):
    """Raised when registering or validating a task dependency cycle."""

    def __init__(self, cycle: tuple[str, ...]) -> None:
        self.cycle = cycle
        chain = " -> ".join(cycle)
        super().__init__(f"Task dependency cycle detected: {chain}")


@dataclass(frozen=True, slots=True)
class TaskNode:
    """Single task vertex in a mission's persisted dependency DAG."""

    task_id: str
    title: str = ""
    depends_on: tuple[str, ...] = ()
    status: TaskStatus = "pending"
    artifacts: tuple[str, ...] = ()
    summary: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)
    required_capabilities: tuple[str, ...] = ()
    assigned_runner: str = ""
    updated_at_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        """Serialize to JSON-compatible dictionary."""
        return {
            "task_id": self.task_id,
            "title": self.title,
            "depends_on": list(self.depends_on),
            "status": self.status,
            "artifacts": list(self.artifacts),
            "summary": self.summary,
            "evidence": dict(self.evidence),
            "required_capabilities": list(self.required_capabilities),
            "assigned_runner": self.assigned_runner,
            "updated_at_ms": int(self.updated_at_ms),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> TaskNode:
        """Deserialize a persisted task vertex, validating status values."""
        raw_status = str(data.get("status") or "pending")
        status: TaskStatus = (
            cast(TaskStatus, raw_status) if raw_status in _VALID_STATUSES else "pending"
        )
        raw_deps = data.get("depends_on") or ()
        raw_artifacts = data.get("artifacts") or ()
        raw_caps = data.get("required_capabilities") or ()
        raw_evidence = data.get("evidence")
        return cls(
            task_id=str(data["task_id"]),
            title=str(data.get("title") or ""),
            depends_on=tuple(dict.fromkeys(str(d) for d in raw_deps if str(d).strip())),
            status=status,
            artifacts=tuple(dict.fromkeys(str(a) for a in raw_artifacts if str(a).strip())),
            summary=str(data.get("summary") or ""),
            evidence=dict(raw_evidence) if isinstance(raw_evidence, Mapping) else {},
            required_capabilities=tuple(
                dict.fromkeys(str(c).strip().lower() for c in raw_caps if str(c).strip())
            ),
            assigned_runner=str(data.get("assigned_runner") or ""),
            updated_at_ms=int(data.get("updated_at_ms") or 0),
        )


def _now_ms() -> int:
    return int(time.time() * 1000)


def _clean_tuple(values: Iterable[str] | None, *, lower: bool = False) -> tuple[str, ...]:
    if not values:
        return ()
    items = [
        (str(v).strip().lower() if lower else str(v).strip())
        for v in values
        if str(v).strip()
    ]
    return tuple(dict.fromkeys(items))


def _detect_cycle(nodes: Mapping[str, TaskNode]) -> tuple[str, ...] | None:
    """Return the cycle path ``(a, b, ..., a)`` if the graph has a cycle, else None."""
    state: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
    stack: list[str] = []

    def dfs(node_id: str) -> tuple[str, ...] | None:
        state[node_id] = 1
        stack.append(node_id)
        node = nodes.get(node_id)
        deps = node.depends_on if node is not None else ()
        for dep in deps:
            if dep == node_id:
                return (node_id, dep)
            if dep not in nodes:
                continue
            dep_state = state.get(dep, 0)
            if dep_state == 1:
                idx = stack.index(dep)
                return tuple([*stack[idx:], dep])
            if dep_state == 0:
                found = dfs(dep)
                if found is not None:
                    return found
        stack.pop()
        state[node_id] = 2
        return None

    for task_id in sorted(nodes):
        if state.get(task_id, 0) == 0:
            found = dfs(task_id)
            if found is not None:
                return found
    return None


class TaskDependencyGraph:
    """Atomic, persistent DAG of mission tasks and prerequisite evidence handoffs."""

    def __init__(self, mission_id: str, tasks: Iterable[TaskNode] = ()) -> None:
        self.mission_id = mission_id
        self._tasks: dict[str, TaskNode] = {}
        for task in tasks:
            self._tasks[task.task_id] = task
        self.validate_acyclic()

    @property
    def tasks(self) -> dict[str, TaskNode]:
        """Shallow copy of all task nodes keyed by ``task_id``."""
        return dict(self._tasks)

    def get(self, task_id: str) -> TaskNode | None:
        return self._tasks.get(task_id)

    def validate_acyclic(self) -> None:
        """Raise :class:`DependencyCycleError` if any cycle exists."""
        cycle = _detect_cycle(self._tasks)
        if cycle is not None:
            raise DependencyCycleError(cycle)

    def register_task(
        self,
        task_id: str,
        *,
        title: str = "",
        depends_on: Iterable[str] = (),
        status: TaskStatus = "pending",
        artifacts: Iterable[str] = (),
        summary: str = "",
        evidence: Mapping[str, Any] | None = None,
        required_capabilities: Iterable[str] = (),
        assigned_runner: str = "",
    ) -> TaskNode:
        """Add or replace a task vertex, rejecting any cycle atomically."""
        clean_id = task_id.strip()
        if not clean_id:
            raise ValueError("task_id must be a non-empty string")
        if status not in _VALID_STATUSES:
            raise ValueError(f"Unsupported task status: {status!r}")
        node = TaskNode(
            task_id=clean_id,
            title=title.strip() or clean_id,
            depends_on=_clean_tuple(depends_on),
            status=status,
            artifacts=_clean_tuple(artifacts),
            summary=summary.strip(),
            evidence=dict(evidence) if evidence else {},
            required_capabilities=_clean_tuple(required_capabilities, lower=True),
            assigned_runner=assigned_runner.strip(),
            updated_at_ms=_now_ms(),
        )
        previous = self._tasks.get(clean_id)
        self._tasks[clean_id] = node
        try:
            self.validate_acyclic()
        except DependencyCycleError:
            if previous is None:
                self._tasks.pop(clean_id, None)
            else:
                self._tasks[clean_id] = previous
            raise
        return node

    def update_status(
        self,
        task_id: str,
        status: TaskStatus,
        *,
        summary: str | None = None,
        artifacts: Iterable[str] | None = None,
        evidence: Mapping[str, Any] | None = None,
        assigned_runner: str | None = None,
    ) -> TaskNode:
        """Update status and optional completion evidence for an existing task."""
        if task_id not in self._tasks:
            raise KeyError(f"Unknown task_id: {task_id!r}")
        if status not in _VALID_STATUSES:
            raise ValueError(f"Unsupported task status: {status!r}")
        cur = self._tasks[task_id]
        merged_evidence = dict(cur.evidence)
        if evidence:
            merged_evidence.update(evidence)
        updated = TaskNode(
            task_id=cur.task_id,
            title=cur.title,
            depends_on=cur.depends_on,
            status=status,
            artifacts=(
                _clean_tuple([*cur.artifacts, *artifacts])
                if artifacts is not None
                else cur.artifacts
            ),
            summary=cur.summary if summary is None else summary.strip(),
            evidence=merged_evidence,
            required_capabilities=cur.required_capabilities,
            assigned_runner=(
                cur.assigned_runner if assigned_runner is None else assigned_runner.strip()
            ),
            updated_at_ms=_now_ms(),
        )
        self._tasks[task_id] = updated
        return updated

    def blocked_by(self, task_id: str) -> list[str]:
        """Return prerequisite task IDs that are not yet ``completed``."""
        node = self._tasks.get(task_id)
        if node is None:
            raise KeyError(f"Unknown task_id: {task_id!r}")
        return [
            dep
            for dep in node.depends_on
            if dep not in self._tasks or self._tasks[dep].status != "completed"
        ]

    def failed_upstream(self, task_id: str) -> list[str]:
        """Return prerequisite task IDs that ended in ``failed`` or ``cancelled``."""
        node = self._tasks.get(task_id)
        if node is None:
            raise KeyError(f"Unknown task_id: {task_id!r}")
        return [
            dep
            for dep in node.depends_on
            if dep in self._tasks and self._tasks[dep].status in ("failed", "cancelled")
        ]

    def topological_order(self) -> list[str]:
        """Deterministic topological ordering (prerequisites before dependents)."""
        self.validate_acyclic()
        in_degree: dict[str, int] = {tid: 0 for tid in self._tasks}
        dependents: dict[str, list[str]] = {tid: [] for tid in self._tasks}
        for tid, node in self._tasks.items():
            for dep in node.depends_on:
                if dep in self._tasks:
                    in_degree[tid] += 1
                    dependents[dep].append(tid)
        queue: deque[str] = deque(sorted(tid for tid, deg in in_degree.items() if deg == 0))
        order: list[str] = []
        while queue:
            tid = queue.popleft()
            order.append(tid)
            newly_zero: list[str] = []
            for child in dependents[tid]:
                in_degree[child] -= 1
                if in_degree[child] == 0:
                    newly_zero.append(child)
            if newly_zero:
                merged = sorted([*queue, *newly_zero])
                queue = deque(merged)
        return order

    def ready_tasks(self) -> list[TaskNode]:
        """Pending tasks whose prerequisites are all ``completed``."""
        return [
            self._tasks[tid]
            for tid in self.topological_order()
            if self._tasks[tid].status == "pending" and not self.blocked_by(tid)
        ]

    def blocked_tasks(self) -> list[TaskNode]:
        """Pending tasks still waiting on at least one unfinished prerequisite."""
        return [
            self._tasks[tid]
            for tid in self.topological_order()
            if self._tasks[tid].status == "pending" and bool(self.blocked_by(tid))
        ]

    def build_prerequisite_context(
        self,
        task_id: str,
        *,
        max_chars: int = DEFAULT_PREREQUISITE_MAX_CHARS,
    ) -> str:
        """Build a bounded prerequisite evidence handoff block for a worker prompt.

        Includes completed upstream tasks (summary, artifact paths, and compact
        key/value evidence) in deterministic prerequisite order, clipped cleanly
        to ``max_chars``.
        """
        node = self._tasks.get(task_id)
        if node is None:
            raise KeyError(f"Unknown task_id: {task_id!r}")
        if not node.depends_on or max_chars <= 0:
            return ""
        sections: list[str] = []
        for dep_id in node.depends_on:
            dep = self._tasks.get(dep_id)
            if dep is None or dep.status != "completed":
                continue
            lines = [f"- [{dep.task_id}] {dep.title or dep.task_id} (status: completed)"]
            if dep.summary:
                lines.append(f"  Summary: {dep.summary}")
            if dep.artifacts:
                lines.append(f"  Artifacts: {', '.join(dep.artifacts)}")
            if dep.evidence:
                compact_pairs = [
                    f"{k}={json.dumps(v, ensure_ascii=False, sort_keys=True)}"
                    if isinstance(v, (dict, list))
                    else f"{k}={v}"
                    for k, v in sorted(dep.evidence.items())
                ]
                lines.append(f"  Evidence: {'; '.join(compact_pairs)}")
            sections.append("\n".join(lines))
        if not sections:
            return ""
        header = (
            "## Prerequisite Evidence Handoff\n"
            "Completed upstream tasks and produced artifacts you may build upon:"
        )
        full = f"{header}\n" + "\n".join(sections)
        if len(full) <= max_chars:
            return full
        suffix = "\n... [prerequisite context truncated]"
        if max_chars <= len(suffix):
            return full[:max_chars]
        return full[: max_chars - len(suffix)].rstrip() + suffix

    def to_dict(self) -> dict[str, Any]:
        """Full persistent JSON payload."""
        ordered = self.topological_order()
        return {
            "version": DEPENDENCY_GRAPH_VERSION,
            "mission_id": self.mission_id,
            "tasks": [self._tasks[tid].to_dict() for tid in ordered],
        }

    def to_activity_payload(self) -> dict[str, Any]:
        """Read-only API snapshot for live workspace task DAG views."""
        ordered = self.topological_order()
        counts: dict[str, int] = {status: 0 for status in sorted(_VALID_STATUSES)}
        items: list[dict[str, Any]] = []
        for tid in ordered:
            node = self._tasks[tid]
            counts[node.status] = counts.get(node.status, 0) + 1
            blocked = self.blocked_by(tid)
            failed_up = self.failed_upstream(tid)
            handoff_preview = self.build_prerequisite_context(tid, max_chars=600)
            items.append(
                {
                    **node.to_dict(),
                    "blocked_by": blocked,
                    "failed_upstream": failed_up,
                    "is_ready": node.status == "pending" and not blocked,
                    "prerequisite_handoff": handoff_preview,
                }
            )
        return {
            "mission_id": self.mission_id,
            "tasks": items,
            "counts": counts,
            "total": len(items),
        }

    def save(self, mission_dir: Path) -> Path:
        """Persist the DAG atomically inside ``mission_dir``."""
        mission_dir.mkdir(parents=True, exist_ok=True)
        target = mission_dir / DEPENDENCY_GRAPH_FILENAME
        payload = self.to_dict()
        fd, tmp_name = tempfile.mkstemp(
            dir=mission_dir, prefix=".task_dependencies.", suffix=".json"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
            os.replace(tmp_name, target)
        except BaseException:
            Path(tmp_name).unlink(missing_ok=True)
            raise
        return target

    @classmethod
    def load(
        cls,
        mission_dir: Path,
        *,
        mission_id: str | None = None,
    ) -> TaskDependencyGraph | None:
        """Load persisted DAG from ``mission_dir``, or None when absent/unreadable."""
        target = mission_dir / DEPENDENCY_GRAPH_FILENAME
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
        except FileNotFoundError:
            log.debug("dependency_context: no DAG file at %s", target)
            return None
        except (OSError, ValueError):
            log.warning("dependency_context: unreadable DAG file %s", target, exc_info=True)
            return None
        if not isinstance(raw, Mapping):
            log.warning("dependency_context: invalid DAG root type in %s", target)
            return None
        raw_tasks = raw.get("tasks")
        if not isinstance(raw_tasks, list):
            log.warning("dependency_context: invalid tasks field in %s", target)
            return None
        nodes: list[TaskNode] = []
        for entry in raw_tasks:
            if isinstance(entry, Mapping) and entry.get("task_id"):
                nodes.append(TaskNode.from_dict(entry))
        resolved_id = str(raw.get("mission_id") or mission_id or mission_dir.name)
        return cls(resolved_id, nodes)


__all__ = [
    "DEFAULT_PREREQUISITE_MAX_CHARS",
    "DEPENDENCY_GRAPH_FILENAME",
    "DEPENDENCY_GRAPH_VERSION",
    "DependencyCycleError",
    "TaskDependencyGraph",
    "TaskNode",
    "TaskStatus",
]
