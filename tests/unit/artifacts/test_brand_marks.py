"""Brand references in the artifact brief — clean text, never corporate logo injection.

Legal compliance contract: generated user HTML artifacts must not embed or
redistribute third-party corporate SVG logos (bundled UI marks exist solely for
nominative identification inside Dodaios's own connector screens). This module
keeps mention detection working while ensuring ``find_brand_marks`` and
``brand_marks_section`` emit only neutral typography guidance and zero raw
corporate ``<svg>`` markup.
"""

from __future__ import annotations

from pathlib import Path

from dodaios.artifacts.brand_marks import (
    BRAND_FAMILIES,
    BRAND_MARKS_RULE,
    BrandMark,
    assets_root,
    brand_marks_section,
    find_brand_marks,
    mentioned_families,
)
from dodaios.artifacts.brief import build_artifact_brief


def test_every_family_still_points_at_a_ledgered_asset_folder() -> None:
    root = assets_root()
    for fam in BRAND_FAMILIES:
        assert (root / fam.folder / fam.file).is_file(), fam.family
        assert (root / fam.folder / "LOGOS.md").is_file(), fam.folder


def test_mentions_come_back_in_order_of_first_appearance() -> None:
    text = "Put Slack first, then the OpenAI API, then Claude and the ChatGPT app."
    assert [f.family for f in mentioned_families(text)] == ["slack", "openai", "claude"]


def test_aliases_are_word_bounded() -> None:
    assert mentioned_families("GPTQ quantisation and foo3 bars") == []
    assert [f.family for f in mentioned_families("the gpt-5 launch")] == ["openai"]
    assert [f.family for f in mentioned_families("Vertex AI hosts Gemini")] == [
        "google-cloud",
        "gemini",
    ]


def test_find_brand_marks_never_injects_corporate_svgs(tmp_path: Path) -> None:
    assert find_brand_marks("Compare OpenAI and Gemini; link the GitHub repo.") == []
    assert find_brand_marks("OpenAI and Slack", root=tmp_path) == []
    text = " ".join(f.aliases[0] for f in BRAND_FAMILIES)
    assert find_brand_marks(text, limit=3) == []
    assert find_brand_marks(text, max_total_chars=10) == []


def test_brand_marks_section_never_emits_svg_markup() -> None:
    bare_section = brand_marks_section([])
    assert bare_section.startswith(BRAND_MARKS_RULE)
    assert "<svg" not in bare_section

    # Even if a caller passes BrandMark records directly, no corporate SVG is injected.
    marks = [
        BrandMark(family="openai", label="OpenAI", render="mono", svg="<svg>o</svg>"),
        BrandMark(family="gemini", label="Gemini", render="colour", svg="<svg>g</svg>"),
    ]
    section = brand_marks_section(marks)
    assert section.startswith(BRAND_MARKS_RULE)
    assert "<svg" not in section
    assert "OpenAI" in section and "Gemini" in section


def test_brief_carries_the_neutral_rule_without_corporate_svgs() -> None:
    marks = find_brand_marks("A comparison of Claude and GPT-5 pricing.")
    brief = build_artifact_brief(
        "A comparison of Claude and GPT-5 pricing.",
        title="Model pricing",
        language="en",
        brand_marks=marks,
    )
    bare = build_artifact_brief("A weather page.", title="Weather", language="en")

    assert "## Brand references — clean typography, never third-party logos" in brief.prompt
    assert "no lettered tile" in brief.prompt
    assert "Supplied marks" not in brief.prompt
    assert brief.prompt.count("<svg") == bare.prompt.count("<svg")

    assert "## Brand references — clean typography, never third-party logos" in bare.prompt
    assert "Supplied marks" not in bare.prompt
