"""How the field-of-work terms read a person's words, on a small lexicon of the tests' own."""

from __future__ import annotations

import json
import time
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from dodaios.briefs import field_terms
from dodaios.briefs.field_terms import FieldHit, Reading, TermHit, read

_ALL = {"en": ["x"], "de": ["x"], "es": ["x"], "pt": ["x"]}
_KEYFRAME = {
    "term": "keyframe interpolation",
    "means": "how a value moves between two keyframes",
    "said": {"en": ["animation jump*"], "de": ["animation spring*"]},  # i18n-allow
    "code": ["interpolation", "Keyframe"],
}
_BROLL = {
    "term": "b-roll",
    "means": "footage cut over the main shot",
    "said": {"en": ["extra footage over"]},
    "code": ["broll"],
}


def _make(
    key: str = "video",
    *,
    cues: Sequence[str] = (),
    strong: Sequence[str] = (),
    terms: Sequence[dict[str, Any]] = (),
) -> field_terms.Field:
    row = {"key": key, "title": key.title(), "cues": {"en": list(cues)}, "strong": list(strong)}
    field = field_terms._field({**row, "terms": list(terms)})
    assert field is not None
    return field


def _video() -> field_terms.Field:
    cues = ["timeline", "clip|footage"]
    return _make(cues=cues, strong=["videoschnitt"], terms=[_KEYFRAME, _BROLL])


def _matches(phrase: str, text: str) -> bool:
    """Whether ``phrase`` occurs in ``text``: as a strong cue it alone makes the field."""
    return bool(read(text, fields=[_make(strong=[phrase])]).fields)


def _write(path: Path, fields: list[dict[str, Any]]) -> Path:
    path.write_text(json.dumps({"fields": fields}), encoding="utf-8")
    return path


def _sound(key: str = "video") -> dict[str, Any]:
    said = {"en": ["a b"], "de": ["c d"], "es": ["e f"], "pt": ["g h"]}
    term = {"term": "t", "means": "m", "said": said}
    return {"key": key, "title": "T", "cues": _ALL, "terms": [term]}


# --- phrases --------------------------------------------------------------------


def test_words_of_a_phrase_stand_in_order_with_up_to_two_words_between():
    assert _matches("audio sync", "audio sync")
    assert _matches("audio sync", "the audio out of sync")
    assert not _matches("audio sync", "the audio is out of sync")
    assert not _matches("audio sync", "sync the audio")


def test_a_later_occurrence_of_a_middle_word_still_completes_the_phrase():
    # The first "out" leads nowhere ("sync" is three words on); the second one does.
    assert _matches("sound out sync", "sound out loud, out of sync")


def test_a_star_matches_every_word_that_starts_so():
    assert _matches("render*", "the rendering stalls")
    assert _matches("render*", "render")
    assert not _matches("render", "the rendering stalls")
    assert not _matches("render*", "a prerender step")


def test_a_bar_matches_either_word():
    assert _matches("clip|footage jump*", "the footage jumps")
    assert _matches("clip|footage jump*", "the Clip jumped")
    assert not _matches("clip|footage jump*", "the shot jumps")


def test_case_and_accents_are_ignored_both_ways():
    assert _matches("schärfe", "SCHÄRFE fehlt")  # i18n-allow
    assert _matches("schärfe", "die scharfe Kante")  # i18n-allow
    assert _matches("straße", "STRASSE")  # i18n-allow
    assert _matches("strasse", "Straße")  # i18n-allow
    assert _matches("transição", "TRANSICAO")
    assert _matches("transicion brusca", "una Transición muy brusca")


def test_a_written_word_of_several_tokens_matches_them_in_a_row():
    assert _matches("b-roll", "add some B-Roll here")
    assert _matches("b-roll", "add some b roll here")
    assert _matches("e-mail", "the e-mail bounces")
    assert not _matches("e-mail", "the email bounces")  # one token: list "email" as its own phrase


# --- fields ---------------------------------------------------------------------


def test_a_lone_cue_makes_no_field_but_a_strong_one_does():
    assert read("put it on the timeline", fields=[_video()]).empty
    assert read("im videoschnitt", fields=[_video()]).titles() == ["Video"]  # i18n-allow


