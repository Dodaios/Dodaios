"""Skill registry: in-memory store of all loaded skills + hot reload.

Hot-Reload via watchdog (FileSystemEventHandler + debounce 500ms, asyncio.Lock).
The actual dispatching (which skill triggers on which voice utterance)
happens in the `TriggerMatcher`.
"""
from __future__ import annotations

import asyncio
import logging
import re
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal

from dodaios.core.file_watch import ChangeFilter

from .loader import discover_skills
from .schema import (
    Skill,
    SkillLifecycleState,
    SkillRegistryReloaded,
)

# watchdog is optional — without it there's no hot reload
try:
    from watchdog.events import FileSystemEventHandler  # type: ignore
    from watchdog.observers import Observer  # type: ignore
    _HAVE_WATCHDOG = True
except Exception:  # pragma: no cover
    FileSystemEventHandler = object  # type: ignore
    Observer = None  # type: ignore
    _HAVE_WATCHDOG = False


def _read_block(block: str) -> dict | None:
    """A YAML frontmatter block as a mapping, or ``None`` when it is not one."""
    import yaml

    try:
        meta = yaml.safe_load(block)
    except yaml.YAMLError:  # an unreadable block is not a mapping
        return None
    return meta if isinstance(meta, dict) else None


def _frontmatter_state(block: str) -> str | None:
    """The top-level ``state`` a YAML frontmatter block parses to, or ``None``."""
    meta = _read_block(block)
    value = meta.get("state") if meta is not None else None
    return str(value) if value is not None else None


def _state_value_spans(block: str) -> list[tuple[int, int]]:
    """Where the VALUE of each top-level ``state`` key sits in ``block``.

    Read from the YAML structure, not guessed from the text: a line that
    merely looks like ``state: …`` inside a quoted value or a block scalar is
    part of that value and is not listed. A key counts when the loader could
    read it as the state, which includes the spellings the portable reading
    folds together (``State``, ``STATE``).
    """
    import yaml

    from .portable import _normalise_key

    try:
        root = yaml.compose(block, Loader=yaml.SafeLoader)
    except yaml.YAMLError:  # an unreadable block names no key to edit
        return []
    if not isinstance(root, yaml.MappingNode):
        return []
    return [
        (value.start_mark.index, value.end_mark.index)
        for key, value in root.value
        if isinstance(key, yaml.ScalarNode) and _normalise_key(key.value) == "state"
    ]


def _rewrite_state_in_frontmatter(text: str, new_state: str) -> str:
    """Sets the `state` field in the YAML frontmatter to `new_state`.

    Plan-§7.5-Promote: SKILL.md is edited minimally-invasively, no
    schema re-render — comments and every other line are preserved.

    The frontmatter block is the one the loader reads
    (``loader.frontmatter_span``), and the edit is checked against the same
    YAML reading: the returned block parses to ``state: new_state``. Every
    top-level key the loader could take for the state gets the new value in
    place; without a ``state`` key, or when that edit does not produce the
    wanted state, the key is added as the last line of the block, where it
    wins over everything before it. A file that already says so is returned
    as it is.

    A text without a frontmatter is returned unchanged, and a block that is
    not readable YAML stays unreadable (the loader holds such a file as a
    draft). A caller that must not let a skill through as live checks the
    parsed state of what it wrote (``remote.hold_as_draft``).
    """
    from .loader import frontmatter_span

    # The loader reads a file without its byte-order mark, so the mark is not
    # part of what is searched for the opening line here either.
    mark = "\ufeff" if text.startswith("\ufeff") else ""
    text = text[len(mark):]

    span = frontmatter_span(text)
    if span is None:
        return mark + text
    start, end, _body_start = span
    block = text[start:end]
    newline = "\r\n" if "\r\n" in text[:end] else "\n"

    edited = block
    for value_start, value_end in sorted(_state_value_spans(block), reverse=True):
        if value_end > value_start:
            edited = edited[:value_start] + new_state + edited[value_end:]
        else:  # `state:` with nothing after it: an empty value has no span to replace
            edited = edited[:value_start] + f" {new_state}" + edited[value_end:]
    if _frontmatter_state(edited) != new_state:
        # No such key yet, or the edit above did not hold. The last key of a
        # mapping wins, so the block's own last line settles it. An edit that
        # left the block unreadable is dropped in favour of the original.
        base = edited if _read_block(edited) is not None else block
        edited = base.rstrip() + f"{newline}state: {new_state}{newline}"
    return mark + text[:start] + edited + text[end:]


