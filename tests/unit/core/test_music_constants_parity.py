"""Parity test for the layers that share the music-settings vocabulary (BUG-008 class).

1. ``dodaios/core/music_constants.py``       — the Python tuples (source of truth)
2. ``dodaios/core/config.py::MusicConfig``  — the Pydantic Literals (asserted at import)
3. ``dodaios/ui/web/settings_routes.py``    — the accepted set the route answers

A drift shows up here as one failing test instead of a Pydantic
``literal_error`` on load or a 400 on a valid value.
"""
from __future__ import annotations

from typing import get_args

from dodaios.core.config import MusicConfig
from dodaios.core.music_constants import MUSIC_PLAYBACK_MODES, MUSIC_SERVICES


def test_python_literals_match_the_tuples() -> None:
    fields = MusicConfig.model_fields
    assert set(get_args(fields["preferred_service"].annotation)) == set(MUSIC_SERVICES)
    assert set(get_args(fields["playback"].annotation)) == set(MUSIC_PLAYBACK_MODES)


def test_route_accepts_exactly_the_tuples() -> None:
    from dodaios.ui.web import settings_routes

    assert set(settings_routes.MUSIC_SERVICES) == set(MUSIC_SERVICES)
    assert set(settings_routes.MUSIC_PLAYBACK_MODES) == set(MUSIC_PLAYBACK_MODES)
