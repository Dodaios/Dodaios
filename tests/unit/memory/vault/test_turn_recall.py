"""Per-message recall from the memory vault (ADR-0044)."""

from __future__ import annotations

import pytest

from dodaios.memory.vault import runtime as vault_runtime
from dodaios.memory.vault.store import MemoryVault
from dodaios.rsi import params


@pytest.fixture
def vault(tmp_path):
    v = MemoryVault(tmp_path / "vault.db")
    vault_runtime.set_active(v)
    yield v
    vault_runtime.set_active(None)


def test_recall_brings_matching_memories_that_are_not_always_in_mind(vault):
    vault.remember("I live in Berlin.", "profile")
    vault.remember("We hiked the Zugspitze with Lea last summer.", "episode", entities=["Lea"])
    vault.remember(
        "Lea has a chronic illness diagnosis.", "episode", entities=["Lea"], sensitivity="sensitive"
    )
    private = vault.remember(
        "Secret diary entry about Zugspitze.", "episode", entities=["Zugspitze"]
    ).memory
    vault.set_scope(private.id, "private")

    block = vault_runtime.turn_block("When did we hike the Zugspitze with Lea?")
    assert block.startswith("## Possibly relevant memories")
    assert "We hiked the Zugspitze with Lea last summer." in block
    assert "chronic illness" not in block
    assert "Secret diary entry" not in block

    # Sensitive and private memories are excluded by default, opt-in when explicitly requested.
    assert vault_runtime.turn_block("chronic illness diagnosis") == ""
    sensitive_block = vault_runtime.turn_block(
        "chronic illness diagnosis", include_sensitive=True
    )
    assert "Lea has a chronic illness diagnosis." in sensitive_block
    private_block = vault_runtime.turn_block(
        "Secret diary entry Zugspitze", include_sensitive=True
    )
    assert "Secret diary entry about Zugspitze." in private_block

    # Explicit user-triggered vault.search() still finds sensitive/private rows.
    assert any("chronic illness" in h.memory.text for h in vault.search("chronic illness"))

    # Already in the always-on block: not repeated.
    assert "I live in Berlin." not in vault_runtime.turn_block("Where do I live, Berlin?")
    used = {m.text: m.use_count for m in vault.list()}
    assert used["We hiked the Zugspitze with Lea last summer."] >= 1


def test_dated_notes_excludes_sensitive_and_private_by_default(vault):
    from datetime import UTC, datetime, timedelta

    soon = (datetime.now(UTC) + timedelta(days=3)).isoformat(timespec="seconds")
    vault.remember("Project launch milestone.", "project", due_at=soon)
    vault.remember("Therapy session.", "project", due_at=soon, sensitivity="sensitive")
    priv = vault.remember("Private checkup.", "project", due_at=soon).memory
    vault.set_scope(priv.id, "private")

    default_texts = [text for _, text in vault_runtime.dated_notes(days=14)]
    assert default_texts == ["Project launch milestone."]

    all_texts = [text for _, text in vault_runtime.dated_notes(days=14, include_sensitive=True)]
    assert "Therapy session." in all_texts and "Private checkup." in all_texts


def test_recall_stays_quiet_on_small_talk_and_without_a_vault(vault):
    vault.remember("We hiked the Zugspitze last summer.", "episode")
    assert vault_runtime.turn_block("can you tell me what you know?") == ""
    assert vault_runtime.turn_block("   ") == ""
    vault_runtime.set_active(None)
    assert vault_runtime.turn_block("Zugspitze") == ""


def test_recall_drops_weak_hits_and_respects_the_budget(vault):
    for i in range(20):
        vault.remember(f"Concert number {i} with the jazz band was great.", "episode")
    block = vault_runtime.turn_block("jazz concert")
    lines = [line for line in block.splitlines() if line.startswith("- ")]
    assert 0 < len(lines) <= params.get("recall.turn_limit")
    assert len(block) <= params.get("recall.turn_max_chars") + 200


@pytest.mark.asyncio
async def test_manager_recall_helper_is_bounded(vault, monkeypatch):
    from dodaios.brain.manager import BrainManager

    vault.remember("We hiked the Zugspitze last summer.", "episode")
    assert "Zugspitze" in await BrainManager._vault_recall("Zugspitze hike")

    def slow(_text: str) -> str:
        import time

        time.sleep(0.5)
        return "late"

    monkeypatch.setattr(vault_runtime, "turn_block", slow)
    assert await BrainManager._vault_recall("anything") == ""
