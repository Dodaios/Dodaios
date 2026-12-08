"""Tests for ``scripts/health_report.py`` on a tiny fixture tree."""

from __future__ import annotations

import ast
import importlib.util
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "health_report.py"
_spec = importlib.util.spec_from_file_location("health_report", SCRIPT)
hr = importlib.util.module_from_spec(_spec)
sys.modules["health_report"] = hr
_spec.loader.exec_module(hr)


def test_read_text_strips_bom_so_the_file_parses(tmp_path):
    f = tmp_path / "a.py"
    f.write_bytes(b"\xef\xbb\xbfx = 1\n")
    text = hr.read_text(f)
    assert text == "x = 1\n"
    assert hr.parse(text) is not None


def test_long_functions_and_patterns():
    src = "def big():\n" + "    pass\n" * 5 + "\ndef small():\n    pass\n"
    tree = ast.parse(src)
    assert hr.long_functions({"m.py": tree}, limit=3) == [("m.py:1 big", 6)]
    code = (
        "def f():\n    global X\n    try:\n        pass\n    except Exception:\n        pass\n"
        "    try:\n        pass\n    except:\n        pass\n    y = 1  # type: ignore\n"
    )
    counts = hr.pattern_counts({"m.py": code}, {"m.py": ast.parse(code)})
    assert counts == {
        "except_exception": 1,
        "bare_except": 1,
        "type_ignore": 1,
        "global_statements": 1,
    }


def test_largest_scc_finds_the_cycle():
    edges = {("a", "b"), ("b", "c"), ("c", "a"), ("c", "d")}
    assert hr.largest_scc({"a", "b", "c", "d"}, edges) == ["a", "b", "c"]
    assert len(hr.largest_scc({"a", "b"}, {("a", "b")})) == 1


def test_package_edges_separate_module_level_from_lazy():
    core = "import dodaios.ui\n\ndef f():\n    from dodaios import brain\n"
    trees = {
        "dodaios/core/x.py": ast.parse(core),
        "dodaios/ui/__init__.py": ast.parse(""),
    }
    packages = {"core", "ui", "brain"}
    edges = hr.package_edges(trees, packages)
    assert edges["runtime"] == {("core", "ui"), ("core", "brain")}
    assert edges["module"] == {("core", "ui")}
    assert edges["type_checking"] == set()


def test_package_edges_leave_type_checking_imports_out_of_runtime():
    src = (
        "from __future__ import annotations\n"
        "from typing import TYPE_CHECKING\n"
        "import dodaios.ui\n"
        "if TYPE_CHECKING:\n"
        "    from dodaios.harness import X\n"
        "    def g():\n"
        "        from dodaios.brain import Y\n"
        "else:\n"
        "    import dodaios.voice\n"
    )
    trees = {"dodaios/core/x.py": ast.parse(src)}
    edges = hr.package_edges(trees, {"core", "ui", "harness", "brain", "voice"})
    assert edges["module"] == {("core", "ui"), ("core", "voice")}
    assert edges["runtime"] == edges["module"]
    assert edges["type_checking"] == {("core", "harness"), ("core", "brain")}


def test_package_edges_attribute_form_and_class_body():
    src = (
        "import typing\n"
        "if typing.TYPE_CHECKING:\n"
        "    import dodaios.ui\n"
        "class C:\n"
        "    import dodaios.brain\n"
        "    f = lambda: __import__('x')\n"
    )
    edges = hr.package_edges({"dodaios/core/x.py": ast.parse(src)}, {"core", "ui", "brain"})
    assert edges["module"] == {("core", "brain")}
    assert edges["type_checking"] == {("core", "ui")}


def test_comment_share_counts_comments_and_docstrings():
    src = '"""doc\nmore"""\n# c\nx = 1\n'
    out = hr.comment_share({"m.py": src}, {"m.py": ast.parse(src)})
    assert out == {"lines": 4, "comment_lines": 1, "docstring_lines": 2}


def test_tests_reading_source_and_env_names():
    src = "def test_a(tmp_path):\n    Path('dodaios/x.py').read_text()\ndef test_b():\n    pass\n"
    out = hr.tests_reading_source({"t.py": src}, {"t.py": ast.parse(src)})
    assert out == {"files": 1, "test_functions": 1}
    names = hr.env_names({"a.py": "JARVIS_A DODAIOS_B JARVIS_A"})
    assert names == {"JARVIS": ["JARVIS_A"], "DODAIOS": ["DODAIOS_B"]}