def test_a_described_term_needs_a_cue_beside_it():
    assert read("the animation jumps", fields=[_video()]).empty
    reading = read("the animation jumps on the timeline", fields=[_video()])
    assert [hit.score for hit in reading.fields] == [3]
    assert [hit.term for hit in reading.terms] == ["keyframe interpolation"]


def test_a_term_named_shows_the_field_and_is_not_offered_again():
    reading = read("the keyframe interpolation is off", fields=[_video()])
    assert reading.titles() == ["Video"] and reading.terms == ()


def test_a_second_field_stays_from_half_the_first_score_and_never_a_third():
    first = _make("a", strong=["alpha", "beta"])
    second = _make("b", strong=["gamma"])
    assert [h.key for h in read("alpha beta gamma", fields=[first, second]).fields] == ["a", "b"]
    first = _make("a", strong=["alpha", "beta", "delta"])
    assert [h.key for h in read("alpha beta delta gamma", fields=[first, second]).fields] == ["a"]
    three = [_make(word, strong=[word]) for word in ("alpha", "beta", "gamma")]
    assert len(read("alpha beta gamma", fields=three).fields) == 2


# --- what is quoted -------------------------------------------------------------


def test_the_quote_is_the_persons_own_words_as_written():
    words = "Die ANIMATION   springt\nso komisch, im Videoschnitt"  # i18n-allow
    reading = read(words, fields=[_video()])
    assert [hit.said for hit in reading.terms] == ["ANIMATION springt"]  # i18n-allow
    reading = read("some extra footage laid over it, videoschnitt", fields=[_video()])
    assert [hit.said for hit in reading.terms] == ["extra footage laid over"]


def test_context_can_tip_the_field_but_is_never_quoted():
    words = "the animation jumps"
    context = "videoschnitt: there is extra footage over the main shot"
    assert read(words, fields=[_video()]).empty
    reading = read(words, context=context, fields=[_video()])
    assert reading.titles() == ["Video"]
    assert [hit.term for hit in reading.terms] == ["keyframe interpolation"]
    assert all(hit.said in words for hit in reading.terms)


def test_the_lexicon_loads_from_a_file(tmp_path):
    [field] = field_terms._load_file(_write(tmp_path / "video.json", [_sound()]))
    assert field.key == "video" and [term.term for term in field.terms] == ["t"]
    (tmp_path / "broken.json").write_text("{not json", encoding="utf-8")
    assert field_terms._load_file(tmp_path / "broken.json") == []


# --- the reading as the agent gets it ---------------------------------------------


def _both() -> Reading:
    return read("the animation jumps, extra footage over the shot", fields=[_video()])


def test_terms_the_brief_already_names_are_left_out():
    assert [hit.term for hit in _both().unused("")] == ["keyframe interpolation", "b-roll"]
    assert [hit.term for hit in _both().unused("Fix the keyframe interpolation.")] == ["b-roll"]
    # A plain word of code ("Interpolation", "BROLL") names nothing; an identifier does.
    assert [hit.term for hit in _both().unused("Smooth the Interpolation; add BROLL.")] == [
        "keyframe interpolation",
        "b-roll",
    ]
    assert [hit.term for hit in _both().unused("Look at interpolate_keyframes().")] == [
        "keyframe interpolation",
        "b-roll",
    ]
    # Another ending of the same words names the term too.
    assert [hit.term for hit in _both().unused("Fix the keyframes' interpolations.")] == [
        "b-roll"
    ]
    assert _both().block("Fix the keyframe interpolation and the b-roll.") == ""


def test_the_block_says_it_is_a_reading_and_the_codes_name_wins():
    block = _both().block("Fix the keyframe interpolation.")
    assert block.startswith("Terms of the field (Video)")
    assert "reading of their words" in block and "the code's name wins" in block
    line = '- "extra footage over" -> b-roll: footage cut over the main shot'
    assert block.splitlines()[1:] == [line]


