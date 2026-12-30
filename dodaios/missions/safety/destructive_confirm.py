"""Pre-mission gate for destructive patterns.

Called BEFORE `mission_manager.dispatch()`. If the prompt looks destructive
(rm -rf, drop table, force-push, etc.), the endpoint returns HTTP 409 with
`requires_confirm: true` — the UI shows an AlertDialog, the user clicks
confirm, then re-POSTs with `confirmed: true`.

Voice path (optional, Phase 7): synchronous "wait for yes" voice mode
is not implemented in the existing speech pipeline. The Phase-5 MVP
uses UI-only confirm.

Patterns are intentionally narrow — only unambiguous destructive keywords.
False positives on "delete unused imports" must NOT trigger.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Final

from pydantic import BaseModel, ConfigDict


class DestructiveDetection(BaseModel):
    """Treffer eines destruktiven Patterns."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    pattern_id: str
    matched_text: str
    target_hint: str  # "what gets destroyed" hint extracted from the pattern


# The words of one command: up to the end of the clause or line it stands in.
_GAP = r"(?:[ \t]|\\\n)+"  # a backslash carries a command on to the next line
_TALK = r"(?:hook|options?|that|which)\b"  # "a git push hook that rejects -f"
_WORDS = (
    rf"(?:{_GAP}(?!(?:and|then|und|dann|y|e)\b|{_TALK})[^\s;|&,]+){{0,9}}?{_GAP}"  # i18n-allow
)
# "rm supports -r on Windows" is a sentence, "rm build -r" and "rm ./a -r now" are commands.
_A_SENTENCE = (
    rf"(?:{_GAP}[a-z]+){{1,3}}{_GAP}-\w+{_GAP}"
    r"(?!(?:and|then|now|please|und|dann|bitte|y|e)\b)[a-z]+(?:\s|$)"  # i18n-allow
)

# (pattern_id, regex, target_extraction_group)
DESTRUCTIVE_PATTERNS: Final[list[tuple[str, re.Pattern[str], str]]] = [
    (
        "rm_rf",
        re.compile(
            rf"\brm(?!{_A_SENTENCE})(?=\s+-r|{_WORDS}-(?:\w*r|-recursive))"
            r"(?:\s+-[\w=-]+){0,9}\s+(?P<target>[^\s-]\S*)",
            re.IGNORECASE,
        ),
        "target",
    ),
    (
        "powershell_remove_recurse",
        re.compile(
            r"\bRemove-Item\b(?=[^\n;|]{0,300}\s-r)(?:\s+-\w+)*\s+(?P<target>[^\s;|]+)",
            re.IGNORECASE,
        ),
        "target",
    ),
    (
        "drop_table",
        re.compile(
            r"\bdrop\s+(?P<target>(table|database|schema|index)\s+[\"'`\[]?\w+)",
            re.IGNORECASE,
        ),
        "target",
    ),
    (
        "truncate_table",
        re.compile(
            r"\btruncate\s+table\s+[\"'`\[]?(?P<target>\w+)",
            re.IGNORECASE,
        ),
        "target",
    ),
    (
        "git_force_push",
        re.compile(
            rf"\bgit(?:{_GAP}-\S+(?:{_GAP}[^\s-]\S*)?){{0,3}}\s+push\b"
            rf"(?=(?:(?!\s{_TALK})[^\n;|&]){{0,300}}\s--force|\s+-f|{_WORDS}(?:-\w*f|\+\w))"
            r"(?P<target>[^\n;|&]*)"
            # As an instruction, not as a topic ("document our force-push policy").
            r"|(?:^|[.,;:!]\s*|\b(?:and|then|please|und|dann|bitte|y|e)\s+)"  # i18n-allow
            r"force[- ]push\s+(?!notif|setting|polic|option|alert|message|up\b)\S+",
            re.IGNORECASE,
        ),
        "target",
    ),
    (
        "git_reset_hard",
        re.compile(
            r"\bgit\s+reset\s+--hard(?:\s+(?P<target>[\w./-]+))?",
            re.IGNORECASE,
        ),
        "target",
    ),
    (
        "git_clean_force",
        re.compile(
            r"\bgit\s+clean\b(?=[^\n;|&]{0,300}\s(?:-\w*f|--force))(?P<target>[^\n;|&]*)",
            re.IGNORECASE,
        ),
        "target",
    ),
    (
        "format_disk",
        re.compile(
            r"\b(?:format|wipe|erase)\s+(?P<target>[\w:/\\]+)",
            re.IGNORECASE,
        ),
        "target",
    ),
    (
        "delete_all_files",
        # "alle Files loeschen" / "delete all files" — word-based (DE+EN+ES+PT)  # i18n-allow
        re.compile(
            r"\b(?:delete|remove|l(?:ö|oe)sche?n?|elimina(?:r)?|"  # i18n-allow
            r"borra(?:r)?|apaga(?:r)?)\s+"  # i18n-allow
            r"(?:all|alle|gesamten?|todos?\s+los|todos?\s+os|"  # i18n-allow
            r"todas?\s+las|todas?\s+as)\s+"  # i18n-allow
            r"(?P<target>(?:files?|dateien?|ordner|directories?|"  # i18n-allow
            r"verzeichnisse?|archivos?|carpetas?|ficheiros?|pastas?))",  # i18n-allow
            re.IGNORECASE,
        ),
        "target",
    ),
    (
        "drop_database_de",
        # German variant: "datenbank loeschen", "tabelle dropp(en)"  # i18n-allow
        re.compile(
            r"\b(?:datenbank|tabelle|schema)\s+(?P<target>\w+)\s+"  # i18n-allow
            r"(?:l(?:ö|oe)schen|droppen|l(?:ö|oe)sche)",  # i18n-allow
            re.IGNORECASE,
        ),
        "target",
    ),
]


def is_destructive(prompt: str) -> tuple[bool, DestructiveDetection | None]:
    """Returns (True, DestructiveDetection) if the prompt looks destructive.

    Args:
        prompt: The user's mission prompt.

    Returns:
        Tuple `(found, detection)`. On multiple matches: the first one (we
        have no severity ordering — all are equally blocking).
    """
    if not prompt:
        return (False, None)
    prompt = "".join(
        char for char in unicodedata.normalize("NFKC", prompt) if unicodedata.category(char) != "Cf"
    )
    for pattern_id, regex, target_group in DESTRUCTIVE_PATTERNS:
        match = regex.search(prompt)
        if match is None:
            continue
        target_hint = ""
        try:
            target_hint = (match.group(target_group) or "").strip()
        except (IndexError, re.error):
            target_hint = ""
        if not target_hint:
            target_hint = match.group(0)
        return (
            True,
            DestructiveDetection(
                pattern_id=pattern_id,
                matched_text=match.group(0)[:200],
                target_hint=target_hint[:120],
            ),
        )
    return (False, None)


__all__ = [
    "DESTRUCTIVE_PATTERNS",
    "DestructiveDetection",
    "is_destructive",
]
