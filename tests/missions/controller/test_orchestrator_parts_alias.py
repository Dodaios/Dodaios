"""Names patched on the orchestrator module must reach the code in orchestrator_parts.

The mixins read the orchestrator's module globals as ``_o.<name>`` when they run, so a
test that patches ``orchestrator.<name>`` keeps working. Nothing here starts a worker,
a model or a Git process.
"""
from __future__ import annotations

import ast
import asyncio
import builtins
import symtable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.missions.controller import orchestrator
from dodaios.missions.controller.orchestrator import Controller

PARTS = Path(orchestrator.__file__).parent / "orchestrator_parts"
RUNTIME_PARTS = sorted(
    p for p in PARTS.glob("*.py") if p.name not in ("__init__.py", "_host_state.py")
)


def _bare_global_reads(tab: symtable.SymbolTable) -> set[str]:
    found: set[str] = set()
    for sym in tab.get_symbols():
        if tab.get_type() == "function" and sym.is_global() and sym.is_referenced():
            found.add(sym.get_name())
    for child in tab.get_children():
        found |= _bare_global_reads(child)
    return found


@pytest.mark.parametrize("path", RUNTIME_PARTS, ids=lambda p: p.name)
def test_every_module_global_is_read_through_the_alias(path: Path) -> None:
    source = path.read_text(encoding="utf-8")
    bare = _bare_global_reads(symtable.symtable(source, str(path), "exec"))
    bare -= {n for n in bare if hasattr(builtins, n)}
    bare.discard("_o")
    assert bare == set(), f"{path.name} reads these module names without the alias: {bare}"


@pytest.mark.parametrize("path", RUNTIME_PARTS, ids=lambda p: p.name)
def test_alias_targets_exist_and_are_not_read_at_import_time(path: Path) -> None:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "_o"
        ):
            assert hasattr(orchestrator, node.attr), f"orchestrator has no {node.attr}"
    for cls in (n for n in tree.body if isinstance(n, ast.ClassDef)):
        for member in cls.body:
            if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                eager = [
                    *member.decorator_list,
                    *member.args.defaults,
                    *[d for d in member.args.kw_defaults if d],
                ]
                for expr in eager:
                    names = {n.id for n in ast.walk(expr) if isinstance(n, ast.Name)}
                    assert "_o" not in names, f"{member.name} reads _o at import time"
            else:
                names = {n.id for n in ast.walk(member) if isinstance(n, ast.Name)}
                assert "_o" not in names, "class body reads _o at import time"


def _controller_with_store(sink: list[Any]) -> Controller:
    async def append_and_publish(env: Any) -> None:
        sink.append(env)

    k = Controller.__new__(Controller)
    store = SimpleNamespace(append_and_publish=append_and_publish)
    k.__dict__["_manager"] = SimpleNamespace(store=store)
    return k


def test_patched_clock_reaches_the_events_mixin(monkeypatch: pytest.MonkeyPatch) -> None:
    sink: list[Any] = []
    k = _controller_with_store(sink)
    monkeypatch.setattr(orchestrator, "now_ms", lambda: 4242)
    asyncio.run(
        k._publish_worker_progress(
            mission_id="m", worker_id="w", note="n", tokens_so_far=1, cost_so_far=0.0
        )
    )
    assert [e.ts_ms for e in sink] == [4242]


def test_patched_logger_reaches_the_archive_mixin(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: list[str] = []

    class _Log:
        def warning(self, msg: str, *args: Any, **kwargs: Any) -> None:
            seen.append(msg)

    monkeypatch.setattr(orchestrator, "logger", _Log())
    (tmp_path / "stream.jsonl").mkdir()  # reading a directory raises OSError
    k = Controller.__new__(Controller)
    assert k._read_stream_log(tmp_path) == ""
    assert seen == ["Read stream.jsonl failed: %s"]
