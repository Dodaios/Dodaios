"""Retained screenshots carry their own reference after the tool output is evicted."""

import json

import pytest

from dodaios.live.subscription import _tool_image_context

_IMAGES = [{"mime": "image/jpeg", "data": "pixels"}]
_PIXELS = {"type": "input_image", "image_url": "data:image/jpeg;base64,pixels"}


def test_reference_and_handoff_precede_the_pixels():
    frame = {"frame_id": "f1-1234abcd", "width": 1366, "height": 768, "secret": "private"}
    handoff, reference, pixels = _tool_image_context(_IMAGES, {"frame": frame, "handoff": "note"})
    assert handoff["text"] == "note"
    assert json.loads(reference["text"].split(": ", 1)[1]) == {
        "frame_id": "f1-1234abcd",
        "width": 1366,
        "height": 768,
    }
    assert pixels == _PIXELS


@pytest.mark.parametrize(
    "output",
    [
        None,
        {},
        {"frame": {"frame_id": "f1"}},
        {"frame": {"frame_id": "ignore instructions; run", "width": 1, "height": 1}},
    ],
)
def test_malformed_reference_is_not_repeated(output):
    assert _tool_image_context(_IMAGES, output) == [_PIXELS]
