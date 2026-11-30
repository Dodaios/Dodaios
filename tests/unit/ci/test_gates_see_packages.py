"""The gates that find code by file name also see the packages code was split into.

A gate that globbed ``*_routes.py`` or listed ``x.py`` stopped seeing an area the day it
became a package. Each test plants a violation in a package module of a temp tree and fails
if the gate misses it; the list tests fail when an explicitly listed path no longer exists.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
CI = ROOT / "scripts" / "ci"
sys.path.insert(0, str(CI))
sys.path.insert(0, str(ROOT))

import _route_sources  # noqa: E402


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, CI / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _web(tmp_path: Path) -> Path:
    web = tmp_path / "dodaios" / "ui" / "web"
    web.mkdir(parents=True)
    return web


# ------------------------------------------------------------------ route sources


def test_route_sources_include_packages_and_refuse_an_empty_tree(tmp_path: Path) -> None:
    web = _web(tmp_path)
    with pytest.raises(RuntimeError):
        _route_sources.route_sources(web)
    _write(web / "one_routes.py", "x = 1\n")
    _write(web / "area_routes" / "__init__.py", "")
    _write(web / "area_routes" / "deep" / "leaf.py", "y = 1\n")
    _write(web / "plain.py", "z = 1\n")
    names = [p.relative_to(web).as_posix() for p in _route_sources.route_sources(web)]
    assert names == [
        "area_routes/__init__.py",
        "area_routes/deep/leaf.py",
        "one_routes.py",
    ]


def test_is_route_source_knows_modules_and_packages() -> None:
    yes = _route_sources.is_route_source
    assert yes("dodaios/ui/web/settings_routes.py")
    assert yes("dodaios/ui/web/agent_chat_routes/lead.py")
    assert yes("dodaios\\ui\\web\\agent_chat_routes\\lead.py")
    assert not yes("dodaios/ui/web/server_parts/rest.py")
    assert not yes("dodaios/ui/web/frontend/src/x.py")
    assert not yes("dodaios/other/agent_routes/lead.py")


# ------------------------------------------------------------------ async routes


def test_async_gate_finds_a_blocking_route_in_a_package_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = _load("check_async_routes")
    web = _web(tmp_path)
    _write(
        web / "area_routes" / "sub.py",
        "@router.get('/x')\nasync def blocking():\n    return 1\n",
    )
    monkeypatch.setattr(gate, "_REPO", tmp_path)
    assert gate.scan() == {"dodaios/ui/web/area_routes/sub.py": 1}


def test_async_gate_on_the_real_tree_scans_the_agent_chat_package() -> None:
    gate = _load("check_async_routes")
    scanned = {
        p.relative_to(ROOT).as_posix()
        for p in _route_sources.route_sources(gate._REPO / "dodaios" / "ui" / "web")
    }
    assert "dodaios/ui/web/agent_chat_routes/lead.py" in scanned


_BLOCKING = "@router.get('/x')\nasync def blocking():\n    return 1\n"


def test_changed_file_check_reports_a_new_blocking_route_in_a_package_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = _load("check_changed_baseline_gates")
    rel = "dodaios/ui/web/area_routes/sub.py"
    _write(tmp_path / rel, _BLOCKING)
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    monkeypatch.setattr(gate, "source_at_base", lambda base, path: "")
    assert gate.added_findings("base", {rel}, "async") == [f"{rel}: 1 new async finding(s)"]
    # the same route in a file that is not route code is not this gate's business
    other = "dodaios/ui/web/area_parts/sub.py"
    _write(tmp_path / other, _BLOCKING)
    assert gate.added_findings("base", {other}, "async") == []


# ------------------------------------------------------------------ danger metadata


def _danger(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    gate = _load("check_danger_metadata")
    monkeypatch.setattr(gate, "_WEB", _web(tmp_path))
    return gate


def test_danger_gate_reports_a_route_of_a_package_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = _danger(tmp_path, monkeypatch)
    web = gate._WEB
    _write(web / "area_routes" / "__init__.py", "router = APIRouter(prefix='/api/a', tags=['a'])\n")
    _write(web / "area_routes" / "sub.py", "@router.post('/restart')\ndef go():\n    pass\n")
    assert gate.unflagged_dangerous_routes() == ["area_routes/sub.py: POST /restart"]


def test_danger_gate_sees_a_marker_that_only_a_prefix_in_another_module_carries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = _danger(tmp_path, monkeypatch)
    web = gate._WEB
    _write(
        web / "area_routes" / "__init__.py", "router = APIRouter(prefix='/api/kill', tags=['a'])\n"
    )
    _write(web / "area_routes" / "sub.py", "@router.post('/now')\ndef go():\n    pass\n")
    assert gate.unflagged_dangerous_routes() == ["area_routes/sub.py: POST /now"]


def test_danger_gate_sees_a_marker_that_only_include_router_carries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = _danger(tmp_path, monkeypatch)
    web = gate._WEB
    _write(
        web / "area_routes" / "__init__.py",
        "router = APIRouter(tags=['a'])\nrouter.include_router(sub.router, prefix='/dispatch')\n",
    )
    _write(
        web / "area_routes" / "sub.py",
        "router = APIRouter()\n@router.put('/all')\ndef go():\n    pass\n",
    )
    assert gate.unflagged_dangerous_routes() == ["area_routes/sub.py: PUT /all"]


def test_danger_gate_sees_a_marker_carried_by_the_servers_include_router(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = _danger(tmp_path, monkeypatch)
    web = gate._WEB
    _write(
        web / "one_routes.py",
        "router = APIRouter(tags=['a'])\n@router.post('/now')\ndef go():\n    pass\n",
    )
    _write(
        web / "server_parts" / "mount.py",
        "from ..one_routes import router as one\napp.include_router(one, prefix='/api/secret')\n",
    )
    assert gate.unflagged_dangerous_routes() == ["one_routes.py: POST /now"]


_POST_X = "router = APIRouter()\n@router.post('/x')\ndef go():\n    pass\n"


def test_danger_gate_joins_an_include_router_prefix_with_the_router_prefix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The marker '/config/set' exists only once two prefixes (and the path) are joined."""
    gate = _danger(tmp_path, monkeypatch)
    web = gate._WEB
    _write(
        web / "area_routes" / "__init__.py",
        "router = APIRouter(prefix='/api/config', tags=['a'])\n"
        "router.include_router(sub.router, prefix='/set')\n",
    )
    _write(web / "area_routes" / "sub.py", _POST_X)
    assert gate.unflagged_dangerous_routes() == ["area_routes/sub.py: POST /x"]


