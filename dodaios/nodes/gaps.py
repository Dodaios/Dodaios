"""What is still empty in a node an agent is building.

An agent builds a node in steps: a skeleton first (the headings, the slide
titles, the columns), then one section, slide or handful of rows per call
(``docs/node-live-build.md``). A skeleton that is never filled looks like a
finished node everywhere a node is listed: a deck of a title slide and a
blank one stood in the library as "done" after the call it was started in
had ended (3 Dec 2026).

:func:`gaps` reads a node's spec and names the places that hold nothing yet,
in words the agent can act on ("slide 2", "the section 'Result'"). It judges
emptiness only, never quality: a place with any content of its own is not a
gap. :func:`unfinished` is the same list for a node whose current content an
assistant wrote; a node the person made or saved themselves is theirs, and an
empty place in it is their business.

Pure functions over clean specs (what a type's ``normalize`` returns). Nothing
here calls a model, a renderer or the store. Each type's reader is part of its
:class:`~dodaios.nodes.kinds.NodeKind` (``gaps``).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any, Final

#: ``Node.extra`` key the store sets while an assistant's write is the node's
#: current content (``store.py``), with the agent's name for the app to show.
BUILT_BY: Final[str] = "built_by"

#: Gaps one answer names at most; more are counted ("and 4 more").
MAX_NAMED: Final[int] = 6
_TITLE_CHARS: Final[int] = 60

#: A deck layout's own content: a slide that holds none of these fields (and no
#: free element) shows a title at most. The opening, a chapter divider and the
#: closing slide are complete with their title.
_SLIDE_CONTENT: Final[dict[str, tuple[str, ...]]] = {
    "title": ("title",),
    "section": ("title",),
    "closing": ("title",),
    "bullets": ("text", "bullets"),
    "columns": ("columns",),
    "quote": ("quote",),
    "stats": ("stats",),
    "chart": ("chart",),
    "table": ("table",),
    "image": ("image",),
    "steps": ("steps",),
    "blank": (),
}

_HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t#]*$")
_FENCE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")


def _name(text: Any) -> str:
    words = " ".join(str(text or "").split())
    return words if len(words) <= _TITLE_CHARS else words[: _TITLE_CHARS - 1].rstrip() + "…"


def _doc_sections(spec: dict[str, Any]) -> list[tuple[str, bool]]:
    """Return ``(title, filled)`` for every heading section in a docs spec."""
    markdown = str(spec.get("markdown") or "")
    if not markdown.strip():
        return []
    # (level, title, has text of its own or a filled part under it)
    sections: list[list[Any]] = []
    fence = ""
    for line in markdown.split("\n"):
        mark = _FENCE.match(line)
        if mark and (not fence or mark.group(1).startswith(fence)):
            fence = "" if fence else mark.group(1)[:3]
        heading = None if fence or mark else _HEADING.match(line)
        if heading:
            sections.append([len(heading.group(1)), heading.group(2), False])
        elif line.strip() and sections:
            sections[-1][2] = True
    out: list[tuple[str, bool]] = []
    for index, (level, title, filled) in enumerate(sections):
        if filled:
            out.append((_name(title), True))
            continue
        # A heading with nothing of its own is no gap while a part under it has text.
        has_deeper = any(
            deeper_filled
            for deeper_level, _, deeper_filled in _sub_sections(sections, index, level)
        )
        out.append((_name(title), has_deeper))
    return out


def _sub_sections(sections: list[list[Any]], index: int, level: int) -> list[list[Any]]:
    sub: list[list[Any]] = []
    for entry in sections[index + 1 :]:
        if entry[0] <= level:
            break
        sub.append(entry)
    return sub


def _docs(spec: dict[str, Any]) -> list[str]:
    markdown = str(spec.get("markdown") or "")
    if not markdown.strip():
        return ["the document has no text"]
    return [f"the section '{title}'" for title, filled in _doc_sections(spec) if not filled]


def _slide_is_empty(slide: dict[str, Any]) -> bool:
    if slide.get("elements"):
        return False
    background = slide.get("background")
    if isinstance(background, dict) and background.get("image"):
        return False  # a picture that fills the slide is the slide
    layout = str(slide.get("layout") or "blank")
    return not any(slide.get(key) for key in _SLIDE_CONTENT.get(layout, ()))


def _slides(spec: dict[str, Any]) -> list[str]:
    slides = [slide for slide in spec.get("slides") or [] if isinstance(slide, dict)]
    if not slides:
        return ["the deck has no slides"]
    return [
        f"slide {number}" + (f" ('{_name(slide.get('title'))}')" if slide.get("title") else "")
        for number, slide in enumerate(slides, start=1)
        if _slide_is_empty(slide)
    ]


def _sheets(spec: dict[str, Any]) -> list[str]:
    sheets = [sheet for sheet in spec.get("sheets") or [] if isinstance(sheet, dict)]
    if not sheets:
        return ["the sheet has no columns"]
    found = []
    for sheet in sheets:
        rows = sheet.get("rows") or []
        if not any(_row_has_value(row) for row in rows):
            found.append(f"the sheet '{_name(sheet.get('name'))}' (no rows)")
    return found


def _row_has_value(row: Any) -> bool:
    cells = row.values() if isinstance(row, dict) else row if isinstance(row, list) else ()
    return any(cell not in (None, "") for cell in cells)


def _data(spec: dict[str, Any]) -> list[str]:
    sections = [section for section in spec.get("sections") or [] if isinstance(section, dict)]
    if not sections:
        return ["the analysis has no figures"]
    found = []
    for number, section in enumerate(sections, start=1):
        if any(section.get(key) for key in ("text", "metrics", "charts", "tables")):
            continue
        title = _name(section.get("title"))
        found.append(f"the section '{title}'" if title else f"section {number}")
    return found


_BY_TYPE: Final[dict[str, Callable[[dict[str, Any]], list[str]]]] = {
    "docs": _docs,
    "slides": _slides,
    "sheets": _sheets,
    "data": _data,
}


def reader_for(type_name: str) -> Callable[[dict[str, Any]], list[str]] | None:
    """The function that reads a type's spec for empty places; ``None`` for a
    type built with a tool of its own (a board, a clip)."""
    return _BY_TYPE.get(type_name)


def gaps(type_name: str, spec: Any) -> tuple[str, ...]:
    """The places of ``spec`` that hold nothing yet, in reading order.

    Read by the type's own reader (``NodeKind.gaps``); empty for a type that
    has none and for a spec that is not an object.
    """
    from dodaios.nodes.kinds import kind_of  # the kinds name their reader from here
    from dodaios.nodes.types import NodeError

    try:
        read = kind_of(type_name).gaps
    except NodeError:  # not a node type: nothing to read
        return ()
    if read is None or not isinstance(spec, dict):
        return ()
    return tuple(read(spec))


def unfinished(node: Any) -> tuple[str, ...]:
    """The gaps of a node whose current content an assistant wrote, else none."""
    extra = getattr(node, "extra", None)
    if not isinstance(extra, dict) or not extra.get(BUILT_BY):
        return ()
    return gaps(str(getattr(node, "type", "")), getattr(node, "spec", None))


def named(found: tuple[str, ...] | list[str]) -> str:
    """``found`` as one clause: the first few by name, the rest counted."""
    shown = list(found[:MAX_NAMED])
    more = len(found) - len(shown)
    return ", ".join(shown) + (f" and {more} more" if more > 0 else "")


def _slides_progress(spec: dict[str, Any]) -> tuple[int, int, int, str]:
    slides = [s for s in spec.get("slides") or [] if isinstance(s, dict)]
    total = len(slides)
    empty = [s for s in slides if _slide_is_empty(s)]
    next_label = _name(empty[0].get("title")) if empty else ""
    return (max(0, total - len(empty)), total, len(empty), next_label)


def _docs_progress(spec: dict[str, Any]) -> tuple[int, int, int, str]:
    sections = _doc_sections(spec)
    total = len(sections)
    empty = [title for title, filled in sections if not filled]
    return (max(0, total - len(empty)), total, len(empty), empty[0] if empty else "")


def _sheets_progress(spec: dict[str, Any]) -> tuple[int, int, int, str]:
    sheets = [s for s in spec.get("sheets") or [] if isinstance(s, dict)]
    total = len(sheets)
    empty = [s for s in sheets if not any(_row_has_value(r) for r in (s.get("rows") or []))]
    next_label = _name(empty[0].get("name")) if empty else ""
    return (max(0, total - len(empty)), total, len(empty), next_label)


def _data_progress(spec: dict[str, Any]) -> tuple[int, int, int, str]:
    sections = [s for s in spec.get("sections") or [] if isinstance(s, dict)]
    total = len(sections)
    empty = [
        s
        for s in sections
        if not any(s.get(k) for k in ("text", "metrics", "charts", "tables"))
    ]
    next_label = _name(empty[0].get("title")) if empty else ""
    return (max(0, total - len(empty)), total, len(empty), next_label)


_PROGRESS_BY_TYPE: Final[dict[str, Callable[[dict[str, Any]], tuple[int, int, int, str]]]] = {
    "slides": _slides_progress,
    "docs": _docs_progress,
    "sheets": _sheets_progress,
    "data": _data_progress,
}


def outline_progress(type_name: str, spec: Any) -> tuple[int, int, int, str]:
    """Structured outline progress ``(done, total, remaining, next_label)`` for live UI.

    ``next_label`` is the clean title/name of the first remaining empty section,
    slide or sheet from the spec itself (never localized prose).
    """
    reader = _PROGRESS_BY_TYPE.get(type_name)
    if reader is None or not isinstance(spec, dict):
        return (0, 0, 0, "")
    return reader(spec)


__all__ = [
    "BUILT_BY",
    "MAX_NAMED",
    "gaps",
    "named",
    "outline_progress",
    "reader_for",
    "unfinished",
]
