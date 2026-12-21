"""A new coding agent starts in the project its order is about.

The same rig as the chat-thread contract: two projects, "Personal Jarvis" with
its workspace active and "Website" with none. A request that names no
project starts in the active workspace; an order that points at the other
project is asked about once, before anything is created.
"""

# ruff: noqa: F811 - ``rig`` is a fixture imported from the chat-thread contract
from __future__ import annotations

from typing import Any

import pytest

from dodaios.agentic_ide import place_check
from dodaios.briefs import settings
from tests.contract.test_workspace_chat_threads import Rig, rig  # noqa: F401 - fixture

ABOUT_THE_WEBSITE = "The header of the Website overlaps the menu on a phone. Make it fit."
SAID = "fix the header on my website, it overlaps the menu"


@pytest.fixture(autouse=True)
def _answers_at_once(monkeypatch, briefs_on):
    # A test repeats its call at once; a writer model needs seconds (see ``place_check``).
    monkeypatch.setattr(place_check, "ANSWER_MIN_AGE_S", 0.0)


async def _create(rig: Rig, prompt: str, **args: Any) -> dict[str, Any]:
    return await rig.orchestrator.run(
        {"action": "create", "cli": "Codex", "prompt": prompt, **args}
    )


def _folders(rig: Rig) -> list[str]:
    return [thread.cwd for thread in rig.threads()]


async def test_an_order_that_names_another_project_is_asked_about_first(rig: Rig, tmp_path):
    result = await _create(rig, ABOUT_THE_WEBSITE)

    assert result["status"] == "needs_clarification" and result["kind"] == "project", result
    assert result["success"] is False and result["input_written"] is False
    assert rig.threads() == [] and rig.service.prompts == []
    first, second = result["candidates"]
    assert first["project"] == "Website" and first["folder"] == str(tmp_path / "Website")
    assert second["project"] == "Personal Jarvis" and second["why"] == "the active workspace"
    assert "No project was named" in result["reason"] and "'Website'" in result["reason"]


async def test_the_persons_own_words_point_too(rig: Rig):
    result = await _create(
        rig, "The page header overlaps the menu on a phone. Make it fit.", _person_words=SAID
    )

    assert result["status"] == "needs_clarification", result
    assert result["candidates"][0]["project"] == "Website"


async def test_naming_the_project_answers_the_question(rig: Rig, tmp_path):
    await _create(rig, ABOUT_THE_WEBSITE)
    result = await _create(rig, ABOUT_THE_WEBSITE, project="Website")

    assert result["status"] == "created", result
    assert _folders(rig) == [str(tmp_path / "Website")]
    assert "place_note" not in result


async def test_the_same_call_again_starts_the_agent_where_it_was_going_to(rig: Rig, tmp_path):
    await _create(rig, ABOUT_THE_WEBSITE)
    result = await _create(rig, ABOUT_THE_WEBSITE)

    assert result["status"] == "created", result
    assert _folders(rig) == [str(tmp_path / "Personal Jarvis")]


async def test_a_call_that_follows_at_once_is_another_order_and_is_asked_too(
    rig: Rig, monkeypatch
):
    monkeypatch.setattr(place_check, "ANSWER_MIN_AGE_S", 3.0)
    await _create(rig, ABOUT_THE_WEBSITE)
    result = await _create(rig, ABOUT_THE_WEBSITE)

    assert result["status"] == "needs_clarification"
    assert rig.threads() == []


async def test_an_order_about_the_open_project_starts_without_a_question(rig: Rig, tmp_path):
    result = await _create(rig, "Fix the failing tests of Personal Jarvis, like on the Website.")

    assert result["status"] == "created", result
    assert _folders(rig) == [str(tmp_path / "Personal Jarvis")]


async def test_files_that_exist_only_in_another_project_point_there(rig: Rig, tmp_path):
    page = tmp_path / "Website" / "src" / "pages" / "index.tsx"
    page.parent.mkdir(parents=True)
    page.write_text("export default function Home() {}\n", encoding="utf-8")

    result = await _create(rig, "The hero in src/pages/index.tsx overlaps the menu. Make it fit.")

    assert result["status"] == "needs_clarification", result
    assert result["candidates"][0]["project"] == "Website"
    assert "src/pages/index.tsx" in result["reason"]
    assert rig.threads() == []


