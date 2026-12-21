"""Reading an order for the project it is about (``place_check``)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from dodaios.agentic_ide import place_check


def _project(root: Path, name: str, folder: str = "") -> dict[str, Any]:
    path = root / (folder or name)
    path.mkdir(parents=True, exist_ok=True)
    return {"id": name.lower(), "name": name, "path": str(path)}


def _pointed(
    projects: list[dict[str, Any]], *, said: str = "", brief: str = "", named: bool = False,
    read_disk: bool = True,
) -> list[str]:
    here = projects[0]
    found = place_check.pointers(
        said=said, brief=brief, here=here["path"], here_project_id=here["id"],
        projects=projects, named=named, read_disk=read_disk,
    )
    return [pointer.project["name"] for pointer in found]


def test_a_name_is_heard_however_it_is_written(tmp_path):
    projects = [_project(tmp_path, "Dodaios"), _project(tmp_path, "Personal Jarvis")]

    for said in (
        "fix the login in Personal Jarvis",
        "fix the login in personal-jarvis",
        "fix the login in PersonalJarvis",
        "fix the login in my personal jarvis project",
    ):
        assert _pointed(projects, said=said) == ["Personal Jarvis"], said


def test_the_folder_name_is_a_name_too(tmp_path):
    projects = [_project(tmp_path, "Dodaios"), _project(tmp_path, "Shop", folder="storefront")]

    assert _pointed(projects, said="the storefront checkout is broken") == ["Shop"]


def test_a_name_inside_a_longer_project_name_is_not_that_project(tmp_path):
    projects = [_project(tmp_path, "Dodaios"), _project(tmp_path, "Dodaios Website")]

    assert _pointed(projects, said="the Dodaios website shows an old logo") == ["Dodaios Website"]
    assert _pointed(projects, said="Dodaios shows an old logo") == []


def test_naming_the_project_it_starts_in_settles_it(tmp_path):
    projects = [_project(tmp_path, "Dodaios"), _project(tmp_path, "Website")]

    assert _pointed(projects, said="copy the footer of the Website into Dodaios") == []


def test_filler_words_and_short_names_name_nothing(tmp_path):
    projects = [
        _project(tmp_path, "Dodaios"), _project(tmp_path, "My Project"), _project(tmp_path, "QA"),
    ]

    assert _pointed(projects, said="in my project the QA run fails, fix it") == []


def test_a_word_for_a_part_of_every_project_names_none(tmp_path):
    projects = [
        _project(tmp_path, "Dodaios"), _project(tmp_path, "tests"), _project(tmp_path, "Docs"),
    ]
    page = Path(projects[1]["path"]) / "suites" / "smoke.py"
    page.parent.mkdir()
    page.write_text("x\n", encoding="utf-8")

    assert _pointed(projects, said="run the tests and update the docs") == []
    # Its files still point at it.
    assert _pointed(projects, brief="Make suites/smoke.py pass on Windows.") == ["tests"]


def test_every_other_project_named_is_a_candidate(tmp_path):
    projects = [
        _project(tmp_path, "Dodaios"), _project(tmp_path, "Website"), _project(tmp_path, "Shop"),
    ]

    assert _pointed(projects, said="use the Website header in the Shop") == ["Website", "Shop"]


def test_a_named_place_is_not_questioned_by_names(tmp_path):
    projects = [_project(tmp_path, "Dodaios"), _project(tmp_path, "Website")]

    assert _pointed(projects, said="fix the Website header", named=True) == []


def test_a_path_into_another_projects_folder_points_there_without_the_disk(tmp_path):
    projects = [_project(tmp_path, "Dodaios"), _project(tmp_path, "Website")]
    brief = f"The header in {projects[1]['path']}/src/header.tsx overlaps the menu."

    assert _pointed(projects, brief=brief, named=True, read_disk=False) == ["Website"]


def test_the_project_that_holds_most_of_the_named_files_is_the_candidate(tmp_path):
    projects = [
        _project(tmp_path, "Dodaios"), _project(tmp_path, "Website"), _project(tmp_path, "Shop"),
    ]
    for project, files in ((projects[1], ("src/a.ts", "src/b.ts")), (projects[2], ("src/a.ts",))):
        for name in files:
            path = Path(project["path"]) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x\n", encoding="utf-8")

    assert _pointed(projects, brief="Merge src/a.ts and src/b.ts into one module.") == ["Website"]


def test_a_file_that_is_to_be_made_points_nowhere(tmp_path):
    projects = [_project(tmp_path, "Dodaios"), _project(tmp_path, "Website")]

    assert _pointed(projects, brief="Add the parser as src/parse/new_parser.py.") == []


def test_one_project_is_never_questioned(tmp_path):
    assert _pointed([_project(tmp_path, "Dodaios")], said="fix the Website header") == []
