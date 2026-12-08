"""The old UI path of the provider families re-exports the same objects and nothing else."""

from __future__ import annotations

import dodaios.providers.families as families
import dodaios.ui.web.provider_families as old


def test_old_path_names_are_the_same_objects() -> None:
    assert old.__all__ == ["LOCAL_FAMILY", "SUBSCRIPTION_FAMILY", "build_families", "family_of"]
    for name in old.__all__:
        assert getattr(old, name) is getattr(families, name), name


def test_families_module_imports_nothing_from_ui() -> None:
    import ast
    from pathlib import Path

    tree = ast.parse(Path(families.__file__).read_text(encoding="utf-8"))
    sources = [
        node.module or ""
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
    ] + [alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names]
    assert not [s for s in sources if s == "dodaios.ui" or s.startswith("dodaios.ui.")]
    assert not [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.level]
