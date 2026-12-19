"""A live observer must distinguish an append from a different transcript."""

import os
from types import SimpleNamespace

import pytest

from dodaios.agent_chat import subagent_transcripts as reader


@pytest.mark.parametrize("platform", ["nt", "posix"])
def test_observer_compares_the_same_clock_for_the_folder_and_open_handle(monkeypatch, platform):
    monkeypatch.setattr(reader, "os", SimpleNamespace(name=platform))
    fields = dict(st_dev=11, st_ino=13, st_mtime_ns=41, st_size=512, st_birthtime_ns=17)
    directory = SimpleNamespace(st_ctime_ns=17, **fields)
    handle = SimpleNamespace(st_ctime_ns=37, **fields)
    stamp = reader._stamp(directory)
    assert (stamp == reader._stamp(handle)) is (platform == "nt")
    for field in ("st_dev", "st_ino", "st_mtime_ns", "st_size"):
        changed = SimpleNamespace(**{**vars(directory), field: 999})
        assert reader._stamp(changed) != stamp
    replaced = SimpleNamespace(**{**vars(directory), "st_birthtime_ns": 29})
    assert (reader._stamp(replaced) != stamp) is (platform == "nt")
    del directory.st_birthtime_ns
    assert reader._stamp(directory) == stamp


def test_real_observer_snapshot_agrees_after_a_second_write(tmp_path):
    path = tmp_path / "activity.jsonl"
    path.write_bytes(b"{}\n")
    with path.open("ab") as stream:
        stream.write(b'{"ordinal":2}\n')
    with path.open("rb") as stream:
        snapshot = reader._stamp(path.stat())
        assert snapshot[2:] == reader._stamp(os.fstat(stream.fileno()))[2:]
    path.write_bytes(b'{"ordinal":3}\n')
    assert reader._stamp(path.stat()) != snapshot
