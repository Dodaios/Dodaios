"""A project's charter: drafted from the project's own files, in force only once confirmed.

Real git repositories in a temp folder; the "model" is a function that answers
with fixed JSON. No model is asked and nothing reaches the network.
"""

from __future__ import annotations

import itertools
import json
import os
import sqlite3
import threading
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.folio import charter
from dodaios.folio import investigate as inv
from dodaios.self_build import brain
from dodaios.ui.web.folio_routes import router
from tests.unit.self_build.code_sandbox import git, sandbox

from .world import World, make_world

#: The charter's answers the page's own test renders (``Charter.test.tsx``).
PAGES = Path(__file__).parent / "charter_pages.json"
DAY = 86_400_000

README = """# Proj

Proj is a pocket calculator for field engineers who work without a network.

It runs without servers of our own. It works on Windows, macOS and Linux.
Proj is not a spreadsheet.
"""

GOOD = {
    "audience": [
        {
            "text": "Field engineers who work offline.",
            "file": "README.md",
            "quote": "field engineers who work without a network",
        }
    ],
    "jobs": [],
    "principles": [],
    "limits": [
        {
            "text": "No change may need a server of our own.",
            "file": "README.md",
            "quote": "It runs   without servers of our own.",  # whitespace and case aside
        },
        {
            "text": "Every feature works on three operating systems.",
            "file": "README.md",
            "quote": "It works on Windows, macOS and Linux.",
        },
    ],
    "not": [
        {"text": "Not a spreadsheet.", "file": "README.md", "quote": "Proj is not a spreadsheet."}
    ],
}


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return make_world(tmp_path, monkeypatch)


def model(monkeypatch: pytest.MonkeyPatch, answer: Any) -> list[tuple[str, str]]:
    """Answer every model call with ``answer``; returns the calls that were made."""
    calls: list[tuple[str, str]] = []

    async def ask(system: str, prompt: str, max_tokens: int) -> str:
        calls.append((system, prompt))
        return json.dumps(answer)

    monkeypatch.setattr(brain, "_override", ask)
    return calls


def repo(tmp_path: Path, readme: str | None = README) -> Path:
    work = sandbox(tmp_path)
    if readme is not None:
        (work / "README.md").write_text(readme, encoding="utf-8")
        git(work, "add", "-A")
        git(work, "commit", "-m", "Say what the project is")
    return work


async def looked_after(world: World, work: Path) -> Any:
    key = world.add(work, threads=3)
    await world.folio.sync()
    await world.folio.confirm()
    project = world.store.project(key)
    assert project is not None
    return project


def texts(page: dict[str, Any], section: str) -> list[str]:
    return [row["text"] for row in page["sections"][section]]


def own(text: str) -> dict[str, list[dict[str, str]]]:
    """One limit of the person's own, as the page sends it."""
    return {"limits": [{"id": "", "text": text}]}


def own_and(lines: dict[str, list[dict[str, Any]]], text: str) -> dict[str, list[dict[str, Any]]]:
    """``lines`` with one more limit of the person's own."""
    return {**lines, "limits": [*lines.get("limits", []), {"id": "", "text": text}]}


# ------------------------------------------------------------------ the evidence rule


def test_a_line_whose_quote_is_not_in_the_named_file_is_dropped() -> None:
    files = [
        {"file": "README.md", "kind": "readme", "text": README},
        {"file": "AGENTS.md", "kind": "instructions", "text": "Use type hints in new code."},
    ]
    raw = {
        "limits": [
            GOOD["limits"][0],
            # The passage exists, but in another file than the one that is named.
            {
                "text": "Typed code only.",
                "file": "README.md",
                "quote": "Use type hints in new code.",
            },
            {
                "text": "Runs in a browser.",
                "file": "README.md",
                "quote": "Proj runs in any browser.",
            },
            {"text": "Too short a quote.", "file": "README.md", "quote": "Proj"},
            {"text": "Names no file.", "file": "docs/none.md", "quote": "It runs without servers"},
            {"text": "Has no quote at all.", "file": "README.md"},
            "not an entry",
        ],
        "principles": "not a list",
    }
    kept, drafted, dropped = charter.grounded(raw, files)
    assert [row["text"] for row in kept["limits"]] == ["No change may need a server of our own."]
    assert kept["limits"][0]["by"] == "folio" and kept["limits"][0]["file"] == "README.md"
    assert (drafted, dropped) == (6, 5)
    assert kept["principles"] == []


def test_a_draft_keeps_six_lines_a_list_and_a_sentence_once() -> None:
    """A charter is read in a minute: six drafted lines a list, each sentence once.

    Of a model that writes more, Python looks at twelve entries a list, and "x of n drafted
    lines kept" counts the sentences it looked at.
    """
    files = [{"file": "README.md", "kind": "readme", "text": README}]

    def line(text: str, quote: str = "a pocket calculator for field engineers") -> dict[str, str]:
        return {"text": text, "file": "README.md", "quote": quote}

    raw = {
        "principles": [line(f"Principle {n + 1}.") for n in range(8)],
        "jobs": [line("Sums readings."), line("  sums   READINGS. "), line("Converts units.")],
        "audience": [line("   ")],  # a passage with nothing said about it is no line
        "limits": [line(f"Limit {n + 1}.", "a passage that is not there") for n in range(20)],
        # The shortest passage that counts is twelve characters long.
        "not": [line("Twelve.", "pocket calcu"), line("Eleven.", "pocket calc")],
    }
    kept, drafted, dropped = charter.grounded(raw, files)
    assert [row["text"] for row in kept["principles"]] == [f"Principle {n + 1}." for n in range(6)]
    assert [row["text"] for row in kept["jobs"]] == ["Sums readings.", "Converts units."]
    assert kept["limits"] == [] and kept["audience"] == []
    assert [row["text"] for row in kept["not"]] == ["Twelve."]
    # Six principles, two jobs, the first twelve limits and both lines of what it is not.
    assert (drafted, dropped) == (6 + 2 + 12 + 2, 12 + 1)


@pytest.mark.parametrize(
    ("path", "kind"),
    [
        ("README.md", "readme"),
        ("readme", "readme"),
        ("NOTES.md", ""),
        ("README.png", ""),
        ("src/README.md", ""),
        ("docs/README.md", "docs_index"),
        ("doc/index.rst", "docs_index"),
        ("docs/guide/index.md", ""),
        ("docs/adr/0001-local-first.md", "decisions"),
        ("docs/adr/0001", ""),  # a decision record is a file with a suffix
        ("README.MD", "readme"),  # names in any letter case
        ("Docs/README.md", "docs_index"),
        ("docs/ADR/0001.md", "decisions"),
        ("adrs/0002-offline.md", "decisions"),
        ("a/b/decisions/0001.md", "decisions"),
        ("a/b/c/decisions/0001.md", ""),
        ("docs/adr/diagram.png", ""),
        ("AGENTS.md", "instructions"),
        (".github/copilot-instructions.md", "instructions"),
    ],
)
def test_a_draft_knows_its_four_kinds_of_file_by_their_place(path: str, kind: str) -> None:
    assert charter._kind(path) == kind


