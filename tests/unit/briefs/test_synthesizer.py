"""Tests for the read-only brief synthesizer, repo reader, and de-bloated assembly."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from dodaios.briefs import (
    WRITER_SYNTHESIZER,
    BriefDraft,
    Order,
    Recipient,
    assemble,
    glossary,
    handoff,
    lint,
    profiles,
    repo_facts,
    repo_reader,
    standing,
    synthesizer,
)
from dodaios.core.protocols import BrainDelta, BrainRequest


class _ScriptedBrain:
    """Deterministic Brain stand-in that yields scripted rounds of deltas."""

    def __init__(self, rounds: list[list[BrainDelta]]) -> None:
        self._rounds = list(rounds)
        self.requests: list[BrainRequest] = []

    async def complete(self, request: BrainRequest) -> AsyncIterator[BrainDelta]:
        self.requests.append(request)
        deltas = self._rounds.pop(0) if self._rounds else []
        for delta in deltas:
            yield delta


class _FailingBrain:
    async def complete(self, request: BrainRequest) -> AsyncIterator[BrainDelta]:
        raise RuntimeError("provider unavailable")
        yield  # pragma: no cover


class _SlowBrain:
    async def complete(self, request: BrainRequest) -> AsyncIterator[BrainDelta]:
        await asyncio.sleep(5.0)
        yield BrainDelta(content="too late")


@pytest.fixture
def sample_repo(tmp_path: Path) -> Path:
    root = tmp_path / "app"
    (root / "ui" / "src").mkdir(parents=True)
    (root / "sync").mkdir(parents=True)
    (root / "ui" / "src" / "ReminderRail.tsx").write_text(
        "export function ReminderRail() {\n"
        "  // Renders bare calendar icon and raw ISO date under Busy\n"
        "  return <div title='Busy: 2026-11-14 10:15' />;\n"
        "}\n",
        encoding="utf-8",
    )
    (root / "sync" / "client.py").write_text(
        "def upload(note):\n"
        "    raise TimeoutError('timed out after 10s')\n",
        encoding="utf-8",
    )
    (root / "AGENTS.md").write_text(
        "You are done when `python -m pytest -q` passes.\n",
        encoding="utf-8",
    )
    return root


def test_repo_reader_reads_real_files_and_blocks_traversal(sample_repo: Path, tmp_path: Path):
    secret = tmp_path / "outside.txt"
    secret.write_text("top-secret", encoding="utf-8")

    reader = repo_reader.RepoReader(sample_repo)
    assert reader.available is True
    assert "ui/src/ReminderRail.tsx" in reader.execute("find_files", {"pattern": "reminder"})
    assert "ReminderRail.tsx:3:" in reader.execute("search_code", {"query": "2026-11-14"})

    content = reader.execute("read_file", {"path": "ui/src/ReminderRail.tsx", "start_line": 1})
    assert "# ui/src/ReminderRail.tsx (lines 1-4 of 4)" in content
    assert "L2:   // Renders bare calendar icon" in content
    assert reader.files_read == ["ui/src/ReminderRail.tsx"]

    assert "not found" in reader.execute("read_file", {"path": "../outside.txt"}).lower()
    assert "not found" in reader.execute("read_file", {"path": str(secret)}).lower()

    (sample_repo / "bin.dat").write_bytes(b"\x00\x01\x02\x03")
    assert "binary" in reader.execute("read_file", {"path": "bin.dat"}).lower()


async def test_synthesizer_reads_repo_and_emits_grounded_brief(sample_repo: Path, briefs_on):
    brain = _ScriptedBrain(
        [
            [
                BrainDelta(
                    tool_call={
                        "id": "call_1",
                        "name": "search_code",
                        "input": {"query": "ReminderRail"},
                        "thought_signature": "sig_abc",
                    }
                )
            ],
            [
                BrainDelta(
                    tool_call={
                        "id": "call_2",
                        "name": "read_file",
                        "input": {"path": "ui/src/ReminderRail.tsx"},
                    }
                )
            ],
            [
                BrainDelta(
                    tool_call={
                        "id": "call_3",
                        "name": "emit_brief",
                        "input": {
                            "task": (
                                "Make reminder rows in `ui/src/ReminderRail.tsx` (`ReminderRail`) "
                                "show the reminder title and a relative hover timestamp instead "
                                "of a bare icon and raw ISO date."
                            ),
                            "criteria": (
                                "Unit test for ReminderRail passes and `python -m pytest -q` "
                                "is green."
                            ),
                            "resolved_words": [
                                {"said": "left rail", "means": "ui/src/ReminderRail.tsx"}
                            ],
                        },
                    }
                )
            ],
        ]
    )

    result = await handoff.synthesize(
        "make the reminders in the left rail readable and clear on hover",
        Recipient(cli="codex", folder=str(sample_repo)),
        conversation=(("user", "the left rail reminders are hard to scan"),),
        brain=brain,
    )

    assert result.status == "ready"
    assert result.draft is not None
    assert "ReminderRail.tsx" in result.draft.task
    assert "python -m pytest -q" in result.draft.criteria
    assert result.files_read == ("ui/src/ReminderRail.tsx",)
    assert result.resolved_words == ({"said": "left rail", "means": "ui/src/ReminderRail.tsx"},)
    # Thought signature is preserved verbatim when replaying tool_use history.
    assistant_msg = brain.requests[1].messages[1]
    assert isinstance(assistant_msg.content, list)
    assert assistant_msg.content[0]["thought_signature"] == "sig_abc"
    # Resolved glossary entry was persisted for this project.
    entries = glossary.lookup(str(sample_repo), "left rail")
    assert any(e.means == "ui/src/ReminderRail.tsx" for e in entries)


async def test_synthesizer_can_request_clarification_before_starting(sample_repo: Path):
    brain = _ScriptedBrain(
        [
            [
                BrainDelta(
                    tool_call={
                        "id": "c1",
                        "name": "ask_clarification",
                        "input": {
                            "questions": [
                                {
                                    "question": (
                                        "Should relative dates apply to all dates or only "
                                        "reminders due today?"
                                    ),
                                    "options": ["Only today", "All upcoming dates"],
                                    "recommended": "Only today",
                                }
                            ]
                        },
                    }
                )
            ]
        ]
    )
    spec = synthesizer.SynthesisInput(
        request="improve the reminder dates",
        folder=str(sample_repo),
    )
    result = await synthesizer.synthesize(spec, brain=brain)
    assert result.status == "needs_clarification"
    assert result.draft is None
    assert len(result.questions) == 1
    assert result.questions[0].recommended == "Only today"


async def test_synthesizer_parses_plain_markdown_reply_and_finalizes_after_max_rounds(
    sample_repo: Path,
):
    plain = _ScriptedBrain(
        [
            [
                BrainDelta(
                    content=(
                        "Fix upload timeouts in `sync/client.py` (`upload`).\n\n"
                        "Done when: a timeout retry test passes."
                    )
                )
            ]
        ]
    )
    res_plain = await synthesizer.synthesize(
        synthesizer.SynthesisInput(request="fix upload timeouts", folder=str(sample_repo)),
        brain=plain,
    )
    assert res_plain.status == "ready" and res_plain.draft is not None
    assert res_plain.draft.task.startswith("Fix upload timeouts")
    assert "timeout retry test" in res_plain.draft.criteria

    # Exceeding max_rounds triggers one final tool-less round instead of dropping research.
    loop_brain = _ScriptedBrain(
        [
            [
                BrainDelta(
                    tool_call={
                        "id": "r1",
                        "name": "read_file",
                        "input": {"path": "sync/client.py"},
                    }
                )
            ],
            [
                BrainDelta(
                    content=(
                        "Make `upload` in `sync/client.py` retry on TimeoutError.\n\n"
                        "Done when: retry test passes."
                    )
                )
            ],
        ]
    )
    res_max = await synthesizer.synthesize(
        synthesizer.SynthesisInput(request="fix upload", folder=str(sample_repo)),
        brain=loop_brain,
        max_rounds=1,
    )
    assert res_max.status == "ready" and res_max.draft is not None
    assert res_max.files_read == ("sync/client.py",)
    assert loop_brain.requests[-1].tools == ()


async def test_synthesizer_falls_back_cleanly_without_boilerplate_and_uses_rescue(
    sample_repo: Path, monkeypatch
):
    # Timeout produces plain fallback with zero canned phrases.
    timed_out = await synthesizer.synthesize(
        synthesizer.SynthesisInput(request="  fix   the upload  ", folder=str(sample_repo)),
        brain=_SlowBrain(),
        timeout_s=0.05,
    )
    assert timed_out.status == "fallback"
    assert timed_out.draft is not None
    assert timed_out.draft.task == "fix the upload"
    assert "Exercise the case" not in timed_out.draft.text()

    # Primary writer failure crosses to rescue writer.
    rescue_brain = _ScriptedBrain(
        [
            [
                BrainDelta(
                    content=(
                        "Fix upload retries in `sync/client.py`.\n\n"
                        "Done when: retry test passes."
                    )
                )
            ]
        ]
    )
    monkeypatch.setattr(
        synthesizer,
        "_resolve_default_writer",
        lambda timeout_s: (_FailingBrain(), "tool_model:dead"),
    )
    monkeypatch.setattr(
        synthesizer, "_resolve_rescue", lambda timeout_s, exclude: (rescue_brain, "api:rescue")
    )
    rescued = await synthesizer.synthesize(
        synthesizer.SynthesisInput(request="fix upload", folder=str(sample_repo)),
        timeout_s=5.0,
    )
    assert rescued.status == "ready"
    assert rescued.writer == "api:rescue"


def test_synthesized_brief_assembly_omits_transcript_patchwork_and_generic_closing():
    order = Order(
        writer=WRITER_SYNTHESIZER,
        draft=BriefDraft(
            task=(
                "Make `ReminderRail` in `ui/src/ReminderRail.tsx` render the title and "
                "relative hover date."
            ),
            criteria="ReminderRail test passes and `python -m pytest -q` is green.",
        ),
        recipient=Recipient(cli="codex", model="gpt-5-codex"),
        person_words=(
            "ähm die erinnerungen links in der leiste sehen komisch aus"  # i18n-allow
        ),
    )
    assembled = assemble.assemble(order, profiles.CODEX, kind="implement")
    assert "For reference:" not in assembled
    assert "ähm" not in assembled  # i18n-allow
    assert profiles.CODEX.closing not in assembled
    assert "Done when:" in assembled
    assert len(standing.WORK_ORDER_RULES) < 700


def test_synthesized_brief_lint_keeps_safety_guardrails_and_skips_style_nagging(sample_repo: Path):
    facts = repo_facts.lookup(sample_repo, "sync/client.py")

    bad_path_and_brake = Order(
        writer=WRITER_SYNTHESIZER,
        draft=BriefDraft(
            task="Fix upload in sync/nonexistent.py. Do not merge. IMPORTANT: NEVER fail.",
            criteria="Tests pass.",
        ),
        recipient=Recipient(folder=str(sample_repo)),
        person_words="fix the upload",
    )
    codes = {f.code for f in lint.check(bad_path_and_brake, facts=facts)}
    assert {"path_not_found", "git_brake"} <= codes
    # Stylistic noise checks do not fire on synthesized briefs.
    assert not (codes & {"shouting", "generic_done", "no_starting_point"})
