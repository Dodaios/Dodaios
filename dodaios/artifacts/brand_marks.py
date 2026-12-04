"""Neutral brand-reference rules for generated user HTML artifacts.

Third-party corporate logos bundled for Dodaios's own connector screens are
nominative UI identifiers for those integrations — they must NOT be copied,
re-embedded, or redistributed into arbitrary user-generated HTML pages.

This module keeps the public lookup/formatting surface so artifact briefs can
still recognise mentioned companies or products, while instructing workers to
render every third-party name in clean typography (or a subtle neutral pill)
with zero injected corporate SVGs and zero invented logo imitations.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

from dodaios.core.paths import repo_root

Render = Literal["colour", "mono"]

# Kept for backwards-compatible introspection via ``assets_root()``; this
# module no longer reads or injects third-party SVGs into generated HTML.
_ASSETS_SUBDIR: Final = Path("dodaios") / "ui" / "web" / "frontend" / "src" / "assets"

MAX_MARKS: Final = 8
MAX_TOTAL_SVG_CHARS: Final = 24_000


@dataclass(frozen=True)
class BrandFamily:
    """One recognised company/product family and the aliases that name it."""

    family: str
    label: str
    folder: str
    file: str
    render: Render
    aliases: tuple[str, ...]


# Order matters twice: a longer alias must win over a shorter one it contains
# ("Google Cloud" before any bare "Google"), and the table's order is the
# tie-break when two families first appear at the same position.
BRAND_FAMILIES: Final[tuple[BrandFamily, ...]] = (
    BrandFamily(
        "google-cloud",
        "Google Cloud / Vertex AI",
        "providers",
        "google-cloud.svg",
        "colour",
        ("Google Cloud", "Vertex AI", "Vertex"),
    ),
    BrandFamily(
        "gemini",
        "Gemini",
        "providers",
        "gemini.svg",
        "colour",
        ("Gemini", "Google DeepMind", "DeepMind"),
    ),
    BrandFamily(
        "openai",
        "OpenAI",
        "providers",
        "openai.svg",
        "mono",
        ("OpenAI", "ChatGPT", "GPT-5", "GPT-4", "GPT", "Codex", "Whisper", "o3", "o4"),
    ),
    BrandFamily(
        "claude", "Claude / Anthropic", "providers", "claude.svg", "colour", ("Anthropic", "Claude")
    ),
    BrandFamily("xai", "xAI / Grok", "providers", "xai.svg", "mono", ("xAI", "Grok")),
    BrandFamily("nvidia", "NVIDIA", "providers", "nvidia.svg", "colour", ("NVIDIA", "Nvidia")),
    BrandFamily("ollama", "Ollama", "providers", "ollama.svg", "mono", ("Ollama",)),
    BrandFamily("groq", "Groq", "providers", "groq.svg", "mono", ("Groq",)),
    BrandFamily("openrouter", "OpenRouter", "providers", "openrouter.svg", "mono", ("OpenRouter",)),
    BrandFamily(
        "elevenlabs",
        "ElevenLabs",
        "providers",
        "elevenlabs.svg",
        "mono",
        ("ElevenLabs", "Eleven Labs"),
    ),
    BrandFamily("cartesia", "Cartesia", "providers", "cartesia.svg", "colour", ("Cartesia",)),
    BrandFamily("github", "GitHub", "brands", "github.svg", "mono", ("GitHub",)),
    BrandFamily("vercel", "Vercel", "brands", "vercel.svg", "mono", ("Vercel",)),
    BrandFamily("notion", "Notion", "brands", "notion.svg", "mono", ("Notion",)),
    BrandFamily("slack", "Slack", "brands", "slack.svg", "colour", ("Slack",)),
    BrandFamily("discord", "Discord", "brands", "discord.svg", "colour", ("Discord",)),
    BrandFamily("telegram", "Telegram", "brands", "telegram.svg", "colour", ("Telegram",)),
    BrandFamily("spotify", "Spotify", "brands", "spotify.svg", "colour", ("Spotify",)),
    BrandFamily(
        "youtube_music",
        "YouTube Music",
        "brands",
        "youtube_music.svg",
        "colour",
        ("YouTube Music",),
    ),
    BrandFamily("gmail", "Gmail", "brands", "gmail.svg", "colour", ("Gmail",)),
    BrandFamily(
        "google_calendar",
        "Google Calendar",
        "brands",
        "google_calendar.svg",
        "colour",
        ("Google Calendar",),
    ),
    BrandFamily(
        "google_drive", "Google Drive", "brands", "google_drive.svg", "colour", ("Google Drive",)
    ),
    BrandFamily("dropbox", "Dropbox", "brands", "dropbox.svg", "colour", ("Dropbox",)),
    BrandFamily("linear", "Linear", "brands", "linear.svg", "colour", ("Linear",)),
    BrandFamily("asana", "Asana", "brands", "asana.svg", "colour", ("Asana",)),
    BrandFamily("airtable", "Airtable", "brands", "airtable.svg", "colour", ("Airtable",)),
    BrandFamily("todoist", "Todoist", "brands", "todoist.svg", "colour", ("Todoist",)),
    BrandFamily("clickup", "ClickUp", "brands", "clickup.svg", "colour", ("ClickUp",)),
    BrandFamily("supabase", "Supabase", "brands", "supabase.svg", "colour", ("Supabase",)),
    BrandFamily("canva", "Canva", "brands", "canva.svg", "colour", ("Canva",)),
    BrandFamily(
        "home_assistant",
        "Home Assistant",
        "brands",
        "home_assistant.svg",
        "colour",
        ("Home Assistant",),
    ),
    BrandFamily("cal_com", "Cal.com", "brands", "cal_com.svg", "mono", ("Cal.com",)),
)


@dataclass(frozen=True)
class BrandMark:
    """Compatibility record for a brand reference (never embeds corporate SVGs)."""

    family: str
    label: str
    render: Render
    svg: str = ""


def assets_root() -> Path:
    """The folder where the app's UI mark ledgers live (not injected into artifacts)."""
    return repo_root() / _ASSETS_SUBDIR


