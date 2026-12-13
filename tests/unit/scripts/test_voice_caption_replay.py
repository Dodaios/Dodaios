"""The offline caption comparison counts missing words and controls separately."""

import json

import pytest

from scripts.bench.voice_caption_replay import load_corpus, summary, useful, word_errors


def test_speech_errors_are_weighted_by_reference_words_and_include_lost_turns():
    def row(ref, text, delay):
        return {
            **word_errors(ref, text), "false_positive": bool(text and not ref),
            "final_ms": delay, "partial_ms": None, "relay_ms": delay,
            "paint_ms": delay, "decode_ms": 5,
        }

    report = summary([
        row("one two three four", "one too three four", 50),
        row("five", "", None),
        row("", "invented words", None),
    ])
    assert report["wer"] == 2 / 5
    assert report["missing_final"] == 1
    assert report["false_positives"] == 1
    assert report["p95"]["final_ms"] == 50
    assert report["p95"]["partial_ms"] is None


def test_partial_is_useful_only_with_a_correct_pair():
    assert useful("Open the first tab", "the first")
    assert not useful("Open the first tab", "Open tab")


def test_changed_audio_is_rejected_before_decode(tmp_path):
    manifest = tmp_path / "set.jsonl"
    (tmp_path / "clip.wav").write_bytes(b"edited")
    manifest.write_text(json.dumps({
        "id": "test", "audio": "clip.wav", "reference": "read", "sha256": "incorrect",
    }), encoding="utf-8")
    with pytest.raises(ValueError, match="checksum"):
        load_corpus(manifest)
