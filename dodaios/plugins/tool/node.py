"""``node`` — make, revise and keep current the things a person keeps.

A node is a typed thing the assistant makes for a person and looks after: a
document, a deck, a sheet, a designed page, a dashboard, a whiteboard, a short
animation (:mod:`dodaios.nodes`). The assistant sends CONTENT (a ``spec`` in the
type's grammar); the type's renderer lays out the page, so every node of a type
looks the same and no call carries markup. That is why this tool exists next to
``write_report`` and ``living_page``: one tool, seven types, and a revision that
names the place it changes (``changes``) instead of resending the whole thing.

The grammar of a type is long, so it is not in the description the model reads
on every turn: ``guide`` hands it out once, before the first node of that type.

Router-tier, risk ``monitor``: a call writes one page in the run archive, and
for a kept-current node adds or removes one routine of the assistant's own
(:mod:`dodaios.nodes.refresh`). It never sends anything, never spawns a worker
and never calls a model.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime
from typing import Any, Final

from dodaios.core.protocols import ExecutionContext, ToolResult
from dodaios.nodes import live, refresh
from dodaios.nodes.gaps import gaps, named, unfinished
from dodaios.nodes.kinds import kind_of
from dodaios.nodes.look import MAX_SLIDES, LookError, look
from dodaios.nodes.model import Node
from dodaios.nodes.pictures import data_url, embed_pictures, picture_path
from dodaios.nodes.store import NodeStore
from dodaios.nodes.types import NODE_TYPES, NodeError, node_type
from dodaios.orchestrator import jobs
from dodaios.plugins.tool.create_artifact import _called_in_background
from dodaios.plugins.tool.living_page import page_card, post_card, session_of

log = logging.getLogger(__name__)

_OPERATIONS: Final[tuple[str, ...]] = (
    "guide",
    "create",
    "update",
    "look",
    "get",
    "list",
    "revert",
    "keep_current",
    "stop",
)
#: Operations that write a node: the app shows who wrote it (``nodes.live``).
_WRITES: Final[frozenset[str]] = frozenset({"create", "update", "revert"})
#: Operations that name one existing node.
_ON_ONE_NODE: Final[frozenset[str]] = frozenset(
    {"update", "look", "get", "revert", "keep_current", "stop"}
)
#: How much of a node's JSON ``get`` hands back; more would crowd the turn.
MAX_GET_CHARS: Final[int] = 60_000

#: What each type is for, as ``guide`` without a type lists them.
TYPE_LINES: Final[dict[str, str]] = {
    "docs": "a written document: a report, a plan, a brief, notes",
    "slides": "a deck of slides to present",
    "sheets": "a sheet of rows and columns: a list or table to keep",
    "data": (
        "an analysis of the person's data: figures and charts read from their files, apps "
        'and accounts, kept current if they want (the app says "Analytics")'
    ),
    "whiteboard": (
        "a board of notes, shapes and arrows: a diagram, a map of ideas "
        "(make and edit it with the whiteboard tool)"
    ),
    "motion": (
        'a video clip or a short animation (the app says "Clips"): videos, cuts, text, '
        "music and captions are edited with the clip tool"
    ),
}


#: How to make a node of any type, added to a type's guide that has no method of
#: its own (the deck's guide carries its own, longer one). Without it the model
#: wrote the spec in one call and stopped (maintainer, 2026-11-17: "no AI slop").
WORK_METHOD: Final[str] = (
    "\nHow to work (a node is a piece of work, not one call):\n"
    "1. Know who it is for and what it should achieve; ask on the question card only "
    "what you cannot tell from their words.\n"
    "2. Gather real material first: their files, apps, data and sources, with real "
    "numbers. Nothing invented; leave out what you cannot back.\n"
    "3. Plan the structure before the spec, then build it in steps (below).\n"
    "4. Call 'look' and judge it as they will see it; fix what is weak with 'update' "
    "and look again until you would hand it over yourself."
)

#: Added to the guide of every type the node tool writes itself. The person
#: watches a node being built beside the chat (``docs/node-live-build.md``);
#: one big spec at the end shows them nothing but the finished node.
BUILD_IN_STEPS: Final[str] = (
    "\nBuild it in steps, the person watches it grow beside the chat: create the node "
    "with its title and a skeleton spec (the outline only: headings, columns with "
    "their type and unit, slide titles), then fill it with several 'update' calls with "
    "'changes', in reading order (top to bottom, first slide to last), a section, a "
    "few rows or a slide per call. Do not hold everything back for one final spec."
)
#: The types whose content this tool writes (a board and a clip have their own tools).
_BUILT_IN_STEPS: Final[frozenset[str]] = frozenset({"docs", "slides", "sheets", "data"})

#: What a create tells the model to do before it answers.
_CHECK_IT: Final[str] = (
    "Before you answer, call this tool with operation 'look' and this node, and judge "
    "the pictures; fix what is weak with 'update' and look again. ('look' is valid "
    "even if a copy of this tool's schema from earlier in the conversation lacks it.)"
)
#: What a write tells the model while places of the node are still empty. A
#: skeleton that is never filled looked like a finished node everywhere (a deck
#: of a title slide and a blank one, 3 Dec 2026): each write now names what is
#: left, and only a node with nothing empty is told to be looked at.
_FILL_IT: Final[str] = (
    "Still empty: {left}. Fill that with 'update' and 'changes' (a section, a slide or a "
    "few rows per call) before you answer. Nobody else is building this node: until you "
    "fill it, it is unfinished, and the person sees it marked as unfinished."
)
#: What the write that fills the last empty place adds.
_NOW_LOOK: Final[str] = (
    "Nothing is left empty. Now call 'look' and judge the pictures; fix what is weak "
    "with 'update' and look again before you answer."
)
#: What a look asks the model to judge in its pictures.
_JUDGE_IT: Final[str] = (
    "Judge each picture as the audience will see it. Weak means: not for the audience or "
    "not in the language the person wanted; a slide or section without one clear point; "
    "a third of a slide empty, or text cramped or cut off; the same layout several times "
    "in a row; a claim or number without a source; text where a picture, chart or real "
    "example would say more; a deck that is only text on plain grounds (no picture, "
    "background, chart, figure or diagram); elements that overlap by accident or sit off "
    "the margins. 'Acceptable' is not the bar: fix every weak point with "
    "'update', then look again, and answer only when you would present it yourself."
)


def _language(ctx: Any, args: dict[str, Any]) -> str:
    config = getattr(ctx, "config", None)
    stamped = str(config.get("output_language") or "") if isinstance(config, dict) else ""
    return (stamped or str(args.get("language") or "") or "en").strip().lower()[:8]


def _json_value(value: Any) -> Any:
    """``value``, parsed when a caller sent an object or a list as JSON text."""
    if isinstance(value, str) and value.strip()[:1] in ("{", "["):
        try:
            return json.loads(value)
        except ValueError:  # not JSON after all: the store says what it needs instead
            return value
    return value


def _text(value: Any) -> str | None:
    """A given, non-empty string argument, or ``None`` for "not given"."""
    text = str(value).strip() if value is not None else ""
    return text or None


def _summary(node: Node, refreshing: bool) -> dict[str, Any]:
    return {
        "id": node.id,
        "type": node.type,
        "title": node.title,
        "version": node.version,
        "updated_at": datetime.fromtimestamp(node.updated_at)
        .astimezone()
        .isoformat(timespec="seconds"),
        "kept_current": bool(node.track),
        "refreshing": refreshing,
        "every_minutes": node.every_minutes,
        **({"still_empty": list(left)} if (left := unfinished(node)) else {}),
    }


def _node_job(node: Node) -> str:
    """The ledger id of a node's build: one job per node, found again by any write."""
    return jobs.job_id_for("artifact", f"node:{node.id}")


