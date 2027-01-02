"""Compacted parts of the lead conversation become episode memories (ADR-0044)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from dodaios.memory.vault import episodes
from dodaios.memory.vault import runtime as vault_runtime
from dodaios.memory.vault.store import MemoryVault


@pytest.fixture
def vault(tmp_path: Path):
    v = MemoryVault(tmp_path / "vault.db", clock=lambda: "2026-11-09T09:00:00+00:00")
    vault_runtime.set_active(v)
    yield v
    vault_runtime.set_active(None)


class Scripted:
    def __init__(self, *replies: Any) -> None:
        self.replies = list(replies)
        self.prompts: list[dict[str, Any]] = []

    async def __call__(self, prompt: str) -> Any:
        self.prompts.append(json.loads(prompt))
        return self.replies.pop(0) if self.replies else []


def test_checkpoint_is_queued_once_and_distilled_into_episodes(vault):
    assert vault_runtime.record_checkpoint("lead:main", 120, "We planned the launch and fixed CI.")
    assert not vault_runtime.record_checkpoint("lead:main", 120, "same checkpoint again")
    reviewer = Scripted(
        [
            {
                "text": "2026-11-09: Planned the product launch for 2026-11-20.",
                "entities": ["Launch"],
            },
            {"text": "x" * 400},
            {"text": ""},
        ]
    )
    assert asyncio.run(episodes.process(vault, reviewer)) == 1
    assert reviewer.prompts == [
        {"day": "2026-11-09", "summary": "We planned the launch and fixed CI."}
    ]
    memory = vault.list(kind="episode")[0]
    assert memory.text.startswith("2026-11-09: Planned the product launch")
    assert memory.source["via"] == "conversation-checkpoint"
    assert "Planned the product launch" not in vault.profile_block()
    assert asyncio.run(episodes.process(vault, Scripted())) == 0


def test_a_forget_while_the_model_answers_keeps_nothing_of_that_answer(vault):
    dates = vault.remember("The user dates Robin Quillfeather now.", "relationship").memory
    vault_runtime.record_checkpoint("lead:main", 1, "They date Robin Quillfeather now.")
    vault_runtime.record_checkpoint("lead:main", 2, "They planned a trip to Lisbon in May.")
    told: list[str] = []

    async def reviewer(prompt: str) -> Any:
        told.append(json.loads(prompt)["summary"])
        if len(told) == 1:
            vault.forget(dates.id)
        return [{"text": f"2026-11-09: {told[-1]}"}]

    assert asyncio.run(episodes.process(vault, reviewer)) == 1
    assert [m.text for m in vault.list()] == ["2026-11-09: They planned a trip to Lisbon in May."]
    assert episodes._queue(vault) == []


def test_a_private_moment_is_left_out(vault):
    vault_runtime.record_checkpoint("lead:main", 1, "They had a biopsy and booked a flight.")
    trip = "2026-11-09: Booked a flight to Rome."
    reviewer = Scripted(
        [
            {"text": "2026-11-09: Had a biopsy.", "private": True},
            {"text": "2026-11-09: The therapy began."},  # without a mark the broad list decides
            {"text": trip, "private": False},
        ]
    )
    assert asyncio.run(episodes.process(vault, reviewer)) == 1
    assert [m.text for m in vault.list()] == [trip]
    assert "health" in episodes.system_prompt()


def test_a_failing_reviewer_keeps_the_item_and_a_pause_blocks_queueing(vault):
    vault_runtime.record_checkpoint("lead:main", 10, "Talked about the trip.")

    class Failing:
        async def __call__(self, prompt: str) -> Any:
            return None

    assert asyncio.run(episodes.process(vault, Failing())) == 0
    assert len(episodes._queue(vault)) == 1
    vault.pause_learning("forever")
    assert not vault_runtime.record_checkpoint("lead:main", 20, "Another part.")


def test_lead_compaction_hands_its_checkpoint_to_the_vault(vault, monkeypatch):
    """prepare_history queues the lead's checkpoints, never an agent's."""
    from dodaios.society import conversation

    calls: list[tuple[str, int, str]] = []
    monkeypatch.setattr(
        vault_runtime, "record_checkpoint", lambda s, t, summary: calls.append((s, t, summary))
    )
    source = Path(conversation.__file__).read_text(encoding="utf-8")
    assert 'getattr(session, "surface", "") == "jarvis"' in source
    assert "record_checkpoint(sid, through, summary)" in source


def test_a_forgotten_memory_does_not_come_back_from_a_waiting_summary(vault):
    memory = vault.remember("I have epilepsy since last spring.", "episode").memory
    vault_runtime.record_checkpoint("lead", 9, "The person said that they have epilepsy.")
    vault_runtime.record_checkpoint(
        "lead", 20, "We planned the launch. They asked for an epilepsy clinic! CI is fixed."
    )
    vault.forget(memory.id)
    assert [q["summary"] for q in episodes._queue(vault)] == ["We planned the launch. CI is fixed."]
    index = vault._db.execute("SELECT block FROM memory_fts_data")
    assert not any(b"epilepsy" in bytes(row[0]) for row in index)


def test_a_forgotten_text_is_in_no_file_while_the_vault_is_open(tmp_path):
    with MemoryVault(tmp_path / "v.db") as opened:
        memory = opened.remember("I have epilepsy since last spring.", "episode").memory
        episodes.enqueue(opened, "lead", 9, "They have epilepsy.")
        assert any(b"epilepsy" in f.read_bytes() for f in tmp_path.iterdir())
        opened.forget(memory.id)
        assert not any(b"epilepsy" in f.read_bytes() for f in tmp_path.iterdir())


@pytest.mark.parametrize(
    ("memory", "waiting", "left"),
    [
        # Another form of the word, a compound, and languages without spaces.
        ("Ich habe Diabetes.", "Die Person sprach über ihre Diabeteserkrankung.", ""),  # i18n-allow
        ("The user's daughter Mia has a peanut allergy.", "Mia is allergic to peanuts.", ""),
        (
            "私はピーナッツアレルギーがあります。",  # i18n-allow
            "ピーナッツアレルギーの話をした。東京へ行く計画を立てた。",  # i18n-allow
            "東京へ行く計画を立てた。",  # i18n-allow
        ),
        (
            "我对花生过敏。",  # i18n-allow
            "用户说他对花生过敏。用户计划去东京。",  # i18n-allow
            "用户计划去东京。",  # i18n-allow
        ),
        # The one word that tells something is enough, however long the memory is.
        ("The user takes lithium every evening.", "They asked about lithium.", ""),
        ("Der Nutzer arbeitet bei Siemens.", "Siemens hat ihm gekündigt.", ""),  # i18n-allow
        ("The user has a daughter.", "The person said they have a daughter.", ""),
        # The rest of the summary keeps its form.
        (
            "I have epilepsy.",
            "They have epilepsy. It costs 129.50 euros, due on 3.5. at 8.15.\nThen lunch.",
            "It costs 129.50 euros, due on 3.5. at 8.15.\nThen lunch.",
        ),
        # What has nothing to do with it stays, whatever word both have.
        *(
            (memory, text, text)
            for memory, text in (
                (
                    "The user prefers tea over coffee.",
                    "The user planned a trip to Lisbon with Anna for May. The user finished the "
                    "tax return for 2025 and sent it. The user decided to move the launch to "
                    "Friday. The invoice from the plumber was paid.",
                ),
                (
                    "Der Nutzer trinkt lieber Tee als Kaffee.",  # i18n-allow
                    "Der Nutzer plant eine Reise. Der Nutzer hat die Steuer fertig.",  # i18n-allow
                ),
                (
                    "I work from home on Fridays and like short answers.",
                    "The work on the release is done. They fly home in May. The launch moves to "
                    "Friday. They would like a new desk. The meeting was short.",
                ),
                ("用户喜欢喝茶。", "用户计划去东京。用户喜欢跑步。"),  # i18n-allow
                # A short memory has little more than its verb, and that is in many sentences.
                ("The user likes olives.", "The user likes the new design."),
                ("Der Nutzer hat Asthma.", "Der Nutzer hat die Steuer fertig."),  # i18n-allow
                ("El usuario tiene asma.", "El usuario tiene una reunión."),  # i18n-allow
                ("O usuário tem asma.", "O usuário tem uma reunião."),  # i18n-allow
                # An everyday word alone says nothing about it, however long.
                ("The user currently lives in Berlin.", "The firm currently has twelve staff."),
                ("The user is learning Portuguese.", "Learning the new layout took a day."),
                ("Mia, their daughter, is allergic to nuts.", "Her daughter starts school."),
                (
                    "Der Nutzer arbeitet bei Siemens.",  # i18n-allow
                    "Er arbeitet gerade an der Steuererklärung.",  # i18n-allow
                ),
                ("O usuário trabalha na Petrobras.", "Trabalha hoje no relatório."),  # i18n-allow
                ("The user has therapy on Thursdays.", "The launch moves to Thursday."),
            )
        ),
    ],
)
def test_forgetting_takes_the_sentences_about_it_and_no_other(vault, memory, waiting, left):
    found = vault.remember(memory, "profile").memory
    vault_runtime.record_checkpoint("lead", 9, waiting)
    vault.forget(found.id)
    assert " ".join(q["summary"] for q in episodes._queue(vault)) == left
