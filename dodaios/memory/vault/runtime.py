"""The process-wide memory vault and the helpers prompt builders and tools call.

``prompt_block()`` is what every engine (chat, realtime voice, GPT-Live)
puts into its instructions; ``remember_explicitly()`` is what a "remember
that ..." request writes. Both are cheap: the block is cached and only
rebuilt after a write.
"""

from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dodaios.memory.vault.identifiers import extract_identifiers
from dodaios.memory.vault.models import Memory, WriteResult
from dodaios.memory.vault.store import MemoryVault
from dodaios.rsi import overlay, params

log = logging.getLogger(__name__)

VAULT_FILENAME = "vault.db"

_HEADER = (
    "## What you know about the user (long-term memory)\n"
    "Follow stored preferences and standing instructions consistently across "
    "conversations unless the user explicitly overrides or revokes them; use "
    "other facts when helpful and never recite them unprompted. Search with "
    "memory-search for anything not listed here."
)

_active: MemoryVault | None = None
_lock = threading.Lock()
_cache: dict[bool, tuple[int, str]] = {}
_generation = 0
_budgets = {"full": 2400, "compact": 1200}


def vault_path(config: Any) -> Path:
    """``memory.vault.path`` if set, else ``<memory.data_dir>/memory/vault.db``."""
    memory = getattr(config, "memory", None)
    vault_cfg = getattr(memory, "vault", None)
    explicit = str(getattr(vault_cfg, "path", "") or "").strip()
    if explicit:
        return Path(explicit).expanduser()
    from dodaios.core.config import DATA_DIR

    data_dir = str(getattr(memory, "data_dir", "") or "").strip()
    base = Path(data_dir) if data_dir and data_dir not in ("./data", "data") else DATA_DIR
    return base / "memory" / VAULT_FILENAME


