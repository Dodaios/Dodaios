"""Whether a new coding agent's order belongs to the project it would start in.

A new agent works in the place its request names. A request that names none
starts in the active workspace, whatever the order is about: asked for a
change in one project while another was active, the agent started in the wrong
repository, and nothing told it, the writer of its brief or the person so.

So before anything is created the order is read for a pointer at another of
the person's projects:

* the person's words or the brief name that project and not the one the agent
  would start in. Only a request that named no place is read this way: a place
  the writer named is its decision;
* the brief names files that exist in that project and none that exist where
  the agent would start. This questions a named place too.

A pointer is a question to the writer, asked once per order: the same call
again starts the agent where it was going to start, because the person's work
must not hang on a check. Nothing here asks a model. The file look-up is a few
``stat`` calls behind a deadline, and a spoken turn's clock skips it.
"""

from __future__ import annotations

import asyncio
import hashlib
import time
from collections.abc import Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any, Final

from loguru import logger

from dodaios.rsi import domains

from .references import words

__all__ = [
    "ANSWER_MIN_AGE_S",
    "ASKED_TTL_S",
    "LOOKUP_DEADLINE_S",
    "Pointer",
    "Questions",
    "assumed_note",
    "assumed_project",
    "names_place",
    "pointers",
    "question",
]

#: The arguments of a creation that name where the new agent works.
_PLACE_KEYS: Final[tuple[str, ...]] = (
    "folder", "project", "project_id", "workspace", "workspace_id",
)
#: The same call counts as the writer's answer only this long after the
#: question: a model needs seconds to read it, and a call that arrives sooner
#: is another order of the same batch.
ANSWER_MIN_AGE_S: float = 3.0
#: How long a question is remembered as asked.
ASKED_TTL_S: Final[float] = 10 * 60.0
#: The longest the file look-up may take; a folder that answers slower gives no pointer.
LOOKUP_DEADLINE_S: Final[float] = 1.5
_MAX_PATHS: Final[int] = 8
_MAX_PROJECTS: Final[int] = 24
#: A project's name is at most this many spoken words.
_MAX_NAME_WORDS: Final[int] = 5
_MIN_NAME_CHARS: Final[int] = 3
#: Names that are also the word for a part of every codebase. A project called
#: "tests" is not named by "run the tests"; its files still point at it.
_PARTS_OF_ANY_PROJECT: Final[frozenset[str]] = frozenset(
    "api app backend build client code config core data demo dev doc docs example examples "
    "frontend lib main notes script scripts server src test tests tool tools ui utils web".split()
)


@dataclass(frozen=True, slots=True)
class Pointer:
    """One other project an order points at, and what in the order does."""

    project: dict[str, Any]
    why: str


def names_place(args: dict[str, Any]) -> bool:
    """Whether a creation's arguments say where the new agent works."""
    return any(str(args.get(key) or "").strip() for key in _PLACE_KEYS)


def _aliases(project: dict[str, Any]) -> set[str]:
    """What a project is called, each name with its words joined ("personaljarvis")."""
    names = (str(project.get("name") or ""), Path(str(project.get("path") or "")).name)
    joined = {"".join(words(name)) for name in names}
    return {
        alias for alias in joined
        if len(alias) >= _MIN_NAME_CHARS and alias not in _PARTS_OF_ANY_PROJECT
    }


def _spans(tokens: Sequence[str], alias: str) -> list[tuple[int, int]]:
    """Where ``alias`` is said in ``tokens``, as one word or as several in a row."""
    found: list[tuple[int, int]] = []
    for start in range(len(tokens)):
        said = ""
        for end in range(start, min(start + _MAX_NAME_WORDS, len(tokens))):
            said += tokens[end]
            if said == alias:
                found.append((start, end + 1))
            if not alias.startswith(said):
                break
    return found


def _named_elsewhere(
    text: str, here: Sequence[dict[str, Any]], others: Sequence[dict[str, Any]],
) -> list[Pointer]:
    """The other projects a text names, unless it also names the one it starts in."""
    tokens = words(text)
    said = [
        (project, span)
        for project in (*here, *others)
        for alias in _aliases(project)
        for span in _spans(tokens, alias)
    ]
    # "the Dodaios website" names the project Dodaios Website, not Dodaios: a
    # name said inside a longer project name does not count.
    whole = [
        (project, span) for project, span in said
        if not any(
            other[0] <= span[0] and span[1] <= other[1] and other != span for _, other in said
        )
    ]
    if any(project in here for project, _ in whole):
        return []
    named = [project for project in others if any(project is p for p, _ in whole)]
    return [Pointer(project, "the request names this project") for project in named]


def _folder_elsewhere(brief: str, others: Sequence[dict[str, Any]]) -> list[Pointer]:
    """The other project whose own folder a brief spells out in a path."""
    for project in others:
        root = str(project.get("path") or "").rstrip("/\\")
        if root and (f"{root}/" in brief or f"{root}\\" in brief):
            return [Pointer(project, "the brief names a path in this project's folder")]
    return []


