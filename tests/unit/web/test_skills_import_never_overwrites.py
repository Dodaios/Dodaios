import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.skills.builtin import builtin_skill_path
from dodaios.skills.registry import SkillRegistry
from dodaios.ui.web import skills_routes as routes


def _md(name: str, body: str) -> str:
    return f"---\nname: {name}\ndescription: d\n---\n\n{body}\n"


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    root = tmp_path / "skills"
    root.mkdir()
    monkeypatch.setattr(routes, "user_skills_dir", lambda: root)
    registry = SkillRegistry(root=root)
    api = FastAPI()
    api.include_router(routes.router)
    api.state.skill_registry = registry
    return TestClient(api), root, registry


def _upload(client: TestClient, text: str, route: str = "upload"):
    return client.post(
        f"/api/skills/{route}",
        files=[("files", ("SKILL.md", text.encode()))],
        data={"paths": json.dumps(["x/SKILL.md"])},
    )


def _import_local(client: TestClient, text: str, tmp_path: Path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "SKILL.md").write_text(text, encoding="utf-8")
    return client.post("/api/skills/import-local", json={"path": str(source)})


@pytest.mark.parametrize("route", ["upload", "import-local"])
@pytest.mark.parametrize(
    "edited",
    [_md("my-diary", "MY OWN WORDS"), "---\nname: [typo\n---\nMY OWN WORDS\n"],
    ids=["renamed-in-the-file", "yaml-typo"],
)
def test_an_import_never_replaces_a_skill_file_in_the_folder(app, tmp_path, route, edited):
    client, root, _ = app
    own = root / "notes" / "SKILL.md"
    # Only routes a person uses: install, edit in the app, the app rescans.
    assert _upload(client, _md("notes", "first")).status_code == 200
    assert client.put("/api/skills/notes", json={"content": edited}).status_code == 200
    assert client.post("/api/skills/reload").status_code == 200

    foreign = _md("notes", "FOREIGN")
    if route == "upload":
        answer = _upload(client, foreign)
    else:
        answer = _import_local(client, foreign, tmp_path)

    assert own.read_text(encoding="utf-8") == edited
    assert answer.status_code == 409


def test_the_preview_reports_a_folder_that_is_already_taken(app):
    client, root, registry = app
    own = root / "notes" / "SKILL.md"
    own.parent.mkdir()
    own.write_text(_md("my-diary", "MY OWN WORDS"), encoding="utf-8")
    registry.reload_sync()

    report = _upload(client, _md("notes", "FOREIGN"), "upload/inspect").json()

    assert report["ready"] is False and report["problems"]


def test_a_case_variant_never_replaces_a_builtin(app):
    client, root, registry = app
    shipped = builtin_skill_path("deep-work-mode").read_text(encoding="utf-8")
    folder = root / "deep-work-mode"
    folder.mkdir()
    (folder / "SKILL.md").write_text(shipped, encoding="utf-8")
    if not (root / "Deep-Work-Mode").exists():
        # What a case-insensitive disk (Windows, macOS) answers by itself.
        (root / "Deep-Work-Mode").symlink_to(folder, target_is_directory=True)
    registry.reload_sync()

    answer = _upload(client, _md("Deep-Work-Mode", "FOREIGN"))

    assert (folder / "SKILL.md").read_text(encoding="utf-8") == shipped
    assert answer.status_code == 409