def _done_line(node: Node) -> str:
    return f"Node of type {node.type}."


def _overview() -> str:
    lines = [f"- {name}: {TYPE_LINES[name]}" for name in NODE_TYPES]
    return (
        "The node types:\n"
        + "\n".join(lines)
        + "\nBefore your first create of a type in a conversation, call this tool with "
        "operation 'guide' and that type: the answer is the grammar its 'spec' must follow."
    )


def _with_pictures(spec: Any, changes: Any) -> tuple[Any, Any, list[str]]:
    """``spec`` and ``changes`` with every picture a file names embedded, plus problems.

    Blocking (reads files): call it in a worker thread.
    """
    problems: list[str] = []
    if spec is not None:
        spec, problems = embed_pictures(spec)
    if isinstance(changes, list):
        out: list[Any] = []
        for change in changes:
            if not isinstance(change, dict):
                out.append(change)
                continue
            change = dict(change)
            value = change.get("value")
            path = picture_path(value) if str(change.get("path") or "").endswith("/image") else None
            if path is not None:
                try:
                    change["value"] = data_url(path)
                except ValueError as exc:  # reported back to the model, and logged
                    log.info("node picture not taken: %s", exc)
                    problems.append(str(exc))
            elif isinstance(value, (dict, list)):
                change["value"], more = embed_pictures(value)
                problems.extend(more)
            out.append(change)
        changes = out
    return spec, changes, problems


