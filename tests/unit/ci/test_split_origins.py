"""A file split out of another gets at least every CI lane and every test of its origin.

The map lives in ``scripts/ci/_split_origins.py`` and is read by the lane classifier, the
agent-runtime suite and the test selector. The real-tree test compares lanes AND selected
tests for every mapped pair, every ``x.py`` -> ``x/`` / ``x_parts/`` pair and every route
package, and fails when a mapped path or its origin no longer exists.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
CI = ROOT / "scripts" / "ci"
sys.path.insert(0, str(CI))
sys.path.insert(0, str(ROOT))

import _route_sources  # noqa: E402
import _split_origins  # noqa: E402


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, CI / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _lanes(classify, path: str) -> set[str]:
    return {lane for lane, on in classify.classify([path]).items() if on}


@pytest.fixture(scope="module")
def suite():
    tracked = (
        subprocess.run(["git", "ls-files", "tests"], cwd=ROOT, capture_output=True, check=True)
        .stdout.decode()
        .splitlines()
    )
    tests = [t for t in tracked if Path(t).name.startswith("test_") and t.endswith(".py")]
    texts = {t: (ROOT / t).read_text(encoding="utf-8-sig", errors="replace") for t in tests}
    return tests, texts


def _pairs() -> list[tuple[str, str]]:
    """(origin, split-out file) for every mapped, rule-covered and route-package pair."""
    pairs: set[tuple[str, str]] = set()
    for key, origin in _split_origins.ORIGINS.items():
        if key.endswith("/"):
            folder = ROOT / key
            members = [p.relative_to(ROOT).as_posix() for p in folder.rglob("*.py")]
        else:
            members = [key] if (ROOT / key).is_file() else []
        pairs.update((origin, m) for m in members if m != origin)
    web = ROOT / "dodaios" / "ui" / "web"
    for stem, files in _route_sources.route_units(web).items():
        facade = f"dodaios/ui/web/{stem}/__init__.py"
        if len(files) > 1 or files[0].name == "__init__.py":
            pairs.update(
                (facade, f.relative_to(ROOT).as_posix()) for f in files if f.name != "__init__.py"
            )
    return sorted(pairs)


def test_every_mapped_path_and_origin_exists() -> None:
    assert _split_origins.missing_entries(ROOT) == []


def test_a_missing_mapped_path_is_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(_split_origins.ORIGINS, "dodaios/a/part.py", "dodaios/a/whole.py")
    gone = _split_origins.missing_entries(tmp_path)
    assert "dodaios/a/part.py" in gone and "dodaios/a/whole.py" in gone


def test_every_split_out_file_lights_the_lanes_and_selects_the_tests_of_its_origin(suite) -> None:
    classify = _load("classify_changes")
    select = _load("select_tests")
    tests, texts = suite
    pairs = _pairs()
    assert len(pairs) > 40
    failures: list[str] = []
    for origin, member in pairs:
        missing_lanes = _lanes(classify, origin) - _lanes(classify, member)
        _, of_origin = select.select([origin], tests, texts)
        _, of_member = select.select([member], tests, texts)
        lost = set(of_origin) - set(of_member)
        if missing_lanes or lost:
            failures.append(
                f"{member}: lanes lost {sorted(missing_lanes)},"
                f" tests lost {len(lost)} of {len(of_origin)}"
            )
    assert not failures, "\n".join(failures[:20])


# ------------------------------------------------------------------ planted cases


def test_origins_of_follows_the_map_and_the_route_package_rule(tmp_path: Path) -> None:
    origins = _split_origins.origins_of
    assert origins("dodaios/ui/desktop_boot.py") == ["dodaios/ui/desktop_app.py"]
    assert origins("dodaios/commands/defs/skills.py") == ["dodaios/commands/registry.py"]
    assert origins("dodaios\\speech\\pipeline_parts\\wake.py") == ["dodaios/speech/pipeline.py"]
    assert origins("dodaios/other/module.py") == []
    (tmp_path / "dodaios/ui/web").mkdir(parents=True)
    (tmp_path / "dodaios/ui/web/old_routes.py").write_text("", encoding="utf-8")
    assert origins("dodaios/ui/web/old_routes/sub.py", tmp_path) == ["dodaios/ui/web/old_routes.py"]
    assert origins("dodaios/ui/web/new_routes/sub.py", tmp_path) == [
        "dodaios/ui/web/new_routes/__init__.py"
    ]


def test_classify_lights_the_updater_lane_for_the_file_split_out_of_the_desktop_app() -> None:
    classify = _load("classify_changes")
    assert classify.classify(["dodaios/ui/desktop_app.py"])["updater"]
    assert classify.classify(["dodaios/ui/desktop_boot.py"])["updater"]
    assert classify.classify(["dodaios/speech/realtime_session_runner.py"])["macos_desktop"]


def test_the_runtime_suite_touches_the_parts_of_a_listed_file() -> None:
    suite_module = _load("agent_runtime_suite")
    assert suite_module.touches("dodaios/agent_chat/service.py")
    assert suite_module.touches("dodaios/agent_chat/service_parts/events.py")


def test_select_applies_the_file_name_rule_to_the_origin_too() -> None:
    select = _load("select_tests")
    tests = ["tests/unit/speech/test_pipeline_wake.py", "tests/unit/x/test_unrelated.py"]
    tests += [f"tests/unit/y/test_n{i}.py" for i in range(60)]
    texts = {t: "" for t in tests}
    _mode, chosen = select.select(["dodaios/speech/pipeline_parts/wake.py"], tests, texts)
    assert "tests/unit/speech/test_pipeline_wake.py" in chosen
    more = ["tests/unit/ui/test_desktop_app_x.py", *tests]
    _mode, chosen = select.select(["dodaios/ui/desktop_boot.py"], more, {t: "" for t in more})
    assert "tests/unit/ui/test_desktop_app_x.py" in chosen


def test_select_matches_test_names_for_a_package_init() -> None:
    select = _load("select_tests")
    wanted = "tests/integration/test_settings_routes.py"
    tests = [wanted] + [f"tests/unit/y/test_n{i}.py" for i in range(60)]
    texts = {t: "" for t in tests}
    _mode, chosen = select.select(["dodaios/ui/web/settings_routes/__init__.py"], tests, texts)
    assert wanted in chosen
    _mode, chosen = select.select(["tests/settings_routes/__init__.py"], tests, texts)
    assert wanted not in chosen
