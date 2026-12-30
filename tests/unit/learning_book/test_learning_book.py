"""The learning book's shape: four faked loops, one entry shape, two tracks, pages by time.

Each loop is faked by the answer its own read path gives (the rows of "Recently
learned", ``GET /api/self-build``, ``GET /api/self-improvement``, the lessons and
checks of ``folio.db``). No store, no model and no network.
"""

from __future__ import annotations

from typing import Any

import pytest

from dodaios.learning_book import LOOPS, PAGE_SIZE, STATES, TRACKS, LoopRead, build, loops
from dodaios.learning_book.book import MAX_PAGE_SIZE, news_ms
from dodaios.society.notebook import identity as notebook_identity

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
    "ended_ms",
    "ended_by",
    "actions",
    "facts",
}


def memory_answer() -> dict[str, Any]:
    return {
        "running": True,
        "paused": False,
        "memories": [
            {
                "id": "mem-short",
                "text": "Prefers answers without a summary at the end.",
                "target": "user",
                "recorded_at": "2027-01-10T08:00:00+00:00",
                "current": True,
                "ended_at": None,
                "evidence": "stop summarising everything",
                "via": "review",
            },
            # A how-to the assistant wrote for itself; the self-change registry
            # keeps an entry for it from the next night on (c-note).
            {
                "id": "m1",
                "text": "Quote paths with spaces for the shell tool.",
                "target": "memory",
                "recorded_at": "2027-01-11T08:00:00+00:00",
                "current": True,
                "ended_at": None,
                "evidence": "",
                "via": "",
                "note": "how_to",
            },
        ],
        # The learning ledger, newest first: an entry added and later removed.
        "ledger": [
            {
                "ts": "2027-01-09T08:00:00+00:00",
                "target": "memory",
                "operation": "remove",
                "entry_id": notebook_identity("The staging server is called orion."),
                "before": "The staging server is called orion.",
                "after": "",
                "evidence": "",
            },
            {"ts": "2027-01-08T09:00:00+00:00", "operation": "review", "source": "idle"},
            {
                "ts": "2027-01-08T08:00:00+00:00",
                "target": "memory",
                "operation": "add",
                "entry_id": "",
                "before": "",
                "after": "The staging server is called orion.",
                "evidence": "orion is staging",
                "source": "review: the person said so",
            },
            {
                "ts": "2027-01-07T08:00:00+00:00",
                "target": "soul",
                "operation": "add",
                "after": "  ",
            },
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
                "trial_started_ms": NOW - 9 * DAY + 5,
                "updated_ms": NOW - 8 * DAY,
            },
            # Still being made, or never live: nothing was changed, so the book lists none of it.
            {"id": "b-building", "kind": "skill", "state": "building", "title": "x"},
            {"id": "b-failed", "kind": "agent", "state": "failed", "title": "y"},
            # A proposal an older version left, archived when the app started, and a build
            # undone while it was still being made: neither was ever on trial.
            {
                "id": "b-retired",
                "kind": "skill",
                "state": "archived",
                "title": "z",
                "created_ms": NOW - 30 * DAY,
                "trial_started_ms": 0,
                "updated_ms": NOW - DAY,
            },
            {
                "id": "b-dropped",
                "kind": "skill",
                "state": "undone",
                "title": "w",
                "updated_ms": NOW,
            },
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
        # Taken back, in the overview's own row shape (``rsi.overview._change``).
        "taken_back": [
            {
                "id": "c-back",
                "surface": "parameter",
                "target": "recall.turn_limit",
                "state": "reverted",
                "author": "tuner",
                "reason": "cheaper on 12 tasks",
                "doc": "How many earlier turns recall reads.",
                "before": 8,
                "after": 4,
                "since_ms": NOW - 6 * DAY + 3,
                "admitted": {**admitted, "n": 140},
                "last_check": {**admitted, "step": "settle", "verdict": "reject", "n": 90},
                "taken_back_ms": NOW - 5 * DAY,
                "taken_back_by": "gate",
            },
            {
                "id": "c-own",
                "surface": "prompt",
                "target": "persona",
                "state": "reverted",
                "author": "owner",
                "since_ms": NOW - 6 * DAY,
                "taken_back_ms": NOW - 6 * DAY,
                "taken_back_by": "owner",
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
                "kept_ms": NOW - 7 * DAY,
            },
            {
                "id": "k2",
                "project": "p1",
                "title": "Lint",
                "command": "ruff check",
                "passes": 0,
                "fails": 0,
                "state": "archived",
                "kept_ms": NOW - 8 * DAY,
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
        # Newest first by the time each row shows: when it began, or when it ended.
        times = [news_ms(row) for row in book[track]["entries"]]
        assert times == sorted(times, reverse=True)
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
    # The how-to is listed once, as the memory's note; the registry's entry for it is not a row.
    assert book["learned"]["total"] == 6 and book["changed"]["total"] == 4


def test_each_loop_says_its_state_and_names_its_own_one_button() -> None:
    heads = {head["loop"]: head for head in build(readers(), now_ms=NOW)["loops"]}

    # The memory's own stop is the Memory page's "Pause learning", called as that page calls it.
    assert heads["memory"]["state"] == "running"
    assert heads["memory"]["control"] == {
        "method": "PUT",
        "path": "/api/memory/vault/pause",
        "body": {"forever": True},
    }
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
    assert [heads[name]["entries"] for name in LOOPS] == [3, 3, 2, 2]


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


def test_a_folio_check_no_merge_kept_yet_is_not_in_the_book() -> None:
    """A candidate judges no change until a merged change passed it (docs/folio.md), so
    nothing was learned yet: the book lists the checks a merge kept and those archived."""
    answer = folio_answer()
    answer["checks"].append(
        {
            "id": "k3",
            "project": "p1",
            "title": "",
            "command": "pytest extra/test_extra.py",
            "trigger": "extra/",
            "passes": 0,  # a candidate judged no change: count_check counts only checks in use
            "fails": 0,
            "state": "candidate",
            "kept_ms": 0,
        }
    )
    states = {row["id"]: row["state"] for row in loops.folio(answer).entries}
    assert states == {
        "folio:lesson:7": "in_effect",
        "folio:check:k1": "in_effect",
        "folio:check:k2": "archived",
    }


def test_a_folio_check_is_dated_by_the_merge_that_kept_it_or_else_when_it_was_noted() -> None:
    """A kept check is in effect from the merge that kept it (``kept_ms``), not from when a
    run first named it; one kept before Folio wrote that down (``kept_ms`` 0) is dated when
    it was noted, the only time there is for it."""
    answer = folio_answer()
    answer["checks"][0]["created_ms"] = NOW - 9 * DAY  # noted two days before its merge
    answer["checks"][1].update(kept_ms=0, created_ms=NOW - 10 * DAY)
    at = {row["id"]: row["at_ms"] for row in loops.folio(answer).entries}
    assert at["folio:check:k1"] == NOW - 7 * DAY
    assert at["folio:check:k2"] == NOW - 10 * DAY


def test_an_entry_from_each_loop_says_what_why_expected_and_seen() -> None:
    rows = by_id(build(readers(), now_ms=NOW))

    learned = rows["memory:mem-short"]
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

    # The how-to note: the memory's, with the Undo and the track only the registry keeps.
    note = rows["memory:m1"]
    assert (note["kind"], note["track"], note["state"]) == ("note", "learned", "in_effect")
    assert note["at_ms"] == NOW - 4 * DAY  # written then; the registry adopted it a night later
    assert note["actions"] == {
        "take_back": {
            "method": "POST",
            "path": "/api/self-improvement/changes/c-note/undo",
            "body": None,
        },
        "lock": None,
    }
    assert note["observed"] == {
        "measured": True,
        "kind": "track",
        "shown": 6,
        "shown_through": 5,
        "min_requests": 5,
    }
    assert note["facts"]["note"] == "how_to"
    assert "self_improvement:c-note" not in rows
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
    # Since then: one Folio lesson; one setting went into effect.
    assert book["since"] == {"since_ms": NOW - 3 * DAY - 1, "learned": 1, "changed": 1}
    # The count is over everything, not over the page that is shown.
    short = build(readers(), since_ms=0, limit=1, now_ms=NOW)
    assert (short["since"]["learned"], short["since"]["changed"]) == (6, 4)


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
    odd_memory = loops.memory(
        {
            "running": True,
            "paused": "maybe",
            "memories": [
                None,
                {"id": "m1", "text": "no time", "recorded_at": "soon"},
                {"id": "m2"},
            ],
            "ledger": [{"operation": "add", "after": "no time either", "ts": None}, "line", {}],
        }
    )
    assert [(row["what"], row["at_ms"]) for row in odd_memory.entries] == [
        ("no time", 0),
        ("no time either", 0),
    ]
    assert odd_memory.entries[0]["state"] == "archived"  # not said to be current: not in effect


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
    for _ in range(10):  # a cursor that never moves on fails, never hangs
        page = build(readers(), loop="folio", track="learned", before_ms=before, limit=1)
        seen += [row["id"] for row in page["learned"]["entries"]]
        before = page["learned"]["next_before_ms"]
        if before is None:
            break
    else:
        pytest.fail("paging never ended")
    assert seen == ["folio:lesson:7", "folio:check:k1", "folio:check:k2"]
    with pytest.raises(ValueError):
        build(readers(), loop="goals")


def test_take_back_on_a_build_is_offered_where_built_for_you_offers_undo() -> None:
    """The rule of ``canUndo`` in views/selfBuild/BuildActions.tsx, and of ``self_build.undo``."""

    def built(state: str, **more: Any) -> dict[str, Any]:
        row = {"id": f"b-{state}", "kind": "skill", "state": state, "title": state}
        return {**row, "trial_started_ms": NOW - DAY, **more}

    made = {"type": "skill", "id": "weekly-report"}
    answer = {
        "status": {},
        "builds": [
            built("trial", undoable=True, artefact=made),
            built("kept", undoable=True, artefact=made),
            # Archived after its trial, the skill it made still exists: Undo removes it.
            {**built("archived", undoable=False, artefact=made), "id": "b-archived-made"},
            # Archived after a trial whose artefact is gone: nothing left to undo.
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
    back = next(row for row in answer["taken_back"] if row["id"] == "c-back")
    rows = {row["id"]: row for row in loops.self_improvement(answer).entries}
    assert rows["self_improvement:c-back"]["at_ms"] == NOW - 6 * DAY + 3
    assert rows["self_improvement:c-back"]["ended_ms"] == NOW - 5 * DAY
    # Never applied (an older registry, or a row without the time): when it was made.
    del back["since_ms"]
    back["created_ms"] = NOW - 7 * DAY
    rows = {row["id"]: row for row in loops.self_improvement(answer).entries}
    assert rows["self_improvement:c-back"]["at_ms"] == NOW - 7 * DAY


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


def test_the_memorys_one_button_is_the_memory_pages_pause_learning() -> None:
    """The vault's "Pause learning" is the memory's own stop: the head says it and names it."""
    pause = "/api/memory/vault/pause"
    running = loops.memory({"running": True, "paused": False})
    assert (running.state, running.control) == (
        "running",
        {"method": "PUT", "path": pause, "body": {"forever": True}},
    )
    paused = loops.memory({"running": True, "paused": True})
    assert (paused.state, paused.control) == (
        "paused",
        {"method": "PUT", "path": pause, "body": {}},
    )
    # Without the vault nothing can pause learning: no button, still running.
    assert (
        loops.memory({"running": True, "paused": None}).state,
        loops.memory({"running": True}).control,
    ) == (
        "running",
        None,
    )
    # Learning switched off in the settings: stopped, and the setting is its switch.
    off = loops.memory({"running": False, "paused": True})
    assert (off.state, off.control) == ("stopped", None)
    heads = {
        head["loop"]: head
        for head in build({**dict.fromkeys(LOOPS), loops.MEMORY: lambda: paused}, now_ms=NOW)[
            "loops"
        ]
    }
    assert (heads["memory"]["state"], heads["memory"]["control"]["body"]) == ("paused", {})


def ledger_line(
    ts: str, operation: str, *, before: str = "", after: str = "", entry: str = ""
) -> dict[str, Any]:
    return {
        "ts": f"2027-01-{ts}+00:00",
        "target": "memory",
        "operation": operation,
        "entry_id": entry,
        "before": before,
        "after": after,
        "evidence": f"said on {ts}",
        "source": "review",
    }


def test_a_notebook_entry_is_listed_once_in_the_state_its_ledger_left_it() -> None:
    """Every version of an entry once: an add opens it, a replace or remove of its id ends it."""
    a, b = notebook_identity("Lives in Hamburg."), notebook_identity("Drinks coffee black.")
    lines = [
        ledger_line("09T08:00:00", "replace", before="Uses vim.", after="Uses helix.", entry="d"),
        ledger_line("08T08:00:00", "remove", before="Works at night.", entry="c"),
        ledger_line("07T08:00:00", "remove", before="Drinks coffee black.", entry=b),
        # The same words again while the entry is there: the notebook keeps one, so does the book.
        ledger_line("06T09:00:00", "add", after="Drinks coffee black."),
        ledger_line("06T08:00:00", "add", after="Drinks coffee black."),
        ledger_line(
            "05T08:00:00", "replace", before="Lives in Hamburg.", after="Lives in Berlin.", entry=a
        ),
        ledger_line("04T08:00:00", "add", after="Lives in Hamburg."),
    ]
    rows = loops.memory({"running": True, "ledger": lines}).entries
    found = {row["what"]: (row["state"], row["at_ms"], row["ended_ms"]) for row in rows}
    stamp = loops._stamp_ms
    day = lambda d: stamp(f"2027-01-{d}T08:00:00+00:00")  # noqa: E731
    assert found == {
        "Lives in Hamburg.": ("archived", day("04"), day("05")),
        "Lives in Berlin.": ("in_effect", day("05"), None),
        "Drinks coffee black.": ("archived", day("06"), day("07")),
        # Added before the lines read: known from its end alone, and dated there.
        "Works at night.": ("archived", day("08"), day("08")),
        "Uses vim.": ("archived", day("09"), day("09")),
        "Uses helix.": ("in_effect", day("09"), None),
    }
    assert len(rows) == len(found) == len({row["id"] for row in rows})
    # Why it was written stays with it after it ended.
    hamburg = next(row for row in rows if row["what"] == "Lives in Hamburg.")
    assert hamburg["source"]["evidence"] == "said on 04T08:00:00"


def test_an_added_entry_is_known_by_its_words_whatever_id_its_add_line_names() -> None:
    """The review passes the model's ``entry_id`` through on an add, but the notebook
    names the new entry after its words; the remove that ends it carries that name."""
    words = "The staging server is called orion."
    lines = [
        ledger_line("05T08:00:00", "remove", before=words, entry=notebook_identity(words)),
        ledger_line("04T08:00:00", "add", after=words, entry="e-the-model-made-up"),
    ]
    (row,) = loops.memory({"running": True, "ledger": lines}).entries
    assert (row["what"], row["state"]) == (words, "archived")
    assert row["ended_ms"] == loops._stamp_ms("2027-01-05T08:00:00+00:00")


def test_a_vault_memory_is_in_effect_only_while_the_vault_holds_it_current() -> None:
    rows = loops.memory(
        {
            "running": True,
            "memories": [
                {
                    "id": "m-new",
                    "text": "Lives in Berlin.",
                    "target": "user",
                    "recorded_at": "2027-01-12T08:00:00+00:00",
                    "current": True,
                    "ended_at": "2027-01-13T08:00:00+00:00",
                    "evidence": "moved to Berlin",
                },
                {
                    "id": "m-old",
                    "text": "Lives in Hamburg.",
                    "target": "user",
                    "recorded_at": "2027-01-02T08:00:00+00:00",
                    "current": False,
                    "ended_at": "2027-01-12T08:00:00+00:00",
                    "evidence": "I live in Hamburg",
                },
            ],
        }
    ).entries
    found = {row["id"]: row for row in rows}
    new, old = found["memory:m-new"], found["memory:m-old"]
    # A current memory has not ended, whatever its row carries.
    assert (new["state"], new["ended_ms"], new["ended_by"]) == ("in_effect", None, "")
    assert (old["state"], old["ended_ms"]) == (
        "archived",
        loops._stamp_ms("2027-01-12T08:00:00+00:00"),
    )
    assert old["at_ms"] == loops._stamp_ms("2027-01-02T08:00:00+00:00")
    assert old["source"]["evidence"] == "I live in Hamburg"


def test_the_head_counts_what_ended_since_the_last_look() -> None:
    """A change taken back, a build archived or a memory ended after the last look is news."""
    # c-back went into effect at NOW - 6 days + 3 and was taken back at NOW - 5 days.
    book = build(readers(), since_ms=NOW - 5 * DAY - 1, now_ms=NOW)
    assert book["since"]["changed"] == 3  # the build on trial, the setting in effect, c-back
    assert build(readers(), since_ms=NOW - 5 * DAY, now_ms=NOW)["since"]["changed"] == 2
    # The notebook entry about orion was removed at NOW - 6 days.
    assert build(readers(), since_ms=NOW - 6 * DAY - 1, now_ms=NOW)["since"]["learned"] == 4
    assert build(readers(), since_ms=NOW - 6 * DAY, now_ms=NOW)["since"]["learned"] == 3
    # An entry that ended keeps when it went into effect; its row shows when it ended.
    rows = by_id(build(readers(), now_ms=NOW))
    assert rows["self_improvement:c-back"]["at_ms"] == NOW - 6 * DAY + 3
    assert news_ms(rows["self_improvement:c-back"]) == NOW - 5 * DAY


def test_a_change_taken_back_keeps_why_what_was_expected_and_what_was_seen() -> None:
    answer = self_improvement_answer()
    back = {row["id"]: row for row in loops.self_improvement(answer).entries}[
        "self_improvement:c-back"
    ]
    assert back["state"] == "taken_back" and back["actions"] == {"take_back": None, "lock": None}
    assert back["what"] == "How many earlier turns recall reads."
    assert back["source"]["count"] == 140 and back["source"]["evidence"] == "cheaper on 12 tasks"
    assert back["expected"]["kind"] == "admitted" and back["expected"]["n"] == 140
    assert back["observed"] == {
        "measured": True,
        "kind": "check",
        "verdict": "reject",
        "n": 90,
        "diff": 0.4,
        "low": 0.3,
        "high": 0.5,
    }
    # The values it had, for the page's sentence, and who took it back: its gate, by itself.
    assert (back["facts"]["change"]["before"], back["facts"]["change"]["after"]) == (8, 4)
    assert (back["ended_ms"], back["ended_by"]) == (NOW - 5 * DAY, "assistant")

    def taken_back_by(actor: str | None) -> str:
        found = self_improvement_answer()
        row = found["taken_back"][0]
        if actor is None:
            del row["taken_back_by"]
        else:
            row["taken_back_by"] = actor
        return loops.self_improvement(found).entries[-1]["ended_by"]

    assert taken_back_by("owner") == "person"
    assert taken_back_by("trainer") == "assistant"
    assert taken_back_by(None) == ""  # a registry that does not say


def test_a_build_that_never_went_live_is_not_listed_and_an_ended_one_says_when() -> None:
    rows = by_id(build(readers(), now_ms=NOW))
    for never in ("b-retired", "b-dropped", "b-building", "b-failed"):
        assert f"self_build:{never}" not in rows
    undone = rows["self_build:b-undone"]
    assert (undone["state"], undone["ended_ms"]) == ("taken_back", NOW - 8 * DAY)
    assert rows["self_build:b-trial"]["ended_ms"] is None
    # A build kept again after it was archived is in effect: it has not ended.
    kept = loops.self_build(
        {"builds": [{"id": "k", "state": "kept", "trial_started_ms": NOW - DAY, "updated_ms": NOW}]}
    ).entries[0]
    assert (kept["state"], kept["ended_ms"]) == ("in_effect", None)


def test_the_same_words_in_two_notebooks_are_two_entries() -> None:
    """The notebook gives the same words the same id in USER.md, MEMORY.md and SOUL.md:
    an entry is known by its notebook and its id, so one never ends the other."""
    words = "Works on the Dodaios project."

    def line(ts: str, target: str, operation: str) -> dict[str, Any]:
        return {
            **ledger_line(ts, operation, **({"after": words} if operation == "add" else {})),
            "target": target,
            **(
                {}
                if operation == "add"
                else {"before": words, "entry_id": notebook_identity(words)}
            ),
        }

    # The ledger stamps whole seconds: one review adds the words to two notebooks at one time.
    lines = [  # newest first, as the ledger is read
        line("06T08:00:00", "user", "remove"),
        line("05T08:00:00", "soul", "add"),
        line("04T08:00:00", "user", "add"),
        line("04T08:00:00", "memory", "add"),
    ]
    rows = loops.memory({"running": True, "ledger": lines}).entries
    found = {row["facts"]["target"]: row for row in rows}
    assert sorted(found) == ["memory", "soul", "user"] and len(rows) == 3
    assert (found["memory"]["state"], found["memory"]["ended_ms"]) == ("in_effect", None)
    assert found["soul"]["state"] == "in_effect" and found["soul"]["kind"] == "note"
    assert (found["user"]["state"], found["user"]["ended_ms"]) == (
        "archived",
        loops._stamp_ms("2027-01-06T08:00:00+00:00"),
    )
    # Three entries, three ids: the page keeps one row per id.
    assert len({row["id"] for row in rows}) == 3


def test_the_book_knows_a_note_by_the_same_marks_the_loops_use() -> None:
    """Named in ``loops.py`` so the book adds nothing to the app's start; pinned here."""
    from dodaios.memory.vault import lessons
    from dodaios.rsi import adopt

    assert loops._HOW_TO == lessons.HOW_TO
    assert loops._NOTE_PREFIX == adopt.PREFIX
    assert loops._NOTE_SYNC == adopt.AUTHOR


def test_a_note_the_registry_keeps_is_listed_once_as_the_memorys() -> None:
    """Two tracks, never mixed: a how-to is the memory's note, written and ended there.

    The registry's entry for it (``rsi.adopt``) is not a second row: the note's
    row gets what only the registry keeps, its Undo and the requests it was shown in.
    """
    whole = by_id(build(readers(), since_ms=0, now_ms=NOW))
    notes = [row for row in whole.values() if "Quote paths" in (row["what"] or "")]
    assert [row["id"] for row in notes] == ["memory:m1"]
    assert all(row["loop"] != "self_improvement" or row["kind"] != "note" for row in whole.values())

    # Under the memory's pill it is the same row, Undo included; under Self-improvement's it is not.
    mine = by_id(build(readers(), loop="memory", now_ms=NOW))["memory:m1"]
    assert mine == whole["memory:m1"]
    assert "memory:m1" not in by_id(build(readers(), loop="self_improvement", now_ms=NOW))

    # Self-improvement unreadable: the note is still the memory's, without what the registry keeps.
    alone = by_id(build(readers(broken=loops.SELF_IMPROVEMENT), now_ms=NOW))["memory:m1"]
    assert alone["actions"]["take_back"] is None and alone["observed"] == {"measured": False}
    # The memory unreadable: its notes are missing with it, never moved to the other track.
    without = by_id(build(readers(broken=loops.MEMORY), now_ms=NOW))
    assert not [row for row in without.values() if row["kind"] == "note"]

    # A note the memory does not list (forgotten there) is not listed from the registry either.
    answer = self_improvement_answer()
    answer["overview"]["stack"][1]["target"] = "lesson:m-forgotten"
    read = loops.self_improvement(answer)
    assert "memory:m-forgotten" in read.lends and len(read.entries) == 2


def _ended_note(actor: str | None, *, current: bool = False) -> dict[str, Any]:
    """The how-to m1, ended in the memory at NOW - 2 days; its registry entry taken back
    by ``actor`` at NOW - 1 day (the registry's sync runs a night after the note ended)."""
    memory = memory_answer()
    note = memory["memories"][1]
    note.update(current=current, ended_at="2027-01-13T08:00:00+00:00")
    improvement = self_improvement_answer()
    row = improvement["overview"]["stack"].pop(1)
    row.update(state="reverted", taken_back_ms=NOW - DAY)
    if actor is not None:
        row["taken_back_by"] = actor
    improvement["taken_back"].append(row)
    found = build(
        {
            **dict.fromkeys(LOOPS),
            loops.MEMORY: lambda: loops.memory(memory),
            loops.SELF_IMPROVEMENT: lambda: loops.self_improvement(improvement),
        },
        now_ms=NOW,
    )
    return by_id(found)["memory:m1"]


def test_a_note_ended_says_who_took_it_back_and_never_names_the_registrys_sync() -> None:
    ended_ms = loops._stamp_ms("2027-01-13T08:00:00+00:00")
    # Taken back in Self-improvement (or from the book): by the person, or by the gate itself.
    by_person = _ended_note("owner")
    assert (by_person["state"], by_person["ended_by"]) == ("taken_back", "person")
    assert (_ended_note("gate")["state"], _ended_note("gate")["ended_by"]) == (
        "taken_back",
        "assistant",
    )
    # Its time is the memory's record of the end.
    assert by_person["ended_ms"] == ended_ms
    # Ended in the memory (the person ended or forgot it on the Memory page, or the
    # learner replaced it): the registry's sync only noticed a night later. Nobody is
    # named, and it is dated when the memory ended it, not when the sync ran.
    for actor in ("memory-learner", "", None):
        synced = _ended_note(actor)
        assert (synced["state"], synced["ended_by"], synced["ended_ms"]) == (
            "archived",
            "",
            ended_ms,
        )
        assert synced["actions"]["take_back"] is None
    # The memory holds it current: in effect, whatever the registry's entry says.
    held = _ended_note("owner", current=True)
    assert (held["state"], held["ended_ms"], held["ended_by"]) == ("in_effect", None, "")


def test_a_note_ended_in_the_memory_before_the_registrys_sync_offers_no_take_back() -> None:
    """Until the registry's sync runs, its entry for a note the memory ended is still
    in effect, with its Undo. The note has ended: there is nothing left to take back."""
    memory = memory_answer()
    memory["memories"][1].update(current=False, ended_at="2027-01-13T08:00:00+00:00")
    found = build(
        {
            **dict.fromkeys(LOOPS),
            loops.MEMORY: lambda: loops.memory(memory),
            loops.SELF_IMPROVEMENT: lambda: loops.self_improvement(self_improvement_answer()),
        },
        now_ms=NOW,
    )
    note = by_id(found)["memory:m1"]
    assert (note["state"], note["ended_by"]) == ("archived", "")
    assert note["actions"]["take_back"] is None


def _beyond_the_window(
    asked: list[list[str]], *, holds: bool = True, fails: bool = False, **note: Any
) -> Any:
    """The memory read without the how-to m1, which lies past its window; the vault
    still holds it (unless ``holds`` is False: forgotten) and reads it by its id."""
    held = {**memory_answer()["memories"][1], **note}

    def read() -> LoopRead:
        answer = memory_answer()
        answer["memories"].pop(1)
        found = loops.memory(answer)

        def lookup(refs: list[str]) -> list[dict[str, Any]]:
            asked.append(refs)
            if fails:
                raise OSError("database disk image is malformed")
            return loops.vault_memories([held] if holds else [])

        found.lookup = lookup
        return found

    return read


def test_a_note_older_than_the_memorys_read_is_read_by_its_id_and_listed_once() -> None:
    """The memory reads only its newest rows, and a how-to stays in effect for months.
    What the registry keeps about it is never dropped: the memory reads the note by
    its id, and the book lists it once, as the memory's, as if it were in the window."""
    whole = build(readers(), since_ms=0, now_ms=NOW)
    asked: list[list[str]] = []
    beyond = {**readers(), loops.MEMORY: _beyond_the_window(asked)}
    found = build(beyond, since_ms=0, now_ms=NOW)
    # Only the note another loop keeps something about, and only because it was missing.
    assert asked == [["m1"]]
    assert found == whole
    note = by_id(found)["memory:m1"]
    assert note["actions"]["take_back"]["path"] == "/api/self-improvement/changes/c-note/undo"
    assert by_id(build(beyond, loop="memory", now_ms=NOW))["memory:m1"] == note

    # Listed by the memory's own read: nothing is read twice.
    asked.clear()
    listed = readers()
    listed[loops.MEMORY] = lambda: _with_lookup(loops.memory(memory_answer()), asked)
    assert build(listed, now_ms=NOW)["learned"]["total"] == whole["learned"]["total"]
    assert asked == []

    # Forgotten in the memory: not listed, and not listed from the registry either.
    gone = build({**readers(), loops.MEMORY: _beyond_the_window([], holds=False)}, now_ms=NOW)
    assert "memory:m1" not in by_id(gone)
    assert not [row for row in by_id(gone).values() if row["kind"] == "note"]

    # A read by id that fails is a memory that could not be read, named as such.
    failed = build({**readers(), loops.MEMORY: _beyond_the_window([], fails=True)}, now_ms=NOW)
    assert failed["unreadable"] == [loops.MEMORY]
    assert not [row for row in by_id(failed).values() if row["loop"] == loops.MEMORY]
    assert any(row["loop"] == loops.SELF_IMPROVEMENT for row in by_id(failed).values())


def _with_lookup(read: LoopRead, asked: list[list[str]]) -> LoopRead:
    def lookup(refs: list[str]) -> list[dict[str, Any]]:
        asked.append(refs)
        return []

    read.lookup = lookup
    return read


def test_a_note_the_registry_only_saw_end_is_not_read_by_its_id() -> None:
    """The registry's sync closing the entry of a note gone from the memory kept
    nothing about it: past the memory's window it is like any other memory there."""
    asked: list[list[str]] = []
    improvement = self_improvement_answer()
    row = improvement["overview"]["stack"].pop(1)
    row.update(state="reverted", taken_back_ms=NOW - DAY, taken_back_by="memory-learner")
    improvement["taken_back"].append(row)
    found = build(
        {
            **readers(),
            loops.MEMORY: _beyond_the_window(asked),
            loops.SELF_IMPROVEMENT: lambda: loops.self_improvement(improvement),
        },
        now_ms=NOW,
    )
    assert asked == [] and "memory:m1" not in by_id(found)
    # Taken back by the person there: read by its id, and it says so.
    row["taken_back_by"] = "owner"
    ended = {"current": False, "ended_at": "2027-01-13T08:00:00+00:00"}
    found = build(
        {
            **readers(),
            loops.MEMORY: _beyond_the_window(asked, **ended),
            loops.SELF_IMPROVEMENT: lambda: loops.self_improvement(improvement),
        },
        now_ms=NOW,
    )
    note = by_id(found)["memory:m1"]
    assert asked == [["m1"]]
    assert (note["state"], note["ended_by"]) == ("taken_back", "person")
    assert note["ended_ms"] == loops._stamp_ms(ended["ended_at"])


def test_the_lists_read_newest_first_by_the_time_each_row_shows() -> None:
    """A row shows when it began, or when it ended if that came later, and the
    lists are ordered and paged by that time, so they read newest first."""
    answer = {
        "status": {},
        "builds": [
            {
                "id": "b-new",
                "kind": "skill",
                "state": "trial",
                "title": "new",
                "trial_started_ms": NOW - 3 * DAY,
                "undoable": True,
            },
            # On trial long ago, archived yesterday: its row says yesterday.
            {
                "id": "b-old",
                "kind": "skill",
                "state": "archived",
                "title": "old",
                "trial_started_ms": NOW - 10 * DAY,
                "updated_ms": NOW - DAY,
            },
            {
                "id": "b-mid",
                "kind": "skill",
                "state": "kept",
                "title": "mid",
                "trial_started_ms": NOW - 5 * DAY,
                "updated_ms": NOW - 2 * DAY,
            },
        ],
    }
    only = {**dict.fromkeys(LOOPS), loops.SELF_BUILD: lambda: loops.self_build(answer)}
    page = build(only, now_ms=NOW)["changed"]
    assert [row["id"] for row in page["entries"]] == [
        "self_build:b-old",
        "self_build:b-new",
        "self_build:b-mid",
    ]
    assert page["entries"][0]["at_ms"] == NOW - 10 * DAY  # when it began stays with it
    # Paged by the same time: one per page, none lost, none twice.
    seen: list[str] = []
    cursors: list[int] = []
    before = None
    for _ in range(10):  # a cursor that never moves on fails, never hangs
        page = build(only, track="changed", before_ms=before, limit=1, now_ms=NOW)["changed"]
        seen += [row["id"] for row in page["entries"]]
        before = page["next_before_ms"]
        if before is None:
            break
        cursors.append(before)
    else:
        pytest.fail("paging never ended")
    assert seen == ["self_build:b-old", "self_build:b-new", "self_build:b-mid"]
    assert cursors == [NOW - DAY, NOW - 3 * DAY]

    # Two entries that ended at one instant are never split between two pages,
    # whenever each of them began.
    twin = {**answer["builds"][1], "id": "b-twin", "trial_started_ms": NOW - 8 * DAY}
    answer["builds"].append(twin)
    first = build(only, track="changed", limit=1, now_ms=NOW)["changed"]
    assert [row["id"] for row in first["entries"]] == ["self_build:b-old", "self_build:b-twin"]
    assert first["next_before_ms"] == NOW - DAY


def test_an_entry_that_ended_before_it_was_learned_reads_at_when_it_was_learned() -> None:
    """The vault can learn a fact together with an end already past ("worked at Acme
    until 2020"). Its row shows when it was learned, and it is ordered, paged and
    counted since the last look by that time, never by the earlier end."""
    answer = {**memory_answer(), "ledger": []}
    acme = {
        "id": "m-acme",
        "text": "Worked at Acme until 2020.",
        "target": "user",
        "recorded_at": "2027-01-12T08:00:00+00:00",
        "current": False,
        "ended_at": "2020-01-01T00:00:00+00:00",
    }
    answer["memories"].append(acme)
    only = {**dict.fromkeys(LOOPS), loops.MEMORY: lambda: loops.memory(answer)}
    learned = loops._stamp_ms(acme["recorded_at"])
    first = build(only, track="learned", limit=1, since_ms=learned - 1, now_ms=NOW)
    (row,) = first["learned"]["entries"]
    assert (row["id"], row["state"]) == ("memory:m-acme", "archived")
    assert row["ended_ms"] == loops._stamp_ms(acme["ended_at"]) < row["at_ms"]
    assert news_ms(row) == learned
    assert first["learned"]["next_before_ms"] == learned
    assert first["since"]["learned"] == 1


def test_an_entry_in_effect_has_not_ended_whatever_its_loop_passes() -> None:
    from dodaios.learning_book.entries import entry

    def made(state: str) -> dict[str, Any]:
        return entry(
            loop="memory",
            section="agent-instructions",
            ref="r",
            track="learned",
            kind="memory",
            what="x",
            at_ms=NOW - DAY,
            state=state,
            ended_ms=NOW,
            ended_by="person",
        )

    for state in ("in_effect", "on_trial", "locked"):
        assert (made(state)["ended_ms"], made(state)["ended_by"]) == (None, "")
    assert (made("archived")["ended_ms"], made("archived")["ended_by"]) == (NOW, "person")
