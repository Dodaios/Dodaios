"""``ChunkedBackend.get``: which backend entries it reads, in which order, and what it answers.

The same expectations hold before and after the rewrite of the bank branch that made the
type checker happy: every piece is read, in index order, before a missing one is reported.
Everything is in memory and the values are made up.
"""

from __future__ import annotations

import pytest

from dodaios.marketplace.token_store import ChunkedBackend

KEY = "plugin_p_tokens"
BANK_HEAD = "\x00JCH2\x000:3"
LEGACY_HEAD = "\x00JCHUNKS\x003"


class Recording:
    def __init__(self, entries: dict[str, str], fail_on: str | None = None) -> None:
        self.entries = entries
        self.fail_on = fail_on
        self.reads: list[str] = []

    def get(self, key: str) -> str | None:
        self.reads.append(key)
        if key == self.fail_on:
            raise RuntimeError("fake backend read failure")
        return self.entries.get(key)

    def set(self, key: str, value: str) -> None:
        raise AssertionError("get must not write")

    def delete(self, key: str) -> None:
        raise AssertionError("get must not delete")


def _bank(pieces: dict[int, str], head: str = BANK_HEAD) -> dict[str, str]:
    entries = {KEY: head}
    entries.update({f"{KEY}__b0_{i}": piece for i, piece in pieces.items()})
    return entries


def _legacy(pieces: dict[int, str]) -> dict[str, str]:
    entries = {KEY: LEGACY_HEAD}
    entries.update({f"{KEY}__{i}": piece for i, piece in pieces.items()})
    return entries


def _outcome(backend: Recording) -> tuple[str, str | None]:
    try:
        return "value", ChunkedBackend(backend).get(KEY)
    except RuntimeError as exc:
        return "RuntimeError", str(exc)


BANK_READS = [KEY, f"{KEY}__b0_0", f"{KEY}__b0_1", f"{KEY}__b0_2"]
LEGACY_READS = [KEY, f"{KEY}__0", f"{KEY}__1", f"{KEY}__2"]
MISSING = ("RuntimeError", "Incomplete token storage generation")
FAILED = ("RuntimeError", "fake backend read failure")
LEGACY_MISSING_1 = ("RuntimeError", "missing chunk 1/3 for 'plugin_p_tokens'")
LEGACY_MISSING_0 = ("RuntimeError", "missing chunk 0/3 for 'plugin_p_tokens'")
BAD_MANIFEST = ("RuntimeError", "Invalid token storage manifest")


@pytest.mark.parametrize(
    "entries,fail_on,reads,expected",
    [
        (_bank({0: "a", 1: "b", 2: "c"}), None, BANK_READS, ("value", "abc")),
        (_bank({1: "b", 2: "c"}), None, BANK_READS, MISSING),
        (_bank({0: "a", 2: "c"}), None, BANK_READS, MISSING),
        (_bank({0: "a", 1: "b"}), None, BANK_READS, MISSING),
        (_bank({}), None, BANK_READS, MISSING),
        (_bank({0: "", 1: "b", 2: ""}), None, BANK_READS, ("value", "b")),
        (_bank({0: "", 1: "", 2: ""}), None, BANK_READS, ("value", "")),
        (_bank({0: "a", 1: "b", 2: "c"}), KEY, [KEY], FAILED),
        (
            _bank({0: "a", 1: "b", 2: "c"}),
            f"{KEY}__b0_0",
            BANK_READS[:2],
            FAILED,
        ),
        (
            _bank({0: "a", 1: "b", 2: "c"}),
            f"{KEY}__b0_1",
            BANK_READS[:3],
            FAILED,
        ),
        (
            _bank({0: "a", 1: "b", 2: "c"}),
            f"{KEY}__b0_2",
            BANK_READS,
            FAILED,
        ),
        # a manifest cannot name zero pieces, and a bad one is refused before any piece is read
        (_bank({}, "\x00JCH2\x000:0"), None, [KEY], BAD_MANIFEST),
        (_bank({}, "\x00JCH2\x002:1"), None, [KEY], BAD_MANIFEST),
        # the older layout keeps its own branch, with its own errors
        (_legacy({0: "a", 1: "b", 2: "c"}), None, LEGACY_READS, ("value", "abc")),
        (_legacy({0: "a", 2: "c"}), None, LEGACY_READS[:3], LEGACY_MISSING_1),
        (_legacy({1: "b", 2: "c"}), None, LEGACY_READS[:2], LEGACY_MISSING_0),
        # a bare value and an absent key are one read
        ({KEY: "plain"}, None, [KEY], ("value", "plain")),
        ({}, None, [KEY], ("value", None)),
    ],
    ids=[
        "complete", "missing_first", "missing_middle", "missing_last", "none_present",
        "empty_pieces_mixed", "all_empty_pieces", "error_on_head", "error_on_first",
        "error_on_middle", "error_on_last", "zero_pieces_refused", "bad_bank_refused",
        "legacy_complete", "legacy_missing_middle", "legacy_missing_first", "plain", "absent",
    ],
)  # fmt: skip
def test_reads_order_and_result(entries, fail_on, reads, expected) -> None:
    backend = Recording(entries, fail_on)
    assert _outcome(backend) == expected
    assert backend.reads == reads
