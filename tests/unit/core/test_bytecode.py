"""Modules are compiled before the start that imports them, never during it."""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import pytest

from dodaios.core import bytecode


def _compiled(source: Path) -> Path:
    return Path(importlib.util.cache_from_source(str(source)))


def _package(tmp_path: Path) -> Path:
    root = tmp_path / "pkg"
    (root / "sub").mkdir(parents=True)
    (root / "__init__.py").write_text("", encoding="utf-8")
    (root / "a.py").write_text("A = 1\n", encoding="utf-8")
    (root / "sub" / "b.py").write_text("B = 2\n", encoding="utf-8")
    return root


def test_every_module_of_the_folder_is_compiled(tmp_path: Path) -> None:
    root = _package(tmp_path)

    assert bytecode.compile_package(root, workers=1) is True

    for name in ("__init__.py", "a.py", "sub/b.py"):
        assert _compiled(root / name).is_file(), name


def test_a_changed_module_is_compiled_again_and_an_unchanged_one_is_left(tmp_path: Path) -> None:
    root = _package(tmp_path)
    assert bytecode.compile_package(root, workers=1)
    unchanged = _compiled(root / "sub" / "b.py")
    before = unchanged.stat().st_mtime_ns
    stale = _compiled(root / "a.py").read_bytes()

    source = root / "a.py"
    source.write_text("A = 1\nADDED = 'new code'\n", encoding="utf-8")
    later = source.stat().st_mtime + 5
    os.utime(source, (later, later))
    assert bytecode.compile_package(root, workers=1) is True

    assert _compiled(source).read_bytes() != stale
    assert unchanged.stat().st_mtime_ns == before


def test_a_module_that_does_not_compile_is_reported_and_the_rest_is_done(tmp_path: Path) -> None:
    root = _package(tmp_path)
    (root / "broken.py").write_text("def (:\n", encoding="utf-8")

    assert bytecode.compile_package(root, workers=1) is False

    assert _compiled(root / "a.py").is_file()
    assert not _compiled(root / "broken.py").exists()


def test_a_packaged_build_has_nothing_to_compile(tmp_path: Path, monkeypatch) -> None:
    root = _package(tmp_path)
    monkeypatch.setattr(sys, "frozen", True, raising=False)

    assert bytecode.compile_package(root, workers=1) is True

    assert not _compiled(root / "a.py").exists()


def test_a_machine_without_a_process_pool_compiles_in_one_process(
    tmp_path: Path, monkeypatch
) -> None:
    root = _package(tmp_path)
    real = bytecode.compileall.compile_dir
    asked: list[int] = []

    def no_pool(target: str, *, quiet: int, workers: int) -> bool:
        asked.append(workers)
        if workers != 1:
            raise NotImplementedError("no process pool here")
        return real(target, quiet=quiet, workers=workers)

    monkeypatch.setattr(bytecode.compileall, "compile_dir", no_pool)

    assert bytecode.compile_package(root) is True
    assert asked == [0, 1]
    assert _compiled(root / "a.py").is_file()


def test_the_default_target_is_the_running_package() -> None:
    assert (bytecode.package_dir() / "core" / "bytecode.py").is_file()


@pytest.mark.parametrize(("count", "commands"), [(0, 0), (1, 1), (100, 1), (101, 2), (250, 3)])
def test_commands_carry_a_bounded_number_of_files(count: int, commands: int) -> None:
    files = [f"dodaios/m{i}.py" for i in range(count)]

    built = bytecode.compile_commands("python-under-test", files)

    assert len(built) == commands
    assert [name for command in built for name in command[4:]] == files
    for command in built:
        assert command[:4] == ["python-under-test", "-m", "compileall", "-q"]
        assert len(command) - 4 <= 100
