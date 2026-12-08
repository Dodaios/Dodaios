"""The learning book's shape: four faked loops, one entry shape, two tracks, pages by time.

Each loop is faked by the answer its own read path gives (the rows of "Recently
learned", ``GET /api/self-build``, ``GET /api/self-improvement``, the lessons and
checks of ``folio.db``). No store, no model and no network.
"""

from __future__ import annotations

from typing import Any

import pytest

from dodaios.learning_book import LOOPS, PAGE_SIZE, STATES, TRACKS, LoopRead, build, loops
from dodaios.learning_book.book import MAX_PAGE_SIZE

DAY = 86_400_000
NOW = 1_800_000_000_000

ENTRY_KEYS = {
    "id",
    "loop",
    "track",
    "kind",
    "what",
    "source",
    "expected",
    "observed",
    "at_ms",
    "state",
    "actions",
    "facts",
}


def memory_answer() -> dict[str, Any]:
    return {
        "running": True,
        "activity": [
            {
                "ts": "2027-01-10T08:00:00+00:00",
                "source": "review: the person corrected it",
                "target": "user",
                "operation": "add",
                "text": "Prefers answers without a summary at the end.",
                "evidence": "stop summarising everything",
            },
            {
                "ts": "2027-01-09T08:00:00+00:00",
                "target": "memory",
                "operation": "remove",
                "text": "The staging server is called orion.",
                "evidence": "",
            },
            {"ts": "2027-01-08T08:00:00+00:00", "target": "soul", "operation": "add", "text": "  "},
        ],
    }


def self_build_answer() -> dict[str, Any]:
    return {
        "status": {"paused": False, "silent": False},
        "builds": [
            {
                "id": "b-trial",
                "kind": "skill",
                "state": "trial",
                "title": "A weekly report from the sales sheet",
                "case": "Asked for 4 times on 3 days.",
                "evidence": ["turn:1", "turn:2", "turn:3"],
                "uses": 4,
                "outcomes": {"accepted": 3, "corrected": 1},
                "created_ms": NOW - 5 * DAY,
                "trial_started_ms": NOW - 4 * DAY,
                "undoable": True,
            },
            {
                "id": "b-undone",
                "kind": "routine",
                "state": "undone",
                "title": "Morning digest",
                "created_ms": NOW - 9 * DAY,
            },
            # Still being made, or never live: nothing was changed, so the book lists none of it.
            {"id": "b-building", "kind": "skill", "state": "building", "title": "x"},
            {"id": "b-failed", "kind": "agent", "state": "failed", "title": "y"},
        ],
    }


def self_improvement_answer() -> dict[str, Any]:
    admitted = {"step": "admit", "verdict": "accept", "n": 12, "diff": 0.4, "low": 0.3, "high": 0.5}
    return {
        "overview": {
            "status": {"paused": False, "readonly": False, "locks_readable": True},
            "stack": [
                {
                    "id": "c-live",
                    "surface": "parameter",
                    "target": "recall.min_score",
                    "state": "live",
                    "author": "tuner",
                    "reason": "better on 12 practice tasks",
                    "doc": "How well a memory must match before it is shown.",
                    "since_ms": NOW - 2 * DAY,
                    "admitted": admitted,
                    "last_check": {**admitted, "step": "settle", "n": 9},
                    "lockable": True,
                    "locked": True,
                },
                {
                    "id": "c-note",
                    "surface": "lesson",
                    "target": "lesson:m1",
                    "state": "live",
                    "author": "memory-learner",
                    "text": "Quote paths with spaces for the shell tool.",
                    "since_ms": NOW - 3 * DAY,
                    "admitted": None,
                    "last_check": None,
                    "track": {"shown": 6, "shown_through": 5, "min_requests": 5},
                    "lockable": False,
                    "locked": False,
                },
                # A build the registry mirrors: "Built for you" reports it, not this loop.
                {
                    "id": "c-mirror",
                    "surface": "routine",
                    "target": "build:b-trial",
                    "state": "trial",
                    "author": "self-build",
                    "since_ms": NOW,
                },
            ],
            "candidates": [
                {
                    "id": "c-waits",
                    "surface": "parameter",
                    "target": "recall.turn_limit",
                    "state": "proposed",
                    "author": "tuner",
                    "since_ms": NOW,
                },
            ],
        },
        "changes": [
            {
                "id": "c-live",
                "surface": "parameter",
                "target": "recall.min_score",
                "state": "live",
                "author": "tuner",
                "created_ms": NOW - 2 * DAY,
            },
            {
                "id": "c-back",
                "surface": "parameter",
                "target": "recall.turn_limit",
                "state": "reverted",
                "author": "tuner",
                "reason": "cheaper on 12 tasks",
                "created_ms": NOW - 6 * DAY,
                "updated_ms": NOW - 5 * DAY,
            },
            {
                "id": "c-own",
                "surface": "prompt",
                "target": "persona",
                "state": "reverted",
                "author": "owner",
                "created_ms": NOW - 6 * DAY,
            },
        ],
    }


