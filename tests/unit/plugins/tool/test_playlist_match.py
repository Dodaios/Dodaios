"""Direct unit tests for playlist name normalization and liked-songs detection (#2740)."""

from __future__ import annotations

import pytest

from dodaios.plugins.tool._playlist_match import (
    LIKED_NAMES,
    is_liked_name,
    normalize_name,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("My Running Playlist", "running"),
        ("the chill playlist", "chill"),
        ("  MY   Morning   Run   Playlist  ", "morning run"),
        ("Workout 2026", "workout 2026"),
        ("my playlist", ""),
        ("   ", ""),
        ("", ""),
        (None, ""),
        ("meine Lauf Wiedergabeliste", "lauf"),  # i18n-allow: spoken-input vocabulary
        ("mi lista jazz", "jazz"),  # i18n-allow: spoken-input vocabulary
    ],
)
def test_normalize_name_strips_filler_and_normalizes_whitespace(
    raw: str | None, expected: str
) -> None:
    assert normalize_name(raw) == expected  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "raw",
    [
        "liked songs",
        "LIKED SONGS",
        "my likes",
        "  My Liked Songs Playlist  ",
        "Favorites",
        "favourites",
        "Meine Likes",  # i18n-allow: spoken-input vocabulary
        "mis me gusta",  # i18n-allow: spoken-input vocabulary
    ],
)
def test_is_liked_name_recognizes_liked_aliases(raw: str) -> None:
    assert is_liked_name(raw) is True


def test_is_liked_name_matches_all_canonical_entries() -> None:
    for alias in LIKED_NAMES:
        assert is_liked_name(alias) is True
        assert is_liked_name(alias.upper()) is True


@pytest.mark.parametrize(
    "raw",
    [
        "running",
        "my running playlist",
        "liked jazz",
        "playlist",
        "",
        "   ",
        None,
    ],
)
def test_is_liked_name_rejects_non_liked_and_empty_inputs(raw: str | None) -> None:
    assert is_liked_name(raw) is False  # type: ignore[arg-type]