def test_collect_on_a_tiny_git_repo(tmp_path):
    (tmp_path / "dodaios" / "core").mkdir(parents=True)
    (tmp_path / "dodaios" / "ui").mkdir()
    (tmp_path / "dodaios" / "__init__.py").write_text("")
    (tmp_path / "dodaios" / "core" / "__init__.py").write_text("import dodaios.ui\n")
    (tmp_path / "dodaios" / "ui" / "__init__.py").write_text("# jarvis\nimport dodaios.core\n")
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "s.sh").write_text("echo hi\n")
    subprocess.run(["git", "-C", str(tmp_path), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)

    report = hr.collect(tmp_path, workers=1)

    assert report["dodaios_python"]["modules"] == 3
    assert report["dodaios_python"]["packages"] == 2
    assert report["import_graph"]["largest_scc_all_imports"] == 2
    assert report["import_graph"]["largest_scc_module_level"] == 2
    assert "TYPE_CHECKING" in report["import_graph"]["method"]
    assert report["import_graph"]["core_imports_upper_layers_at_module_level"] is True
    assert report["jarvis_name"]["occurrences_in_py"] == 1
    assert report["scripts_files"] == 1
    assert "Repo health" in hr.to_markdown(report)


def test_collect_reports_type_checking_cycles_separately_and_counts_modules(tmp_path):
    root = tmp_path / "dodaios"
    (root / "core").mkdir(parents=True)
    (root / "ui").mkdir()
    (root / "__init__.py").write_text("")
    (root / "core" / "__init__.py").write_text(
        "from typing import TYPE_CHECKING\nimport dodaios.helper\n"
        "if TYPE_CHECKING:\n    import dodaios.ui\n"
    )
    (root / "ui" / "__init__.py").write_text("import dodaios.core\n")
    (root / "helper.py").write_text("import dodaios.ui\n")
    subprocess.run(["git", "-C", str(tmp_path), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)

    g = hr.collect(tmp_path, workers=1)["import_graph"]

    assert g["nodes"] == 3
    assert g["largest_scc_module_level"] == 3
    assert g["largest_scc_module_level_incl_type_checking"] == 3
    assert g["edges_type_checking_only"] == 1
    assert g["core_imports_upper_layers_at_module_level"] is False


NL = chr(10)


def test_health_report_agrees_with_the_layer_gate(tmp_path):
    """One method: the module-level cycle equals the one scripts/ci/check_layers.py gates."""
    root = tmp_path / "dodaios"
    for pkg in ("a", "b", "c"):
        (root / pkg).mkdir(parents=True)
    (root / "__init__.py").write_text("")
    (root / "a" / "__init__.py").write_text("import dodaios.b" + NL)
    (root / "b" / "__init__.py").write_text("import dodaios.c" + NL)
    (root / "c" / "__init__.py").write_text(
        NL.join(
            ["from typing import TYPE_CHECKING", "if TYPE_CHECKING:", "    import dodaios.a", ""]
        )
    )
    (root / "m.py").write_text("import dodaios.a" + NL)

    subprocess.run(["git", "-C", str(tmp_path), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    gate_spec = importlib.util.spec_from_file_location(
        "check_layers_for_health", SCRIPT.parent / "ci" / "check_layers.py"
    )
    gate = importlib.util.module_from_spec(gate_spec)
    sys.modules["check_layers_for_health"] = gate
    gate_spec.loader.exec_module(gate)
    size, _ = gate.largest_cycle(gate.collect_edges(tmp_path))
    g = hr.collect(tmp_path, workers=1)["import_graph"]
    assert g["largest_scc_module_level"] == size
    assert g["largest_scc_module_level_incl_type_checking"] == 3


def _git_repo(root, files: dict[str, bytes]):
    for name, data in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)


def test_collect_counts_a_function_in_a_bom_file(tmp_path):
    body = "def big():\n" + "    pass\n" * 250
    bom = b"\xef\xbb\xbf"
    _git_repo(tmp_path, {"dodaios/__init__.py": b"", "dodaios/m.py": bom + body.encode()})
    report = hr.collect(tmp_path, workers=1)
    assert report["functions_over_200_lines"]["count"] == 1


def test_collect_names_every_python_file_it_cannot_parse(tmp_path):
    import pytest

    _git_repo(
        tmp_path,
        {
            "dodaios/__init__.py": b"",
            "dodaios/ok.py": b"x = 1\n",
            "dodaios/broken.py": b"def f(:\n",
            "tests/zero.py": b"x = 1\x00\n",
        },
    )
    with pytest.raises(hr.ScanError) as info:
        hr.collect(tmp_path, workers=1)
    named = [path for path, _ in info.value.problems]
    assert named == ["dodaios/broken.py", "tests/zero.py"]


def test_main_exits_nonzero_and_prints_the_file(tmp_path, capsys, monkeypatch):
    _git_repo(tmp_path, {"dodaios/__init__.py": b"", "dodaios/broken.py": b"def f(:\n"})
    monkeypatch.setattr(hr, "__file__", str(tmp_path / "scripts" / "health_report.py"))
    real = hr.collect
    monkeypatch.setattr(hr, "collect", lambda root: real(root, workers=1))
    assert hr.main([]) == 1
    err = capsys.readouterr().err
    assert "dodaios/broken.py" in err and "not scanned" in err
