"""The account store is parsed once per change, not once per lookup (ADR-0049, item 3).

A thread list asks for each row's account folder twice; parsing the JSON store
on every ask grew with the number of threads. These tests pin that repeated
lookups parse it once, that every write through this module is seen at once,
that an edit from outside (another process, a hand edit) is seen once the file
changes, and that a writer never mutates the copy readers share.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from dodaios import agent_accounts

_OLD = time.time() - 3600  # outside the "just written" window


@pytest.fixture(autouse=True)
def _isolated_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    monkeypatch.setattr(agent_accounts, "_store_path", lambda: tmp_path / "accounts.json")
    monkeypatch.setattr(agent_accounts, "_accounts_root", lambda: tmp_path / "dirs")
    monkeypatch.setattr(
        agent_accounts, "_native_dir", lambda platform: tmp_path / "native" / platform
    )
    agent_accounts._invalidate_store_cache()
    yield tmp_path
    agent_accounts._invalidate_store_cache()


def _age(path: Path, mtime: float = _OLD) -> None:
    os.utime(path, (mtime, mtime))


def _count_parses(monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    counts = {"parse": 0}
    real = agent_accounts._parse_store

    def counting(path: Path) -> dict[str, object]:
        counts["parse"] += 1
        return real(path)

    monkeypatch.setattr(agent_accounts, "_parse_store", counting)
    return counts


def test_repeated_lookups_parse_the_store_once(tmp_path, monkeypatch) -> None:
    work = agent_accounts.create_account("claude", "Work seat")
    agent_accounts.set_active("claude", work.id)
    _age(tmp_path / "accounts.json")
    counts = _count_parses(monkeypatch)

    for _ in range(50):
        assert agent_accounts.active_account("claude").id == work.id
        assert agent_accounts.config_dir_for("claude", work.id) == work.config_dir
        resolved = agent_accounts.resolve(work.id)
        assert resolved is not None and resolved.label == "Work seat"
    assert counts["parse"] == 1


def test_a_write_through_the_module_is_seen_at_once(tmp_path, monkeypatch) -> None:
    work = agent_accounts.create_account("claude", "Work seat")
    _age(tmp_path / "accounts.json")
    assert agent_accounts.active_account("claude").builtin

    agent_accounts.set_active("claude", work.id)
    assert agent_accounts.active_account("claude").id == work.id
    agent_accounts.rename_account(work.id, "Renamed seat")
    resolved = agent_accounts.resolve(work.id)
    assert resolved is not None and resolved.label == "Renamed seat"
    agent_accounts.set_auto_switch(enabled=False)
    assert agent_accounts.auto_switch().enabled is False


def test_an_outside_edit_is_seen_once_the_file_changes(tmp_path, monkeypatch) -> None:
    work = agent_accounts.create_account("claude", "Work seat")
    store = tmp_path / "accounts.json"
    _age(store)
    assert agent_accounts.active_account("claude").builtin

    document = json.loads(store.read_text(encoding="utf-8"))
    document["active"] = {"claude": work.id}
    store.write_text(json.dumps(document), encoding="utf-8")
    _age(store, _OLD + 60)  # another process wrote it: new mtime

    assert agent_accounts.active_account("claude").id == work.id


def test_a_store_written_just_now_is_not_cached(tmp_path, monkeypatch) -> None:
    agent_accounts.create_account("claude", "Work seat")
    counts = _count_parses(monkeypatch)
    # Its mtime is within the filesystem's timestamp granularity of a next
    # write that could keep the size, so a signature match proves nothing yet.
    agent_accounts.list_accounts("claude")
    agent_accounts.list_accounts("claude")
    assert counts["parse"] == 2


def test_writers_never_mutate_what_readers_share(tmp_path, monkeypatch) -> None:
    agent_accounts.create_account("claude", "Work seat")
    _age(tmp_path / "accounts.json")
    shared = agent_accounts._read_store()
    before = json.dumps(shared, sort_keys=True)

    private = agent_accounts._store_for_update()
    private["accounts"].append({"id": "x"})
    private["active"]["claude"] = "x"

    assert json.dumps(shared, sort_keys=True) == before
    assert agent_accounts._read_store() is shared


def test_a_missing_store_is_the_first_run_state_and_a_new_one_is_seen(
    tmp_path, monkeypatch
) -> None:
    assert [a.builtin for a in agent_accounts.list_accounts("claude")] == [True]
    assert [a.builtin for a in agent_accounts.list_accounts("claude")] == [True]
    work = agent_accounts.create_account("claude", "Work seat")
    assert work.id in {a.id for a in agent_accounts.list_accounts("claude")}
