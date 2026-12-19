"""The memory lines a prompt actually carried, read back out of that prompt."""

from __future__ import annotations

from dodaios.memory.vault import runtime as vault_runtime
from dodaios.memory.vault.attached import (
    close_sent_memories,
    lines_attached,
    record_sent_prompt,
    watch_sent_memories,
)
from dodaios.memory.vault.store import MemoryVault


def _block(*lines: str) -> str:
    body = "\n".join(lines)
    return (
        "## Possibly relevant memories (looked up for this message)\n"
        "From the user's long-term memory; use them only if they fit the question.\n"
        f"{body}"
    )


def test_lines_are_the_bullets_of_the_block_and_nothing_else():
    prompt = (
        "You know this already.\n\n"
        "## What you know about the user (long-term memory)\n"
        "- I live in Berlin.\n\n"
        + _block("- Lea's birthday is on 14 March.", "- We hiked the Zugspitze. (since 2024-08-01)")
        + "\n\nReply in the user's language."
    )
    assert lines_attached(prompt) == (
        "- Lea's birthday is on 14 March.",
        "- We hiked the Zugspitze. (since 2024-08-01)",
    )
    assert lines_attached("no recall block here") == ()
    # The same line in two copies of the block is one memory.
    assert lines_attached(_block("- Once."), _block("- Once.")) == ("- Once.",)


def test_lines_follow_min_score(tmp_path, monkeypatch):
    """The same question under two recall settings yields two different lists."""
    vault = MemoryVault(tmp_path / "vault.db")
    vault_runtime.set_active(vault)
    try:
        vault.remember(
            "Lea's birthday is on 14 March.",
            "reference",
            entities=["Lea"],
            sensitivity="sensitive",
        )
        low = vault_runtime.turn_block("When is Lea's birthday?")
        low_lines = lines_attached(low)
        assert any("14 March" in line for line in low_lines)

        real = vault_runtime.params.get

        def gated(name: str, session_id: str = ""):
            if name == "recall.min_score":
                return 10_000.0
            return real(name, session_id)

        monkeypatch.setattr(vault_runtime.params, "get", gated)
        high = vault_runtime.turn_block("When is Lea's birthday?")
        assert lines_attached(high) == ()
        assert low_lines != lines_attached(high)
    finally:
        vault_runtime.set_active(None)


def test_record_reads_the_prompt_and_does_not_look_up_again(monkeypatch):
    def boom(*_args, **_kwargs):
        raise AssertionError("recall was recomputed")

    monkeypatch.setattr(vault_runtime, "turn_block", boom)
    seen: list[tuple[str, ...]] = []
    token = watch_sent_memories("brain", seen.append)
    try:
        record_sent_prompt(
            "system prompt without the block",
            _block("- Lea's birthday is on 14 March.") + "\n\nNext section",
            source="brain",
        )
        # A second provider attempt with the same lines is not a new note.
        record_sent_prompt(_block("- Lea's birthday is on 14 March."), source="brain")
        # A CLI watcher is not this turn.
        record_sent_prompt(_block("- Something else."), source="cli")
        # A later attempt whose prompt differs replaces the note.
        record_sent_prompt("no block this time", source="brain")
    finally:
        close_sent_memories(token)
    assert seen == [("- Lea's birthday is on 14 March.",), ()]
    # The watch is closed: a voice turn, or the next chat, records nothing.
    record_sent_prompt(_block("- After."), source="brain")
    assert seen == [("- Lea's birthday is on 14 March.",), ()]


def test_record_without_a_watcher_changes_nothing():
    """A voice turn, and every caller that is not listening, records nothing and raises nothing."""
    record_sent_prompt(_block("- Lea's birthday is on 14 March."), source="brain")