def open_from_config(config: Any) -> MemoryVault | None:
    """Open the vault and make it the active one; ``None`` when switched off."""
    vault_cfg = getattr(getattr(config, "memory", None), "vault", None)
    if vault_cfg is not None and not getattr(vault_cfg, "enabled", True):
        set_active(None)
        return None
    if _active is not None:
        return _active
    if vault_cfg is not None:
        _budgets["full"] = int(getattr(vault_cfg, "profile_max_chars", 2400))
        _budgets["compact"] = max(400, _budgets["full"] // 2)
    vault = MemoryVault(vault_path(config))
    set_active(vault)
    return vault


def _bump_locked() -> None:
    global _generation
    _generation += 1
    _cache.clear()


def set_active(vault: MemoryVault | None) -> None:
    global _active
    with _lock:
        old, _active = _active, vault
        _bump_locked()
    if old is not None and old is not vault:
        try:
            old.close()
        except Exception:  # broad-except: closing an old handle never fails a swap
            log.debug("memory vault: could not close the old handle", exc_info=True)


def active() -> MemoryVault | None:
    return _active


def changed() -> None:
    """Drop the cached prompt block; called after every write."""
    with _lock:
        _bump_locked()


def budget_chars(*, compact: bool = False) -> int:
    """Characters the always-on block may use (voice gets the compact budget)."""
    return _budgets["compact" if compact else "full"]


def prompt_block(*, compact: bool = False, vault: MemoryVault | None = None) -> str:
    """The always-on memory block, ``""`` while no vault runs or it is empty.

    ``vault`` reads another vault than the live one (a benchmark run's copy).
    Such a read, and any read inside a benchmark run, neither uses nor fills
    the cache: the cache belongs to live turns.
    """
    replay = vault is not None or overlay.replaying()
    with _lock:
        target = vault or _active
        if target is None:
            return ""
        gen = _generation
        if not replay:
            cached = _cache.get(compact)
            if cached is not None and cached[0] == gen:
                return cached[1]
    try:
        body = target.profile_block(max_chars=_budgets["compact" if compact else "full"])
    except Exception:  # broad-except: a vault fault never breaks a prompt build
        log.warning("memory vault: could not build the prompt block", exc_info=True)
        return ""
    block = f"{_HEADER}\n{body}" if body else ""
    if not replay:
        with _lock:
            if _generation == gen and _active is target:
                _cache[compact] = (gen, block)
    return block


# Words that hint at a kind, in the shipped input languages.
_WORDS = {
    "procedural": (
        "always never don't stop avoid reply answer format "
        "immer nie niemals künftig zukünftig antworte vermeide duze sieze "  # i18n-allow
        "siempre nunca"  # i18n-allow
    ),
    "preference": (
        "like love hate prefer prefers preferred favorite favourite concise brief detailed "
        "emojis smalltalk "
        "mag liebe hasse lieber bevorzuge bevorzugt kurz ausführlich direkt "  # i18n-allow
        "prefiero gusta"  # i18n-allow
    ),
    "relationship": (
        "wife husband partner girlfriend boyfriend mother father mom dad sister brother "
        "son daughter friend colleague boss "
        "frau mann freundin freund mutter vater schwester bruder sohn tochter "  # i18n-allow
        "kollege kollegin chef chefin"  # i18n-allow
    ),
    "project": (
        "project deadline goal plan launch projekt ziel abgabe frist"  # i18n-allow
    ),
}

#: Words that say nothing about what a message is about (shipped input languages).
_STOPWORDS = frozenset(
    (
        "the and you your what when where who how why can could would should will "
        "are was were have has had this that these those with from for about into "
        "please tell know remember just also some any more much very "
        "der die das und ich du wir ihr sie ist sind war was wer wie wo wann warum "  # i18n-allow
        "ein eine einen dem den des mit von für über auf noch auch bitte mal mir "  # i18n-allow
        "mich dir dich mein meine kannst kann weißt hast habe nicht oder aber "  # i18n-allow
        "que los las una por para como con del pero"  # i18n-allow
    ).split()
)

#: Budget and size of the per-message recall are the parameters ``recall.turn_max_chars``,
#: ``recall.turn_limit`` and ``recall.relative_floor`` (dodaios/rsi/params/catalog.py).

_TURN_HEADER = (
    "## Possibly relevant memories (looked up for this message)\n"
    "From the user's long-term memory; use them only if they fit the question."
)


@dataclass(frozen=True, slots=True)
class Recall:
    """What one message brings to the model's mind."""

    #: Ids of the memories the always-on block holds anyway.
    in_mind: frozenset[str]
    #: The memories looked up for this message, best first.
    chosen: tuple[Memory, ...]
    #: Their lines as the prompt shows them.
    lines: tuple[str, ...]

    @property
    def chars(self) -> int:
        """Characters this recall adds to the prompt (the header included)."""
        if not self.lines:
            return 0
        return len(_TURN_HEADER) + sum(len(line) + 1 for line in self.lines)

    def shows(self, memory_id: str) -> bool:
        """True when the model has this memory in front of it for the message."""
        return memory_id in self.in_mind or any(m.id == memory_id for m in self.chosen)


_NOTHING = Recall(frozenset(), (), ())


def in_mind_ids(vault: MemoryVault, *, compact: bool = False) -> frozenset[str]:
    """Ids of the memories the always-on block holds: what the model has without a lookup."""
    budget = _budgets["compact" if compact else "full"]
    hidden = overlay.hidden_memories()
    return frozenset(
        m.id
        for _, memories in vault.profile_selection(max_chars=budget)
        for m in memories
        if m.id not in hidden
    )


def recall_for(
    vault: MemoryVault,
    user_text: str,
    *,
    compact: bool = False,
    in_mind: frozenset[str] | None = None,
) -> Recall:
    """Which memories this message brings up. Reads only: nothing is counted or cached.

    Cheap and local: one FTS query on the vault, no model call. ``in_mind``
    hands in the always-on ids when the caller already has them (a benchmark
    run asks hundreds of messages against one unchanged vault).
    """
    identifiers = extract_identifiers(user_text)
    words = [
        w for w in re.findall(r"\w+", user_text.casefold()) if len(w) > 2 and w not in _STOPWORDS
    ]
    if not words and not identifiers:
        return _NOTHING
    search_query = " ".join(dict.fromkeys([*identifiers, *words]))
    limit = int(params.get("recall.turn_limit"))
    max_chars = int(params.get("recall.turn_max_chars"))
    if in_mind is None:
        in_mind = in_mind_ids(vault, compact=compact)
    # A message that matches nothing well enough brings up nothing. The relative
    # floor below cannot say that: the best hit always passes its own share.
    min_score = float(params.get("recall.min_score"))
    hidden = overlay.hidden_memories()
    hits = [
        h
        for h in vault.search(search_query, limit=limit * 2)
        if h.memory.id not in in_mind and h.memory.id not in hidden and h.score >= min_score
    ]
    hits = _with_lessons(vault, user_text, hits, in_mind)
    if not hits:
        return Recall(in_mind, (), ())
    floor = hits[0].score * float(params.get("recall.relative_floor"))
    lines: list[str] = []
    used = 0
    chosen: list[Memory] = []
    for hit in hits:
        if hit.score < floor or len(lines) >= limit:
            break
        memory = hit.memory
        line = f"- {memory.text}"
        if memory.valid_from and memory.origin != "imported":
            line += f" (since {memory.valid_from[:10]})"
        if used + len(line) > max_chars:
            break
        lines.append(line)
        used += len(line) + 1
        chosen.append(memory)
    return Recall(in_mind, tuple(chosen), tuple(lines))


def turn_block(user_text: str, *, compact: bool = False, vault: MemoryVault | None = None) -> str:
    """Memories that match this message and are not already always in mind.

    ``""`` when nothing fits, no vault runs or the message has no content
    words. A live turn counts the shown memories as used; a benchmark run
    (another ``vault``, or an active overlay) counts nothing.
    """
    replay = vault is not None or overlay.replaying()
    vault = vault or _active
    if vault is None or not user_text.strip():
        return ""
    try:
        found = recall_for(vault, user_text, compact=compact)
    except Exception:  # broad-except: recall must never break a turn
        log.warning("memory vault: per-message recall failed", exc_info=True)
        return ""
    if not found.lines:
        return ""
    if not replay:
        try:
            vault.mark_used([m.id for m in found.chosen])
        except Exception:  # broad-except: a usage counter is not worth failing a turn over
            log.debug("memory vault: could not count recall use", exc_info=True)
    return _TURN_HEADER + "\n" + "\n".join(found.lines)


def _with_lessons(
    vault: Any, user_text: str, hits: list[Any], in_mind: frozenset[str]
) -> list[Any]:
    """Rank lessons and how-to notes that fit this message in with the search hits.

    A lesson is recalled by what it was about (its words and the situation
    that triggered it), not only by the words of its sentence, and it ranks
    next to the best hit: the rule matters more than a related fact.
    """
    from dodaios.memory.vault import lessons
    from dodaios.memory.vault.models import SearchHit

    hidden = overlay.hidden_memories()
    fitting = [
        (m, s)
        for m, s in lessons.recall(vault, user_text)
        if m.id not in in_mind and m.id not in hidden
    ]
    if not fitting:
        return hits
    top = hits[0].score if hits else 1.0
    base = float(params.get("recall.lesson_base"))
    cap = float(params.get("recall.lesson_cap"))
    best: dict[str, SearchHit] = {h.memory.id: h for h in hits}
    for memory, similarity in fitting:
        score = top * min(cap, base + similarity)
        known = best.get(memory.id)
        if known is None or known.score < score:
            best[memory.id] = SearchHit(memory, score)
    return sorted(best.values(), key=lambda h: h.score, reverse=True)


_KIND_HINTS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (kind, re.compile(r"\b(" + "|".join(map(re.escape, words.split())) + r")\b", re.I))
    for kind, words in _WORDS.items()
)


