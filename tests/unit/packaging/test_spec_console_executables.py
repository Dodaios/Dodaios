"""``dodaios.spec`` builds the launcher and the console CLI under their names and earlier names.

The frozen build ships four executables in one folder: the windowed launcher
(``DodaiosApp``) and the same windowed program once more as ``PersonalJarvis``,
which taskbar pins and logon tasks of earlier releases start, the console
command (``dodaios``) and the same console program once more as ``jarvis``,
which scripts and shell history still call. This runs the real
spec with stand-in PyInstaller names and checks the targets it declares, for
every OS the spec is built on.
"""

from __future__ import annotations

import shutil
import sys
import types
from pathlib import Path

import pytest

from dodaios.core import branding

REPO_ROOT = Path(__file__).resolve().parents[3]
SPEC_PATH = REPO_ROOT / "packaging" / "dodaios.spec"


def _exec_spec(
    monkeypatch: pytest.MonkeyPatch, root: Path, platform: str
) -> list[tuple[str, tuple[object, ...], dict[str, object]]]:
    """Run the real spec for ``platform``; return every build call in order."""
    calls: list[tuple[str, tuple[object, ...], dict[str, object]]] = []

    def recorder(name: str):
        def _call(*args: object, **kwargs: object) -> types.SimpleNamespace:
            calls.append((name, args, kwargs))
            return types.SimpleNamespace(
                target=name,
                name=kwargs.get("name"),
                pure=[],
                zipped_data=[],
                scripts=[],
                binaries=[],
                zipfiles=[],
                datas=[],
            )

        return _call

    hooks = types.ModuleType("PyInstaller.utils.hooks")
    hooks.collect_data_files = lambda *a, **k: []  # type: ignore[attr-defined]
    hooks.collect_dynamic_libs = lambda *a, **k: []  # type: ignore[attr-defined]
    hooks.collect_submodules = lambda *a, **k: []  # type: ignore[attr-defined]
    hooks.copy_metadata = lambda *a, **k: []  # type: ignore[attr-defined]
    # The Windows version resource: any structure the spec asks for is recorded.
    versioninfo = types.ModuleType("PyInstaller.utils.win32.versioninfo")
    versioninfo.__getattr__ = lambda kind: (  # type: ignore[method-assign]
        lambda *args, **kwargs: types.SimpleNamespace(kind=kind, args=args, kwargs=kwargs)
    )
    for name, module in (
        ("PyInstaller", types.ModuleType("PyInstaller")),
        ("PyInstaller.utils", types.ModuleType("PyInstaller.utils")),
        ("PyInstaller.utils.hooks", hooks),
        ("PyInstaller.utils.win32", types.ModuleType("PyInstaller.utils.win32")),
        ("PyInstaller.utils.win32.versioninfo", versioninfo),
        # The spec probes these optional packages with __import__; stand-ins keep
        # a real (possibly platform-specific) import from running under a fake OS.
        ("webview", types.ModuleType("webview")),
        ("pystray", types.ModuleType("pystray")),
        ("PIL", types.ModuleType("PIL")),
    ):
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(sys, "platform", platform)

    spec_file = root / "packaging" / "dodaios.spec"
    namespace: dict[str, object] = {"SPECPATH": str(spec_file.parent), "__file__": str(spec_file)}
    for builtin in ("Analysis", "PYZ", "EXE", "COLLECT", "BUNDLE"):
        namespace[builtin] = recorder(builtin)
    source = (root / "packaging" / "dodaios.spec").read_text(encoding="utf-8")
    exec(compile(source, str(root / "packaging" / "dodaios.spec"), "exec"), namespace)  # noqa: S102
    return calls


