"""``packaging/linux/build.sh`` with a reused freeze: runtime state is never packaged."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]

pytestmark = pytest.mark.skipif(
    sys.platform != "linux" or platform.machine() != "x86_64" or shutil.which("bash") is None,
    reason="the script builds on Linux x86_64 only",
)


def _executable(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)
    return path


@pytest.fixture
def layout(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    for tree in ("packaging/linux", "dodaios/core"):
        shutil.copytree(ROOT / tree, root / tree, ignore=shutil.ignore_patterns("__pycache__"))
    for file in (
        "dodaios/__init__.py",
        "dodaios/assets/icons/dodaios.png",
        "docs/examples/dodaios.toml.example",
    ):
        (root / file).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / file, root / file)
    (root / "dodaios/ui/web/dist").mkdir(parents=True)
    (root / "dodaios/ui/web/dist/index.html").write_text("<html></html>", encoding="utf-8")
    for name in ("DodaiosApp", "dodaios", "jarvis"):
        _executable(root / "dist/Jarvis" / name, "#!/bin/sh\n")
    (root / "dist/Jarvis/_internal").mkdir()
    return root


def _build(root: Path, **env: str) -> subprocess.CompletedProcess[str]:
    # No network: a build that wants to download fails here.
    for name in ("curl", "wget"):
        _executable(root / "bin" / name, "#!/bin/sh\nexit 1\n")
    return subprocess.run(
        ["bash", str(root / "packaging/linux/build.sh")],
        env={
            "PATH": f"{root / 'bin'}{os.pathsep}{os.environ['PATH']}",
            "HOME": str(root),
            "PYTHON": sys.executable,
            "SKIP_PYINSTALLER": "1",
            "SKIP_FRONTEND": "1",
            "BUILD_DEB": "0",
            **env,
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _packaged(image: Path) -> list[str]:
    with tarfile.open(image) as archive:
        return archive.getnames()


def test_runtime_state_left_in_the_freeze_is_not_packaged(layout: Path) -> None:
    internal = layout / "dist/Jarvis/_internal"
    for folder in ("data", "data-dev", "logs"):
        (internal / folder).mkdir()
        (internal / folder / "canary.txt").write_text("private", encoding="utf-8")
    (internal / "app.txt").write_text("app", encoding="utf-8")
    tool = _executable(
        layout / "tool", '#!/bin/bash\n# --no-appstream <AppDir> <out>\ntar cf "$3" -C "$2" .\n'
    )
    done = _build(layout, APPIMAGETOOL=str(tool))
    assert done.returncode == 0, done.stdout + done.stderr
    names = _packaged(layout / "dist/installers/Dodaios-Linux-x86_64.AppImage")
    assert any(name.endswith("_internal/app.txt") for name in names)
    assert [name for name in names if name.endswith("canary.txt")] == []
