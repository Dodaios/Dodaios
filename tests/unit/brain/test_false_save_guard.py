"""Unit tests for false-save reply guard and fake-tool-marker rejection."""

from __future__ import annotations

import pytest

from dodaios.brain.false_save_guard import (
    FalseSaveCheckResult,
    ToolExecutionRecord,
    check_false_save_reply,
    strip_fake_tool_markers,
)
from dodaios.brain.output_filter import (
    check_false_save_reply as exported_check_false_save_reply,
)
from dodaios.brain.output_filter import scrub_for_voice


@pytest.mark.parametrize(
    ("reply", "language"),
    [
        ("Done! I saved this to memory for next time.", "en"),
        ("I have stored that in your memory.", "en"),
        ("Pronto, salvei na memória para futuras conversas.", "pt"),
        ("Listo, lo he guardado en tu memoria.", "es"),
        ("Ich habe das im Gedächtnis gespeichert.", "de"),  # i18n-allow: German test fixture
    ],
)
def test_flags_false_memory_save_claim_across_locales(reply: str, language: str) -> None:
    res = check_false_save_reply(reply, executed_tools=[], language=language)
    assert isinstance(res, FalseSaveCheckResult)
    assert res.flagged is True
    assert "false_memory_save_claim" in res.reasons
    assert res.honest_notice
    assert res.honest_notice in res.final_reply


def test_allows_memory_save_claim_when_memory_write_tool_succeeded() -> None:
    tools = [ToolExecutionRecord(name="remember", succeeded=True, category="memory_write")]
    res = check_false_save_reply("I saved this to memory.", executed_tools=tools)
    assert res.flagged is False
    assert res.reason == ""
    assert res.honest_notice == ""
    assert res.final_reply == "I saved this to memory."


def test_flags_memory_save_claim_when_curator_rejected_save() -> None:
    tools = [
        ToolExecutionRecord(
            name="wiki_curator",
            succeeded=False,
            category="memory_write",
            rejected=True,
            detail="duplicate entry",
        )
    ]
    res = check_false_save_reply("I have stored that in the wiki.", executed_tools=tools)
    assert res.flagged is True
    assert res.reason == "memory_save_rejected"
    assert "rejected" in res.honest_notice.lower()


@pytest.mark.parametrize(
    ("reply", "language"),
    [
        ("I studied the file and found the bug.", "en"),
        ("Li o arquivo e encontrei o problema.", "pt"),
        ("Leí el archivo y todo parece bien.", "es"),
        ("Ich habe die Datei gelesen und geprüft.", "de"),  # i18n-allow: German test fixture
    ],
)
def test_flags_false_file_read_claim_without_file_read_tool(reply: str, language: str) -> None:
    res = check_false_save_reply(reply, executed_tools=[], language=language)
    assert res.flagged is True
    assert "false_file_read_claim" in res.reasons
    assert res.honest_notice


def test_allows_file_read_claim_when_file_read_tool_succeeded() -> None:
    tools = [ToolExecutionRecord(name="read_file", succeeded=True, category="file_read")]
    res = check_false_save_reply("I studied the file and found two warnings.", executed_tools=tools)
    assert res.flagged is False


def test_flags_false_file_write_claim_without_file_write_tool() -> None:
    res = check_false_save_reply("I updated the file with the new timeout.", executed_tools=[])
    assert res.flagged is True
    assert "false_file_write_claim" in res.reasons


def test_does_not_flag_honest_negations() -> None:
    honest_replies = [
        ("I did not save this to memory because the tool failed.", "en"),
        ("I couldn't read the file because it was missing.", "en"),
        ("Não salvei na memória ainda.", "pt"),
        ("No guardé esto en la memoria.", "es"),
        ("Ich habe das nicht im Gedächtnis gespeichert.", "de"),  # i18n-allow: German test fixture
    ]
    for reply, lang in honest_replies:
        res = check_false_save_reply(reply, executed_tools=[], language=lang)
        assert res.flagged is False, f"Unexpected flag for honest reply: {reply}"


def test_strips_fake_literal_tool_markers_and_flags() -> None:
    raw = (
        "[used tool remember_fact] Sure! [tool: save_note] "
        '<tool_call>{"name":"x"}</tool_call> Done.'
    )
    cleaned, count = strip_fake_tool_markers(raw)
    assert count == 3
    assert "[used tool" not in cleaned
    assert "[tool:" not in cleaned
    assert "<tool_call>" not in cleaned
    assert "Sure!" in cleaned and "Done." in cleaned

    res = check_false_save_reply(raw, executed_tools=[])
    assert res.flagged is True
    assert res.fake_markers_removed == 3
    assert "fake_tool_marker" in res.reasons
    assert "[used tool" not in res.stripped_reply
    assert res.honest_notice


def test_output_filter_exports_guard_and_strips_bracket_tool_markers() -> None:
    assert exported_check_false_save_reply is check_false_save_reply
    scrubbed = scrub_for_voice("[used tool remember] Everything is ready now.", language="en")
    assert "[used tool" not in scrubbed.cleaned
    assert "Everything is ready now." in scrubbed.cleaned
    assert "removed_tool_json" in scrubbed.actions
