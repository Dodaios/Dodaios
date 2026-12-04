"""Single source of truth for the contact ``relationship`` vocabulary.

Why this module exists
======================

``relationship`` is an enum-like value that lives in four places at once
(see ``docs/anti-drift-three-layer.md``):

1. **Producer** — :mod:`dodaios.contacts.store` writes it into the ``<slug>.md``
   frontmatter; it imports the symbolic constants from here, never a raw string.
2. **Persistence** — the YAML frontmatter key ``relationship`` (the contact
   ``.md`` file; there is no SQL layer for contacts).
3. **Pydantic** — :mod:`dodaios.ui.web.contacts_routes` types the field with the
   :data:`Relationship` ``Literal`` so an unknown value is a 422/400, not a
   silent write.
4. **UI label** — the ``contacts.rel.*`` i18n keys.

The import-time assertion below fails the process at boot if the ``Literal``
ever drifts from the tuple — the cheap insurance against the BUG-008
multi-layer-enum-drift class (AP-4).
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal, get_args

# --- Layer 0: symbolic constants (import these at call sites, never the string).
REL_FAMILY = "family"
REL_FRIEND = "friend"
REL_COLLEAGUE = "colleague"
REL_PARTNER = "partner"
REL_ACQUAINTANCE = "acquaintance"
REL_OTHER = "other"

#: All accepted ``relationship`` values. Order is stable for the UI select and
#: for tests asserting against ``typing.get_args(Relationship)``.
RELATIONSHIPS: tuple[str, ...] = (
    REL_FAMILY,
    REL_FRIEND,
    REL_COLLEAGUE,
    REL_PARTNER,
    REL_ACQUAINTANCE,
    REL_OTHER,
)

#: Sensible default when none is supplied but a concrete value is required.
DEFAULT_RELATIONSHIP = REL_OTHER

#: Pydantic/typing layer. MUST stay in lockstep with :data:`RELATIONSHIPS`.
Relationship = Literal[
    "family", "friend", "colleague", "partner", "acquaintance", "other"
]

# Runtime guard: fail loudly at import time if the Literal drifts from the tuple.
assert set(get_args(Relationship)) == set(RELATIONSHIPS), (
    "Relationship Literal drifted from RELATIONSHIPS — update both layers "
    "(see docs/anti-drift-three-layer.md)."
)


def normalize_relationship(value: str | None) -> str | None:
    """Normalise a relationship string to its canonical form.

    - ``None`` or blank → ``None`` (the field is optional).
    - A known value (case-insensitive, surrounding whitespace ignored) →
      the canonical lowercase form.
    - Anything else → :class:`ValueError` (callers map this to a 400).
    """
    if value is None:
        return None
    v = value.strip().lower()
    if not v:
        return None
    if v not in set(RELATIONSHIPS):
        raise ValueError(
            f"Unknown relationship {value!r}. Valid: {', '.join(RELATIONSHIPS)}."
        )
    return v


#: Optional outbound AI-calling consent defaults (UWG § 7 / TCPA / EU AI Act).
#: Backwards-compatible defaults so existing contact records without these
#: frontmatter keys continue to load unchanged.
DEFAULT_AI_CALL_CONSENT: bool = False
DEFAULT_DO_NOT_CALL: bool = False


@dataclass(frozen=True)
class ContactCallConsent:
    """Optional outbound-call consent and opt-out metadata for a contact."""

    ai_call_consent: bool = DEFAULT_AI_CALL_CONSENT
    do_not_call: bool = DEFAULT_DO_NOT_CALL

    @classmethod
    def from_contact(cls, contact: Any) -> ContactCallConsent:
        """Resolve consent flags from a Contact object or frontmatter mapping."""
        if contact is None:
            return cls()
        meta = getattr(contact, "_meta", None)
        if not isinstance(meta, Mapping):
            meta = contact if isinstance(contact, Mapping) else {}
        ai_call_consent = bool(
            getattr(
                contact,
                "ai_call_consent",
                meta.get("ai_call_consent", DEFAULT_AI_CALL_CONSENT),
            )
        )
        do_not_call = bool(
            getattr(
                contact,
                "do_not_call",
                meta.get("do_not_call", DEFAULT_DO_NOT_CALL),
            )
        )
        return cls(ai_call_consent=ai_call_consent, do_not_call=do_not_call)


__all__ = [
    "ContactCallConsent",
    "DEFAULT_AI_CALL_CONSENT",
    "DEFAULT_DO_NOT_CALL",
    "DEFAULT_RELATIONSHIP",
    "REL_ACQUAINTANCE",
    "REL_COLLEAGUE",
    "REL_FAMILY",
    "REL_FRIEND",
    "REL_OTHER",
    "REL_PARTNER",
    "RELATIONSHIPS",
    "Relationship",
    "normalize_relationship",
]
