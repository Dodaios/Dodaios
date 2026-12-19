"""The terms of the person's field, as the brief pipeline passes them on.

A request in everyday words ("the animation jumps between the two points") is
read against the lexicon of fields of work (``dodaios.briefs.field_terms``).
These tests hold what changes for the writer, the repository search and the
agent when that reading is on, against the same order with it switched off.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from dodaios.agentic_ide import prompt_blueprint, prompt_composer
from dodaios.briefs import (
    WRITER_SYNTHESIZER,
    BriefDraft,
    Order,
    Recipient,
    assemble,
    field_terms,
    handoff,
    kit,
    settings,
    synthesizer,
)
from dodaios.briefs.profiles import NEUTRAL

# Dictated German, as the person said it: speech input, not prose.
SAID = (
    "die animation in dem video springt so komisch zwischen den zwei punkten "  # i18n-allow
    "mach das mal weicher"  # i18n-allow
)
DRAFT = "The animation in the video jumps between two points; make the motion smoother."


def _switch(on: bool) -> None:
    settings.configure(SimpleNamespace(briefs=SimpleNamespace(field_terms=on)))


@pytest.fixture
def editor(tmp_path: Path) -> Path:
    """A small video editor: the motion between two keyframes lives in one file.

    Its words are the code's (keyframe, easing), not the person's; the panel
    that shares the person's words (animation, points, video) is the decoy.
    """
    root = tmp_path / "cutter"
    for folder in ("src/timeline", "src/player", "src/export", "src/ui"):
        (root / folder).mkdir(parents=True)
    (root / "src/ui/AnimationPanel.tsx").write_text(
        "// the animation panel lists the points of the video and jumps to one\n"
        "export function AnimationPanel() {}\n",
        encoding="utf-8",
    )
    (root / "src/timeline/keyframes.ts").write_text(
        "// the value of a track at time t\n"
        "export function interpolateKeyframes(a: Keyframe, b: Keyframe, t: number) {\n"
        "  return a.value + (b.value - a.value) * easing(t);\n}\n",
        encoding="utf-8",
    )
    (root / "src/player/Playback.tsx").write_text(
        "// plays the video and moves the playhead\nexport function Playback() {}\n",
        encoding="utf-8",
    )
    (root / "src/export/encoder.ts").write_text(
        "// writes the finished video to a file\nexport function encode() {}\n",
        encoding="utf-8",
    )
    (root / "src/ui/Toolbar.tsx").write_text(
        "// the buttons above the timeline\nexport function Toolbar() {}\n", encoding="utf-8"
    )
    (root / "package.json").write_text('{"scripts": {"test": "vitest run"}}', encoding="utf-8")
    return root


def _order(folder: Path | None = None, *, draft: str = DRAFT, writer: str = "lead") -> Order:
    return Order(
        writer=writer,
        draft=BriefDraft(task=draft, criteria="the motion between two points is smooth"),
        recipient=Recipient(cli="codex", folder=str(folder or "")),
        person_words=SAID,
    )


def test_the_writer_is_told_the_field_and_the_term_for_what_was_described(briefs_on, editor):
    made = kit.build(_order(editor), with_draft=False).as_dict()
    field = made["field_of_work"]
    assert field["field"][0] == "video editing"
    terms = {row["term"]: row["said"] for row in field["their_words_in_the_field"]}
    assert "keyframe interpolation" in terms
    assert "punkten" in terms["keyframe interpolation"].lower()  # i18n-allow


def test_the_terms_lead_the_repository_search_to_the_file_that_holds_the_thing(
    briefs_on, editor
):
    _switch(False)
    before = [p.path for p in kit.build(_order(editor), with_draft=False).facts.starting_points]
    _switch(True)
    after = [p.path for p in kit.build(_order(editor), with_draft=False).facts.starting_points]
    # The person's words find only the panel that shares them; the term's names
    # in code (keyframe, easing) find the file that holds the motion.
    assert "src/timeline/keyframes.ts" not in before
    assert "src/timeline/keyframes.ts" in after


def test_the_agent_reads_the_terms_its_brief_left_out_before_the_persons_words(briefs_on):
    text = assemble.assemble(_order(), NEUTRAL)
    block = text.index("Terms of the field (video editing")
    assert text.index(DRAFT) < block < text.index("> " + SAID)
    assert '-> keyframe interpolation' in text
    assert "the code's name wins" in text


def test_a_brief_that_names_the_thing_already_gets_no_terms(briefs_on):
    named = "Smooth the keyframe interpolation between two points of the animation."
    text = assemble.assemble(_order(draft=named), NEUTRAL)
    assert "-> keyframe interpolation" not in text


def test_a_synthesized_brief_keeps_only_the_terms_its_writer_chose(briefs_on):
    text = assemble.assemble(_order(writer=WRITER_SYNTHESIZER), NEUTRAL)
    assert "Terms of the field" not in text


def test_a_request_of_no_known_field_is_assembled_as_before(briefs_on):
    plain = Order(
        writer="lead",
        draft=BriefDraft(task="Rename the helper `load_rows` to `read_rows` everywhere."),
        person_words="nenn die hilfsfunktion load_rows bitte in read_rows um",  # i18n-allow
    )
    on = assemble.assemble(plain, NEUTRAL)
    _switch(False)
    assert assemble.assemble(plain, NEUTRAL) == on
    assert "Terms of the field" not in on


def test_switched_off_nothing_is_read_or_added(briefs_on, editor):
    _switch(False)
    assert "field_of_work" not in kit.build(_order(editor), with_draft=False).as_dict()
    assert "Terms of the field" not in assemble.assemble(_order(), NEUTRAL)
    assert field_terms.WRITER_RULE not in synthesizer._system_prompt()
    assert field_terms.reading_for(SAID).empty


def test_the_synthesizer_gets_the_reading_and_the_rule_for_every_other_field(briefs_on):
    spec = synthesizer.SynthesisInput(request=SAID)
    prompt = synthesizer._build_user_prompt(
        spec, checks=[], entries=[], wishes="", repo_available=False
    )
    assert "FIELD OF WORK: video editing" in prompt
    assert "keyframe interpolation" in prompt and "in code often:" in prompt
    assert prompt.index("FIELD OF WORK") < prompt.index("PERSON'S REQUEST")
    assert field_terms.WRITER_RULE in synthesizer._system_prompt()


def test_the_voice_composer_names_the_field_to_its_writer_and_to_the_agent(briefs_on):
    section = prompt_composer._field_of_work(SAID)
    block = prompt_blueprint.user_block(
        utterance=SAID,
        instruction=SAID,
        terminal_name="T1",
        agent_display="Agent",
        profile_lines=[],
        candidates=[],
        skeletons={},
        house_rules="",
        field_of_work=section,
    )
    assert "FIELD OF WORK: video editing" in block
    assert block.index("FIELD OF WORK") < block.index("WHAT THE USER SAID")
    sent = handoff.composed("## Task\nSmooth the animation between two points.", utterance=SAID)
    assert "-> keyframe interpolation" in sent


@pytest.mark.parametrize(("words", "term"), [
    ("what users see", "user interface"),
    ("was der User sieht", "user interface"),  # i18n-allow
    ("lo que el usuario ve", "user interface"),  # i18n-allow
    ("o que o usuário vê", "user interface"),  # i18n-allow
    ("Improve desktop app performance", "performance profiling"),
    ("Verbessere die Performance der Dodaios Desktop-App", "performance profiling"),  # i18n-allow
    ("rendimiento de la aplicación de escritorio", "performance profiling"),  # i18n-allow
    ("desempenho do aplicativo desktop", "performance profiling"),  # i18n-allow
])
def test_agent_receives_terms_without_an_assumed_cause(briefs_on, words, term):
    order = Order(
        writer="lead",
        draft=BriefDraft(task="Improve the app."),
        recipient=Recipient(),
        person_words=words,
    )
    sent = assemble.assemble(order, NEUTRAL)
    assert f"-> {term}" in sent
    assert sent.count("-> ") == 1
    assert words in sent


def test_change_guidance_is_shared_but_does_not_turn_review_into_edits(briefs_on):
    from dodaios.agentic_ide import prompt_blueprint, task_kind
    from dodaios.core.agent_brief import AGENT_BRIEF_RULE, CHANGE_EVIDENCE, FIELD_TERMS

    for prompt in (AGENT_BRIEF_RULE, synthesizer._system_prompt(),
                   prompt_blueprint.system_prompt(task_kind.KIND_IMPLEMENT)):
        assert FIELD_TERMS in prompt
        assert CHANGE_EVIDENCE in prompt
    for kind in (task_kind.KIND_REVIEW, task_kind.KIND_QUESTION, task_kind.KIND_INVESTIGATE):
        assert CHANGE_EVIDENCE not in prompt_blueprint.system_prompt(kind)
