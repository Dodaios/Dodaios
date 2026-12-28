"""Direct tests for git checkpoint ref segment cleaning."""

import pytest

from dodaios.agentic_ide.turn_checkpoints import safe_ref_segment


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("sess-1", "sess-1"),
        ("Turn_2", "Turn_2"),
        ("a/b", "a-b"),
        ("feat/../x", "feat-x"),
        ("name.lock", "name-lock"),
        ("Turn 1: fix", "Turn-1-fix"),
        ("abc.", "abc"),
        ("/abc/", "abc"),
        ("..", "item"),
        ("", "item"),
        ("  ", "item"),
    ],
)
def test_safe_ref_segment(text: str, expected: str) -> None:
    assert safe_ref_segment(text) == expected


def test_safe_ref_segment_uses_custom_fallback() -> None:
    assert safe_ref_segment("..", "session") == "session"