def folio_answer() -> dict[str, Any]:
    return {
        "paused": True,
        "first_visit": False,
        "projects": {"p1": "atlas"},
        "lessons": [
            {
                "id": "7",
                "project": "p1",
                "text": "Run the migration test before a schema change.",
                "ts_ms": NOW - DAY,
            },
        ],
        "checks": [
            {
                "id": "k1",
                "project": "p1",
                "title": "",
                "command": "pytest tests/db",
                "trigger": "db/",
                "passes": 7,
                "fails": 2,
                "state": "active",
                "created_ms": NOW - 7 * DAY,
            },
            {
                "id": "k2",
                "project": "p1",
                "title": "Lint",
                "command": "ruff check",
                "passes": 0,
                "fails": 0,
                "state": "archived",
                "created_ms": NOW - 8 * DAY,
            },
        ],
    }


ANSWERS = {
    loops.MEMORY: (loops.memory, memory_answer),
    loops.SELF_BUILD: (loops.self_build, self_build_answer),
    loops.SELF_IMPROVEMENT: (loops.self_improvement, self_improvement_answer),
    loops.FOLIO: (loops.folio, folio_answer),
}


def readers(*, broken: str = "", off: str = "") -> dict[str, Any]:
    def reader(name: str) -> Any:
        mapper, answer = ANSWERS[name]

        def read() -> LoopRead:
            if name == broken:
                raise OSError("database disk image is malformed")
            return mapper(answer())

        return None if name == off else read

    return {name: reader(name) for name in LOOPS}