def as_draft(text: str) -> str:
    return _rewrite_state_in_frontmatter(text, SkillLifecycleState.DRAFT.value)


def was_on(path: Path) -> bool:
    """Whether an unreadable skill was no draft before it broke, as far as its text says.

    A draft keeps its ``state: draft`` line (:func:`as_draft`), however somebody else
    spells it; a text without a frontmatter says nothing, so it waits to be switched on.
    """
    from .loader import frontmatter_span

    text = path.read_text(encoding="utf-8-sig", errors="replace") if path.is_file() else ""
    span = frontmatter_span(text)
    draft = r"(?i)\bstate\W*:[^:]*\bdraft\b"
    return span is not None and not re.search(draft, text[span[0] : span[1]])


def lint_skill_text(text: str) -> list[str]:
    """What the safety lint finds in the body of a whole ``SKILL.md`` text."""
    from .authoring.draft_writer import safe_lint_skill_body
    from .loader import frontmatter_span

    text = text.removeprefix("\ufeff")
    span = frontmatter_span(text)
    return list(safe_lint_skill_body(text if span is None else text[span[2] :]))


log = logging.getLogger(__name__)

#: Namespace prefixes a speaker or a model naturally drops ("the gmail skill").
#: Mirrors ``dodaios.skills.explicit_request._DROPPABLE_NAME_PREFIXES``.
_DROPPABLE_NAME_PREFIXES = frozenset({"plugin", "cli"})
#: Trailing tokens a model tacks onto a skill name ("the morning routine skill").
_DROPPABLE_NAME_SUFFIXES = frozenset({"skill", "skills"})