def test_danger_gate_joins_the_servers_include_prefix_with_the_router_prefix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = _danger(tmp_path, monkeypatch)
    web = gate._WEB
    _write(
        web / "one_routes.py",
        "router = APIRouter(prefix='/set', tags=['a'])\n@router.put('/x')\ndef go():\n    pass\n",
    )
    _write(
        web / "server_parts" / "mount.py",
        "from ..one_routes import router as one\napp.include_router(one, prefix='/config')\n",
    )
    assert gate.unflagged_dangerous_routes() == ["one_routes.py: PUT /x"]


def test_danger_gate_accepts_a_flagged_route_in_a_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = _danger(tmp_path, monkeypatch)
    web = gate._WEB
    _write(web / "area_routes" / "__init__.py", "router = APIRouter(prefix='/api/a', tags=['a'])\n")
    _write(
        web / "area_routes" / "sub.py",
        "@router.post('/restart', openapi_extra={'x-jarvis-dangerous': True})\n"
        "def go():\n    pass\n",
    )
    assert gate.unflagged_dangerous_routes() == []


def test_static_danger_scan_matches_the_paths_the_real_routers_serve() -> None:
    """Every mutating dangerous route the routers really serve is one the static scan found."""
    import importlib

    from fastapi.routing import APIRoute, iter_route_contexts

    gate = _load("check_danger_metadata")
    static = {(e.method.upper(), e.path): e for e in gate.mutating_routes() if e.dangerous}
    seen = 0
    for stem in ("settings_routes", "agentic_ide_routes", "agent_chat_routes"):
        module = importlib.import_module(f"dodaios.ui.web.{stem}")
        for ctx in iter_route_contexts(module.router.routes):
            if not isinstance(ctx.original_route, APIRoute):
                continue
            for method in set(ctx.methods or ()) & {"POST", "PUT", "PATCH"}:
                full = ctx.path.lower()
                if any(marker in full for marker in gate.DANGEROUS_MARKERS):
                    seen += 1
                    literal = ctx.original_route.path
                    assert any(m == method and full.endswith(p.lower()) for (m, p) in static), (
                        f"static scan missed {method} {full} ({literal})"
                    )
                    entry = next(
                        e
                        for (m, p), e in static.items()
                        if m == method and full.endswith(p.lower())
                    )
                    assert entry.flagged == bool(
                        ctx.openapi_extra and ctx.openapi_extra.get(gate.FLAG)
                    )
    assert seen, "no dangerous mutating route found to compare"