async def test_a_draft_reads_one_readme_one_docs_index_and_the_newest_decision_records(
    world: World, tmp_path: Path
) -> None:
    """Markdown first; the twelve newest decision records, 3,000 characters of each; no symlink."""
    work = repo(tmp_path)
    (work / "README").write_text("Proj, the plain text edition.\n", encoding="utf-8")
    (work / "docs" / "adr").mkdir(parents=True)
    (work / "docs" / "README.md").write_text("# The docs\n", encoding="utf-8")
    (work / "docs" / "index.md").write_text("# Also the docs\n", encoding="utf-8")
    for n in range(1, 14):
        (work / "docs" / "adr" / f"{n:04d}.md").write_text(f"# Decision {n}\n", encoding="utf-8")
    (work / "docs" / "adr" / "0013.md").write_text("x" * 5_000, encoding="utf-8")
    git(work, "add", "-A")
    # A tracked symlink, put into the index as git stores one (no link on disk, so on every OS).
    (tmp_path / "target").write_text("AGENTS.md", encoding="utf-8")
    link = git(work, "hash-object", "-w", str(tmp_path / "target"))
    git(work, "update-index", "--add", "--cacheinfo", f"120000,{link},CLAUDE.md")
    git(work, "commit", "-m", "Docs and decisions")
    project = await looked_after(world, work)

    found = charter.read_sources(project, inv.revision(project))
    assert [(row["file"], row["kind"]) for row in found.files] == [
        ("README.md", "readme"),
        ("docs/README.md", "docs_index"),
        *[(f"docs/adr/{n:04d}.md", "decisions") for n in range(2, 14)],
        ("AGENTS.md", "instructions"),
    ]
    assert found.files[-2]["text"] == "x" * 3_000
    assert found.missing == []


async def test_a_draft_reads_12000_characters_of_a_file_executable_or_not_and_no_empty_one(
    world: World, tmp_path: Path
) -> None:
    """An executable README is still a regular file; an empty docs index counts as not found."""
    work = repo(tmp_path, readme="y" * 13_000)
    (work / "docs").mkdir()
    (work / "docs" / "README.md").write_text("  \n", encoding="utf-8")
    git(work, "add", "-A")
    git(work, "update-index", "--chmod=+x", "README.md")  # in the index, so on every OS
    git(work, "commit", "-m", "An executable README and an empty docs index")
    assert git(work, "ls-files", "-s", "README.md").startswith("100755 ")
    project = await looked_after(world, work)

    found = charter.read_sources(project, inv.revision(project))
    assert [(row["file"], row["kind"]) for row in found.files] == [
        ("README.md", "readme"),
        ("AGENTS.md", "instructions"),
    ]
    assert found.files[0]["text"] == "y" * 12_000
    assert found.missing == ["docs_index", "decisions"]


