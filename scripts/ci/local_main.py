"""Local-only frontend rebuilds. Online previews always use Dodaios Dev."""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

FRONTEND_DIR = "dodaios/ui/web/frontend"
Runner = Callable[..., subprocess.CompletedProcess[str]]


def default_runner(
    cmd: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout: float | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        cmd,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=timeout,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )


def maybe_rebuild_frontend_dist(
    main_wt: Path, changed_paths: list[str], runner: Runner = default_runner
) -> bool:
    """Rebuild ``dodaios/ui/web/dist`` in ``main_wt`` when frontend sources changed.

    Only runs when ``node_modules`` is already installed in ``main_wt`` so tests
    and headless machines without Node stay unaffected. Never raises.
    """
    prefix = f"{FRONTEND_DIR}/"
    if not any(path.replace("\\", "/").startswith(prefix) for path in changed_paths):
        return False
    frontend_dir = main_wt / FRONTEND_DIR
    has_pkg = (frontend_dir / "package.json").is_file()
    if not has_pkg or not (frontend_dir / "node_modules").is_dir():
        return False
    npm = shutil.which("npm")
    if not npm:
        return False
    built = runner([npm, "run", "build"], cwd=frontend_dir)
    return built.returncode == 0
