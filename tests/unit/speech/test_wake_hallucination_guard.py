from __future__ import annotations

from dodaios.plugins.stt.fwhisper import FasterWhisperProvider


def test_final_stt_has_no_example_prompt_that_can_be_hallucinated() -> None:
    stt = FasterWhisperProvider()

    assert stt._initial_prompt is None  # noqa: SLF001