def by_id(book: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {row["id"]: row for track in TRACKS for row in book[track]["entries"]}


def test_the_book_has_one_shape_for_all_four_loops() -> None:
    book = build(readers(), now_ms=NOW)

    assert set(book) == {
        "now_ms",
        "page_size",
        "loops",
        "unreadable",
        "since",
        "learned",
        "changed",
    }
    assert book["now_ms"] == NOW and book["page_size"] == PAGE_SIZE == 20
    assert book["unreadable"] == [] and book["since"] is None
    assert [head["loop"] for head in book["loops"]] == list(LOOPS)
    for head in book["loops"]:
        assert set(head) == {
            "loop",
            "section",
            "readable",
            "state",
            "reason",
            "control",
            "entries",
        }
    for track in TRACKS:
        assert set(book[track]) == {"entries", "total", "next_before_ms"}
        times = [row["at_ms"] for row in book[track]["entries"]]
        assert times == sorted(times, reverse=True)  # newest first
        for row in book[track]["entries"]:
            assert set(row) == ENTRY_KEYS
            assert row["track"] == track and row["state"] in STATES
            assert set(row["source"]) == {"loop", "section", "ref", "evidence", "count"}
            assert set(row["actions"]) == {"take_back", "lock"}
            assert isinstance(row["observed"]["measured"], bool)

    # Two tracks, never mixed: what a loop learned fast, and what went through a registry.
    learned = {row["loop"] for row in book["learned"]["entries"]}
    changed = {row["loop"] for row in book["changed"]["entries"]}
    assert learned == {"memory", "folio"} and changed == {"self_build", "self_improvement"}
    assert book["learned"]["total"] == 5 and book["changed"]["total"] == 5


def test_each_loop_says_its_state_and_names_its_own_one_button() -> None:
    heads = {head["loop"]: head for head in build(readers(), now_ms=NOW)["loops"]}

    # The memory has no stop of its own: its state is shown without a button.
    assert (heads["memory"]["state"], heads["memory"]["control"]) == ("running", None)
    assert heads["memory"]["section"] == "agent-instructions"
    assert heads["self_build"]["state"] == "running"
    assert heads["self_build"]["control"] == {
        "method": "POST",
        "path": "/api/self-build/pause",
        "body": {"paused": True},
    }
    assert heads["self_improvement"]["control"]["path"] == "/api/self-improvement/pause"
    # Folio is paused in this world: its button resumes it.
    assert heads["folio"]["state"] == "paused"
    assert heads["folio"]["control"] == {
        "method": "POST",
        "path": "/api/folio/pause",
        "body": {"paused": False},
    }
    assert [heads[name]["entries"] for name in LOOPS] == [2, 3, 2, 3]


def test_a_stopped_loop_reads_as_stopped_in_its_own_words() -> None:
    stopped = self_improvement_answer()
    stopped["overview"]["status"]["paused"] = True
    head = loops.self_improvement(stopped)
    assert head.state == "stopped" and head.control["body"] == {"paused": False}

    readonly = self_improvement_answer()
    readonly["overview"]["status"]["readonly"] = True
    assert loops.self_improvement(readonly).control is None

    # Before the person's first visit Folio does nothing, and the book is not that visit.
    waiting = loops.folio({**folio_answer(), "first_visit": True})
    assert (waiting.state, waiting.reason, waiting.control) == ("stopped", "first_visit", None)

    quiet = loops.self_build({"status": {"paused": False, "silent": True}, "builds": []})
    assert (quiet.state, quiet.reason) == ("running", "quiet_start")
    assert loops.memory({"running": False, "activity": []}).state == "stopped"


def test_an_entry_from_each_loop_says_what_why_expected_and_seen() -> None:
    rows = by_id(build(readers(), now_ms=NOW))

    learned = next(r for r in rows.values() if r["loop"] == "memory" and r["state"] == "in_effect")
    assert learned["what"] == "Prefers answers without a summary at the end."
    assert learned["kind"] == "memory" and learned["source"]["section"] == "agent-instructions"
    assert learned["source"]["evidence"] == "stop summarising everything"
    assert learned["expected"] == {"kind": "remembered", "target": "user"}
    assert learned["observed"] == {"measured": False}  # nothing counts a memory's use
    assert learned["actions"] == {"take_back": None, "lock": None}
    ended = next(r for r in rows.values() if r["loop"] == "memory" and r["state"] == "archived")
    assert ended["what"] == "The staging server is called orion."

    lesson = rows["folio:lesson:7"]
    assert lesson["kind"] == "lesson" and lesson["facts"]["project_name"] == "atlas"
    assert lesson["expected"] == {"kind": "recalled"} and not lesson["observed"]["measured"]
    check = rows["folio:check:k1"]
    assert check["what"] == "pytest tests/db"  # a check without a title is named by its command
    assert check["observed"] == {"measured": True, "kind": "runs", "passes": 7, "runs": 9}
    assert rows["folio:check:k2"]["state"] == "archived"
    assert rows["folio:check:k2"]["observed"]["measured"] is False  # never run: not measured

    build_row = rows["self_build:b-trial"]
    assert build_row["state"] == "on_trial" and build_row["kind"] == "skill"
    assert build_row["at_ms"] == NOW - 4 * DAY and build_row["source"]["count"] == 3
    assert build_row["expected"] == {"kind": "case", "text": "Asked for 4 times on 3 days."}
    assert build_row["observed"] == {
        "measured": True,
        "kind": "uses",
        "uses": 4,
        "outcomes": {"accepted": 3, "corrected": 1},
    }
    assert build_row["actions"]["take_back"] == {
        "method": "POST",
        "path": "/api/self-build/b-trial/undo",
        "body": None,
    }
    undone = rows["self_build:b-undone"]
    assert undone["state"] == "taken_back" and undone["actions"]["take_back"] is None
    assert "self_build:b-building" not in rows and "self_build:b-failed" not in rows

    change = rows["self_improvement:c-live"]
    assert change["state"] == "locked" and change["kind"] == "parameter"
    assert change["what"] == "How well a memory must match before it is shown."
    assert change["source"] == {
        "loop": "self_improvement",
        "section": "self-improvement",
        "ref": "c-live",
        "evidence": "better on 12 practice tasks",
        "count": 12,
    }
    assert change["expected"]["kind"] == "admitted" and change["expected"]["n"] == 12
    assert change["observed"]["kind"] == "check" and change["observed"]["n"] == 9
    assert change["actions"]["take_back"]["path"] == "/api/self-improvement/changes/c-live/undo"
    # It is locked, so its lock button unlocks: the loop's own route and body.
    assert change["actions"]["lock"] == {
        "method": "POST",
        "path": "/api/self-improvement/locks/remove",
        "body": {"surface": "parameter", "target": "recall.min_score"},
        "locked": True,
    }
    assert change["facts"]["change"]["target"] == "recall.min_score"

    note = rows["self_improvement:c-note"]
    assert note["kind"] == "note" and note["actions"]["lock"] is None
    assert note["expected"] is None  # nothing was measured before it went in
    assert note["observed"] == {
        "measured": True,
        "kind": "track",
        "shown": 6,
        "shown_through": 5,
        "min_requests": 5,
    }
    back = rows["self_improvement:c-back"]
    assert back["state"] == "taken_back" and back["actions"] == {"take_back": None, "lock": None}
    assert back["facts"]["change"]["target"] == "recall.turn_limit"
    # Not listed: a candidate that waits, the person's own change, a build's mirror.
    for hidden in ("c-waits", "c-own", "c-mirror"):
        assert f"self_improvement:{hidden}" not in rows


def test_nothing_can_be_locked_while_the_record_of_locks_cannot_be_read() -> None:
    answer = self_improvement_answer()
    answer["overview"]["status"]["locks_readable"] = False
    rows = {row["id"]: row for row in loops.self_improvement(answer).entries}
    assert rows["self_improvement:c-live"]["actions"]["lock"] is None


@pytest.mark.parametrize("gone", LOOPS)
@pytest.mark.parametrize("how", ["broken", "off"])
def test_a_loop_that_cannot_be_read_is_named_and_only_its_entries_are_missing(
    gone: str, how: str
) -> None:
    whole = build(readers(), now_ms=NOW)
    book = build(readers(**{how: gone}), now_ms=NOW)

    assert book["unreadable"] == [gone]
    heads = {head["loop"]: head for head in book["loops"]}
    assert heads[gone] == {
        "loop": gone,
        "section": loops.SECTIONS[gone],
        "readable": False,
        "state": "unreadable",
        "reason": "",
        "control": None,
        "entries": 0,
    }
    assert all(heads[name]["readable"] for name in LOOPS if name != gone)
    assert set(by_id(book)) == {key for key, row in by_id(whole).items() if row["loop"] != gone}


def test_the_page_works_with_every_loop_switched_off() -> None:
    book = build(dict.fromkeys(LOOPS), since_ms=0, now_ms=NOW)
    assert book["unreadable"] == list(LOOPS)
    assert book["since"] == {"since_ms": 0, "learned": 0, "changed": 0}
    for track in TRACKS:
        assert book[track] == {"entries": [], "total": 0, "next_before_ms": None}


def test_the_head_counts_what_is_newer_than_the_last_look() -> None:
    book = build(readers(), since_ms=NOW - 3 * DAY - 1, now_ms=NOW)
    # Since then: one Folio lesson; one setting and one note went into effect.
    assert book["since"] == {"since_ms": NOW - 3 * DAY - 1, "learned": 1, "changed": 2}
    # The count is over everything, not over the page that is shown.
    short = build(readers(), since_ms=0, limit=1, now_ms=NOW)
    assert (short["since"]["learned"], short["since"]["changed"]) == (5, 5)


def test_a_track_pages_back_in_time_without_losing_or_repeating_an_entry() -> None:
    whole = [row["id"] for row in build(readers(), now_ms=NOW)["changed"]["entries"]]
    seen: list[str] = []
    before = None
    for _ in range(10):
        book = build(readers(), track="changed", before_ms=before, limit=2, now_ms=NOW)
        assert book["learned"] is None  # only the track that was asked for is paged
        page = book["changed"]
        seen += [row["id"] for row in page["entries"]]
        before = page["next_before_ms"]
        if before is None:
            break
    assert seen == whole and len(set(seen)) == len(seen)


def test_entries_of_one_instant_are_never_split_between_two_pages() -> None:
    rows = [{"id": str(i), "project": "p", "text": f"lesson {i}", "ts_ms": NOW} for i in range(5)]
    only = {**dict.fromkeys(LOOPS), loops.FOLIO: lambda: loops.folio({"lessons": rows})}
    page = build(only, limit=2, now_ms=NOW)["learned"]
    assert len(page["entries"]) == 5 and page["next_before_ms"] is None


def test_a_row_another_version_wrote_does_not_break_the_page() -> None:
    odd = loops.folio(
        {
            "lessons": [None, "text", {"id": 1}, {"id": 2, "text": "kept", "bet": {"p": 0.6}}],
            "checks": [{"id": "k", "command": "make test", "passes": "many", "window": [1, 2]}],
            "goals": [{"anything": True}],
        }
    )
    assert [row["what"] for row in odd.entries] == ["kept", "make test"]
    assert odd.entries[1]["observed"] == {"measured": False, "kind": "runs", "passes": 0, "runs": 0}
    assert loops.self_build({"builds": "nope", "status": None}).entries == []
    assert loops.self_improvement({}).entries == []
    assert loops.memory({"activity": [{"text": "no time", "ts": "soon"}]}).entries[0]["at_ms"] == 0


def test_the_head_counts_only_what_is_strictly_newer_than_the_last_look() -> None:
    # The Folio lesson was written at exactly NOW - DAY: seen at that look, so not new.
    book = build(readers(), since_ms=NOW - DAY, now_ms=NOW)
    assert book["since"]["learned"] == 0
    assert build(readers(), since_ms=NOW - DAY - 1, now_ms=NOW)["since"]["learned"] == 1


def test_a_loop_filter_keeps_that_loops_entries_and_still_names_all_four_loops() -> None:
    whole = build(readers(), since_ms=0, now_ms=NOW)
    for name in LOOPS:
        book = build(readers(), since_ms=0, loop=name, now_ms=NOW)
        assert [head["loop"] for head in book["loops"]] == list(LOOPS)
        assert book["loops"] == whole["loops"] and book["unreadable"] == []
        for track in TRACKS:
            expected = [r["id"] for r in whole[track]["entries"] if r["loop"] == name]
            assert [r["id"] for r in book[track]["entries"]] == expected
            assert book[track]["total"] == len(expected)
            # What is new is counted over the entries the answer is about.
            assert book["since"][track] == len(expected)

    # A loop's entries page back on their own: one per page, none lost, none twice.
    seen: list[str] = []
    before = None
    while True:
        page = build(readers(), loop="folio", track="learned", before_ms=before, limit=1)
        seen += [row["id"] for row in page["learned"]["entries"]]
        before = page["learned"]["next_before_ms"]
        if before is None:
            break
    assert seen == ["folio:lesson:7", "folio:check:k1", "folio:check:k2"]
    with pytest.raises(ValueError):
        build(readers(), loop="goals")


def test_take_back_on_a_build_is_offered_where_built_for_you_offers_undo() -> None:
    """The rule of ``canUndo`` in views/selfBuild/BuildActions.tsx, and of ``self_build.undo``."""

    def built(state: str, **more: Any) -> dict[str, Any]:
        return {"id": f"b-{state}", "kind": "skill", "state": state, "title": state, **more}

    made = {"type": "skill", "id": "weekly-report"}
    answer = {
        "status": {},
        "builds": [
            built("trial", undoable=True, artefact=made),
            built("kept", undoable=True, artefact=made),
            # Archived after its trial, the skill it made still exists: Undo removes it.
            {**built("archived", undoable=False, artefact=made), "id": "b-archived-made"},
            # Archived before anything was made (an old proposal): nothing to undo.
            {**built("archived", undoable=False, artefact={}), "id": "b-archived-empty"},
            built("undone", undoable=False, artefact=made),
        ],
    }
    offered = {row["id"]: row["actions"]["take_back"] for row in loops.self_build(answer).entries}
    assert offered["self_build:b-archived-made"] == {
        "method": "POST",
        "path": "/api/self-build/b-archived-made/undo",
        "body": None,
    }
    assert {key for key, action in offered.items() if action} == {
        "self_build:b-trial",
        "self_build:b-kept",
        "self_build:b-archived-made",
    }


def test_a_candidate_on_trial_is_listed_without_take_back_as_on_its_own_page() -> None:
    """The Self-improvement page offers Undo only on its stack, never on a candidate."""
    answer = self_improvement_answer()
    answer["overview"]["candidates"].append(
        {
            "id": "c-canary",
            "surface": "coding_policy",
            "target": "policy:tests#candidate",
            "state": "trial",
            "author": "trainer",
            "since_ms": NOW - DAY,
            "lockable": False,
        }
    )
    rows = {row["id"]: row for row in loops.self_improvement(answer).entries}
    canary = rows["self_improvement:c-canary"]
    assert canary["state"] == "on_trial" and canary["actions"]["take_back"] is None
    # What is in effect from the stack can still be taken back.
    assert rows["self_improvement:c-live"]["actions"]["take_back"] is not None


def test_a_change_taken_back_keeps_the_time_it_went_into_effect() -> None:
    answer = self_improvement_answer()
    back = next(row for row in answer["changes"] if row["id"] == "c-back")
    back["applied_ms"] = NOW - 5 * DAY - 7
    rows = {row["id"]: row for row in loops.self_improvement(answer).entries}
    assert rows["self_improvement:c-back"]["at_ms"] == NOW - 5 * DAY - 7
    # Never applied (an older registry, or a row without the time): when it was made.
    del back["applied_ms"]
    rows = {row["id"]: row for row in loops.self_improvement(answer).entries}
    assert rows["self_improvement:c-back"]["at_ms"] == NOW - 6 * DAY


def test_a_mirrored_build_is_known_by_its_author_or_by_its_target() -> None:
    def mirror(**row: Any) -> dict[str, Any]:
        return {"surface": "skill", "state": "live", "since_ms": NOW, **row}

    answer = self_improvement_answer()
    answer["overview"]["stack"] += [
        mirror(id="by-author", author="self-build", target="weekly-report"),
        mirror(id="by-target", author="tuner", target="build:b-trial"),
    ]
    listed = {row["id"] for row in loops.self_improvement(answer).entries}
    assert not listed & {"self_improvement:by-author", "self_improvement:by-target"}


def test_a_page_is_never_larger_than_the_most_one_request_may_ask_for() -> None:
    assert build(readers(), limit=10_000, now_ms=NOW)["page_size"] == MAX_PAGE_SIZE
    assert build(readers(), limit=0, now_ms=NOW)["page_size"] == 1
