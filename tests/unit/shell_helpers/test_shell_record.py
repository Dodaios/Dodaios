"""The shell helpers, scenario by scenario, as they behaved before they left ``dodaios.ui``.

Each scenario in ``record.SCENARIOS`` runs on a made-up machine and its observation
(return value, calls into Windows, the shell, the registry and processes, log lines
and the files left behind) is compared with the one stored in ``*_record.json``. The
stored observations were taken from the unchanged code. A difference is a failure;
the files are never refreshed to make a run pass.

To write the files for a new scenario, set ``SHELL_RECORD_OUT`` to an empty temporary
folder, run this module, and copy the files from there after reading them.
"""

from __future__ import annotations

import importlib
import json
import os
from pathlib import Path

import pytest

import dodaios
from tests.unit.shell_helpers import record, scen_callers, scen_other, scen_windows

#: Importing the modules is what registers their scenarios.
SCENARIO_MODULES = (scen_callers, scen_other, scen_windows)

#: The code the scenarios exercise. Naming the modules here is what makes the test
#: selector run this file whenever one of them changes.
WATCHED = (
    "dodaios.desktop_shell.icon_utils",
    "dodaios.desktop_shell.msix_redirection",
    "dodaios.platform.foreground_grant",
    "dodaios.autostart.windows",
    "dodaios.notify.desktop",
    "dodaios.setup.desktop_integration",
)

#: First part of a scenario name -> the file that holds its observation.
FILES = {
    "surface": "surface_record.json",
    "msix": "msix_record.json",
    "grant": "grant_record.json",
    "icons": "icons_record.json",
    "branded": "branded_record.json",
    "shortcut": "shortcut_record.json",
    "window": "window_record.json",
    "linux": "linux_record.json",
    "mac": "mac_record.json",
    "caller": "callers_record.json",
}


#: Suffix of the observation a scenario has on a POSIX host when it differs from Windows.
POSIX = "@posix"


def _file(name: str) -> str:
    return FILES[name.split(".", 1)[0]]


def test_the_watched_modules_exist() -> None:
    for name in WATCHED:
        assert importlib.import_module(name).__name__ == name


def test_every_scenario_has_a_file() -> None:
    assert {_file(name) for name in record.SCENARIOS} <= set(FILES.values())


@pytest.mark.parametrize("name", sorted(record.SCENARIOS))
def test_the_scenario_matches_the_record(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if name in record.NT_ONLY and os.name != "nt":
        pytest.skip("the answer depends on the case rules of a Windows file system")
    observed = record.observe(name, tmp_path / "machine", monkeypatch)
    # Keep the registry write in the recording without tying it to a release.
    for call in observed["calls"]:
        if call[:2] == ["SetValueEx", "DisplayVersion"]:
            assert call[4] == dodaios.__version__
            call[4] = "<runtime version>"
    out = os.environ.get("SHELL_RECORD_OUT")
    if out:
        target = Path(out) / _file(name)
        data = json.loads(target.read_text(encoding="utf-8")) if target.is_file() else {}
        data[name] = observed
        target.write_text(
            json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        return
    recorded = record.load(_file(name))
    assert name in recorded, f"{name} has no observation in {_file(name)}"
    # A few answers are facts of the host system (how ``Exec=`` quotes a Windows-style
    # path, whether the file system ignores case); those keep a second observation,
    # taken on Linux, under ``<name>@posix``.
    key = f"{name}{POSIX}" if os.name != "nt" and f"{name}{POSIX}" in recorded else name
    assert observed == recorded[key]


def test_no_observation_is_left_without_a_scenario() -> None:
    for file in set(FILES.values()):
        path = record.HERE / file
        if path.is_file():
            keys = json.loads(path.read_text(encoding="utf-8"))
            names = {key.removesuffix(POSIX) for key in keys}
            stale = names - set(record.SCENARIOS)
            assert not stale, f"{file} holds observations of scenarios that no longer exist"