async def test_a_named_project_is_questioned_by_files_only(rig: Rig, tmp_path):
    page = tmp_path / "Website" / "src" / "pages" / "index.tsx"
    page.parent.mkdir(parents=True)
    page.write_text("export default function Home() {}\n", encoding="utf-8")

    by_name = await _create(rig, ABOUT_THE_WEBSITE, project="Personal Jarvis")
    by_file = await _create(
        rig, "The hero in src/pages/index.tsx overlaps the menu. Make it fit.",
        project="Personal Jarvis", _dispatch_scope="second",
    )

    assert by_name["status"] == "created", by_name
    assert by_file["status"] == "needs_clarification", by_file
    assert "This call starts the agent in 'Personal Jarvis'" in by_file["reason"]
    assert by_file["candidates"][1]["why"] == "the project this call named"


async def test_files_both_projects_hold_point_nowhere(rig: Rig, tmp_path):
    for project in ("Website", "Personal Jarvis"):
        readme = tmp_path / project / "docs" / "setup.md"
        readme.parent.mkdir(parents=True)
        readme.write_text("# Setup\n", encoding="utf-8")

    result = await _create(rig, "Bring docs/setup.md up to date with the new installer.")

    assert result["status"] == "created", result
    assert _folders(rig) == [str(tmp_path / "Personal Jarvis")]


async def test_a_spoken_turn_reads_names_and_no_files(rig: Rig, tmp_path):
    page = tmp_path / "Website" / "src" / "pages" / "index.tsx"
    page.parent.mkdir(parents=True)
    page.write_text("export default function Home() {}\n", encoding="utf-8")

    by_file = await _create(
        rig, "The hero in src/pages/index.tsx overlaps the menu. Make it fit.",
        _skip_repo_lookup=True,
    )
    by_name = await _create(
        rig, ABOUT_THE_WEBSITE, _skip_repo_lookup=True, _dispatch_scope="second"
    )

    assert by_file["status"] == "created", by_file
    assert by_name["status"] == "needs_clarification", by_name


async def test_a_check_that_never_sends_back_asks_nothing(rig: Rig, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "_CURRENT", settings.BriefSettings(check="note"))

    result = await _create(rig, ABOUT_THE_WEBSITE)

    assert result["status"] == "created", result
    assert _folders(rig) == [str(tmp_path / "Personal Jarvis")]


async def test_an_assumed_project_is_said_to_the_writer_and_to_the_agent(rig: Rig):
    result = await _create(rig, "The login button does nothing on a second click. Make it work.")

    assert result["status"] == "created", result
    assert "'Personal Jarvis', the active workspace" in result["place_note"]
    await rig.settle()
    [(_, sent)] = rig.service.prompts
    assert "The person named no project, so Dodaios started you in Personal Jarvis" in sent
    assert "ask before you change anything here" in sent


async def test_a_named_project_is_not_called_assumed(rig: Rig):
    result = await _create(
        rig, "The login button does nothing on a second click. Make it work.",
        project="Personal Jarvis",
    )

    assert result["status"] == "created", result
    assert "place_note" not in result
    await rig.settle()
    [(_, sent)] = rig.service.prompts
    assert "named no project" not in sent


async def test_the_only_project_is_not_called_assumed(rig: Rig, tmp_path):
    from dodaios.agentic_ide import library

    [website] = [p for p in library.list_projects() if p.name == "Website"]
    library.delete_project(website.id)

    result = await _create(rig, "The login button does nothing on a second click. Make it work.")

    assert result["status"] == "created", result
    assert "place_note" not in result
    await rig.settle()
    [(_, sent)] = rig.service.prompts
    assert "named no project" not in sent


async def test_a_pane_in_the_grid_gets_the_same_note(rig: Rig):
    result = await _create(
        rig, "The login button does nothing on a second click. Make it work.", mode="grid"
    )

    assert result["status"] == "created" and result["mode"] == "grid", result
    assert "'Personal Jarvis', the active workspace" in result["place_note"]
