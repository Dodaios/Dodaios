"""remember tool: the user says "remember X" → X is saved to Jarvis' MEMORY.md.

Every later conversation (voice, chat) shows it in its prompt.

The notebook lives in the Society lead's folder of the vault
(``society/jarvis/MEMORY.md``, see :mod:`dodaios.memory.learning.notebook`),
so the person can read and edit it in the app or in Obsidian. Without a
running notebook (a headless test, a boot that disabled learning) the fact
goes to the legacy core-memory file instead, so the request is never lost.

Risk tier: safe — only writes local files.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from dodaios.core.config import DATA_DIR
from dodaios.core.profile_vocabulary import PRIVATE, private_mark, private_topic
from dodaios.core.protocols import ExecutionContext, ToolResult

log = logging.getLogger(__name__)

#: What the model can tell the user when nothing was saved.
_HINT = '; it is saved when the user says "remember that ..." or adds it on the Memory page'


class RememberTool:
    name: str = "remember"
    risk_tier: str = "safe"
    description: str = (
        "Save a durable fact, user preference, or standing instruction into Dodaios' "
        "long-term memory so every future conversation follows it until changed or "
        "revoked. Pass one self-contained sentence in the user's language (resolve "
        "'this' or 'that'). When the user updates an existing preference, pass its "
        "id in replaces_id (from memory-search) so the old version is superseded "
        "cleanly instead of keeping conflicting preferences. Something private "
        "(see 'private') is saved only when the user asked you to remember it or "
        "corrects a stored memory (replaces_id)."
    )
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "fact": {
                "type": "string",
                "description": "What to remember, as one self-contained sentence.",
            },
            "category": {
                "type": "string",
                "description": (
                    "Optional memory kind: 'preference', 'procedural', 'profile', "
                    "'relationship', 'project', 'reference', or 'episode'."
                ),
                "default": "general",
            },
            "replaces_id": {
                "type": "string",
                "description": (
                    "Optional id of an existing memory (from memory-search) that "
                    "this new preference or fact replaces."
                ),
            },
            "private": {"type": "boolean", "description": PRIVATE},
        },
        "required": ["fact"],
    }

    async def execute(self, args: dict[str, Any], ctx: ExecutionContext) -> ToolResult:
        from dodaios.memory.learning.notebook import remember_explicitly
        from dodaios.memory.secret_guard import contains_secret
        from dodaios.memory.vault.runtime import corrects, request_behind, words_behind

        raw = str(args.get("fact") or "")
        fact = " ".join(raw.split())
        if not fact:
            return ToolResult(success=False, output=None, error="fact is missing")
        if contains_secret(raw):  # a header line is known by its line
            return ToolResult(success=False, output=None, error="not saved: looks like a secret")
        said = words_behind(ctx)
        category = str(args.get("category") or "general").strip().lower()
        replaces_id = str(args.get("replaces_id") or "").strip() or None
        asked, origin = request_behind(said, getattr(ctx, "config", None))
        # What a routine says corrects nothing of the user's.
        from_user = said if origin == "user" else ""
        # The model knows more wordings and languages than the list behind private_topic.
        mark = private_mark(args.get("private"))
        private = mark or private_topic(fact)
        # A correction needs no request: refused, the outdated sentence would stay in mind.
        known = origin == "user" and await asyncio.to_thread(corrects, replaces_id)
        if private and not asked and not known:
            return await self._not_asked(fact, from_user)
        vaulted = await self._into_vault(
            fact,
            said,
            category=category,
            replaces_id=replaces_id,
            asked=asked,
            origin=origin,
            private=private,
        )
        if vaulted is not None:
            if vaulted.success and (private or mark is None):
                self._settle(from_user, fact)
            return vaulted
        try:
            change = await asyncio.to_thread(remember_explicitly, fact, evidence=said)
        except LookupError:  # no MEMORY.md notebook: use the legacy store
            return await self._legacy(fact, category)
        except (ValueError, OSError) as exc:  # reported to the model as a failed save
            return ToolResult(success=False, output=None, error=f"not saved: {exc}")
        if change is None:
            return ToolResult(success=True, output=f"Already in MEMORY.md: {fact}")
        return ToolResult(success=True, output=f"Saved to MEMORY.md: {fact}")

    @staticmethod
    async def _not_asked(fact: str, said: str) -> ToolResult:
        """Refuse a private ``fact``, and name what it may correct: that needs no request."""
        from dodaios.memory.vault.runtime import in_mind_about

        error = f"not saved: a private topic the user did not ask to keep{_HINT}"
        older = await asyncio.to_thread(in_mind_about, fact, said)
        if older:
            stored = "; ".join(f"{m.id}: {m.text}" for m in older)
            error += f". If it corrects one of these, pass its id as replaces_id: {stored}"
        return ToolResult(success=False, output=None, error=error)

    @staticmethod
    def _settle(said: str, fact: str) -> None:
        """As for a request in the typed chat: the learning loop asks whether it is private when
        the model did not say, and ends what a private one corrects."""
        from dodaios.memory.learning.loop import current_loop

        loop = current_loop()
        if loop is not None:
            loop.settle(said, fact)

    @staticmethod
    async def _into_vault(
        fact: str,
        said: str,
        *,
        category: str = "general",
        replaces_id: str | None = None,
        asked: bool = True,
        origin: str = "user",
        private: bool = False,
    ) -> ToolResult | None:
        """Save into the memory vault (ADR-0044); ``None`` while it is not running."""
        from dodaios.memory.vault import runtime as vault_runtime
        from dodaios.memory.vault.models import KINDS

        # Map explicit vault kinds directly; ignore "general" or "ephemeral"
        # (ephemeral requires valid_to) so guess_kind decides when unspecified.
        explicit_kind = category if category in KINDS and category != "ephemeral" else None

        try:
            result = await asyncio.to_thread(
                vault_runtime.remember_explicitly,
                fact,
                evidence=said,
                kind=explicit_kind,
                replaces_id=replaces_id,
                asked=asked,
                origin=origin,
                private=private,
            )
        except LookupError:  # no vault running: the caller falls back to the notebook
            return None
        except ValueError as exc:  # reported to the model as a failed save
            return ToolResult(success=False, output=None, error=f"not saved: {exc}")
        if result.action in ("refused", "blocked"):
            hint = _HINT if result.action == "blocked" or not asked else ""
            return ToolResult(success=False, output=None, error=f"not saved: {result.reason}{hint}")
        if result.action == "superseded":
            return ToolResult(success=True, output=f"Updated memory: {fact}")
        if result.action == "existing":
            return ToolResult(success=True, output=f"Already in memory: {fact}")
        return ToolResult(success=True, output=f"Saved to memory: {fact}")

    @staticmethod
    async def _legacy(fact: str, category: str) -> ToolResult:
        from dodaios.memory import CORE_MEMORY_FILENAME, CoreMemory
        from dodaios.memory.learning.notebook import OWNER_ID
        from dodaios.memory.write_feedback import announce_write

        def _write() -> None:
            with announce_write(OWNER_ID, CORE_MEMORY_FILENAME, operation="add"):
                mem = CoreMemory.load(DATA_DIR / CORE_MEMORY_FILENAME)
                mem.add_fact(fact, category=category or "general")

        try:
            await asyncio.to_thread(_write)
        except Exception as exc:  # broad-except: reported to the caller as a failed save
            log.warning("_legacy: reported to the caller as a failed save", exc_info=True)
            return ToolResult(success=False, output=None, error=str(exc))
        return ToolResult(success=True, output=f"Remembered: [{category}] {fact}")