def _files_elsewhere(
    brief: str, here: str, others: Sequence[dict[str, Any]],
) -> list[Pointer]:
    """The other projects that hold the files a brief names, when ``here`` holds none."""
    paths = [
        token.removeprefix("./") for token in domains.paths_in_text(brief) if "/" in token
    ][:_MAX_PATHS]
    stop_at = time.monotonic() + LOOKUP_DEADLINE_S
    try:
        if not paths or any((Path(here) / path).exists() for path in paths):
            return []
        held: list[tuple[int, dict[str, Any], str]] = []
        for project in others[:_MAX_PROJECTS]:
            if time.monotonic() > stop_at:
                return []
            found = [path for path in paths if (Path(str(project["path"])) / path).exists()]
            if found:
                held.append((len(found), project, found[0]))
    except OSError:  # a folder that cannot be asked about gives no pointer
        return []
    most = max((count for count, _, _ in held), default=0)
    return [
        Pointer(project, f"the brief names {path}, which exists here and not where it would start")
        for count, project, path in held
        if count == most
    ]


def pointers(
    *,
    said: str,
    brief: str,
    here: str,
    here_project_id: str,
    projects: Sequence[dict[str, Any]],
    named: bool,
    read_disk: bool,
) -> list[Pointer]:
    """The other projects an order points at; empty when it belongs where it starts.

    ``here`` is the folder the agent would start in and ``projects`` every
    project the person has (``id``, ``name``, ``path``). ``named`` says the
    request named its place and ``read_disk`` that files may be looked up.
    Blocking with ``read_disk``: run it off the event loop.
    """
    here_path = Path(here)

    def is_here(project: dict[str, Any]) -> bool:
        path = Path(str(project.get("path") or ""))
        return project.get("id") == here_project_id or path == here_path

    mine = [project for project in projects if is_here(project)]
    others = [project for project in projects if not is_here(project) and project.get("path")]
    if not others:
        return []
    found: list[Pointer] = []
    if not named:
        found = _named_elsewhere(f"{said}\n{brief}", mine, others)
    found = found or _folder_elsewhere(brief, others)
    if not found and read_disk:
        found = _files_elsewhere(brief, here, others)
    return found


def question(found: Sequence[Pointer], place: dict[str, Any], *, named: bool) -> dict[str, Any]:
    """The reply that asks the writer which project a new agent's order belongs to."""
    here = str(place.get("project") or Path(str(place.get("folder") or "")).name)
    there = " or ".join(f"'{pointer.project['name']}'" for pointer in found)
    chosen = (
        f"This call starts the agent in '{here}'"
        if named
        else f"No project was named, so the agent would start in '{here}', the active workspace"
    )
    return {
        "status": "needs_clarification",
        "success": False,
        "kind": "project",
        "input_written": False,
        "reason": (
            f"Nothing was created. {chosen}, but the order points at {there}: {found[0].why}. "
            "Make the call again with the project the person means; ask them only when their "
            f"words leave it open. The same call again starts the agent in '{here}'."
        ),
        "candidates": [
            *(
                {
                    "project_id": pointer.project["id"],
                    "project": pointer.project["name"],
                    "folder": pointer.project["path"],
                    "why": pointer.why,
                }
                for pointer in found
            ),
            {
                "project_id": str(place.get("project_id") or ""),
                "project": here,
                "folder": str(place.get("folder") or ""),
                "why": "the project this call named" if named else "the active workspace",
            },
        ],
    }


class Questions:
    """The project questions one orchestrator asked, each once per order."""

    def __init__(self) -> None:
        # Questioned orders (folder and brief), by when they were asked.
        self._asked: dict[str, float] = {}

    async def ask(
        self, args: dict[str, Any], graph: dict[str, Any], place: dict[str, Any],
    ) -> dict[str, Any] | None:
        """The question a new agent's order raises about its project, else ``None``.

        ``place`` is where the creation would start, as the orchestrator reads
        ``args``. Runs before anything is claimed or created, and only where a
        hand-off may go back to its writer (``[briefs] check = "revise"``).
        """
        from dodaios.briefs import handoff

        here, brief = str(place.get("folder") or ""), str(args.get("prompt") or "")
        if not here or not handoff.sends_back():
            return None  # without a place the creation asks for one itself
        named = names_place(args)
        try:
            found = await asyncio.wait_for(
                asyncio.to_thread(
                    partial(
                        pointers,
                        said=handoff.who_asks(args)[2],
                        brief=brief,
                        here=here,
                        here_project_id=str(place.get("project_id") or ""),
                        projects=graph["projects"],
                        named=named,
                        read_disk=not args.get("_skip_repo_lookup"),
                    )
                ),
                LOOKUP_DEADLINE_S * 2,
            )
        except TimeoutError:
            logger.warning("Place check: the project folders answered too slowly; not asked")
            return None
        if not found:
            return None
        now = time.monotonic()
        key = hashlib.sha256(f"{here}\n{brief}".encode()).hexdigest()
        self._asked = {k: at for k, at in self._asked.items() if now - at < ASKED_TTL_S}
        asked_at = self._asked.get(key)
        if asked_at is not None and now - asked_at >= ANSWER_MIN_AGE_S:
            return None  # asked before: the writer keeps this place
        self._asked.setdefault(key, now)
        return question(found, place, named=named)


def assumed_project(args: dict[str, Any], graph: dict[str, Any], project: str) -> str:
    """``project`` when a creation starts there untold and the person has others."""
    if names_place(args) or len(graph["projects"]) < 2:
        return ""
    return project


def assumed_note(args: dict[str, Any], graph: dict[str, Any], project: str) -> dict[str, str]:
    """What a creation's receipt adds when its place was assumed, not named."""
    if not assumed_project(args, graph, project):
        return {}
    return {
        "place_note": (
            f"No project was named, so the agent works in '{project}', the active "
            "workspace. Say in your reply which project it works in."
        )
    }