class SkillRegistry:
    """Holds all known skills + provides lookup by name/trigger type.

    Thread-safe via ``asyncio.Lock`` for reloads + an internal `threading.Lock`
    for watchdog callbacks (which fire from a different thread).
    """

    def __init__(
        self,
        root: Path,
        bus: Any | None = None,
        debounce_ms: int = 500,
        state_prefs_loader: Callable[[], dict[str, str]] | None = None,
    ) -> None:
        self.root = Path(root)
        self.bus = bus
        self._debounce_ms = debounce_ms
        # Optional injection: returns ``{skill_name: "active" | "disabled"}`` —
        # the user's persisted on/off choice, re-applied on every (re)load so a
        # toggle survives restarts. ``None`` → legacy behaviour (no overrides).
        self._state_prefs_loader = state_prefs_loader
        self._skills: dict[str, Skill] = {}
        # Monotonic reload counter. Derived caches (e.g. the relevance match
        # index) key on it so they rebuild lazily after a hot reload instead of
        # the registry having to know they exist — and so a rebuild never runs
        # inside the reload itself, where it would sit on the boot path (AP-26)
        # and thrash while the watchdog fires on every keystroke in a SKILL.md.
        self._generation: int = 0
        self._async_lock = asyncio.Lock()
        self._thread_lock = threading.Lock()
        self._observer: Any | None = None
        self._pending_reload: float | None = None   # Unix ts of the next reload
        self._reload_task: asyncio.Task | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    # ------------------------------------------------------------------
    # Lookup
    # ------------------------------------------------------------------

    @property
    def generation(self) -> int:
        """Reload counter — bumped on every successful (re)load.

        Derived read-only caches use ``(id(registry), generation)`` as their key
        so a hot reload invalidates them without the registry holding a
        reference to anything.
        """
        return self._generation

    def put(self, skill: Skill, name: str | None = None) -> None:
        """Replace one entry between two reloads; what is derived from the registry
        (``generation``) follows, so a skill switched off stops matching at once."""
        with self._thread_lock:
            self._skills[name or skill.name] = skill
            self._generation += 1

    def get(self, name: str) -> Skill:
        if name not in self._skills:
            raise KeyError(f"Skill '{name}' not in registry")
        return self._skills[name]

    def resolve(self, name: str) -> Skill:
        """Look up a skill by a name that came from a model or a human.

        ``get`` stays an exact-key read: a caller holding a real registry key
        must never silently land on a neighbour. This is the lookup for the
        other case, where the exact key is precisely what is missing. The
        realtime model asked for ``Morning Routine`` while the key was
        ``morning-routine`` and the resulting ``Unknown skill`` ended three
        live turns in a row (2026-08-20) — the skill was installed, active and
        matched every trigger it had.

        First hit wins:

        1. the exact registry key;
        2. the directory slug, which is what the CLI and the UI display;
        3. the normalized token tuple — case, spacing, hyphens, underscores
           and umlauts all fold away;
        4. the same tuple with a ``plugin-`` / ``cli-`` namespace prefix
           dropped, because nobody asks for "the plugin-gmail skill".

        Steps 2 to 4 iterate in sorted name order, so an ambiguous name always
        resolves to the same skill instead of depending on dict order. Raises
        ``KeyError`` when nothing matches.
        """
        key = str(name or "").strip()
        if not key:
            raise KeyError("Skill name must not be empty")
        with self._thread_lock:
            snapshot = dict(self._skills)
        if key in snapshot:
            return snapshot[key]

        ordered = sorted(snapshot.values(), key=lambda s: str(s.name))

        def _slug_of(skill: Skill) -> str:
            try:
                return str(skill.path.parent.name)
            except Exception:  # noqa: BLE001 — a pathless test double is fine
                return ""

        for skill in ordered:
            if _slug_of(skill) == key:
                return skill

        from .builtin import BUILTIN_SKILL_NAMES
        from .relevance import skill_name_tokens

        wanted = skill_name_tokens(key)
        if not wanted:
            raise KeyError(f"Skill '{name}' not in registry")
        wanted_forms = [wanted]
        if len(wanted) > 1 and wanted[-1] in _DROPPABLE_NAME_SUFFIXES:
            wanted_forms.append(wanted[:-1])

        def _forms(skill: Skill) -> list[tuple[str, ...]]:
            """Token tuples this skill answers to, widest last."""
            out: list[tuple[str, ...]] = []
            for raw in (str(skill.name), _slug_of(skill)):
                tokens = skill_name_tokens(raw) if raw else ()
                if not tokens or tokens in out:
                    continue
                out.append(tokens)
                if len(tokens) > 1 and tokens[0] in _DROPPABLE_NAME_PREFIXES:
                    shortened = tokens[1:]
                    if shortened not in out:
                        out.append(shortened)
                # Clash suffix from create-skill ("Morning Routine 2"): the
                # user still says the name they asked for, without the number.
                if len(tokens) > 1 and tokens[-1].isdigit():
                    shortened = tokens[:-1]
                    if shortened not in out:
                        out.append(shortened)
            return out

        hits: list[Skill] = []
        seen: set[str] = set()
        for form in wanted_forms:
            for skill in ordered:
                skill_key = str(skill.name)
                if skill_key in seen:
                    continue
                if form in _forms(skill):
                    hits.append(skill)
                    seen.add(skill_key)
        if not hits:
            raise KeyError(f"Skill '{name}' not in registry")

        _live = {
            SkillLifecycleState.ACTIVE,
            SkillLifecycleState.VALIDATED,
        }

        def _rank(skill: Skill) -> tuple[int, int, str]:
            # Prefer a live user skill over a bundled one with the same
            # tokens. Live 2026-08-20: "Morning Routine" resolved to the
            # disabled builtin while Morning Routine 2 was the active one.
            active = 0 if skill.state in _live else 1
            bundled = 0 if skill.name not in BUILTIN_SKILL_NAMES else 1
            return (active, bundled, str(skill.name))

        hits.sort(key=_rank)
        return hits[0]

    def list(self) -> list[Skill]:
        return list(self._skills.values())

    def list_active(self) -> list[Skill]:
        """Phase 7.5 (Plan-§AD-8): skills the TriggerMatcher is allowed to see.

        DRAFT/DISABLED skills are excluded — a hot-reload filter
        against accidental activation of Jarvis-Agent-authored drafts.
        """
        return [
            s
            for s in self._skills.values()
            if s.state in (SkillLifecycleState.ACTIVE, SkillLifecycleState.VALIDATED)
        ]

    def list_drafts(self) -> list[Skill]:
        """Plan-§7.5: all skills with state=DRAFT (produced by the Jarvis-Agent worker
        or flagged by the loader due to a schema error)."""
        return [
            s
            for s in self._skills.values()
            if s.state == SkillLifecycleState.DRAFT
        ]

    def promote(self, slug: str) -> Skill:
        """Plan-§7.5 + Plan-§AP-6: explicit user activation of a draft.

        Phases:
        1. Fetch the skill from drafts.
        2. Security lint of the skill body (no eval/exec/system,
           import allowlist): it finds these under their names and common
           aliases, not behind every reflection. It is no sandbox.
        3. Rewrite SKILL.md with `state: active` in the frontmatter.
        4. Reload sync.
        5. Audit entry `skill_promoted`.

        Raises `KeyError` if the slug doesn't exist, `RuntimeError`
        if the skill isn't a DRAFT, `UnsafeSkillError` if the lint
        finds forbidden calls.
        """
        from dodaios.skills.authoring.draft_writer import UnsafeSkillError

        # Plan-§7.5: the user CLI calls with a slug (= path.parent.name); SkillRegistry
        # indexes internally by `skill.name`. Fallback lookup via slug.
        skill = self._skills.get(slug)
        if skill is None:
            for candidate in self._skills.values():
                if candidate.path.parent.name == slug:
                    skill = candidate
                    break
        if skill is None:
            raise KeyError(f"Skill '{slug}' not in registry")
        if skill.state != SkillLifecycleState.DRAFT:
            raise RuntimeError(
                f"Skill '{slug}' is not in DRAFT state "
                f"(currently: {skill.state.value})"
            )

        # The text on disk is what gets activated, so it is what is linted: it may
        # have changed since the last reload.
        text = skill.path.read_text(encoding="utf-8")
        findings = lint_skill_text(text)
        if findings:
            self._record_audit_event(
                error="skill_promote_blocked_unsafe",
                slug=slug,
                extra={"lint_findings": findings},
            )
            raise UnsafeSkillError(
                f"Skill '{slug}' contains disallowed calls: {findings}"
            )

        # Re-write SKILL.md with state=active (Plan-§AD-8: explicit user activation)
        new_text = _rewrite_state_in_frontmatter(text, "active")
        skill.path.write_text(new_text, encoding="utf-8")

        self.reload_sync()
        promoted = self._skills.get(slug)
        if promoted is None:
            for candidate in self._skills.values():
                if candidate.path.parent.name == slug:
                    promoted = candidate
                    break
        if promoted is None:
            raise RuntimeError(
                f"Promote: skill '{slug}' no longer in registry after reload"
            )

        self._record_audit_event(
            error=None,
            slug=slug,
            extra={"action": "skill_promoted", "previous_state": "draft"},
        )
        return promoted

    def _record_audit_event(
        self,
        *,
        error: str | None,
        slug: str,
        extra: dict[str, Any] | None = None,
    ) -> None:
        """Audit entry via SelfModAudit when available on the bus.

        If no audit adapter is configured: the skill promote is still
        emitted on the bus (SkillStateChanged), which suffices for the trail view.
        """
        try:
            from dodaios.core.self_mod import (
                AuditActor,
                AuditEvent,
                AuditSource,
                SelfModAudit,
            )

            audit = SelfModAudit()
            extras = dict(extra or {})
            audit.record(
                AuditEvent(
                    source=AuditSource.UI,
                    requested_by=AuditActor.USER,
                    path=f"skills.{slug}",
                    old_value=None,
                    new_value=None,
                    ok=error is None,
                    rolled_back=False,
                    error=error,
                    **extras,
                )
            )
        except Exception as exc:  # noqa: BLE001
            log.debug("Skill-promote audit fallback (SelfModAudit missing): %s", exc)

    def by_trigger(
        self,
        kind: Literal["voice", "hotkey", "schedule"],
    ) -> list[Skill]:
        out: list[Skill] = []
        for sk in self._skills.values():
            if sk.frontmatter is None:
                continue
            for t in sk.frontmatter.triggers:
                if t.type == kind:
                    out.append(sk)
                    break
        return out

    def needs_setup(self) -> list[Skill]:
        """Skills in DRAFT state (parser or validator error)."""
        return [s for s in self._skills.values() if s.state == SkillLifecycleState.DRAFT]

    # ------------------------------------------------------------------
    # Reload
    # ------------------------------------------------------------------

    def _apply_state_overrides(self, skills: list[Skill]) -> list[Skill]:
        """Overlay the user's persisted on/off choice onto freshly parsed skills.

        AP-15 invariant: a ``DRAFT`` skill is NEVER forced on — only the
        safety-linted ``promote()`` path may activate a draft. A missing override
        leaves the parsed state untouched (a new skill stays VALIDATED = "on").
        """
        if self._state_prefs_loader is None:
            return skills
        try:
            overrides = self._state_prefs_loader()
        except Exception as exc:  # noqa: BLE001 — a broken prefs file must not kill reload
            log.warning("skill state-prefs loader failed: %s", exc)
            return skills
        if not overrides:
            return skills

        out: list[Skill] = []
        for s in skills:
            ov = overrides.get(s.name)
            if ov is None or s.state == SkillLifecycleState.DRAFT:
                out.append(s)
                continue
            if ov == "disabled":
                out.append(replace(s, state=SkillLifecycleState.DISABLED))
            elif ov == "active":
                out.append(replace(s, state=SkillLifecycleState.ACTIVE))
            else:
                out.append(s)
        return out

    def reload_sync(self) -> None:
        """Synchronous reload — for bootstrap + tests."""
        skills = self._apply_state_overrides(discover_skills(self.root))
        with self._thread_lock:
            self._skills = {s.name: s for s in skills}
            self._generation += 1
        self._sync_paired_capabilities()
        self._emit_reloaded()

    async def reload(self) -> None:
        """Async reload with lock."""
        async with self._async_lock:
            skills = await asyncio.get_event_loop().run_in_executor(
                None, discover_skills, self.root
            )
            skills = self._apply_state_overrides(skills)
            with self._thread_lock:
                self._skills = {s.name: s for s in skills}
                self._generation += 1
        self._sync_paired_capabilities()
        self._emit_reloaded()

    def _sync_paired_capabilities(self) -> None:
        """Mirror the paired-skill capabilities after every (re)load.

        The boot registers paired capabilities when the skill context is set,
        but since the serve-first fast boot the disk scan is deferred — that
        registration ran against an EMPTY registry and nothing repaired the
        capability surface afterwards, so the evidence gate refused connected
        plugin domains for the whole session (live 2026-07-17). Hooking the
        sync into the registry's own reload covers every load source with one
        code path: the deferred boot scan, the watchdog hot reload, and the
        explicit reload_sync callers. Best-effort by design — a capability
        fault must never break a skill reload.
        """
        try:
            from dodaios.core.capabilities import get_registry
            from dodaios.skills.plugin_coupling import sync_paired_capabilities

            sync_paired_capabilities(get_registry(), self.list())
        except Exception:  # noqa: BLE001
            # WARNING, not debug: a silently missing sync leaves the evidence
            # gate blind to every connected plugin domain for the whole
            # process lifetime ("no calendar access" on a connected calendar,
            # live 2026-07-17 and 2026-07-18) — that must be visible in logs.
            log.warning("paired-capability sync failed", exc_info=True)

    def _emit_reloaded(self) -> None:
        if self.bus is None:
            return
        total = len(self._skills)
        active = sum(
            1 for s in self._skills.values() if s.state == SkillLifecycleState.ACTIVE
        )
        draft = sum(
            1 for s in self._skills.values() if s.state == SkillLifecycleState.DRAFT
        )
        evt = SkillRegistryReloaded(total=total, active=active, draft=draft)
        # bus.publish is async — fire and forget
        try:
            loop = self._loop or asyncio.get_event_loop()
            if loop.is_running():
                asyncio.run_coroutine_threadsafe(self.bus.publish(evt), loop)
        except RuntimeError:  # pragma: no cover
            pass

    # ------------------------------------------------------------------
    # Hot-Reload (watchdog)
    # ------------------------------------------------------------------

    def start_watcher(self, loop: asyncio.AbstractEventLoop | None = None) -> bool:
        """Starts the filesystem watcher (if watchdog is installed).

        Returns True on success, False if watchdog is missing or the root
        doesn't exist.
        """
        if not _HAVE_WATCHDOG:
            log.info("watchdog not installed — no hot reload")
            return False
        if not self.root.exists():
            log.warning("skill root does not exist: %s", self.root)
            return False

        self._loop = loop or asyncio.get_event_loop()

        registry_self = self
        # A reload reads every skill file, and an observer reports reads too:
        # reloading on any event made this registry reload itself for ever.
        changes = ChangeFilter(lambda name: name.endswith(".md"))
        changes.remember([self.root])

        class _Handler(FileSystemEventHandler):  # type: ignore[misc]
            def on_any_event(self, event: Any) -> None:  # noqa: D401
                if changes.is_change(event):
                    registry_self._schedule_reload()

        observer = Observer()  # type: ignore[operator]
        observer.schedule(_Handler(), str(self.root), recursive=True)
        observer.daemon = True
        observer.start()
        self._observer = observer
        return True

    def stop_watcher(self) -> None:
        if self._observer is None:
            return
        try:
            self._observer.stop()
            self._observer.join(timeout=2.0)
        except Exception:  # pragma: no cover
            log.debug("skill watcher did not stop cleanly", exc_info=True)
        self._observer = None

    def _schedule_reload(self) -> None:
        """Debounce mechanism: on rapidly successive FS events, we
        wait `debounce_ms` before actually reloading."""
        deadline = time.monotonic() + self._debounce_ms / 1000.0
        with self._thread_lock:
            self._pending_reload = deadline
        if self._loop is None:
            return
        try:
            asyncio.run_coroutine_threadsafe(self._debounced_reload(), self._loop)
        except RuntimeError:  # pragma: no cover
            pass

    def _remaining_debounce_s(self) -> float | None:
        """Seconds until the pending reload is due, 0.0 when claimed, or None if idle."""
        with self._thread_lock:
            deadline = self._pending_reload
            if deadline is None:
                return None
            remaining = deadline - time.monotonic()
            if remaining <= 0.0:
                self._pending_reload = None
                return 0.0
            return remaining

    async def _debounced_reload(self) -> None:
        while True:
            remaining = self._remaining_debounce_s()
            if remaining is None:
                return
            if remaining == 0.0:
                break
            await asyncio.sleep(remaining)
        try:
            await self.reload()
        except Exception as exc:  # broad-except: a reload error must not crash the watcher task
            log.exception("skill reload failed: %s", exc)