def test_search_words_are_unique_without_case_and_limited():
    hit = TermHit(field="Video", term="t", means="", said="s", code=("Keyframe", "interpolation"))
    other = TermHit(field="Video", term="u", means="", said="s", code=("keyframe", "broll"))
    reading = Reading(fields=(FieldHit("video", "Video", 5),), terms=(hit, other))
    assert reading.search_words() == ["Keyframe", "interpolation", "broll"]
    assert reading.search_words(limit=2) == ["Keyframe", "interpolation"]


def test_an_empty_reading_gives_nothing():
    assert Reading().as_dict() == {} and Reading().block() == "" and Reading().search_words() == []
    assert read("", fields=[_video()]) == Reading()
    assert read("  \n\t ", fields=[_video()]) == Reading()
    data = _both().as_dict()
    assert data["field"] == ["Video"] and "use" not in data
    assert data["their_words_in_the_field"][0]["said"] == "animation jumps"


def test_a_writer_gets_the_field_and_each_term_with_its_names_in_code():
    assert Reading().for_writer() == ""
    text = _both().for_writer()
    assert text.splitlines()[0] == "FIELD OF WORK: Video"
    assert '- "animation jumps" -> keyframe interpolation' in text
    assert "[in code often: interpolation, Keyframe]" in text
    assert "[in code often: broll]" in text


def test_the_pipeline_reads_only_while_the_switch_is_on_and_never_fails(monkeypatch, caplog):
    from dodaios.briefs import settings

    monkeypatch.setattr(field_terms, "lexicon", lambda: (_video(),))
    words = "the animation jumps on the timeline"
    try:
        assert field_terms.reading_for(words) == read(words) != Reading()
        settings.configure(SimpleNamespace(briefs=SimpleNamespace(field_terms=False)))
        assert field_terms.reading_for(words) == Reading()
    finally:
        settings.reset()

    def broken() -> tuple[field_terms.Field, ...]:
        raise RuntimeError("lexicon broke")

    monkeypatch.setattr(field_terms, "lexicon", broken)
    assert field_terms.reading_for(words) == Reading()
    assert "could not be read" in caplog.text


def test_only_the_start_of_a_long_text_is_read():
    tail = "filler " * 2_000
    assert read("videoschnitt " + tail, fields=[_video()]).titles() == ["Video"]
    assert read(tail + "videoschnitt", fields=[_video()]).empty


# --- checking the lexicon ---------------------------------------------------------


def test_a_sound_lexicon_has_no_problems(tmp_path):
    assert field_terms.lint([_write(tmp_path / "a.json", [_sound()])]) == []


def test_lint_names_what_is_missing_or_malformed(tmp_path):
    row = _sound()
    row["cues"] = {"en": ["ab*", "b-roll|cutaway"]}
    row["terms"].append({"term": "no meaning", "said": _ALL})
    problems = "\n".join(field_terms.lint([_write(tmp_path / "a.json", [row])]))
    assert "no phrases for language 'de'" in problems
    assert "prefix 'ab*' is too short" in problems
    assert "each alternative in 'b-roll|cutaway' must be one word" in problems
    assert "every term needs a term and a meaning" in problems


def test_lint_finds_a_key_defined_in_two_files_and_unreadable_files(tmp_path):
    first = _write(tmp_path / "a.json", [_sound()])
    second = _write(tmp_path / "b.json", [_sound()])
    (tmp_path / "c.json").write_text("{", encoding="utf-8")
    problems = field_terms.lint([first, second, tmp_path / "c.json"])
    assert "b.json:video: key also defined in a.json" in problems
    assert any(p.startswith("c.json: not readable JSON") for p in problems)


# --- speed ------------------------------------------------------------------------

_MIXED = (
    "The animation in my video jumps weirdly between the two points on the timeline and "
    "after the export the audio is out of sync with the lips. "
    "Die Animation springt komisch zwischen den Punkten und der Ton ist versetzt. "  # i18n-allow
    "La animación salta entre los dos puntos y el audio no está sincronizado. "
    "A animação pula entre os dois pontos e o áudio está fora de sincronia. "
    "Sometimes the second save wins when two people edit the same row, the login page "
    "logs me out on refresh, and the invoice total is off by a cent after rounding. "
)