def guess_kind(text: str) -> str:
    """A kind for an explicit request, without a model call."""
    for kind, pattern in _KIND_HINTS:
        if pattern.search(text):
            return kind
    return "profile"


def remember_explicitly(
    content: str,
    *,
    evidence: str = "",
    source: str = "remember tool",
    kind: str | None = None,
    anchor: dict[str, Any] | None = None,
    replaces_id: str | None = None,
) -> WriteResult:
    """Save an explicit "remember that ..." in the user's own words.

    ``anchor`` says where it was said (``session_id``, ``turn_id``,
    ``message_seq``); without one, the chat turn running right now is used,
    so the memory links back to the message. When ``replaces_id`` names a
    current memory, it is superseded in place so history stays intact and
    conflicting preferences do not accumulate. Raises ``LookupError`` while no
    vault runs.
    """
    vault = _active
    if vault is None:
        raise LookupError("the memory vault is not running")
    where = dict(anchor) if anchor else _running_turn_anchor()
    where.pop("user", None)
    src = {**where, "via": source, "evidence": evidence[:500]}
    resolved_kind = kind or guess_kind(content)
    target_id = (replaces_id or "").strip()
    result: WriteResult | None = None
    if target_id:
        existing = vault.get(target_id)
        if existing is not None and existing.is_current(vault.now()):
            result = vault.supersede(
                target_id,
                content,
                kind=kind or None,
                origin="user",
                source=src,
            )
    if result is None:
        result = vault.remember(
            content,
            resolved_kind,
            origin="user",
            source=src,
        )
    if result.action in ("added", "superseded") or result.pinned_changed:
        changed()
    return result