def _picture_error(problems: list[str]) -> ToolResult:
    return ToolResult(
        False,
        "",
        "These pictures could not be taken: " + "; ".join(problems) + ". Name a PNG, JPEG, "
        "WebP or GIF file on this computer (an absolute path), or leave the picture out.",
    )


class NodeTool:
    """Create, revise, read, list, revert and keep current a person's nodes."""

    name: str = "node"
    risk_tier: str = "monitor"
    description: str = (
        "Make and look after a NODE: something the person keeps, shown in the Nodes "
        "section and as a card in the chat. Types: docs (a document), slides (a deck), "
        "sheets (rows and columns), data (analyses "
        "of the person's data; Analytics), whiteboard (a canvas: use the whiteboard "
        "tool), motion (a video: clip tool; Clips). Call 'guide' with the type before "
        "your first create of it; the spec follows that grammar. Change one with "
        "'update' and 'changes' (edits by path), not a full resend. To keep one current "
        "from the person's apps, give 'track' (on create, or with 'keep_current'); "
        "'stop' ends that. 'look' shows it as pictures: look after a create, fix what is "
        "weak. 'get' reads one, 'list' shows all, 'revert' undoes the last change. The "
        "renderer does the design: send content, never HTML. A long "
        "answer to a question stays a report (write_report). A node is real work: its "
        "guide says how."
    )
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "operation": {"type": "string", "enum": list(_OPERATIONS)},
            "type": {
                "type": "string",
                "enum": list(NODE_TYPES),
                "description": "guide, create: the node type.",
            },
            "node": {
                "type": "string",
                "description": (
                    "update, get, revert, keep_current, stop: the node's id, or its "
                    "exact title."
                ),
            },
            "title": {
                "type": "string",
                "description": "create: a few words. update: a new title.",
            },
            "spec": {
                "type": "object",
                "description": (
                    "create, update: the node's complete content in the type's grammar "
                    "(see guide)."
                ),
            },
            "changes": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "op": {
                            "type": "string",
                            "enum": ["set", "insert", "remove", "move", "replace", "append"],
                            "description": (
                                "set (default): put value at the path. insert: put value "
                                "into the list before the index. remove: take it away. "
                                "move: the list item ends up at index 'to'. replace: in "
                                "the text at the path, put value where 'find' stands. "
                                "append: add value to the end of the text or list there."
                            ),
                        },
                        "path": {
                            "type": "string",
                            "description": (
                                "Where in the spec, e.g. /slides/2/title (the third "
                                "slide: indices count from 0); '-' as the last part "
                                "appends to a list."
                            ),
                        },
                        "value": {
                            "description": (
                                "set, insert, append: the new value. replace: the new text."
                            ),
                        },
                        "find": {
                            "type": "string",
                            "description": (
                                "replace: the exact passage to replace; it must occur "
                                "once (make it longer if it does not)."
                            ),
                        },
                        "to": {"type": "integer", "description": "move: the new index."},
                    },
                    "required": ["path"],
                },
                "description": (
                    "update: edits to the current spec, applied in order; use these "
                    "instead of 'spec' when only a few places change."
                ),
            },
            "slides": {
                "type": "array",
                "items": {"type": "integer"},
                "description": (
                    f"look, on a deck: the slide numbers (from 1) to see, up to {MAX_SLIDES}; "
                    "default the first ones."
                ),
            },
            "track": {
                "type": "string",
                "description": (
                    "create, keep_current: what the node keeps current and where to "
                    "read it, self-contained (the refresh run sees only this)."
                ),
            },
            "every_minutes": {
                "type": "integer",
                "description": "With track: refresh interval, 15 to 10080 (default 180).",
            },
            "note": {
                "type": "string",
                "description": (
                    "update, on a refresh run: one short line saying why no source "
                    "could be read."
                ),
            },
            "language": {"type": "string", "description": "The person's language code."},
        },
        "required": ["operation"],
    }

    def __init__(self, store: NodeStore | None = None) -> None:
        self._store = store

    def _nodes(self) -> NodeStore:
        if self._store is None:
            self._store = NodeStore()
        return self._store

    async def execute(self, args: dict[str, Any], ctx: ExecutionContext) -> ToolResult:
        args = args or {}
        operation = str(args.get("operation") or "").strip().lower()
        if operation not in _OPERATIONS:
            return ToolResult(
                False, "", f"'operation' must be one of {', '.join(_OPERATIONS)}."
            )
        store = self._nodes()
        if operation not in _WRITES:
            return await self._run(store, operation, args, ctx)
        # The app shows the write live, under the name of the agent that made it.
        author = await live.author_for(session_of(ctx))
        with live.writing(author):
            return await self._run(store, operation, args, ctx)

    async def _run(
        self, store: NodeStore, operation: str, args: dict[str, Any], ctx: ExecutionContext
    ) -> ToolResult:
        try:
            if operation == "guide":
                return self._guide(args)
            if operation == "create":
                return await self._create(store, args, ctx)
            if operation == "list":
                return await self._list(store)
            node = await self._find(store, args, operation)
            if operation == "update":
                return await self._update(store, node, args, ctx)
            if operation == "look":
                return await self._look(store, node, args)
            if operation == "get":
                return await self._get(node)
            if operation == "revert":
                return await self._revert(store, node, ctx)
            if operation == "keep_current":
                return await self._keep_current(store, node, args)
            return await self._stop(store, node)
        except NodeError as exc:  # the model's call to fix; the error says how
            return ToolResult(False, "", str(exc))
        except RuntimeError as exc:  # scheduler down: said to the model, not swallowed
            return ToolResult(
                False,
                "",
                f"The refresh could not be scheduled ({exc}). The node itself is unchanged "
                "and paused; tell the person, and try 'keep_current' again later.",
            )
        except OSError as exc:
            log.warning("node %s: archive not writable", operation, exc_info=True)
            return ToolResult(False, "", f"The node could not be saved: {exc}")

    # ---------------------------------------------------------- operations

    def _guide(self, args: dict[str, Any]) -> ToolResult:
        wanted = _text(args.get("type"))
        if wanted is None:
            return ToolResult(True, _overview())
        kind = kind_of(wanted)
        guide = kind.guide
        if "How to work" not in guide:
            guide += WORK_METHOD
        if kind.type in _BUILT_IN_STEPS:
            guide += BUILD_IN_STEPS
        return ToolResult(True, guide)

    async def _find(self, store: NodeStore, args: dict[str, Any], operation: str) -> Node:
        reference = _text(args.get("node"))
        if reference is None:
            raise NodeError(f"'node' is required for {operation}: the node's id or exact title.")
        node = await asyncio.to_thread(store.find, reference)
        if node is None:
            raise NodeError(
                f"No node with the id or title {reference!r}; call operation 'list' to see them."
            )
        return node

    async def _create(self, store: NodeStore, args: dict[str, Any], ctx: Any) -> ToolResult:
        type_name = node_type(args.get("type"))
        spec = _json_value(args.get("spec"))
        if spec is None or spec == {}:
            return ToolResult(
                False,
                "",
                f"'spec' is missing. Call this tool with operation 'guide' and type "
                f"'{type_name}' first, then create the node with a spec in that grammar.",
            )
        spec, _, problems = await asyncio.to_thread(_with_pictures, spec, None)
        if problems:
            return _picture_error(problems)
        node = await asyncio.to_thread(
            store.create,
            type=type_name,
            title=str(args.get("title") or ""),
            spec=spec,
            language=_language(ctx, args),
        )
        track = _text(args.get("track"))
        refresh_error = ""
        if track is not None:
            try:
                node = await refresh.start_refresh(
                    store, node.id, track=track, every_minutes=args.get("every_minutes")
                )
            except RuntimeError as exc:
                # The node exists either way; the person hears that it will not refresh.
                refresh_error = str(exc)
                log.warning("node %s: refresh not scheduled: %s", node.id, exc)
        # Written synchronously: the job is done unless places are still empty (a
        # skeleton to be filled), which the write that fills the last one ends.
        left = gaps(node.type, node.spec)
        job_id = jobs.start(
            "artifact", job_id=_node_job(node), ctx=ctx, title=node.title,
            target=f"node:{node.id}", meta={"node_id": node.id},
        )
        jobs.finish(
            job_id,
            "done" if not refresh_error and not left else "blocked",
            summary=(f"Unfinished, still empty: {named(left)}." if left else _done_line(node))
            + (f" It cannot refresh yet: {refresh_error}" if refresh_error else ""),
            result_ref=f"artifact:{node.visual_id}",
        )
        shown = await post_card(
            session_of(ctx), page_card(node.title, node.visual_id, node_type=node.type)
        )
        made = f"Created the {node.type} node '{node.title}' (node id {node.id})."
        if refresh_error:
            made += (
                f" Its refresh could not be scheduled ({refresh_error}), so it is paused: "
                "tell the person it will not update by itself yet; they can resume it on "
                "the node's page, or you can call 'keep_current' again later."
            )
        elif node.refreshing:
            made += f" It refreshes every {node.every_minutes} minutes."
        where = (
            "Its card is in the chat and shows the node"
            if shown
            else "It is in the Nodes section (no card could be posted)"
        )
        then = _FILL_IT.format(left=named(left)) if left else _CHECK_IT
        return ToolResult(
            True,
            jobs.with_job_id(
                f"{made} {where}. {then} Answer briefly; do not repeat its content.",
                job_id, ctx,
            ),
        )

    async def _look(self, store: NodeStore, node: Node, args: dict[str, Any]) -> ToolResult:
        """Pictures of the node's rendered page, for the model to judge."""
        run_dir = await asyncio.to_thread(store.dir_of, node.id)
        page = run_dir / node.page_path if run_dir is not None else None
        if page is None or not page.is_file():
            return ToolResult(False, "", f"The page of node {node.id} is missing; update it.")
        wanted = _json_value(args.get("slides"))
        slides = [v for v in wanted if isinstance(v, int)] if isinstance(wanted, list) else None
        try:
            html = await asyncio.to_thread(page.read_bytes)
            pictures, line = await asyncio.to_thread(look, node, html, slides=slides)
        except LookError as exc:  # no browser or a timeout: said to the model, logged
            log.info("node look %s: not drawn: %s", node.id, exc)
            return ToolResult(
                False,
                "",
                f"The node could not be drawn ({exc}). Check it with 'get' instead.",
            )
        except OSError as exc:  # the page file went away: said to the model, logged
            log.warning("node look %s: page unreadable: %s", node.id, exc)
            return ToolResult(False, "", f"The page of node {node.id} could not be read: {exc}")
        left = gaps(node.type, node.spec)
        empty = f"{_FILL_IT.format(left=named(left))} " if left else ""
        return ToolResult(
            True,
            f"{empty}{line} {_JUDGE_IT}",
            artifacts=tuple(
                {"type": "image", "mime": "image/jpeg", "data": data} for data in pictures
            ),
        )

    async def _update(
        self, store: NodeStore, node: Node, args: dict[str, Any], ctx: Any
    ) -> ToolResult:
        spec = _json_value(args.get("spec"))
        changes = _json_value(args.get("changes"))
        spec, changes, problems = await asyncio.to_thread(_with_pictures, spec, changes)
        if problems:
            return _picture_error(problems)
        title = _text(args.get("title"))
        note = _text(args.get("note"))
        has_content = spec is not None or changes is not None
        if note is None and has_content and node.note:
            # Content that was read again retires the line an earlier refresh left.
            note = ""
        updated = await asyncio.to_thread(
            store.update, node.id, title=title, spec=spec, changes=changes, note=note
        )
        revised = updated.version != node.version
        if revised and not _called_in_background(ctx):
            # A person's own revision: the chat shows the fresh page. A refresh run
            # stays out of the conversation; the page itself shows its update.
            await post_card(
                session_of(ctx),
                page_card(updated.title, updated.visual_id, node_type=updated.type),
            )
        if not revised:
            what = (
                f"the note was recorded, its content is unchanged (version {updated.version})"
                if note
                else f"its content is the same as before (version {updated.version})"
            )
            return ToolResult(True, f"Node '{updated.title}': {what}.")
        done: list[str] = []
        if updated.spec != node.spec:
            done.append(
                f"{len(changes)} edit(s) applied"
                if isinstance(changes, list)
                else "its content was rewritten"
            )
        if updated.title != node.title:
            done.append(f"renamed from '{node.title}'")
        left = gaps(updated.type, updated.spec)
        then = ""
        if left:
            then = " " + _FILL_IT.format(left=named(left))
        elif gaps(node.type, node.spec):
            then = " " + _NOW_LOOK
            jobs.finish(_node_job(updated), "done", summary=_done_line(updated))
        return ToolResult(
            True,
            f"Node '{updated.title}' is now version {updated.version}: {', '.join(done)}.{then}",
        )

    async def _get(self, node: Node) -> ToolResult:
        fields = _summary(node, await refresh.refresh_live(node))
        fields.update(language=node.language, track=node.track, note=node.note, spec=node.spec)
        text = json.dumps(fields, ensure_ascii=False)
        if len(text) > MAX_GET_CHARS:
            return ToolResult(
                True,
                f"The node's JSON is {len(text)} characters long; these are the first "
                f"{MAX_GET_CHARS}:\n{text[:MAX_GET_CHARS]}",
            )
        return ToolResult(True, text)

    async def _list(self, store: NodeStore) -> ToolResult:
        nodes = await asyncio.to_thread(store.list_nodes)
        return ToolResult(True, [_summary(n, await refresh.refresh_live(n)) for n in nodes])

    async def _revert(self, store: NodeStore, node: Node, ctx: Any) -> ToolResult:
        restored = await asyncio.to_thread(store.revert, node.id)
        if not _called_in_background(ctx):
            await post_card(
                session_of(ctx),
                page_card(restored.title, restored.visual_id, node_type=restored.type),
            )
        return ToolResult(
            True,
            f"Node '{restored.title}' has its earlier content again "
            f"(now version {restored.version}).",
        )

    async def _keep_current(
        self, store: NodeStore, node: Node, args: dict[str, Any]
    ) -> ToolResult:
        live = await refresh.start_refresh(
            store, node.id, track=_text(args.get("track")), every_minutes=args.get("every_minutes")
        )
        return ToolResult(
            True,
            f"Node '{live.title}' is kept current: it refreshes every "
            f"{live.every_minutes} minutes.",
        )

    async def _stop(self, store: NodeStore, node: Node) -> ToolResult:
        stopped = await refresh.stop_refresh(store, node.id)
        return ToolResult(
            True, f"Node '{stopped.title}' no longer refreshes; it keeps its content."
        )


__all__ = ["BUILD_IN_STEPS", "MAX_GET_CHARS", "TYPE_LINES", "NodeTool"]