def test_a_full_length_text_is_read_fast_enough_for_every_hand_off():
    text = (_MIXED * 40)[:6_000]
    assert len(text) == 6_000
    field_terms.lexicon()  # loaded once, outside the measurement
    runs = 5
    started = time.perf_counter()
    for _ in range(runs):
        read(text)
    assert (time.perf_counter() - started) / runs < 0.25


def test_a_typed_out_umlaut_matches_the_phrase_written_with_one():
    assert _matches("schärfe fehlt", "die Schaerfe fehlt")  # i18n-allow
    assert _matches("schärfe fehlt", "die Schärfe fehlt")  # i18n-allow
    assert _matches("lücke*", "eine luecke im schnitt")  # i18n-allow
    assert not _matches("lücke*", "eine lucie")  # i18n-allow


# --- fingerprints: a term recognised from its words, not from one exact phrase ---

_DUCKING = {
    "term": "sidechain ducking",
    "means": "the music is turned down while someone speaks",
    "said": {"en": ["music quieter when voice"]},
    "code": ["ducking"],
}


def _with_rare_words(*fields: field_terms.Field) -> list[field_terms.Field]:
    """The fields beside thirty unrelated terms, so a word of one term is rare, as in
    the shipped lexicon; the unrelated field has no cues and never scores."""
    filler = [
        {"term": f"filler {n}", "means": "m", "said": {"en": [f"qqfill{n}a qqfill{n}b"]}}
        for n in range(30)
    ]
    return [*fields, _make("other", terms=filler)]


def _audio(*, cues: Sequence[str] = ("mix",)) -> list[field_terms.Field]:
    return _with_rare_words(_make("audio", cues=cues, terms=[_DUCKING]))


def test_three_words_of_a_term_in_any_order_describe_it():
    reading = read("the voice gets super quiet whenever the music kicks in, fix the mix",
                   fields=_audio())
    assert [hit.key for hit in reading.fields] == ["audio"]
    assert [hit.term for hit in reading.terms] == ["sidechain ducking"]
    assert reading.terms[0].said == "voice gets super quiet whenever the music"


def test_two_words_of_a_term_are_not_enough():
    assert read("the voice and the music, fix the mix", fields=_audio()).terms == ()


def test_the_words_of_a_term_have_to_stand_close_together():
    far = "the voice " + "and so on " * 6 + "is quieter, and the music, fix the mix"
    assert read(far, fields=_audio()).terms == ()


def test_a_heavy_match_shows_its_field_without_a_cue_and_a_light_one_does_not():
    light = "the voice is quiet with music"
    heavy = "the voice is quiet with music, sidechain style"
    assert read(light, fields=_audio(cues=())).fields == ()
    assert [hit.key for hit in read(heavy, fields=_audio(cues=())).fields] == ["audio"]


def test_everyday_code_words_are_never_part_of_a_fingerprint():
    assert not field_terms._printable("javascript")
    assert not field_terms._printable("container")
    assert field_terms._printable("quieter")
    term = {"term": "t", "means": "m", "said": {"en": ["convert the script to javascript"]}}
    assert _make(terms=[term]).terms[0].print == ()


def test_a_phrase_of_the_lexicon_outranks_words_that_only_fit_a_fingerprint():
    video = _make("video", cues=["clip"], terms=[_KEYFRAME])
    fields = _with_rare_words(video, _make("audio", cues=["mix"], terms=[_DUCKING]))
    said = "the clip animation jumps, and the voice is quieter with music, sidechain, mix"
    reading = read(said, fields=fields)
    assert reading.fields[0].key == "video"
    assert {hit.key for hit in reading.fields} == {"video", "audio"}


def test_a_part_of_a_terms_name_or_an_identifier_of_it_names_the_term():
    term = TermHit(
        field="Audio", term="loudness normalization (LUFS)", means="", said="s",
        code=("lufs", "normalize_loudness", "loudness"),
    )
    reading = Reading(fields=(FieldHit("audio", "Audio", 3),), terms=(term,))
    assert reading.unused("Bring every episode to -14 LUFS.") == ()
    assert reading.unused("Call normalize_loudness() on export.") == ()
    assert reading.unused("The loudness differs between episodes.") == (term,)
