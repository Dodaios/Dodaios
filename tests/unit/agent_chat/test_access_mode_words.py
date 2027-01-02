"""The menu says in every interface language what a mode in which nothing asks also does."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dodaios.agent_chat.permissions import _LADDERS, is_bypass, permission_modes

LOCALES = Path(__file__).parents[3] / "dodaios/ui/web/frontend/src/i18n/locales/access_modes"
WORDS = {
    path.stem: json.loads(path.read_text(encoding="utf-8"))["access_modes"]
    for path in LOCALES.glob("*.json")
}


def test_every_interface_language_has_the_same_modes() -> None:
    assert set(WORDS) == {"de", "en", "es", "pt", "zh"}
    offered = {m.text_key for runner in _LADDERS for m in permission_modes(runner)} - {""}
    for language, words in WORDS.items():
        assert set(words) == offered, language
        assert all(words.values()), language


@pytest.mark.parametrize("runner", _LADDERS)
def test_a_mode_without_questions_is_worded_for_the_menu_and_no_other_is(runner: str) -> None:
    for mode in permission_modes(runner):
        assert bool(mode.text_key) is is_bypass(runner, mode.id), mode.id
        if mode.text_key:
            assert WORDS["en"][mode.text_key] == mode.description
