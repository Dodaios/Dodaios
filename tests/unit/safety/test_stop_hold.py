"""The owner stop record: scopes, persistence across a restart, who may lift it."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from dodaios.safety.stop_hold import (
    StopHolds,
    blocking_for_job,
    refs_from_context,
    set_stop_holds,
    stop_holds,
)


def test_a_hold_survives_a_restart(tmp_path: Path) -> None:
    path = tmp_path / "holds.json"
    StopHolds(path).hold("routine", "t1", reason="not now", source="telegram")
    after_restart = StopHolds(path)  # a new process reads the same file
    hold = after_restart.blocking(routine="t1")
    assert hold is not None
    assert (hold.kind, hold.reason, hold.source) == ("routine", "not now", "telegram")


@pytest.mark.parametrize(
    ("kind", "ref", "query"),
    [
        ("job", "j1", {"job": "j1"}),
        ("routine", "t1", {"routine": "t1"}),
        ("trigger", "tr1", {"trigger": "tr1"}),
        ("agent", "ada", {"agent": "ada"}),
        ("session", "s1", {"session": "s1"}),
    ],
)
def test_each_scope_blocks_only_its_own_work(tmp_path: Path, kind: str, ref: str, query) -> None:
    holds = StopHolds(tmp_path / "h.json")
    holds.hold(kind, ref, reason="r")
    assert holds.blocking(**query) is not None
    assert holds.blocking() is None
    assert holds.blocking(job="other", routine="other", agent="other") is None


def test_everything_blocks_all_work_and_wins(tmp_path: Path) -> None:
    holds = StopHolds(tmp_path / "h.json")
    holds.hold("routine", "t1", reason="one")
    holds.hold("everything", reason="all")
    found = holds.blocking(routine="t1")
    assert found is not None and found.kind == "everything"
    assert holds.blocking(job="anything") is not None


def test_only_release_lifts_a_hold(tmp_path: Path) -> None:
    holds = StopHolds(tmp_path / "h.json")
    holds.hold("agent", "ada", reason="r")
    assert holds.hold("agent", "ada").reason == "r", "a refresh keeps the first reason"
    assert holds.release("agent", "ada") is not None
    assert holds.blocking(agent="ada") is None
    assert holds.release("agent", "ada") is None


def test_an_unreadable_record_does_not_lift_a_stop(tmp_path: Path) -> None:
    path = tmp_path / "h.json"
    holds = StopHolds(path)
    holds.hold("everything", reason="r")
    path.write_text("{ not json", encoding="utf-8")
    assert holds.blocking(job="x") is not None


def test_scope_needs_a_reference(tmp_path: Path) -> None:
    holds = StopHolds(tmp_path / "h.json")
    with pytest.raises(ValueError):
        holds.hold("routine", "")
    with pytest.raises(ValueError):
        holds.hold("planet", "x")


def test_refs_come_from_the_calling_layer() -> None:
    refs = refs_from_context({"task_id": "t1", "agent_id": "ada", "x": "y"})
    assert refs == {"routine": "t1", "agent": "ada"}


def test_a_repair_path_can_ask_before_touching_a_job() -> None:
    job = SimpleNamespace(id="j1", owner_session="s1", target="ada")
    assert blocking_for_job(job) is None
    stop_holds().hold("job", "j1", reason="owner stopped it")
    assert blocking_for_job(job) is not None
    stop_holds().release("job", "j1")
    stop_holds().hold("session", "s1", reason="r")
    assert blocking_for_job(job) is not None


def test_the_process_store_can_be_swapped(tmp_path: Path) -> None:
    own = StopHolds(tmp_path / "own.json")
    set_stop_holds(own)
    assert stop_holds() is own


@pytest.mark.parametrize(
    "text",
    [
        "", "\x00" * 40, '{"holds": [{"kind"', "{}", "[]", "null", '{"holds": 1}',
        '{"holds": [{"kind": "everything", "created_ms": "x"}]}',
    ],
)
def test_a_damaged_record_holds_until_the_owner_resumes(tmp_path: Path, text: str) -> None:
    path = tmp_path / "h.json"
    running = StopHolds(path)
    running.hold("everything", reason="owner said stop")
    path.write_text(text, encoding="utf-8")
    assert running.blocking(job="x") is not None
    restarted = StopHolds(path)
    assert restarted.blocking(job="x") is not None, "a restart must not lift it either"
    assert restarted.release("everything") is not None
    assert restarted.blocking(job="x") is None and StopHolds(path).blocking(job="x") is None


def test_a_record_that_cannot_be_reached_does_not_lift_a_stop(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "h.json"
    holds = StopHolds(path)
    holds.hold("everything", reason="r")
    real = Path.stat

    def refused(self: Path, **kwargs):
        if self == path:
            raise PermissionError(13, "denied", str(self))
        return real(self, **kwargs)

    monkeypatch.setattr(Path, "stat", refused)
    assert holds.blocking(job="x") is not None


def test_a_record_out_of_reach_for_a_moment_leaves_no_stop_behind(tmp_path: Path) -> None:
    folder = tmp_path / "safety"
    path = folder / "h.json"
    holds = StopHolds(path)
    assert holds.blocking(routine="r") is None
    folder.write_text("a file where the folder belongs", encoding="utf-8")
    assert holds.blocking(routine="r") is not None
    folder.unlink()
    assert holds.blocking(routine="r") is None
    holds.hold("routine", "r1")
    assert StopHolds(path).blocking(routine="r") is None
    assert StopHolds(path).blocking(routine="r1") is not None


def test_a_stop_pressed_while_the_record_is_out_of_reach_is_saved_later(tmp_path: Path) -> None:
    folder = tmp_path / "safety"
    path = folder / "h.json"
    folder.write_text("a file where the folder belongs", encoding="utf-8")
    holds = StopHolds(path)
    holds.hold("everything", reason="owner said stop")
    folder.unlink()
    assert (held := holds.blocking(job="x")) is not None and held.reason == "owner said stop"
    assert StopHolds(path).blocking(job="x") is not None, "and it survives a restart"


def test_a_drive_that_is_away_does_not_lift_a_stop(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "h.json"
    holds = StopHolds(path)
    holds.hold("routine", "r1", reason="r")

    def away(self: Path, *args, **kwargs):  # what Windows says of it: a missing file
        raise FileNotFoundError(2, "The system cannot find the path specified", str(self))

    with monkeypatch.context() as gone:
        gone.setattr(Path, "stat", away)
        gone.setattr(Path, "read_text", away)
        assert holds.blocking(routine="r1") is not None
        assert StopHolds(path).blocking(routine="r1") is not None
    assert holds.blocking(routine="r1") is not None and holds.blocking(routine="r2") is None


def test_a_stop_that_could_not_be_saved_is_saved_at_the_next_check(
    tmp_path: Path, monkeypatch
) -> None:
    path = tmp_path / "h.json"
    holds = StopHolds(path)
    holds.hold("routine", "r1", reason="r")

    def in_use(_src, dst):  # Windows, while another program has the record open
        raise PermissionError(13, "Access is denied", str(dst))

    with monkeypatch.context() as busy:
        busy.setattr("dodaios.safety.stop_hold.os.replace", in_use)
        holds.hold("everything", reason="owner said stop")
        assert holds.save_error
    assert holds.blocking(job="x") is not None and not holds.save_error
    assert StopHolds(path).blocking(job="x") is not None, "and it survives a restart"


def test_a_change_while_the_record_cannot_be_read_costs_no_other_stop(
    tmp_path: Path, monkeypatch
) -> None:
    path = tmp_path / "h.json"
    StopHolds(path).hold("agent", "a1", reason="r")
    StopHolds(path).hold("agent", "a2", reason="r")
    before = path.read_text(encoding="utf-8")
    real = Path.read_text

    def refused(self: Path, *args, **kwargs):
        if self == path:
            raise PermissionError(13, "locked", str(self))
        return real(self, *args, **kwargs)

    holds = StopHolds(path)
    with monkeypatch.context() as locked:
        locked.setattr(Path, "read_text", refused)
        holds.hold("routine", "r9")
        holds.release("agent", "a2")
        holds.release("everything")
        assert holds.save_error, "whoever presses the button has to learn it"
        assert holds.blocking(job="x") is not None, "what the record says is still unknown"
    assert path.read_text(encoding="utf-8") == before
    for store in (holds, StopHolds(path)):
        assert store.blocking(job="x") is None
        assert store.blocking(agent="a1") is not None
        assert store.blocking(agent="a2") is None
        assert store.blocking(routine="r9") is not None
    assert not holds.save_error


def test_no_record_is_no_stop(tmp_path: Path) -> None:
    assert StopHolds(tmp_path / "h.json").blocking(job="x") is None


async def test_a_check_that_fails_counts_as_held(monkeypatch) -> None:
    from dodaios.proactive.engine import _check_stop_held

    def broken(self, **_refs):
        raise RuntimeError("canary")

    monkeypatch.setattr(StopHolds, "blocking", broken)
    assert blocking_for_job(SimpleNamespace(id="j1", owner_session="", target="")) is not None
    assert _check_stop_held() is True