def _running_turn_anchor() -> dict[str, Any]:
    """The chat turn this call runs in, as an anchor; ``{}`` outside a chat turn."""
    from dodaios.core.chat_turn import current_chat_turn

    turn = current_chat_turn.get()
    if turn is None or not turn.direct_user:
        return {}
    found: dict[str, Any] = {"channel": "chat"}
    if turn.session_id:
        found["session_id"] = turn.session_id
    if turn.turn_id:
        found["turn_id"] = turn.turn_id
    return found


_NAME_PATTERNS = (
    re.compile(r"\buser'?s name is ([A-Z][\w'-]{1,40})"),
    re.compile(r"^(?:my )?name(?: is|:)\s*([A-Z][\w'-]{1,40})", re.I),
)


def learned_user_name() -> str | None:
    """The user's first name as a current profile memory states it, else ``None``."""
    vault = _active
    if vault is None:
        return None
    try:
        memories = vault.list(kind="profile")
    except Exception:  # broad-except: no learned name is the honest answer
        log.debug("memory vault: profile unreadable for the name", exc_info=True)
        return None
    for memory in memories:
        for pattern in _NAME_PATTERNS:
            match = pattern.search(memory.text)
            if match:
                return match.group(1)
    return None


# -- dates, pause ------------------------------------------------------------


def dated_notes(*, days: int = 30) -> list[tuple[Any, str]]:
    """``(date, text)`` for current memories falling due soon, for "coming up" grounding."""
    from datetime import date as _date

    vault = _active
    if vault is None:
        return []
    try:
        memories = vault.upcoming(days=days)
    except Exception:  # broad-except: dates are grounding, never a turn breaker
        log.debug("memory vault: upcoming read failed", exc_info=True)
        return []
    notes = []
    for memory in memories:
        try:
            notes.append((_date.fromisoformat((memory.due_at or "")[:10]), memory.text))
        except ValueError:  # an unreadable date is left out of the list
            continue
    return notes


def upcoming(*, days: int = 14) -> list[Any]:
    """Current memories due within ``days`` (overdue first); ``[]`` without a vault."""
    vault = _active
    return [] if vault is None else vault.upcoming(days=days)


def expiring(*, within_hours: float = 48.0) -> list[Memory]:
    """Current temporary/ephemeral memories expiring within ``within_hours``."""
    vault = _active
    return [] if vault is None else vault.list_expiring(within_hours=within_hours)


def learning_paused() -> bool:
    """True while the user has paused background learning."""
    vault = _active
    if vault is None:
        return False
    try:
        return vault.learning_paused_until() is not None
    except Exception:  # broad-except: an unreadable flag must not stop learning silently
        log.warning("memory vault: pause flag unreadable", exc_info=True)
        return False


#: Kinds the user's agents may read: how the user wants things done, nothing private.
AGENT_KINDS = ("preference", "procedural")
AGENT_BLOCK_MAX_CHARS = 1200


def agent_block(*, max_chars: int = AGENT_BLOCK_MAX_CHARS) -> str:
    """The user's preferences and standing instructions for their agents (read-only).

    Agents never see profile facts, people, places or anything sensitive, and
    they cannot write or forget memories (ADR-0044).
    """
    vault = _active
    if vault is None:
        return ""
    try:
        memories = [
            m
            for kind in AGENT_KINDS
            for m in vault.list(kind=kind)
            # A memory the user marked private never reaches their agents.
            if m.sensitivity == "normal" and m.scope in ("global", "work")
        ]
    except Exception:  # broad-except: the agents work on without the user's preferences
        log.debug("memory vault: agent block unavailable", exc_info=True)
        return ""
    memories.sort(
        key=lambda m: (m.pinned, m.kind == "procedural", m.recorded_at),
        reverse=True,
    )
    header = (
        "## How the user wants things done\n"
        "From the user's own memory, read-only; follow it unless the task says otherwise."
    )
    lines: list[str] = []
    used = len(header)
    for memory in memories:
        line = f"- {memory.text}"
        if used + len(line) + 1 > max_chars:
            break
        lines.append(line)
        used += len(line) + 1
    return header + "\n" + "\n".join(lines) if lines else ""


def record_checkpoint(session: str, through_seq: int, summary: str) -> bool:
    """Queue a compacted part of the lead conversation for episode memories.

    Cheap and synchronous (one meta write); the background upkeep distills the
    queue. False when no vault runs, learning is paused, or it was queued already.
    """
    vault = _active
    if vault is None or learning_paused():
        return False
    from dodaios.memory.vault.episodes import enqueue

    try:
        return enqueue(vault, session, through_seq, summary)
    except Exception:  # broad-except: compaction must never fail over memory
        log.warning("memory vault: could not queue a conversation checkpoint", exc_info=True)
        return False
