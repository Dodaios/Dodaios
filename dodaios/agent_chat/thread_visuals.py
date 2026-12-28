"""What a coding agent is told about pictures in its thread.

A coding CLI is built for a terminal, where nothing can be drawn: it explains
a flow in words, saves a chart and names the file. A thread of the Agentic
IDE draws what an answer shows:

* a fenced ``mermaid`` block as a diagram;
* a fenced ``svg`` or ``html`` block as a figure (``RenderedFence.tsx``),
  inert until the person asks for its scripts;
* a picture or a self-contained HTML page linked with image syntax, from the
  thread's folder or the computer's temp folder (``media.py``).

None of that needs a vendor's cooperation, so every CLI can use it. It only
has to know. :data:`VISUALS_GUIDE` says it: Claude Code reads it in its system
prompt (:func:`tell_claude_code`), every other CLI in front of the message,
next to the question block it is told about the same way
(``turn_prompts.ASK_PROTOCOL``).

The guide travels on the command line. Behind a Windows ``.cmd`` shim that
line is read by ``cmd.exe``: a line break ends it and ``%`` or a double quote
changes it. The guide is one paragraph without any of them; a test holds it
to that.
"""

from __future__ import annotations

from typing import Any, Final

#: The fence languages a thread draws; ``visualFenceLanguage`` in
#: ``src/lib/visualFence.ts`` reads the same names (a parity test keeps them equal).
VISUAL_FENCES: Final[tuple[str, ...]] = ("mermaid", "svg", "html")

#: The colours a visual can name instead of fixing its own, so it reads in the
#: light and the dark palette (``VISUAL_TOKENS`` in ``RenderedFence.tsx``).
VISUAL_TOKENS: Final[tuple[str, ...]] = (
    "fg",
    "muted",
    "line",
    "surface",
    "accent",
    "ok",
    "warn",
    "bad",
)

_COLOURS: Final[str] = ", ".join(f"`var(--{name})`" for name in VISUAL_TOKENS)

VISUALS_GUIDE: Final[str] = (
    "Visuals: use a fenced `mermaid` diagram when clearer than prose. Prefer mindmap for "
    "connected ideas, flowchart for steps. Other supported headers: agentflow-beta, "
    "swimlane-beta, sequenceDiagram, stateDiagram-v2, gantt, timeline, kanban, journey, "
    "xychart-beta, pie, sankey-beta, treemap-beta, radar-beta, quadrantChart, venn-beta, "
    "treeView-beta, gitGraph, architecture-beta, C4Context, block, classDiagram, erDiagram, "
    "requirementDiagram, usecase-beta, eventmodeling, ishikawa-beta, cynefin-beta, "
    "wardley-beta, railroad-ebnf-beta, packet. Use free-form HTML or SVG visuals only "
    "when explicitly requested, including saved pages and images. For those previews use "
    "a fenced `svg` with a viewBox or self-contained `html` with inline CSS and no external "
    f"files. Scripts run only after the person clicks. Use {_COLOURS} and no background. "
    "Show saved pictures or pages with `![short title](path)` from the system temp folder "
    "or this folder if asked to keep them. One visual per point, after a sentence that "
    "says what it shows. Do not repeat its markup."
)

#: Claude Code's flag for text added to its system prompt.
_APPEND_FLAG: Final[str] = "--append-system-prompt"


def draws_visuals(session: Any) -> bool:
    """Whether ``session`` is a coding thread, the one place that is told the guide."""
    from dodaios.agent_chat.surface_kits import kit_for

    return bool(kit_for(str(getattr(session, "surface", "") or "agent")).turn_prompts)


def tell_claude_code(argv: list[str], session: Any, guide: str = VISUALS_GUIDE) -> None:
    """Add ``guide`` to a Claude Code thread's system prompt, in place.

    The planner may already append text (the Dodaios tools' preamble); the
    guide joins it, since the flag counts once. A turn whose prompt comes from
    a file (an assistant's identity) is no coding thread and is left alone.
    """
    if not draws_visuals(session) or "--append-system-prompt-file" in argv:
        return
    if _APPEND_FLAG in argv:
        at = argv.index(_APPEND_FLAG) + 1
        if at < len(argv) and guide not in argv[at]:
            argv[at] = f"{argv[at]} {guide}"
        return
    argv += [_APPEND_FLAG, guide]


__all__ = ["VISUALS_GUIDE", "VISUAL_FENCES", "VISUAL_TOKENS", "draws_visuals", "tell_claude_code"]
