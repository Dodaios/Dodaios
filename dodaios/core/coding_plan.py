"""A lead's bounded, dependency-ordered coding assignments, validated before launch."""

from __future__ import annotations

import re
from contextvars import ContextVar
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from typing import Any, Final

MAX_TASKS: Final = 8
# Only the turn started by the coordinator is pinned. The same chat can be reused later.
planned_session: ContextVar[str | None] = ContextVar("planned_session", default=None)
PICKS: Final = ("cli", "model", "effort", "speed")
TASKS_SCHEMA: Final[dict[str, Any]] = {
    "type": "array",
    "minItems": 2,
    "maxItems": MAX_TASKS,
    "description": (
        "For separable coding_agent work in a Git project, split it yourself. Give each task "
        "a unique id, its own brief and optional cli/model/effort/speed. after lists prerequisite "
        "ids. owns lists exclusive repo-relative files or directories to change and commit "
        "(omit for inspection). End with id review, a fresh reviewer of all results that runs "
        "the relevant tests. No push. One approval covers the plan."
    ),
    "items": {
        "type": "object",
        "additionalProperties": False,
        "required": ["id", "task"],
        "properties": {
            "id": {"type": "string", "pattern": "^[a-z][a-z0-9_-]{0,31}$"},
            "task": {"type": "string", "maxLength": 4000},
            "after": {"type": "array", "items": {"type": "string"}, "maxItems": MAX_TASKS},
            "owns": {"type": "array", "items": {"type": "string"}, "maxItems": 32},
            **{key: {"type": "string"} for key in PICKS},
        },
    },
}


@dataclass(frozen=True)
class Assignment:
    id: str
    task: str
    after: tuple[str, ...]
    owns: tuple[str, ...]
    picks: dict[str, str]

    def covers(self, path: str) -> bool:
        return any(path == p or path.startswith(p + "/") for p in self.owns)


def _strings(raw: Any, limit: int) -> tuple[str, ...]:
    if not isinstance(raw, list) or len(raw) > limit or any(
        not isinstance(s, str) or not s.strip() or len(s) > 500 for s in raw
    ):
        raise ValueError("Invalid task dependency or ownership list.")
    return tuple(dict.fromkeys(s.strip() for s in raw))


def _overlap(a: str, b: str) -> bool:
    x, y = a.casefold() + "/", b.casefold() + "/"
    return x.startswith(y) or y.startswith(x)


def _paths(key: str, owns: tuple[str, ...], nodes: dict[str, Assignment]) -> None:
    for path in owns:
        if (
            any(c in path for c in "\\:*?[]\0\n\r")
            or any(part.casefold() in {"", ".", "..", ".git", ".worktrees"}
                   for part in path.split("/"))
        ):
            raise ValueError(f"Use literal repository-relative paths for {key}.")
        if any(_overlap(path, p) for other in nodes.values() for p in other.owns):
            raise ValueError(f"Conflicting file ownership for {key}: {path}.")


def _assignment(item: Any, nodes: dict[str, Assignment]) -> Assignment:
    if not isinstance(item, dict) or set(item) - {"id", "task", "owns", "after", *PICKS}:
        raise ValueError("Use only id, task, owns, after, cli, model, effort and speed.")
    key, task = item.get("id"), item.get("task")
    if (
        not isinstance(key, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", key)
        or key in nodes
    ):
        raise ValueError("Use unique task ids starting with a lowercase letter.")
    if not isinstance(task, str) or not task.strip() or len(task) > 4000:
        raise ValueError(f"Give {key} a distinct brief of up to 4000 characters.")
    values = (item.get(p, "") for p in PICKS)
    if any(not isinstance(v, str) or len(v) > 200 for v in values):
        raise ValueError(f"Invalid model options for {key}.")
    picks = {p: item[p].strip() for p in PICKS if item.get(p, "").strip()}
    after = _strings(item.get("after", []), MAX_TASKS)
    owns = tuple(p.removesuffix("/") for p in _strings(item.get("owns", []), 32))
    _paths(key, owns, nodes)
    return Assignment(key, task.strip(), after, owns, picks)


@dataclass(frozen=True)
class CodingPlan:
    assignments: tuple[Assignment, ...]

    @classmethod
    def parse(cls, raw: Any) -> CodingPlan:
        if not isinstance(raw, list) or not 2 <= len(raw) <= MAX_TASKS:
            raise ValueError(f"Give 2 to {MAX_TASKS} tasks including a final review.")
        nodes: dict[str, Assignment] = {}
        for i, item in enumerate(raw):
            node = _assignment(item, nodes)
            key, after, owns = node.id, node.after, node.owns
            if (key == "review") != (i == len(raw) - 1) or (key == "review" and owns):
                raise ValueError("The last task must be review, with no writes.")
            if key == "review":
                if not set(after) <= nodes.keys():
                    raise ValueError("Unknown prerequisite for review.")
                after = tuple(nodes)
            nodes[key] = Assignment(key, node.task, after, owns, node.picks)
        if any(set(n.after) - nodes.keys() for n in nodes.values()):
            raise ValueError("Every prerequisite must name a task in this plan.")
        try:
            TopologicalSorter({k: n.after for k, n in nodes.items()}).prepare()
        except CycleError as exc:
            raise ValueError("Task dependencies form a cycle.") from exc
        return cls(tuple(nodes.values()))