def _alias_pattern(alias: str) -> re.Pattern[str]:
    # Word-bounded, case-insensitive; "GPT" must not match "GPTQ" or "egpt",
    # and "o3" must not match inside "foo3". Dots and hyphens in the alias are
    # literal.
    return re.compile(r"(?<![A-Za-z0-9])" + re.escape(alias) + r"(?![A-Za-z0-9])", re.IGNORECASE)


def mentioned_families(text: str) -> list[BrandFamily]:
    """The families a request names, in order of first mention."""
    hits: list[tuple[int, int, BrandFamily]] = []
    for order, fam in enumerate(BRAND_FAMILIES):
        first = None
        for alias in fam.aliases:
            m = _alias_pattern(alias).search(text)
            if m and (first is None or m.start() < first):
                first = m.start()
        if first is not None:
            hits.append((first, order, fam))
    hits.sort()
    return [fam for _, _, fam in hits]


def find_brand_marks(
    text: str,
    *,
    root: Path | None = None,
    limit: int = MAX_MARKS,
    max_total_chars: int = MAX_TOTAL_SVG_CHARS,
) -> list[BrandMark]:
    """Return an empty list so generated user HTML never embeds corporate logos.

    The signature is preserved for callers; ``text``, ``root``, ``limit``, and
    ``max_total_chars`` are accepted cleanly without reading or redistributing
    third-party SVG marks into user-generated artifacts.
    """
    _ = (text, root, limit, max_total_chars)
    return []


BRAND_MARKS_RULE: Final = """\
## Brand references — clean typography, never third-party logos
When the page names a company or product, set its name in clean text — styled \
with the page's own typography, optionally paired with a subtle neutral pill or \
a small neutral accent dot in the page's palette. Do NOT embed, redraw, trace, \
or imitate third-party corporate logos or trademarked symbols, and NEVER stand a \
fake logo in: no lettered tile ("G", "OA", "A" in a coloured square), no emoji, \
no invented brand glyph, no generic "AI" spark. Naming a vendor is purely \
descriptive and never implies endorsement or affiliation."""


def brand_marks_section(marks: list[BrandMark]) -> str:
    """Return the neutral typography rule for brand mentions (never raw SVGs)."""
    if not marks:
        return (
            BRAND_MARKS_RULE
            + "\nRender any company or product names in clean text or neutral labels "
            "without third-party logos."
        )
    labels = ", ".join(mark.label for mark in marks if mark.label)
    if not labels:
        return BRAND_MARKS_RULE
    return (
        BRAND_MARKS_RULE
        + f"\nMentioned names ({labels}): set each in clean text or a neutral pill; "
        "do not embed third-party logos."
    )


__all__ = [
    "BRAND_FAMILIES",
    "BRAND_MARKS_RULE",
    "MAX_MARKS",
    "MAX_TOTAL_SVG_CHARS",
    "BrandFamily",
    "BrandMark",
    "assets_root",
    "brand_marks_section",
    "find_brand_marks",
    "mentioned_families",
]
