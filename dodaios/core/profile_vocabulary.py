"""The profile fields the assistant may learn, and what it must never record.

Shared by the ``update_profile`` tool, the REST editor and the capture of facts
from a conversation, so the three writers cannot disagree about the vocabulary
(the BUG-008 enum-drift class). Pure data: it lives below all three.
"""

from __future__ import annotations

# Canonical field allow-list per cluster. The tool refuses fields outside this
# map so the brain cannot write fields the Knowledge matrix never renders (that
# would be silent multi-layer enum drift — BUG-008 class
# bugs #2). It must stay BYTE-FOR-BYTE in sync with ProfileView.tsx's
# CLUSTER_FIELD_KEYS (the UI is the authority for what is visible). The parity is
# pinned by test_profile_update.py::test_canonical_fields_match_matrix_ui.
# NOTE: when adding a *list* field here, also add it to LIST_FIELDS below.
CANONICAL_FIELDS: dict[str, frozenset[str]] = {
    "identity": frozenset({
        "name", "preferred_address", "pronouns", "primary_language",
        "languages", "timezone", "devices", "about",
    }),
    "communication": frozenset({
        "directness", "formality", "verbosity", "humor_types", "emoji_ok",
    }),
    "work_style": frozenset({"focus_mode", "planning_horizon"}),
    "values": frozenset({"top_values", "pet_peeves", "motivations"}),
    "relationship": frozenset({"feedback_pref"}),
}

# Fields that hold a list — an append (deduped) rather than a scalar set. The
# field type is authoritative: a list field is ALWAYS appended, even if the
# model passes operation="set" (so it can never clobber a list into a scalar).
LIST_FIELDS: frozenset[tuple[str, str]] = frozenset({
    ("identity", "languages"),
    ("identity", "devices"),
    ("communication", "humor_types"),
    ("values", "top_values"),
    ("values", "pet_peeves"),
    ("values", "motivations"),
})

# Boolean fields — coerce the truthy/falsey spellings the model may emit.
BOOL_FIELDS: frozenset[tuple[str, str]] = frozenset({
    ("communication", "emoji_ok"),
})

# Privacy contract (USER.md "Do Not Record" + the legacy curator validator):
# never persist these categories, however the model phrases them. Matched
# case-insensitively as substrings of value + evidence.
DO_NOT_RECORD: tuple[str, ...] = (
    "politik", "politisch", "political", "partei", "wahl",
    "religion", "religiös", "religioes", "religious", "kirche", "glaube an gott",  # i18n-allow (DE match vocabulary for a privacy-category filter)
    "diagnose", "diagnos", "depression", "angststörung", "anxiety",  # i18n-allow (DE match vocabulary for a privacy-category filter)
    "therapie", "therapy", "medikament", "krankheit", "mental health",
    "suizid", "suicide", "mbti", "myers-briggs", "enneagram",
)
