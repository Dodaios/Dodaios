from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.skills import prefs
from dodaios.skills.registry import SkillRegistry
from dodaios.skills.runner import SkillRunner
from dodaios.skills.skill_context import SkillContext, set_skill_context
from dodaios.ui.web.skills_routes import router
from tests.unit.brain.test_skill_forced_turn import _make_manager
from tests.unit.brain.test_skill_relevance_routing import FIRE_UTTERANCE, FOCUS_TAGS, _write_skill


async def test_a_disabled_skill_stops_capturing_at_once(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = tmp_path / "skills"
    _write_skill(root, "focus", tags=FOCUS_TAGS)
    for i in range(6):
        _write_skill(root, f"filler-{i}", description=f"topic{i}")
    skills = SkillRegistry(root, state_prefs_loader=prefs.load_state_overrides)
    skills.reload_sync()
    app = FastAPI()
    app.state.skill_registry = skills
    app.include_router(router)
    set_skill_context(SkillContext(registry=skills, runner=SkillRunner(registry=skills)))
    try:
        manager, _ = _make_manager()
        await manager.generate(FIRE_UTTERANCE)
        assert len(manager.captured_turn_contexts) == 1  # it does match while it is on
        answer = TestClient(app).post("/api/skills/focus/disable")
        assert answer.json()["state"] == "disabled"
        await manager.generate(FIRE_UTTERANCE)
        assert len(manager.captured_turn_contexts) == 1
    finally:
        set_skill_context(None)
