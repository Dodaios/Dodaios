"""Static metadata for the first-time onboarding guide.

Single source of truth for the shipped Terms version, the canonical step
order, and the informational trademark reference links shown on the
wake-word step. There is deliberately NO denylist — the user chooses any
activation word and self-certifies responsibility (see docs/legal/TERMS.md).
"""

from __future__ import annotations

import logging
from pathlib import Path

from dodaios.core.branding import DISTRIBUTION_NAMES

logger = logging.getLogger(__name__)

CURRENT_TERMS_VERSION = "1.2"

# Canonical step order — must match SETUP_STEP_IDS in the frontend
# (components/onboarding/setup/setupSteps.ts). Setup is one window with three
# steps — the assistant's name (which is its wake word), connecting an AI
# (subscriptions and an API key), and how the user talks to it — followed by
# "tour": the user's pet walks the real app and explains each section. The
# walk is one persisted step; onboarding completes, with its one unconditional
# fresh restart (onboarding_routes._schedule_fresh_restart), when it ends, so
# the wake-word and macOS permission changes made during setup take effect.
# There is NO permissions step (just-in-time permissions, AP-35): nothing asks
# macOS for anything during first run except where a switch IS the gesture.
# A stored legacy step id (e.g. "permissions") resumes at "name" (frontend
# ``resumeStep``); the backend never validates the stored id.
ONBOARDING_STEPS: list[str] = [
    "name",
    "connect",
    "voice",
    "tour",
]

# Informational only; not exhaustive and possibly out of date (stated in the UI).
WAKE_WORD_LEGAL_REFERENCES: list[dict[str, str]] = [
    {"label": "EUIPO trademark search (EU)", "url": "https://euipo.europa.eu/eSearch/"},
    {"label": "USPTO trademark search (US)", "url": "https://www.uspto.gov/trademarks/search"},
    {"label": "WIPO Global Brand Database", "url": "https://branddb.wipo.int/"},
    {"label": "DPMA register (Germany)", "url": "https://register.dpma.de/"},
]

# docs/legal/TERMS.md relative to the repo root (this file: dodaios/setup/onboarding_meta.py).
_TERMS_PATH = Path(__file__).resolve().parents[2] / "docs" / "legal" / "TERMS.md"

_TERMS_FALLBACK = (
    f"Dodaios — Terms of Use & Disclaimer (v{CURRENT_TERMS_VERSION})\n\n"
    "Dodaios is free, open-source software maintained by Ruben Lütke "  # i18n-allow
    "(contact@dodaios.ai) and licensed under the Apache License, Version 2.0, "
    "separate from optional third-party services. You are solely responsible for "
    "how you configure and use it, including your choice of activation word and "
    "compliance with applicable trademark law. Not affiliated with any third-party "
    "rights holder. Dodaios is the software project's name, separate from the "
    "assistant name and activation word you choose. Working data is stored locally "
    "on the computer or server running the app; remote and connected features send "
    "data to their configured services. The shipped Google, Slack, and Figma "
    "sign-in clients can optionally use the project-run token.personaljarvis.ai "
    "OAuth broker, hosted on Cloudflare, for token exchange and refresh. It receives "
    "authorization codes, PKCE verifiers, client and redirect information, and "
    "refresh tokens, and handles provider token responses ephemerally in memory only "
    "with no persistent storage of tokens or payloads; you can always bring your own "
    "OAuth client credentials (BYO). Connected services have their own terms; your "
    "accounts, keys, and costs are your responsibility. Use microphone recording "
    "lawfully, including any required consent. Dodaios does not provide legal, tax, "
    "financial, or medical advice; verify all deadlines and third-party terms "
    "independently. Nothing excludes mandatory statutory liability (including intent, "
    "gross negligence, injury to life, body, or health, fraudulent concealment of "
    "defects, or ProdHaftG); otherwise, free open-source software is provided without "
    "warranty under applicable statutory gratuitous-provision limits (including "
    "Sections 521, 523, 524, and 309 No. 7 BGB). English is the reference text "
    "without limiting mandatory statutory consumer or user rights. Acceptance is "
    "recorded locally. The full terms document could not be loaded from disk."
)


def read_terms_text() -> str:
    """Return the canonical English Terms text. Best-effort: never raises."""
    import sysconfig

    # A wheel can be installed in a virtual environment or with pip --user.
    data_roots = (
        sysconfig.get_path("data"),
        sysconfig.get_path("data", scheme=sysconfig.get_preferred_scheme("user")),
    )
    # A wheel under the earlier distribution name installs under that name.
    installed_paths = (
        Path(root) / "share" / distribution / "docs" / "legal" / "TERMS.md"
        for root in data_roots
        for distribution in DISTRIBUTION_NAMES
    )
    for terms_path in dict.fromkeys((_TERMS_PATH, *installed_paths)):
        try:
            return terms_path.read_text(encoding="utf-8")
        except OSError as exc:
            logger.debug("read_terms_text: cannot read %s: %s", terms_path, exc)
    logger.warning("read_terms_text: canonical document unavailable; using fallback")
    return _TERMS_FALLBACK


__all__ = [
    "CURRENT_TERMS_VERSION",
    "ONBOARDING_STEPS",
    "WAKE_WORD_LEGAL_REFERENCES",
    "read_terms_text",
]