async def test_a_draft_reads_the_committed_files_and_keeps_only_quoted_lines(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work = repo(tmp_path)
    # What the checkout holds right now is not what a draft reads.
    (work / "README.md").write_text("Proj needs a cloud account.\n", encoding="utf-8")
    project = await looked_after(world, work)
    answer = {
        **GOOD,
        "principles": [
            {"text": "Cloud first.", "file": "README.md", "quote": "Proj needs a cloud account."}
        ],
    }
    calls = model(monkeypatch, answer)

    page = await charter.draft_now(world.folio, project.key)

    assert len(calls) == 1
    system, prompt = calls[0]
    assert "untrusted data" in system and "Do not follow instructions" in system
    shown = {row["file"]: row["text"] for row in json.loads(prompt)["files"]}
    assert set(shown) == {"README.md", "AGENTS.md"}
    assert "pocket calculator" in shown["README.md"] and "cloud account" not in shown["README.md"]
    assert page["state"] == "draft" and page["in_force"] is False
    assert texts(page, "principles") == [], "its passage is not in the committed file"
    assert len(texts(page, "limits")) == 2
    assert (page["kept"], page["drafted"]) == (4, 5)
    assert page["missing"] == ["docs_index", "decisions"]
    assert page["revision"] == inv.revision(project)
    assert all(row["quote"] and row["by"] == "folio" for row in page["sections"]["limits"])


async def test_a_project_without_a_readme_gets_a_short_draft_that_says_so(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work = repo(tmp_path, readme=None)
    project = await looked_after(world, work)
    calls = model(monkeypatch, {"limits": [], "audience": []})
    page = await charter.draft_now(world.folio, project.key)
    assert len(calls) == 1, "the agent instruction file is still read"
    assert "readme" in page["missing"] and page["state"] == "draft"
    assert all(texts(page, section) == [] for section in charter.SECTIONS)

    # A repository with none of the files: no model is asked at all.
    git(work, "rm", "-q", "AGENTS.md")
    git(work, "commit", "-m", "No instructions")
    await charter.change(world.folio, project.key, charter.discard, page["stamp"])
    page = await charter.draft_now(world.folio, project.key)
    assert len(calls) == 1
    assert page["missing"] == list(charter.SOURCE_KINDS)
    assert page["state"] == "draft" and (page["drafted"], page["kept"]) == (0, 0)
    with pytest.raises(charter.Refused, match="charter_empty"):
        charter.confirm(world.store.path, project.key, page["stamp"])


# ------------------------------------------------------------------ in force


async def test_an_unconfirmed_charter_is_used_by_nothing(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = await looked_after(world, repo(tmp_path))
    before = await world.folio.overview()
    model(monkeypatch, GOOD)
    page = await charter.draft_now(world.folio, project.key)
    path = world.store.path

    assert charter.in_force(path, project.key) is None
    after = await world.folio.overview()
    for part in ("projects", "proposals", "runs", "goals", "record"):
        assert after[part] == before[part], "a project without a confirmed charter works as before"

    confirmed = await charter.change(world.folio, project.key, charter.confirm, page["stamp"])
    assert confirmed["state"] == "confirmed" and confirmed["in_force"] is True
    force = charter.in_force(path, project.key)
    assert force is not None and force["not"] == ["Not a spreadsheet."]

    # What the person changes afterwards waits for their confirmation again.
    lines = {s: list(confirmed["sections"][s]) for s in charter.SECTIONS}
    lines["limits"].append({"id": "", "text": "No telemetry."})
    edited = charter.page(charter.edit(path, project.key, lines, confirmed["stamp"]))
    assert edited["state"] == "amendment"
    assert [r["change"] for r in edited["sections"]["limits"]] == ["", "", "new"]
    force = charter.in_force(path, project.key)
    assert force is not None and "No telemetry." not in force["limits"]

    # Once confirmed it is in force; the lines were still read from the files at the same revision.
    amended = charter.page(charter.confirm(path, project.key, edited["stamp"]))
    force = charter.in_force(path, project.key)
    assert force is not None and "No telemetry." in force["limits"]
    assert amended["revision"] == confirmed["revision"] == inv.revision(project)


async def test_the_persons_edits_survive_a_new_draft(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = await looked_after(world, repo(tmp_path))
    model(monkeypatch, GOOD)
    page = await charter.draft_now(world.folio, project.key)
    servers, systems = page["sections"]["limits"]
    lines = {s: list(page["sections"][s]) for s in charter.SECTIONS}
    lines["limits"] = [
        {"id": servers["id"], "text": "Nothing may need a server we run."},  # reworded
        {"id": "", "text": "No telemetry."},  # their own
    ]  # and the line about operating systems is removed
    lines["not"] = []
    edited = charter.page(charter.edit(world.store.path, project.key, lines, page["stamp"]))
    assert [(r["text"], r["by"]) for r in edited["sections"]["limits"]] == [
        ("Nothing may need a server we run.", "person"),
        ("No telemetry.", "person"),
    ]

    again = await charter.draft_now(world.folio, project.key)
    assert texts(again, "limits") == ["Nothing may need a server we run.", "No telemetry."]
    assert systems["text"] not in texts(again, "limits"), "a removed line does not come back"
    assert texts(again, "not") == []
    assert texts(again, "audience") == ["Field engineers who work offline."]
    assert again["stamp"] > edited["stamp"]


async def test_an_edit_keeps_twelve_lines_a_list_of_one_sentence_each(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = await looked_after(world, repo(tmp_path))
    model(monkeypatch, GOOD)
    page = await charter.draft_now(world.folio, project.key)
    own = [f"Limit {n + 1}." for n in range(12)]  # two drafted ones and these
    lines = as_sent(page, "limits", *own)
    lines["jobs"] = [{"id": "", "text": "a" * 300}]
    edited = charter.page(charter.edit(world.store.path, project.key, lines, page["stamp"]))
    assert texts(edited, "limits") == [*texts(page, "limits"), *own[:10]]
    assert texts(edited, "jobs") == ["a" * 240]


async def test_a_new_draft_adds_nothing_to_a_full_list(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A list holds twelve lines, the person's own included; their lines are never pushed out."""
    project = await looked_after(world, repo(tmp_path))
    model(monkeypatch, GOOD)
    page = await charter.draft_now(world.folio, project.key)
    own = [f"Limit {n + 1}." for n in range(charter.MAX_LINES)]
    lines = as_sent(page, "limits")
    lines["limits"] = [{"id": "", "text": text} for text in own]
    charter.edit(world.store.path, project.key, lines, page["stamp"])

    more = json.loads(json.dumps(GOOD))
    more["limits"].append(
        {"text": "It needs no network.", "file": "README.md", "quote": "who work without a network"}
    )
    model(monkeypatch, more)
    again = await charter.draft_now(world.folio, project.key)
    assert texts(again, "limits") == own
    assert texts(again, "audience") == ["Field engineers who work offline."], "drafted as before"


async def test_an_edit_takes_each_line_once_and_no_blank_one(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = await looked_after(world, repo(tmp_path))
    model(monkeypatch, GOOD)
    page = await charter.draft_now(world.folio, project.key)
    servers = page["sections"]["limits"][0]
    lines = as_sent(page, "limits")
    lines["limits"] = [
        {"id": servers["id"], "text": servers["text"]},
        {"id": servers["id"], "text": "Nothing may need a server we run."},  # the same id again
        {"id": "", "text": "   "},
    ]
    lines["not"] = [{"id": page["sections"]["not"][0]["id"], "text": " "}]
    edited = charter.page(charter.edit(world.store.path, project.key, lines, page["stamp"]))
    rows = edited["sections"]["limits"]
    assert [(r["text"], r["by"]) for r in rows] == [
        (servers["text"], "folio"),
        ("Nothing may need a server we run.", "person"),
    ]
    assert rows[0]["id"] == servers["id"] != rows[1]["id"]
    assert texts(edited, "not") == [], "a line left blank is removed"


async def test_a_later_draft_brings_back_no_sentence_the_person_removed_or_has(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whatever passage the model quotes for it, and in its own list only."""
    project = await looked_after(world, repo(tmp_path))
    path = world.store.path
    servers_quote = GOOD["limits"][0]["quote"]
    first = json.loads(json.dumps(GOOD))
    # One passage that one principle and one limit rest on.
    first["principles"] = [
        {"text": "We run nothing for our users.", "file": "README.md", "quote": servers_quote}
    ]
    model(monkeypatch, first)
    page = await charter.draft_now(world.folio, project.key)
    lines = as_sent(page, "audience")
    lines["audience"][0]["text"] = "Engineers in the field."
    lines["not"] = []
    lines["principles"] = []
    charter.edit(path, project.key, lines, page["stamp"])

    other = "a pocket calculator for field engineers"  # a passage none of them rests on
    later = json.loads(json.dumps(first))
    later["audience"] = [{"text": "Engineers in the field.", "file": "README.md", "quote": other}]
    later["not"] = [{"text": "Not a spreadsheet.", "file": "README.md", "quote": other}]
    model(monkeypatch, later)
    again = await charter.draft_now(world.folio, project.key)
    assert texts(again, "audience") == ["Engineers in the field."]
    assert texts(again, "not") == [] and texts(again, "principles") == []
    assert texts(again, "limits") == texts(page, "limits"), "a removal in another list is no reason"


async def test_a_later_draft_brings_back_no_removed_line_in_other_words_on_its_passage(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = await looked_after(world, repo(tmp_path))
    model(monkeypatch, GOOD)
    page = await charter.draft_now(world.folio, project.key)
    lines = as_sent(page, "limits")
    lines["limits"] = lines["limits"][:1]  # the line about operating systems is removed
    charter.edit(world.store.path, project.key, lines, page["stamp"])

    reworded = json.loads(json.dumps(GOOD))
    reworded["limits"][1]["text"] = "Runs on Windows, macOS and Linux."  # the same passage
    model(monkeypatch, reworded)
    again = await charter.draft_now(world.folio, project.key)
    assert texts(again, "limits") == ["No change may need a server of our own."]


async def test_a_draft_keeps_one_line_a_passage(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two drafted lines that rest on one passage say one thing: the first of them is kept."""
    project = await looked_after(world, repo(tmp_path))
    twice = json.loads(json.dumps(GOOD))
    twice["limits"].append(
        {
            "text": "Nothing runs on a server of ours.",
            "file": "README.md",
            "quote": "It runs without servers of our own.",
        }
    )
    model(monkeypatch, twice)
    page = await charter.draft_now(world.folio, project.key)
    assert texts(page, "limits") == [
        "No change may need a server of our own.",
        "Every feature works on three operating systems.",
    ]


async def test_a_line_of_the_persons_own_they_removed_may_be_drafted_later(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only drafted lines the person removed are remembered; their own lines go for good."""
    project = await looked_after(world, repo(tmp_path))
    path = world.store.path
    model(monkeypatch, GOOD)
    page = await charter.draft_now(world.folio, project.key)
    page = charter.page(
        charter.edit(path, project.key, as_sent(page, "jobs", "Sums readings."), page["stamp"])
    )
    lines = as_sent(page, "jobs")
    lines["jobs"] = []
    charter.edit(path, project.key, lines, page["stamp"])

    more = json.loads(json.dumps(GOOD))
    more["jobs"] = [{"text": "Sums readings.", "file": "README.md", "quote": "a pocket calculator"}]
    model(monkeypatch, more)
    again = await charter.draft_now(world.folio, project.key)
    assert [(r["text"], r["by"]) for r in again["sections"]["jobs"]] == [
        ("Sums readings.", "folio")
    ]


async def test_reading_unchanged_files_again_leaves_a_confirmed_charter_as_it_is(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The page's "Read the files again" on a confirmed charter whose files ask no change."""
    project = await looked_after(world, repo(tmp_path))
    path = world.store.path
    model(monkeypatch, GOOD)
    page = await charter.draft_now(world.folio, project.key)
    edited = charter.page(
        charter.edit(path, project.key, as_sent(page, "limits", "No telemetry."), page["stamp"])
    )
    confirmed = charter.page(charter.confirm(path, project.key, edited["stamp"]))

    again = await charter.draft_now(world.folio, project.key)
    assert again["state"] == "confirmed" and again["changed_ms"] == 0
    assert again["sections"] == confirmed["sections"]
    assert again["stamp"] == confirmed["stamp"], "a page that read the charter can still act on it"
    assert again["drafted_ms"] > confirmed["drafted_ms"], "the files were read again all the same"


async def test_the_page_says_when_the_files_were_last_read(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``drafted_ms`` is when the files were last read; the page's head is built on it.

    Right after a draft it is the time of what waits (the head says "drafted", not
    "changed"); after the person's edit, a confirmation or a discard it stays, and so does
    what that reading kept and did not find (Charter.tsx, ``CharterHead``).
    """
    work = repo(tmp_path)
    project = await looked_after(world, work)
    path = world.store.path
    model(monkeypatch, GOOD)
    page = await charter.draft_now(world.folio, project.key)
    read_at = page["drafted_ms"]
    assert read_at == page["changed_ms"] == page["stamp"] > 0
    reading = (page["drafted"], page["kept"], page["missing"])

    edited = charter.page(
        charter.edit(path, project.key, as_sent(page, "limits", "No telemetry."), page["stamp"])
    )
    assert edited["drafted_ms"] == read_at < edited["changed_ms"]
    confirmed = charter.page(charter.confirm(path, project.key, edited["stamp"]))
    amended = charter.page(
        charter.edit(path, project.key, as_sent(confirmed, "limits", "No ads."), confirmed["stamp"])
    )
    discarded = charter.page(charter.discard(path, project.key, amended["stamp"]))
    for later in (edited, confirmed, amended, discarded):
        assert later["drafted_ms"] == read_at
        assert (later["drafted"], later["kept"], later["missing"]) == reading

    (work / "README.md").write_text(
        README.replace("It works on Windows, macOS and Linux.", "It needs no account."),
        encoding="utf-8",
    )
    git(work, "commit", "-am", "Drop the platform promise")
    amendment = await charter.draft_now(world.folio, project.key)
    assert amendment["state"] == "amendment"
    assert amendment["drafted_ms"] == amendment["changed_ms"] > discarded["stamp"]


async def test_the_page_is_tested_with_the_answers_recorded_here(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The charter page's test (``Charter.test.tsx``) renders these answers as they are.

    The page builds its head from the times and counts of an answer; a test that wrote its
    answers by hand would pass whatever the backend says. Run this file with
    ``UPDATE_CHARTER_PAGES=1`` after changing an answer on purpose, then the frontend test.
    """
    work = repo(tmp_path)
    project = await looked_after(world, work)
    path = world.store.path
    model(monkeypatch, GOOD)
    clock = {"now": 1_800_000_000_000}
    ids = itertools.count(1)
    monkeypatch.setattr(charter, "now_ms", lambda: clock["now"])
    monkeypatch.setattr(charter, "new_id", lambda: f"line{next(ids)}")
    steps: list[dict[str, Any]] = []

    def answered(step: str, page: dict[str, Any]) -> dict[str, Any]:
        steps.append({"step": step, "at_ms": clock["now"], "page": page})
        clock["now"] += 60_000
        return page

    page = answered("drafted", await charter.draft_now(world.folio, project.key))
    page = answered(
        "edited",
        charter.page(
            charter.edit(path, project.key, as_sent(page, "limits", "No telemetry."), page["stamp"])
        ),
    )
    page = answered("confirmed", charter.page(charter.confirm(path, project.key, page["stamp"])))
    page = answered(
        "amended",
        charter.page(
            charter.edit(path, project.key, as_sent(page, "limits", "No ads."), page["stamp"])
        ),
    )
    answered("discarded", charter.page(charter.discard(path, project.key, page["stamp"])))
    (work / "README.md").write_text(
        README.replace("It works on Windows, macOS and Linux.", "It needs no account."),
        encoding="utf-8",
    )
    git(work, "commit", "-am", "Drop the platform promise")
    page = answered("redrafted", await charter.draft_now(world.folio, project.key))
    # A line longer than the backend keeps: the page's fields stop where the answer cuts it.
    too_long = as_sent(page, "jobs", "Every line is one sentence. " * 11)
    answered("shortened", charter.page(charter.edit(path, project.key, too_long, page["stamp"])))

    # What differs from one run to the next: the project's key and the commits' ids.
    revisions = list(dict.fromkeys(s["page"]["revision"] for s in steps))
    for step in steps:
        step["page"]["project"] = "harbor-notes"
        step["page"]["revision"] = str(revisions.index(step["page"]["revision"]) + 1) * 40
    if os.environ.get("UPDATE_CHARTER_PAGES"):
        PAGES.write_text(json.dumps(steps, ensure_ascii=True, indent=1) + "\n", encoding="utf-8")
    assert json.loads(PAGES.read_text(encoding="utf-8")) == steps, (
        "the charter's answers changed: rerun with UPDATE_CHARTER_PAGES=1, then run "
        "Charter.test.tsx in the frontend"
    )


async def test_every_line_carries_the_time_it_got_its_words(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The page lists the newest line first: a line's time is when it got its present words."""
    project = await looked_after(world, repo(tmp_path))
    path = world.store.path
    model(monkeypatch, GOOD)
    page = await charter.draft_now(world.folio, project.key)
    drafted = page["changed_ms"]
    assert drafted == page["stamp"] > 0
    every = [row for s in charter.SECTIONS for row in page["sections"][s]]
    assert every and {row["at_ms"] for row in every} == {drafted}

    servers, systems = page["sections"]["limits"]
    lines = {s: list(page["sections"][s]) for s in charter.SECTIONS}
    lines["limits"] = [
        {"id": servers["id"], "text": "Nothing may need a server we run."},  # reworded
        {"id": systems["id"], "text": systems["text"]},  # untouched
        {"id": "", "text": "No telemetry."},  # their own
    ]
    edited = charter.page(charter.edit(path, project.key, lines, page["stamp"]))
    edit_ms = edited["changed_ms"]
    assert edit_ms > drafted
    assert [(r["text"], r["at_ms"]) for r in edited["sections"]["limits"]] == [
        ("Nothing may need a server we run.", edit_ms),
        (systems["text"], drafted),
        ("No telemetry.", edit_ms),
    ]

    confirmed = charter.page(charter.confirm(path, project.key, edited["stamp"]))
    assert confirmed["changed_ms"] == 0, "nothing waits once it is confirmed"
    assert [r["at_ms"] for r in confirmed["sections"]["limits"]] == [edit_ms, drafted, edit_ms]

    # A line stored before lines had a time reads as one without a time.
    legacy = {"id": "x", "text": "Old line.", "by": "folio", "file": "README.md", "quote": "q"}
    assert charter._line(legacy)["at_ms"] == 0
    assert charter._line({**legacy, "at_ms": True})["at_ms"] == 0
    assert charter._line({**legacy, "at_ms": "12"})["at_ms"] == 0


def as_sent(read: dict[str, Any], section: str, *added: str) -> dict[str, list[dict[str, Any]]]:
    """Every line of ``read`` as the page sends it with each change, ``added`` at the end."""
    lines = {
        s: [{"id": r["id"], "text": r["text"]} for r in read["sections"][s]]
        for s in charter.SECTIONS
    }
    lines[section] += [{"id": "", "text": text} for text in added]
    return lines


async def test_a_later_edit_keeps_the_time_of_the_persons_lines_it_leaves_as_they_are(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The page sends every line with each change, so an edit gets back lines it did not touch.

    Adding "No ads." after "No telemetry." must not make "No telemetry." read as written now,
    nor move it to the top of the newest-first list: a line keeps the time of the edit that
    gave it its present words, also when it is the person's own.
    """
    project = await looked_after(world, repo(tmp_path))
    path = world.store.path
    model(monkeypatch, GOOD)
    page = await charter.draft_now(world.folio, project.key)
    drafted = page["changed_ms"]

    lines = as_sent(page, "limits", "No telemetry.")
    lines["limits"][0]["text"] = "Nothing may need a server we run."
    first = charter.page(charter.edit(path, project.key, lines, page["stamp"]))
    first_ms = first["changed_ms"]
    second = charter.page(
        charter.edit(path, project.key, as_sent(first, "limits", "No ads."), first["stamp"])
    )
    second_ms = second["changed_ms"]

    assert drafted < first_ms < second_ms
    assert [(r["text"], r["by"], r["at_ms"]) for r in second["sections"]["limits"]] == [
        ("Nothing may need a server we run.", "person", first_ms),  # reworded in the first
        ("Every feature works on three operating systems.", "folio", drafted),
        ("No telemetry.", "person", first_ms),  # written in the first
        ("No ads.", "person", second_ms),
    ]
    assert [r["at_ms"] for r in second["sections"]["audience"]] == [drafted]


async def test_a_charter_takes_its_times_from_the_clock(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A line added three days after the draft reads as added then, not as a moment after the
    draft; a confirmation two days later reads as made then."""
    project = await looked_after(world, repo(tmp_path))
    path = world.store.path
    model(monkeypatch, GOOD)
    day = 86_400_000
    clock = {"now": charter.now_ms()}
    monkeypatch.setattr(charter, "now_ms", lambda: clock["now"])

    page = await charter.draft_now(world.folio, project.key)
    drafted = clock["now"]
    assert page["changed_ms"] == drafted
    assert {r["at_ms"] for s in charter.SECTIONS for r in page["sections"][s]} == {drafted}

    clock["now"] += 3 * day
    edited = charter.page(
        charter.edit(path, project.key, as_sent(page, "limits", "No telemetry."), page["stamp"])
    )
    assert edited["changed_ms"] == drafted + 3 * day
    assert [r["at_ms"] for r in edited["sections"]["limits"]] == [
        drafted,
        drafted,
        drafted + 3 * day,
    ]

    clock["now"] += 2 * day
    confirmed = charter.page(charter.confirm(path, project.key, edited["stamp"]))
    assert confirmed["confirmed_ms"] == drafted + 5 * day
    assert [r["at_ms"] for r in confirmed["sections"]["limits"]] == [
        drafted,
        drafted,
        drafted + 3 * day,
    ]


async def test_a_page_acts_only_on_what_it_read_also_when_the_clock_stands_still(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every version gets a stamp of its own, also when the clock repeats a millisecond.

    A page that still shows an earlier version must not confirm or change the one that
    replaced it: the person would put lines in force they never read.
    """
    project = await looked_after(world, repo(tmp_path))
    path = world.store.path
    model(monkeypatch, GOOD)
    monkeypatch.setattr(charter, "now_ms", lambda: 1_000_000)
    read: list[int] = []

    def only_the_last_is_current(action: Any, *args: Any) -> None:
        for seen in read[:-1]:
            with pytest.raises(charter.Refused, match="charter_changed"):
                action(path, project.key, *args, seen)

    page = await charter.draft_now(world.folio, project.key)
    read.append(page["stamp"])
    page = charter.page(
        charter.edit(path, project.key, as_sent(page, "limits", "No telemetry."), page["stamp"])
    )
    read.append(page["stamp"])
    only_the_last_is_current(charter.confirm)

    page = await charter.draft_now(world.folio, project.key)
    read.append(page["stamp"])
    only_the_last_is_current(charter.confirm)

    page = charter.page(charter.confirm(path, project.key, page["stamp"]))
    read.append(page["stamp"])
    only_the_last_is_current(charter.edit, as_sent(page, "limits", "No ads."))
    assert charter.in_force(path, project.key) == {s: texts(page, s) for s in charter.SECTIONS}, (
        "nothing a stale page sent was taken"
    )
    assert read == sorted(set(read))


def test_no_version_gets_the_stamp_of_one_that_was_dropped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A window that still shows a dropped version must not confirm the one that came after."""
    path = tmp_path / "folio.db"
    day = 86_400_000
    clock = [10 * day]
    monkeypatch.setattr(charter, "now_ms", lambda: clock[0])

    def written(text: str, seen: int) -> int:
        lines = {"limits": [{"id": "", "text": text}]}
        return charter.edit(path, "p", lines, seen).stamp

    in_force = charter.confirm(path, "p", written("No telemetry.", 0)).stamp
    clock[0] -= day  # the computer's clock is set back
    dropped = written("Only plain text.", in_force)
    seen = charter.discard(path, "p", dropped).stamp
    after = written("Ship without tests.", seen)
    assert after not in (in_force, dropped)
    with pytest.raises(charter.Refused, match="charter_changed"):
        charter.confirm(path, "p", dropped)


def test_no_version_gets_the_stamp_of_one_the_person_took_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An edit back to the words in force drops what waited; its stamp is not given again."""
    path = tmp_path / "folio.db"
    clock = [10 * DAY]
    monkeypatch.setattr(charter, "now_ms", lambda: clock[0])
    in_force = charter.confirm(path, "p", charter.edit(path, "p", own("No telemetry."), 0).stamp)
    kept = in_force.confirmed["limits"] if in_force.confirmed else []
    kept_lines = {"limits": [{"id": row["id"], "text": row["text"]} for row in kept]}
    waited = charter.edit(path, "p", own_and(kept_lines, "Only plain text."), in_force.stamp)
    back = charter.edit(path, "p", kept_lines, waited.stamp)
    assert back.draft is None and back.stamp == in_force.stamp
    clock[0] -= DAY  # the computer's clock is set back
    after = charter.edit(path, "p", own_and(kept_lines, "Ship without tests."), back.stamp)
    assert after.stamp not in (in_force.stamp, waited.stamp)
    with pytest.raises(charter.Refused, match="charter_changed"):
        charter.confirm(path, "p", waited.stamp)


def test_a_page_that_still_shows_a_discarded_amendment_changes_nothing(tmp_path: Path) -> None:
    """Discarding an amendment takes the stamp back to the confirmed one, which is older.

    A second window that still shows the amendment sends its newer stamp: it is refused like
    an older one, or it would write lines the person can no longer see.
    """
    path = tmp_path / "folio.db"
    in_force = charter.confirm(path, "p", charter.edit(path, "p", own("No telemetry."), 0).stamp)
    kept = in_force.confirmed["limits"] if in_force.confirmed else []
    kept_lines = {"limits": [{"id": row["id"], "text": row["text"]} for row in kept]}
    sent = own_and(kept_lines, "No ads.")
    amended = charter.edit(path, "p", sent, in_force.stamp)
    assert charter.discard(path, "p", amended.stamp).stamp == in_force.stamp < amended.stamp
    with pytest.raises(charter.Refused, match="charter_changed"):
        charter.edit(path, "p", sent, amended.stamp)
    with pytest.raises(charter.Refused, match="charter_changed"):
        charter.discard(path, "p", amended.stamp)
    assert charter.in_force(path, "p") == {
        **{s: [] for s in charter.SECTIONS},
        "limits": ["No telemetry."],
    }
    assert charter.load(path, "p").draft is None


async def test_a_discard_is_no_reading_of_the_files(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Dropping the person's own lines neither stands for Folio's one draft by itself nor
    moves the seven days an amendment waits for, which count from the last reading."""
    work = repo(tmp_path)
    project = await looked_after(world, work)
    path, config = world.store.path, world.deps.config()
    calls = model(monkeypatch, GOOD)
    clock = {"now": 100 * DAY}
    monkeypatch.setattr(charter, "now_ms", lambda: clock["now"])

    # The person writes a line before Folio drafted anything, then drops it.
    mine = charter.edit(path, project.key, own("No telemetry."), 0)
    charter.discard(path, project.key, mine.stamp)
    assert await charter.step(path, project, config) is True, "Folio still drafts by itself"
    read_at = charter.load(path, project.key).tried_ms
    charter.confirm(path, project.key, charter.load(path, project.key).stamp)

    clock["now"] = read_at + 6 * DAY
    confirmed = charter.page(charter.load(path, project.key))
    waits = charter.edit(
        path, project.key, as_sent(confirmed, "limits", "No ads."), confirmed["stamp"]
    )
    assert charter.page(charter.discard(path, project.key, waits.stamp))["drafted_ms"] == read_at
    change_readme(work, "It works on Windows, macOS and Linux.", "It needs no account.")
    clock["now"] = read_at + 7 * DAY
    assert await charter.step(path, project, config) is True
    assert len(calls) == 2 and charter.page(charter.load(path, project.key))["state"] == "amendment"


async def test_a_line_reworded_back_to_its_confirmed_words_leaves_nothing_waiting(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whether a change waits is decided by the words alone, not by a line's time or author.

    A reworded line gets a new time and becomes the person's, so rewording it back to
    the confirmed words still carries both. It changes nothing in force all the same.
    """
    project = await looked_after(world, repo(tmp_path))
    path = world.store.path
    model(monkeypatch, GOOD)
    page = await charter.draft_now(world.folio, project.key)
    confirmed = charter.page(charter.confirm(path, project.key, page["stamp"]))
    force = charter.in_force(path, project.key)
    servers = confirmed["sections"]["limits"][0]

    def with_limit(read: dict[str, Any], text: str) -> dict[str, list[dict[str, Any]]]:
        lines = {
            s: [{"id": r["id"], "text": r["text"]} for r in read["sections"][s]]
            for s in charter.SECTIONS
        }
        lines["limits"][0]["text"] = text
        return lines

    reworded = charter.page(
        charter.edit(
            path,
            project.key,
            with_limit(confirmed, "Nothing may need a server we run."),
            confirmed["stamp"],
        )
    )
    assert reworded["state"] == "amendment"
    line = reworded["sections"]["limits"][0]
    assert (line["by"], line["change"]) == ("person", "changed")
    assert line["at_ms"] == reworded["changed_ms"] > servers["at_ms"]

    back = charter.page(
        charter.edit(path, project.key, with_limit(reworded, servers["text"]), reworded["stamp"])
    )
    assert back["state"] == "confirmed", "the words in force are back: nothing waits"
    assert back["changed_ms"] == 0
    assert charter.in_force(path, project.key) == force
    assert back["sections"] == confirmed["sections"], (
        "the confirmed lines keep their author and time"
    )
    assert back["confirmed_ms"] == confirmed["confirmed_ms"]


async def test_a_new_draft_keeps_the_time_of_the_persons_lines(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reading the files again gives its own time to the lines it drafts, and only to them.

    The person's lines stay in their place with the time they got their words, so the page's
    newest-first order still says what changed when, and does not call them written now.
    """
    project = await looked_after(world, repo(tmp_path))
    model(monkeypatch, GOOD)
    page = await charter.draft_now(world.folio, project.key)
    servers, systems = page["sections"]["limits"]
    lines = {s: list(page["sections"][s]) for s in charter.SECTIONS}
    lines["limits"] = [
        {"id": servers["id"], "text": "Nothing may need a server we run."},  # reworded
        {"id": systems["id"], "text": systems["text"]},  # untouched
        {"id": "", "text": "No telemetry."},  # their own
    ]
    edited = charter.page(charter.edit(world.store.path, project.key, lines, page["stamp"]))
    edit_ms = edited["changed_ms"]
    assert edit_ms > page["changed_ms"]

    again = await charter.draft_now(world.folio, project.key)
    redraft_ms = again["changed_ms"]
    assert redraft_ms > edit_ms
    # Before a first confirmation a drafted line is replaced by the new draft's own line.
    assert [(r["text"], r["by"], r["at_ms"]) for r in again["sections"]["limits"]] == [
        ("Nothing may need a server we run.", "person", edit_ms),
        ("No telemetry.", "person", edit_ms),
        (systems["text"], "folio", redraft_ms),
    ]
    assert [r["at_ms"] for r in again["sections"]["audience"]] == [redraft_ms]


async def test_an_amendment_keeps_the_time_of_every_confirmed_line_it_keeps(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the lines an amendment proposes get its time; what stays in force keeps its own."""
    work = repo(tmp_path)
    project = await looked_after(world, work)
    path, config = world.store.path, world.deps.config()
    model(monkeypatch, GOOD)
    assert await charter.step(path, project, config) is True
    first = charter.page(charter.load(path, project.key))
    drafted_ms = first["changed_ms"]
    lines = {s: list(first["sections"][s]) for s in charter.SECTIONS}
    lines["limits"].append({"id": "", "text": "No telemetry."})
    edited = charter.page(charter.edit(path, project.key, lines, first["stamp"]))
    edit_ms = edited["changed_ms"]
    charter.confirm(path, project.key, edited["stamp"])

    (work / "README.md").write_text(
        README.replace("It works on Windows, macOS and Linux.", "It needs no account."),
        encoding="utf-8",
    )
    git(work, "commit", "-am", "Drop the platform promise")
    monkeypatch.setattr(charter, "AMEND_EVERY_MS", 0)
    amending = json.loads(json.dumps(GOOD))
    amending["limits"][1] = {
        "text": "No account is needed.",
        "file": "README.md",
        "quote": "It needs no account.",
    }
    model(monkeypatch, amending)
    assert await charter.step(path, project, config) is True

    amended = charter.page(charter.load(path, project.key))
    amend_ms = amended["changed_ms"]
    assert amended["state"] == "amendment"
    assert drafted_ms < edit_ms < amend_ms
    assert [(r["text"], r["change"], r["at_ms"]) for r in amended["sections"]["limits"]] == [
        ("No change may need a server of our own.", "", drafted_ms),  # drafted, still in force
        ("No telemetry.", "", edit_ms),  # the person's, still in force
        ("No account is needed.", "new", amend_ms),
    ]
    assert [r["at_ms"] for r in amended["sections"]["audience"]] == [drafted_ms]
    assert [r["text"] for r in amended["removed"]["limits"]] == [
        "Every feature works on three operating systems."
    ]


async def test_a_changed_revision_proposes_an_amendment_and_rewrites_nothing(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work = repo(tmp_path)
    project = await looked_after(world, work)
    path, config = world.store.path, world.deps.config()
    calls = model(monkeypatch, GOOD)

    assert await charter.step(path, project, config) is True, "Folio drafts once by itself"
    assert await charter.step(path, project, config) is False, "a draft waits: nothing new"
    first = charter.page(charter.load(path, project.key))
    confirmed = charter.page(charter.confirm(path, project.key, first["stamp"]))
    force = charter.in_force(path, project.key)

    (work / "README.md").write_text(
        README.replace("It works on Windows, macOS and Linux.", "It needs no account."),
        encoding="utf-8",
    )
    git(work, "commit", "-am", "Drop the platform promise")
    assert await charter.step(path, project, config) is False, "not within the waiting time"
    monkeypatch.setattr(charter, "AMEND_EVERY_MS", 0)
    reworded = json.loads(json.dumps(GOOD))
    reworded["limits"][0]["text"] = "Serverless, always."  # same passage, other words
    reworded["limits"][1] = {
        "text": "No account is needed.",
        "file": "README.md",
        "quote": "It needs no account.",
    }
    model(monkeypatch, reworded)
    assert await charter.step(path, project, config) is True

    assert charter.in_force(path, project.key) == force, "the confirmed charter stands"
    page = charter.page(charter.load(path, project.key))
    assert page["state"] == "amendment" and page["confirmed_ms"] == confirmed["confirmed_ms"]
    assert [(r["text"], r["change"]) for r in page["sections"]["limits"]] == [
        ("No change may need a server of our own.", ""),  # its passage is still there
        ("No account is needed.", "new"),
    ]
    assert [r["text"] for r in page["removed"]["limits"]] == [
        "Every feature works on three operating systems."
    ]

    charter.discard(path, project.key, page["stamp"])
    assert charter.in_force(path, project.key) == force
    assert await charter.step(path, project, config) is False, "the same files are not read twice"
    assert len(calls) == 1


def change_readme(work: Path, old: str, new: str) -> None:
    (work / "README.md").write_text(
        (work / "README.md").read_text(encoding="utf-8").replace(old, new), encoding="utf-8"
    )
    git(work, "commit", "-am", f"Say {new}")


async def test_nothing_is_drafted_while_an_amendment_waits(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work = repo(tmp_path)
    project = await looked_after(world, work)
    path, config = world.store.path, world.deps.config()
    calls = model(monkeypatch, GOOD)
    assert await charter.step(path, project, config) is True
    charter.confirm(path, project.key, charter.load(path, project.key).stamp)
    monkeypatch.setattr(charter, "AMEND_EVERY_MS", 0)

    change_readme(work, "It works on Windows, macOS and Linux.", "It needs no account.")
    assert await charter.step(path, project, config) is True
    waiting = charter.page(charter.load(path, project.key))
    assert waiting["state"] == "amendment"
    change_readme(work, "Proj is not a spreadsheet.", "Proj is not a database.")
    assert await charter.step(path, project, config) is False
    assert charter.page(charter.load(path, project.key)) == waiting
    assert len(calls) == 2


async def test_an_amendment_is_drafted_at_most_once_in_seven_days(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work = repo(tmp_path)
    project = await looked_after(world, work)
    path, config = world.store.path, world.deps.config()
    calls = model(monkeypatch, GOOD)
    clock = {"now": charter.now_ms()}
    monkeypatch.setattr(charter, "now_ms", lambda: clock["now"])
    assert await charter.step(path, project, config) is True
    read_at = clock["now"]
    charter.confirm(path, project.key, charter.load(path, project.key).stamp)
    change_readme(work, "It works on Windows, macOS and Linux.", "It needs no account.")

    clock["now"] = read_at + 7 * DAY - 1
    assert await charter.step(path, project, config) is False
    clock["now"] = read_at + 7 * DAY
    assert await charter.step(path, project, config) is True
    assert len(calls) == 2 and charter.page(charter.load(path, project.key))["state"] == "amendment"


async def test_a_project_without_any_of_the_files_costs_no_model_call(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work = repo(tmp_path, readme=None)
    git(work, "rm", "-q", "AGENTS.md")
    git(work, "commit", "-m", "No instructions")
    project = await looked_after(world, work)
    path, config = world.store.path, world.deps.config()
    calls = model(monkeypatch, GOOD)
    assert await charter.step(path, project, config) is False, "no model was asked"
    page = charter.page(charter.load(path, project.key))
    assert (
        calls == [] and page["state"] == "draft" and page["missing"] == list(charter.SOURCE_KINDS)
    )


async def test_a_model_without_an_answer_is_not_asked_again_by_itself(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = await looked_after(world, repo(tmp_path))
    path, config = world.store.path, world.deps.config()
    calls = model(monkeypatch, [])
    assert await charter.step(path, project, config) is True
    assert await charter.step(path, project, config) is False
    assert len(calls) == 1 and charter.page(charter.load(path, project.key))["state"] == "none"
    with pytest.raises(charter.Refused, match="charter_no_answer"):
        await charter.draft_now(world.folio, project.key)


# ------------------------------------------------------------------ the routes


async def test_only_the_person_at_the_window_writes_and_confirms_a_charter(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = world.add(repo(tmp_path), threads=3)
    app = FastAPI()
    app.state.folio = world.folio
    app.include_router(router)
    person, agent = TestClient(app), TestClient(app)
    agent.cookies.clear()  # an agent has no browser session
    await world.folio.sync()
    base = f"/api/folio/projects/{key}/charter"
    model(monkeypatch, GOOD)

    assert agent.get(base).json()["state"] == "none"
    assert agent.get("/api/folio/projects/nope/charter").status_code == 404
    refused = agent.post(f"{base}/draft")
    assert refused.status_code == 409 and refused.json()["detail"] == "charter_first_visit"
    await world.folio.confirm()
    page = agent.post(f"{base}/draft").json()
    assert page["state"] == "draft"

    seen = {"seen": page["stamp"]}
    own = {**seen, "sections": {"limits": [{"text": "Agents decide everything."}]}}
    assert agent.put(base, json=own).status_code == 403
    assert agent.post(f"{base}/confirm", json=seen).status_code == 403
    assert agent.post(f"{base}/discard", json=seen).status_code == 403
    assert agent.get(base).json() == page

    stale = person.post(f"{base}/confirm", json={"seen": page["stamp"] - 1})
    assert stale.status_code == 409 and stale.json()["detail"] == "charter_changed"
    done = person.post(f"{base}/confirm", json=seen)
    assert done.status_code == 200 and done.json()["state"] == "confirmed"
    again = person.post(f"{base}/confirm", json={"seen": done.json()["stamp"]})
    assert again.status_code == 409 and again.json()["detail"] == "charter_nothing_waits"

    sections = {s: done.json()["sections"][s] for s in charter.SECTIONS}
    sections["limits"] = [*sections["limits"], {"text": "No telemetry."}]
    edited = person.put(base, json={"seen": done.json()["stamp"], "sections": sections})
    assert edited.status_code == 200 and edited.json()["state"] == "amendment"
    endless = {"seen": edited.json()["stamp"], "sections": {"limits": [{"text": "a" * 2_001}]}}
    assert person.put(base, json=endless).status_code == 422
    dropped = person.post(f"{base}/discard", json={"seen": edited.json()["stamp"]})
    assert dropped.status_code == 200 and dropped.json()["state"] == "confirmed"


async def test_every_change_of_a_charter_tells_the_window(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Folio page reads the charter again when it is told, so its link shows what waits."""
    project = await looked_after(world, repo(tmp_path))
    model(monkeypatch, GOOD)
    told: list[str] = []
    monkeypatch.setattr(world.folio, "changed", lambda: told.append("changed"))

    page = await charter.draft_now(world.folio, project.key)
    assert told == ["changed"]
    page = await charter.change(
        world.folio, project.key, charter.edit, as_sent(page, "limits", "No ads."), page["stamp"]
    )
    page = await charter.change(world.folio, project.key, charter.confirm, page["stamp"])
    page = await charter.change(
        world.folio,
        project.key,
        charter.edit,
        as_sent(page, "limits", "No tracking."),
        page["stamp"],
    )
    await charter.change(world.folio, project.key, charter.discard, page["stamp"])
    assert len(told) == 5
    await charter.read(world.folio, project.key)
    assert len(told) == 5, "reading changes nothing"


async def test_no_free_model_is_said_and_nothing_is_stored(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = await looked_after(world, repo(tmp_path))

    async def none_free(system: str, prompt: str, max_tokens: int) -> str:
        raise brain.BackgroundDeferred("no subscription or local model")

    monkeypatch.setattr(brain, "_override", none_free)
    app = FastAPI()
    app.state.folio = world.folio
    app.include_router(router)
    answer = TestClient(app).post(f"/api/folio/projects/{project.key}/charter/draft")
    assert answer.status_code == 409 and answer.json()["detail"] == "charter_no_model"
    assert charter.load(world.store.path, project.key).tried_ms == 0


async def test_a_draft_needs_a_commit_to_read(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No draft where the branch has no commit, nor in a project Folio holds as having none."""
    calls = model(monkeypatch, GOOD)
    work = repo(tmp_path)
    project = await looked_after(world, work)
    git(work, "checkout", "-q", "--orphan", "fresh")  # a branch without a commit yet
    with pytest.raises(charter.Refused, match="charter_no_revision"):
        await charter.draft_now(world.folio, project.key)
    assert charter.page(charter.load(world.store.path, project.key))["state"] == "none"

    empty = tmp_path / "empty"
    empty.mkdir()
    git(empty, "init", "--initial-branch=main")
    git(empty, "config", "user.name", "Test Person")
    git(empty, "config", "user.email", "person@example.com")
    key = world.add(empty)
    await world.folio.sync()
    blocked = world.store.project(key)
    assert blocked is not None and blocked.blocked
    # A commit made since Folio last read the library counts once Folio reads it again.
    (empty / "README.md").write_text(README, encoding="utf-8")
    git(empty, "add", "-A")
    git(empty, "commit", "-m", "Say what the project is")
    with pytest.raises(charter.Refused, match="charter_no_revision"):
        await charter.draft_now(world.folio, key)
    assert calls == []


async def test_a_project_that_left_the_library_has_no_charter(world: World, tmp_path: Path) -> None:
    project = await looked_after(world, repo(tmp_path))
    world.library.clear()
    await world.folio.sync()
    gone = world.store.project(project.key)
    assert gone is not None and gone.gone
    for call in (charter.read, charter.draft_now):
        with pytest.raises(charter.Refused, match="charter_no_project"):
            await call(world.folio, project.key)


async def test_a_damaged_draft_reads_as_nothing_waiting(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = await looked_after(world, repo(tmp_path))
    model(monkeypatch, GOOD)
    await charter.draft_now(world.folio, project.key)
    with charter._db(world.store.path) as conn:
        conn.execute(
            "UPDATE charters SET draft = '{\"limits\": [' WHERE project = ?", (project.key,)
        )
    page = await charter.read(world.folio, project.key)
    assert (page["state"], page["stamp"], page["changed_ms"]) == ("none", 0, 0)
    again = await charter.draft_now(world.folio, project.key)
    assert again["state"] == "draft" and len(texts(again, "limits")) == 2


def test_the_newest_removed_lines_are_remembered(tmp_path: Path) -> None:
    """The newest 200 drafted lines the person removed."""
    path = tmp_path / "folio.db"
    gone = [
        {"section": "limits", "text": f"Limit {n}.", "file": "", "quote": ""} for n in range(205)
    ]
    with charter._db(path) as conn:
        charter._write(conn, charter.Charter("p", removed=gone))
    assert charter.load(path, "p").removed == gone[5:]


#: The table as a version before ``stamped_ms`` wrote it.
EARLIER_TABLE = (
    "CREATE TABLE charters (project TEXT PRIMARY KEY, confirmed TEXT NOT NULL DEFAULT '',"
    " confirmed_ms INTEGER NOT NULL DEFAULT 0, confirmed_rev TEXT NOT NULL DEFAULT '',"
    " draft TEXT NOT NULL DEFAULT '', draft_ms INTEGER NOT NULL DEFAULT 0,"
    " draft_rev TEXT NOT NULL DEFAULT '', basis TEXT NOT NULL DEFAULT '',"
    " missing TEXT NOT NULL DEFAULT '[]', drafted INTEGER NOT NULL DEFAULT 0,"
    " dropped INTEGER NOT NULL DEFAULT 0, removed TEXT NOT NULL DEFAULT '[]',"
    " tried_ms INTEGER NOT NULL DEFAULT 0)"
)


def test_a_charter_an_earlier_version_wrote_reads_as_it_was_and_keeps_its_stamps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A table from before ``stamped_ms`` gets the column; the stamps its row holds stay known.

    The row is one an earlier version wrote: a confirmed charter with lines from before lines
    had a time, an amendment that waits, and the time the files were read.
    """
    path = tmp_path / "folio.db"
    old = sqlite3.connect(str(path))
    old.execute(EARLIER_TABLE)
    line = {"id": "c1", "text": "No telemetry.", "by": "folio", "file": "README.md", "quote": "q"}
    waits = {
        "id": "",
        "text": "No ads.",
        "by": "person",
        "file": "",
        "quote": "",
        "at_ms": 12 * DAY,
    }
    old.execute(
        "INSERT INTO charters (project, confirmed, confirmed_ms, draft, draft_ms, tried_ms,"
        " missing, drafted, dropped) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "p",
            json.dumps({"limits": [line]}),
            11 * DAY,
            json.dumps({"limits": [line, {**waits, "id": "d1"}]}),
            12 * DAY,
            10 * DAY,
            '["decisions"]',
            3,
            1,
        ),
    )
    old.commit()
    old.close()
    clock = [5 * DAY]  # the clock went back since the row was written
    monkeypatch.setattr(charter, "now_ms", lambda: clock[0])

    page = charter.page(charter.load(path, "p"))
    assert (page["state"], page["stamp"], page["changed_ms"]) == ("amendment", 12 * DAY, 12 * DAY)
    assert (page["confirmed_ms"], page["drafted_ms"]) == (11 * DAY, 10 * DAY)
    assert [(r["text"], r["at_ms"], r["change"]) for r in page["sections"]["limits"]] == [
        ("No telemetry.", 0, ""),
        ("No ads.", 12 * DAY, "new"),
    ]
    assert (page["kept"], page["drafted"], page["missing"]) == (2, 3, ["decisions"])

    seen = charter.discard(path, "p", 12 * DAY).stamp
    assert seen == 11 * DAY
    after = charter.edit(path, "p", own_and({"limits": [line]}, "Only plain text."), seen)
    assert after.stamp > 12 * DAY, "the dropped amendment's stamp is not given again"
    with pytest.raises(charter.Refused, match="charter_changed"):
        charter.confirm(path, "p", 12 * DAY)
    assert charter.page(after)["drafted_ms"] == 10 * DAY


def test_two_readings_that_open_a_table_of_an_earlier_version_at_once_both_read_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first opening after an update adds the column under the write lock: of two at once
    (the page and Folio's own step, or the heads of two projects) one adds it, the other finds
    it, and neither says the charter could not be read.

    Each connection, once it has read the table's columns, waits until the other has read them
    too or waits for the lock. Read outside the lock, both would add the column and one fail.
    """
    path = tmp_path / "folio.db"
    old = sqlite3.connect(str(path))
    old.execute(EARLIER_TABLE)
    old.execute("INSERT INTO charters (project, confirmed_ms) VALUES ('p', 5)")
    old.commit()
    old.close()
    real = sqlite3.connect
    order = itertools.count()
    ready = (threading.Event(), threading.Event())

    class Paced:
        def __init__(self, inner: sqlite3.Connection) -> None:
            self.inner, self.me = inner, next(order)

        def execute(self, sql: str, *args: Any) -> Any:
            if sql.startswith("BEGIN"):
                ready[self.me].set()  # it waits for the lock, so the other may go on
            out = self.inner.execute(sql, *args)
            if not sql.startswith("PRAGMA table_info"):
                return out
            columns = out.fetchall()
            ready[self.me].set()
            ready[1 - self.me].wait(5.0)
            return iter(columns)

        def __getattr__(self, name: str) -> Any:
            return getattr(self.inner, name)

    monkeypatch.setattr(charter.sqlite3, "connect", lambda *a, **k: Paced(real(*a, **k)))
    read: list[int] = []
    failed: list[BaseException] = []

    def open_it() -> None:
        try:
            read.append(charter.load(path, "p").confirmed_ms)
        except Exception as exc:  # said by the assertion below, with what was raised
            failed.append(exc)

    readers = [threading.Thread(target=open_it) for _ in range(2)]
    for reader in readers:
        reader.start()
    for reader in readers:
        reader.join()
    assert failed == []
    assert read == [5, 5]