@pytest.fixture
def spec_root(tmp_path: Path) -> Path:
    """A minimal checkout: the real spec and the files it reads by path."""
    root = tmp_path / "checkout"
    (root / "dodaios" / "core").mkdir(parents=True)
    (root / "dodaios" / "__init__.py").write_text('__version__ = "9.9.9"\n', encoding="utf-8")
    shutil.copy2(
        REPO_ROOT / "dodaios" / "core" / "macos_privacy_strings.py",
        root / "dodaios" / "core" / "macos_privacy_strings.py",
    )
    (root / "packaging").mkdir()
    shutil.copy2(SPEC_PATH, root / "packaging" / "dodaios.spec")
    # The notice collector walks every installed distribution, which has
    # nothing to do with the executables under test: a stand-in with the same
    # entry point keeps this file about the build targets (and fast).
    helper_dir = root / "scripts" / "packaging"
    helper_dir.mkdir(parents=True)
    (helper_dir / "native_notices.py").write_text(
        "def collect_native_notices(*_args, **_kwargs):\n    return []\n", encoding="utf-8"
    )
    return root


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
def test_the_freeze_ships_the_console_program_under_both_names(
    monkeypatch: pytest.MonkeyPatch, spec_root: Path, platform: str
) -> None:
    calls = _exec_spec(monkeypatch, spec_root, platform)

    analysis = next(kwargs for name, _args, kwargs in calls if name == "Analysis")
    notices = {Path(file).name for file, dest in analysis["datas"] if dest == "external-licenses"}
    assert notices == {"THIRD_PARTY_NOTICES.txt", "inventory.json"}

    executables = [kwargs for name, _args, kwargs in calls if name == "EXE"]
    built = [(kwargs["name"], kwargs["console"]) for kwargs in executables]
    gui = Path(branding.WINDOWS_BRANDED_LAUNCHER_FILE_NAME).stem
    legacy_gui = Path(branding.LEGACY_WINDOWS_BRANDED_LAUNCHER_FILE_NAMES[0]).stem
    assert built == [
        (gui, False),
        # The windowed launcher under its earlier name: pins, logon tasks and
        # shortcuts of earlier releases start that file.
        (legacy_gui, False),
        (branding.CLI_COMMAND_NAME, True),
        (branding.LEGACY_CLI_COMMAND_NAMES[0], True),
    ]
    # One folder holds all of them: no two names may differ by case alone.
    folded = [str(name).casefold() for name, _console in built]
    assert len(set(folded)) == len(folded)

    # Every executable is collected into the one bundle, the launcher first.
    collect = next(args for name, args, _kwargs in calls if name == "COLLECT")
    collected = [item.name for item in collect if getattr(item, "target", None) == "EXE"]
    assert collected == [name for name, _console in built]

    # The two builds of each program differ in nothing but their name.
    for new, legacy in ((executables[0], executables[1]), (executables[2], executables[3])):
        assert {k: v for k, v in new.items() if k != "name"} == {
            k: v for k, v in legacy.items() if k != "name"
        }


def test_the_macos_bundle_still_launches_the_windowed_executable(
    monkeypatch: pytest.MonkeyPatch, spec_root: Path
) -> None:
    calls = _exec_spec(monkeypatch, spec_root, "darwin")

    bundle = next(kwargs for name, _args, kwargs in calls if name == "BUNDLE")
    assert bundle["info_plist"]["CFBundleExecutable"] == branding.MACOS_EXECUTABLE_NAME
    # The last collected executable is a console one; the bundle must say it
    # is a windowed app all the same.
    assert bundle["info_plist"]["LSBackgroundOnly"] is False


def test_frozen_cache_probe_can_read_the_whisper_alias_table(monkeypatch, spec_root):
    calls = _exec_spec(monkeypatch, spec_root, "win32")
    analysis = next(kwargs for name, _args, kwargs in calls if name == "Analysis")
    assert analysis["module_collection_mode"]["faster_whisper.utils"] == "pyz+py"


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
def test_the_paths_the_analysis_names_are_absolute_and_exist(
    monkeypatch: pytest.MonkeyPatch, spec_root: Path, platform: str
) -> None:
    """The spec moved to packaging/ and its entry script did not follow (#2034).

    PyInstaller resolves a relative script or data file against the folder of
    the spec, but a relative hook or import path against the working directory.
    Absolute paths read the same in both, so the spec uses nothing else. The
    installers are built once a day, not on a pull request; this is the check a
    pull request gets.

    It covers what the spec names one by one. The folders it sweeps for files
    (assets, profiles, conductor) are empty in the minimal checkout.
    """
    calls = _exec_spec(monkeypatch, spec_root, platform)
    args, kwargs = next((a, k) for name, a, k in calls if name == "Analysis")
    scripts = args[0]
    assert isinstance(scripts, list)

    sources = [
        Path(str(source))
        for source in (
            *scripts,
            *kwargs["pathex"],
            *kwargs["hookspath"],
            *kwargs["runtime_hooks"],
            *(source for source, _target in kwargs["datas"]),
        )
    ]
    assert [source.as_posix() for source in sources if not source.is_absolute()] == []

    # The interpreter notice comes from the actual build environment.
    for source, target in kwargs["datas"]:
        if target == "licenses/cpython":
            runtime_notice = Path(source)
            assert runtime_notice.is_file()
            assert runtime_notice.name == "LICENSE.txt"
            sources.remove(runtime_notice)
    named = [source.relative_to(spec_root) for source in sources]
    assert named[: len(scripts)] == [Path("dodaios/__main__.py")]

    # The build scripts seed jarvis.toml from this example right before the freeze.
    seeded = {Path("jarvis.toml"): Path("docs/examples/dodaios.toml.example")}
    missing = [
        path.as_posix() for path in named if not (REPO_ROOT / seeded.get(path, path)).exists()
    ]
    assert missing == []
