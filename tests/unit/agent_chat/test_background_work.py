"""Tests for removing unsupported background-work promises."""

import pytest

from dodaios.agent_chat.background_work import without_background_promises


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (
            "Found 3 issues. I'll check again tomorrow. Done.",
            "Found 3 issues.\nDone.",
        ),
        ("Nothing promised here.", "Nothing promised here."),
        ("I'll check again tomorrow", ""),
    ],
    ids=["keeps-findings", "preserves-text-without-promises", "removes-entire-promise"],
)
def test_without_background_promises(response: str, expected: str) -> None:
    assert without_background_promises(response) == expected
