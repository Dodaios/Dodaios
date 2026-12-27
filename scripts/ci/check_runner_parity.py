"""Coding-agent runner parity gate.

Agentic IDE features must ship across every coding-agent runner via shared
protocol/capability contracts, never hardcoded to one CLI alone (AGENTS.md).
This static gate enforces two invariants:

1. Every coding-agent runner in ``CLI_RUNNERS`` (``dodaios/agent_chat/runner_cli/plans.py``)
   plus the external ACP runtimes (``hermes-cli``, ``openclaw-cli``), ``api``
   and ``brain`` is explicitly classified in
   ``dodaios/agent_chat/context_window.py::CONTEXT_WINDOW_CAPABILITIES``, and
   every ``supported: False`` entry declares a written ``reason`` (genuine CLI
   limit).
2. Neither ``dodaios/ui/web/agent_chat_routes/threads.py`` nor the Agentic IDE
   thread views in ``dodaios/ui/web/frontend/src/components/agentic/threads/``
   hardcode single-CLI runner checks (``runner == "claude-cli"``,
   ``runner === "claude-cli"``, etc.) in place of runner capabilities.

Static analysis only — cheap, dependency-free, runs in ``scripts/ci/run_gates.py``.
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
_PLANS = _REPO / "dodaios" / "agent_chat" / "runner_cli" / "plans.py"
_CONTEXT_WINDOW = _REPO / "dodaios" / "agent_chat" / "context_window.py"
_SUBAGENT_EVENTS = _REPO / "dodaios" / "agent_chat" / "subagent_events.py"
_THREADS_ROUTE = _REPO / "dodaios" / "ui" / "web" / "agent_chat_routes" / "threads.py"
_THREADS_UI = (
    _REPO / "dodaios" / "ui" / "web" / "frontend" / "src" / "components" / "agentic" / "threads"
)
_SUBAGENTS_SIDE_UI = (
    _REPO
    / "dodaios"
    / "ui"
    / "web"
    / "frontend"
    / "src"
    / "components"
    / "agentic"
    / "sidePanel"
    / "subagents"
)

_EXTRA_RUNNERS = frozenset({"hermes-cli", "openclaw-cli", "api", "brain"})

_SINGLE_CLI_PY = re.compile(
    r"""\brunner\s*[!=]=\s*["'](?:claude|codex|agy|grok|opencode|kimi|glm|cursor|devin|dsh)-cli["']"""
)
_SINGLE_CLI_TS = re.compile(
    r"""\brunner\s*[!=]==?\s*["'](?:claude|codex|agy|grok|opencode|kimi|glm|cursor|devin|dsh)-cli["']"""
)


def _dict_literal_keys(path: Path, var_name: str) -> dict[str, ast.AST]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        target = None
        value = None
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            target, value = node.target.id, node.value
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(
            node.targets[0], ast.Name
        ):
            target, value = node.targets[0].id, node.value
        if target == var_name and isinstance(value, ast.Dict):
            out: dict[str, ast.AST] = {}
            for k, v in zip(value.keys, value.values, strict=True):
                if isinstance(k, ast.Constant) and isinstance(k.value, str):
                    out[k.value] = v
            return out
    raise RuntimeError(f"{var_name} dict literal not found in {path}")


def _validate_capability_dict(
    path: Path, var_name: str, expected: set[str]
) -> list[str]:
    problems: list[str] = []
    rel = path.relative_to(_REPO).as_posix()
    caps = _dict_literal_keys(path, var_name)
    missing = sorted(expected - set(caps))
    if missing:
        problems.append(f"{var_name} in {rel} is missing runners: {', '.join(missing)}")
    stale = sorted(set(caps) - expected)
    if stale:
        problems.append(f"{var_name} in {rel} lists unknown runners: {', '.join(stale)}")
    for runner, val_node in sorted(caps.items()):
        if not isinstance(val_node, ast.Dict):
            problems.append(f"{var_name}[{runner!r}] must be a dict literal")
            continue
        fields = {
            k.value: v
            for k, v in zip(val_node.keys, val_node.values, strict=True)
            if isinstance(k, ast.Constant) and isinstance(k.value, str)
        }
        supported_node = fields.get("supported")
        if isinstance(supported_node, ast.Constant) and supported_node.value is False:
            reason = fields.get("reason")
            has_reason = (
                isinstance(reason, ast.Constant)
                and isinstance(reason.value, str)
                and bool(reason.value.strip())
            )
            if not has_reason:
                problems.append(
                    f"{var_name}[{runner!r}] sets supported=False without a non-empty reason"
                )
    return problems


def _check_capability_table() -> list[str]:
    planners = set(_dict_literal_keys(_PLANS, "_PLANNERS"))
    expected = planners | _EXTRA_RUNNERS
    return _validate_capability_dict(
        _CONTEXT_WINDOW, "CONTEXT_WINDOW_CAPABILITIES", expected
    ) + _validate_capability_dict(_SUBAGENT_EVENTS, "SUBAGENT_CAPABILITIES", expected)


def _check_no_single_cli_gates() -> list[str]:
    problems: list[str] = []
    if _THREADS_ROUTE.is_file():
        for lineno, line in enumerate(_THREADS_ROUTE.read_text(encoding="utf-8").splitlines(), 1):
            if _SINGLE_CLI_PY.search(line):
                problems.append(
                    f"dodaios/ui/web/agent_chat_routes/threads.py:{lineno}: "
                    f"hardcoded single-CLI runner check ({line.strip()}); "
                    "gate on a capability instead."
                )
    for ui_dir in (_THREADS_UI, _SUBAGENTS_SIDE_UI):
        if not ui_dir.is_dir():
            continue
        for path in sorted(ui_dir.rglob("*.ts*")):
            if ".test." in path.name or ".fixture." in path.name:
                continue
            rel = path.relative_to(_REPO).as_posix()
            for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if _SINGLE_CLI_TS.search(line):
                    problems.append(
                        f"{rel}:{lineno}: hardcoded single-CLI runner check ({line.strip()}); "
                        "gate on a provider capability from /api/agent-chat/catalog instead."
                    )
    return problems


def main() -> int:
    problems = _check_capability_table() + _check_no_single_cli_gates()
    if problems:
        print("Runner parity gate FAILED:")
        for item in problems:
            print(f"  - {item}")
        return 1
    planners = _dict_literal_keys(_PLANS, "_PLANNERS")
    print(
        f"Runner parity gate OK — all {len(planners)} CLI runners + ACP/API runtimes "
        "declare context-window and subagent capabilities with no hardcoded single-CLI gates."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