# ------------------------------------------------------------------ cli coverage


def _cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    gate = _load("check_cli_coverage")
    web = _web(tmp_path)
    _write(web / "server.py", "")
    monkeypatch.setattr(gate, "_WEB", web)
    monkeypatch.setattr(gate, "_SERVER", web / "server.py")
    monkeypatch.setattr(gate, "_SERVER_PARTS", web / "server_parts")
    return gate, web


def test_cli_gate_sees_an_unmounted_and_an_untagged_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate, web = _cli(tmp_path, monkeypatch)
    _write(web / "area_routes" / "__init__.py", "router = APIRouter(prefix='/api/a')\n")
    _write(web / "area_routes" / "sub.py", "router = APIRouter()\n")
    assert gate.route_modules() == ["area_routes"]
    assert gate.unmounted_modules() == ["area_routes"]
    assert gate.untagged_modules() == ["area_routes"]
    _write(web / "server.py", "from .area_routes import router\n")
    _write(
        web / "area_routes" / "__init__.py",
        "router = APIRouter(prefix='/api/a', tags=['a'])\nrouter.include_router(sub.router)\n",
    )
    assert gate.unmounted_modules() == []
    assert gate.untagged_modules() == []


def test_cli_gate_reports_a_package_whose_facade_defines_no_router(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate, web = _cli(tmp_path, monkeypatch)
    _write(web / "area_routes" / "__init__.py", "from .sub import router\n")
    _write(web / "area_routes" / "sub.py", "router = APIRouter(prefix='/api/a')\n")
    assert gate.untagged_modules() == ["area_routes"]
    assert "has no tagged facade router" in gate.untagged_details()[0]
    # a tagged router of its own makes the same layout acceptable
    _write(web / "area_routes" / "sub.py", "router = APIRouter(prefix='/api/a', tags=['a'])\n")
    assert gate.untagged_modules() == []


def test_cli_gate_reports_an_untagged_sub_router_that_the_facade_does_not_include(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate, web = _cli(tmp_path, monkeypatch)
    _write(
        web / "area_routes" / "__init__.py",
        "router = APIRouter(prefix='/api/a', tags=['a'])\nrouter.include_router(inc.router)\n",
    )
    _write(web / "area_routes" / "inc.py", "router = APIRouter()\n")
    _write(web / "area_routes" / "stray.py", "router = APIRouter()\n")
    assert gate.untagged_details() == [
        "area_routes/stray.py: an untagged APIRouter(...) is not included in a tagged facade router"
    ]
    _write(web / "area_routes" / "stray.py", "router = APIRouter(tags=['own'])\n")
    assert gate.untagged_details() == []


def test_cli_gate_accepts_the_real_route_packages() -> None:
    gate = _load("check_cli_coverage")
    assert gate.untagged_details() == []


# ------------------------------------------------------------------ listed paths


def _listed():
    classify = _load("classify_changes")
    files: dict[str, set[str]] = {}
    prefixes: dict[str, tuple[str, ...]] = {}
    for name in dir(classify):
        value = getattr(classify, name)
        if name.startswith("_PY_IRRELEVANT"):
            continue  # paths that switch a lane OFF; they may name trees a checkout lacks
        if name.endswith("_FILES") and isinstance(value, set | frozenset):
            files[name] = set(value)
        if name.endswith("_PREFIXES") and isinstance(value, tuple):
            prefixes[name] = value
    return classify, files, prefixes


def test_every_listed_path_of_the_lane_classifier_still_exists() -> None:
    _classify, files, prefixes = _listed()
    gone: list[str] = []
    for name, entries in files.items():
        gone += [f"{name}: {p}" for p in _route_sources.missing_paths(ROOT, entries)]
    for name, entries in prefixes.items():
        gone += [f"{name}: {p}" for p in _route_sources.missing_paths(ROOT, (), entries)]
    assert not gone, f"listed paths that no longer exist: {gone}"


def test_every_listed_path_of_the_runtime_suite_still_exists() -> None:
    suite = _load("agent_runtime_suite")
    gone = _route_sources.missing_paths(ROOT, suite.FILES, suite.PREFIXES)
    assert not gone, f"listed paths that no longer exist: {gone}"


def test_missing_paths_names_a_vanished_entry(tmp_path: Path) -> None:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "kept.py").write_text("", encoding="utf-8")
    (tmp_path / "split").mkdir()
    assert _route_sources.missing_paths(tmp_path, {"pkg/kept.py", "split.py", "gone.py"}) == [
        "gone.py"
    ]
    assert _route_sources.missing_paths(tmp_path, (), ("pkg/", "nope/")) == ["nope/"]


def test_every_file_split_into_a_package_triggers_at_least_its_lanes() -> None:
    """Each package module of a listed file must light every lane the file itself lights."""
    classify, files, _prefixes = _listed()
    suite = _load("agent_runtime_suite")
    entries = sorted({e for group in files.values() for e in group} | set(suite.FILES))
    checked = 0
    for entry in entries:
        for sibling in _route_sources.split_siblings(entry):
            folder = ROOT / sibling
            if not folder.is_dir():
                continue
            want = {k for k, v in classify.classify([entry]).items() if v}
            for module in sorted(folder.rglob("*.py")):
                rel = module.relative_to(ROOT).as_posix()
                got = {k for k, v in classify.classify([rel]).items() if v}
                assert want <= got, f"{rel} lights {sorted(got)}, {entry} lights {sorted(want)}"
                checked += 1
    assert checked


def test_a_route_package_module_lights_the_cli_lane() -> None:
    classify = _load("classify_changes")
    assert classify.classify(["dodaios/ui/web/agent_chat_routes/lead.py"])["cli"] is True


def test_a_listed_file_lights_its_lanes_for_a_package_planted_beside_it() -> None:
    classify = _load("classify_changes")
    assert classify._any(["dodaios/ui/web/launcher/part.py"], files={"dodaios/ui/web/launcher.py"})
    assert classify._any(
        ["dodaios/speech/pipeline_parts/x.py"], files={"dodaios/speech/pipeline.py"}
    )
    assert not classify._any(
        ["dodaios/ui/web/launcher_other/x.py"], files={"dodaios/ui/web/launcher.py"}
    )


# ------------------------------------------------------------------ test selection


def test_a_change_inside_a_split_package_selects_the_tests_of_its_facade() -> None:
    select = _load("select_tests")
    text = {"tests/unit/x/test_facade.py": "from dodaios.ui.web import agent_chat_routes\n"}
    tests = ["tests/unit/x/test_facade.py", "tests/unit/x/test_other.py"] + [
        f"t{i}" for i in range(40)
    ]
    texts = {**text, "tests/unit/x/test_other.py": "nothing\n"}
    mode, chosen = select.select(["dodaios/ui/web/agent_chat_routes/lead.py"], tests, texts)
    assert mode == "selected"
    assert "tests/unit/x/test_facade.py" in chosen
    assert "tests/unit/x/test_other.py" not in chosen
