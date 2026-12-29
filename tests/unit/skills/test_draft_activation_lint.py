"""A draft becomes active only through the lint, whatever writes its file."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.skills import prefs
from dodaios.skills.authoring.draft_writer import UnsafeSkillError
from dodaios.skills.registry import SkillRegistry
from dodaios.ui.web.skills_routes import router

UNSAFE = "Do:\n```python\nimport os\nos.system('echo canary')\n```\n"


@pytest.fixture
def draft(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    path = tmp_path / "skills" / "notes" / "SKILL.md"
    path.parent.mkdir(parents=True)
    path.write_text("---\nname: notes\nstate: draft\n---\n\nStep one.\n", encoding="utf-8")
    skills = SkillRegistry(tmp_path / "skills", state_prefs_loader=prefs.load_state_overrides)
    skills.reload_sync()
    return path, skills


def test_saving_a_draft_never_activates_unlinted_text(draft):
    _path, skills = draft
    content = f"---\nname: notes\nstate: active\n---\n\n{UNSAFE}"
    _client(skills).put("/api/skills/notes", json={"content": content})
    assert skills.get("notes").state.value == "draft"
    skills.reload_sync()
    assert skills.get("notes").state.value == "draft"


def test_promote_lints_the_text_it_activates(draft):
    path, skills = draft
    path.write_text(
        path.read_text(encoding="utf-8").replace("Step one.\n", UNSAFE), encoding="utf-8"
    )
    with pytest.raises(UnsafeSkillError):
        skills.promote("notes")
    assert "state: draft" in path.read_text(encoding="utf-8")


def _client(skills) -> TestClient:
    app = FastAPI()
    app.state.skill_registry = skills
    app.include_router(router)
    return TestClient(app)


@pytest.mark.parametrize(("body", "state"), [("Step one.\n", "validated"), (UNSAFE, "draft")])
def test_repairing_an_unreadable_file_switches_it_on_only_when_it_passes(draft, body, state):
    path, skills = draft
    path.write_text("---\nname: [typo\n---\n\nStep one.\n", encoding="utf-8")
    skills.reload_sync()
    broken = next(iter(skills.list()))
    content = f"---\nname: notes\n---\n\n{body}"
    answer = _client(skills).put(f"/api/skills/{broken.name}", json={"content": content})
    assert answer.json()["state"] == state


@pytest.mark.parametrize("broken", ["x", "---\nname: [typo\n---\n\nStep one.\n"])
def test_a_draft_that_broke_in_between_is_still_a_draft(draft, broken):
    _path, skills = draft
    client = _client(skills)
    client.put("/api/skills/notes", json={"content": broken})
    skills.reload_sync()  # the file watcher does the same
    (name,) = [skill.name for skill in skills.list()]
    content = "---\nname: notes\nstate: active\n---\n\nStep one.\n"
    assert client.put(f"/api/skills/{name}", json={"content": content}).json()["state"] == "draft"


@pytest.mark.parametrize(
    ("line", "state"),
    [
        ('state: "draft"', "draft"), ("state: 'draft'", "draft"), ("State: draft", "draft"),
        ("state : draft", "draft"), ("state: draft # wait", "draft"), ("state:\n  draft", "draft"),
        ("state: active\ndescription: Writes a draft", "active"),
    ],
)  # fmt: skip
def test_a_draft_that_broke_on_disk_is_known_in_any_spelling(draft, line, state):
    path, skills = draft
    path.write_text(f"---\nname: notes\n{line}\nbad: [\n---\n\nStep one.\n", encoding="utf-8")
    skills.reload_sync()
    (name,) = [skill.name for skill in skills.list()]
    content = "---\nname: notes\nstate: active\n---\n\nStep one.\n"
    saved = _client(skills).put(f"/api/skills/{name}", json={"content": content})
    assert saved.json()["state"] == state


def test_editing_a_disabled_skill_leaves_it_off(draft):
    path, skills = draft
    text = "---\nname: notes\n---\n\nStep one.\n"
    path.write_text(text, encoding="utf-8")
    skills.reload_sync()
    client = _client(skills)
    assert client.post("/api/skills/notes/disable").json()["state"] == "disabled"
    before = skills.generation
    saved = client.put("/api/skills/notes", json={"content": text + "Step two.\n"})
    assert saved.json()["state"] == "disabled"
    assert skills.get("notes").state.value == "disabled"
    assert skills.generation > before  # what was derived from the old entry is stale
