"""Everything learned survives an app update: every frozen state opens with today's code.

Each folder under ``tests/fixtures/rsi/upgrade/`` is the state of an
installation as an earlier version of the app left it (written by
``upgrade_fixture.py``, never regenerated). Today's code must open each one,
apply what it had learned, keep its history readable, and carry on from there.
A change to a kernel schema that breaks this fails here before it ships.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

import pytest

import dodaios
from dodaios.rsi import night as nights
from dodaios.rsi import params
from dodaios.rsi.bench import run
from dodaios.rsi.bench.model import Domain, Source, Split
from dodaios.rsi.bench.store import SCHEMA as BENCH_SCHEMA
from dodaios.rsi.bench.store import BenchStore
from dodaios.rsi.params.live import SCHEMA as PARAMS_SCHEMA
from dodaios.rsi.policy import Policy, PolicyStore
from dodaios.self_change import Draft, SelfChangeRegistry, State, Surface

from . import fakeworld, upgrade_fixture

STATES = sorted(
    (p.name for p in upgrade_fixture.ROOT.iterdir() if p.is_dir()),
    key=lambda name: int(name.removeprefix("v")),
)


def _manifest(name: str) -> dict[str, Any]:
    return json.loads((upgrade_fixture.ROOT / name / "manifest.json").read_text(encoding="utf-8"))


@pytest.fixture(params=STATES)
def home(request, tmp_path: Path, monkeypatch):
    """One frozen state, rebuilt in a scratch folder, with the made-up world running."""
    upgrade_fixture.restore(upgrade_fixture.ROOT / request.param, tmp_path)
    monkeypatch.setitem(run._RUNNERS, Domain.RECALL, fakeworld.scorer)
    yield tmp_path, _manifest(request.param)
    params.install(None)


def _shape(path: Path) -> tuple[int, dict[str, set[str]]]:
    """A file's schema version and its tables with their columns."""
    conn = sqlite3.connect(path)
    try:
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        names = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        tables = {
            name: {row[1] for row in conn.execute(f"PRAGMA table_info({name})")}
            for (name,) in names
        }
    finally:
        conn.close()
    return version, tables


def test_there_is_a_frozen_state_to_test_against() -> None:
    assert {"v1", "v2", "v3"} <= set(STATES)


def test_the_newest_frozen_state_has_todays_schema(tmp_path: Path) -> None:
    """A changed kernel schema needs a frozen state of its own, or nothing tests its update."""
    frozen, fresh = tmp_path / "frozen", tmp_path / "fresh"
    upgrade_fixture.restore(upgrade_fixture.ROOT / STATES[-1], frozen)
    store = params.install(fresh)
    try:
        registry = SelfChangeRegistry(fresh)
        registry.store.list(limit=1)  # its file is made on the first read
        registry.close()
        BenchStore(fresh / "bench.db").close()
        PolicyStore(fresh / "rsi.db").close()
    finally:
        params.release(store)
        params.install(None)
    for name in upgrade_fixture.FILES:
        assert _shape(frozen / name) == _shape(fresh / name), (
            f"the schema of {name} changed since {STATES[-1]}: freeze a new state with"
            f" python -m tests.unit.rsi.upgrade_fixture v{len(STATES) + 1}"
        )


def test_a_learned_coding_policy_still_applies(home) -> None:
    path, manifest = home
    store = PolicyStore(path / "rsi.db")
    try:
        for target, frozen in manifest.get("policies", {}).items():
            assert store.read(target) == frozen["text"]
            cell, _, slot = target.rpartition("#")
            policy = store.policy(cell, slot)
            # The id is how a run names its policy: the same policy must keep it.
            assert policy == Policy.from_text(frozen["text"]) and policy.id == frozen["id"]
    finally:
        store.close()


def test_what_was_learned_still_applies(home) -> None:
    path, manifest = home
    store = params.install(path)
    try:
        assert params.learned() == manifest["learned"]
        for name, value in manifest["learned"].items():
            assert params.get(name) == value
        assert all(entry.status in ("live", "restale") for entry in store.entries())
    finally:
        params.release(store)


def test_the_record_of_every_change_is_still_readable(home) -> None:
    path, manifest = home
    registry = SelfChangeRegistry(path)
    try:
        assert len(registry.store.list(limit=1000)) == manifest["changes"]
        stack = [
            {"id": c.id, "target": c.target, "state": c.state.value} for c in registry.learned()
        ]
        assert stack == manifest["stack"]
        for row in registry.stack():
            steps = [e["step"] for e in row["evidence"]]
            assert steps[0] == "admit" and row["since_ms"] > 0
            assert row["evidence"][0]["evidence"]["target"]["n"] > 0
            detail = registry.detail(row["id"])
            assert detail["before"] is not None and detail["after"] and detail["history"]
    finally:
        registry.close()


def _open_with_handlers(path: Path):
    registry = SelfChangeRegistry(path)
    store = params.install(path)
    policies = PolicyStore(path / "rsi.db")
    registry.register_handler(Surface.PARAMETER, store)
    registry.register_handler(Surface.CODING_POLICY, policies)
    return registry, store, policies


def test_the_persons_locks_still_hold(home) -> None:
    """A lock is part of what was learned about the person: an update never lifts it."""
    path, manifest = home
    registry, store, policies = _open_with_handlers(path)
    try:
        frozen = manifest.get("locks", [])  # a state from before locks has none
        assert registry.lock_snapshot().readable
        assert [
            {"surface": r["surface"], "target": r["target"]} for r in registry.locks()
        ] == frozen
        for lock in frozen:
            surface = Surface(lock["surface"])
            assert registry.is_locked(surface, lock["target"])
            text = (
                Policy(p_max=0).to_text()
                if surface is Surface.CODING_POLICY
                else params.text_for(params.INDEX.by_name(lock["target"]), 9)
            )
            target = lock["target"] + ("#candidate" if surface is Surface.CODING_POLICY else "")
            blocked = registry.propose(Draft(surface, target, text, author="tuner"))
            assert blocked.state is State.BLOCKED and blocked.note == "the person locked this"
        if frozen:
            assert (
                policies.read("fake-cell#active")
                == manifest["policies"]["fake-cell#active"]["text"]
            )
        # Lifting works, and then the target is free again.
        for lock in frozen:
            assert registry.unlock(Surface(lock["surface"]), lock["target"]) is True
        assert registry.locks() == []
    finally:
        registry.close()
        policies.close()
        params.release(store)


def _store_of_main(tmp_path: Path):
    """The registry's storage as the app on ``origin/main`` has it (the app before this change)."""
    import importlib.util
    import subprocess

    from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

    root = Path(__file__).resolve().parents[3]
    try:
        found = subprocess.run(
            ["git", "show", "origin/main:dodaios/self_change/store.py"],
            cwd=root,
            capture_output=True,
            check=True,
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("origin/main is not available here")
    source = tmp_path / "store_of_main.py"
    source.write_bytes(found.stdout)
    spec = importlib.util.spec_from_file_location("dodaios.self_change._store_of_main", source)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # a dataclass looks its own module up
    spec.loader.exec_module(module)
    return module


def test_an_older_app_still_opens_a_file_that_holds_locks(home, tmp_path_factory) -> None:
    """The storage code of ``origin/main`` (not today's) opens the file and reads its changes."""
    path, manifest = home
    registry, store, policies = _open_with_handlers(path)
    registry.locks()  # make sure the newer app has put its table in the file
    registry.close()
    policies.close()
    params.release(store)
    older = _store_of_main(tmp_path_factory.mktemp("older"))
    opened = older.ChangeStore(path / "self_changes.db")
    try:
        found = opened.list(limit=1000)
        assert len(found) == manifest["changes"]
        for change in found:
            assert opened.get(change.id) is not None
            opened.evidence(change.id)
            opened.history(change.id)
        with pytest.raises(sqlite3.IntegrityError, match="never deleted"):
            opened._db().execute("DELETE FROM changes")  # its own guards are untouched
    finally:
        opened.close()
    # Today's app still opens the same file afterwards, with its locks.
    again = SelfChangeRegistry(path)
    try:
        assert [r["target"] for r in again.locks()] == [
            lock["target"] for lock in manifest.get("locks", [])
        ]
    finally:
        again.close()


def test_nothing_the_frozen_older_file_has_is_gone_from_todays_file(tmp_path: Path) -> None:
    """The app before locks reads what its file had: every table and column is still there."""
    older = tmp_path / "older"
    upgrade_fixture.restore(upgrade_fixture.ROOT / "v2", older)
    frozen = _shape(older / "self_changes.db")[1]  # as the older app left it
    registry = SelfChangeRegistry(older)  # today's app opens, and grows, the file
    registry.locks()
    registry.close()
    opened = _shape(older / "self_changes.db")[1]
    for table, columns in frozen.items():
        assert table in opened and columns <= opened[table], table
    assert "locks" in opened and "locks" not in frozen


def test_the_benchmark_keeps_its_tasks_their_splits_and_its_history(home) -> None:
    path, manifest = home
    bench = BenchStore(path / "bench.db")
    try:
        assert not bench.readonly and bench.counts() == manifest["tasks"]
        made = {t.id: t.split for t in fakeworld.tasks(upgrade_fixture.TASKS)}
        for split in Split:
            for task in bench.tasks(Domain.RECALL, splits=(split,)):
                assert made[task.id] is split, "an update moved a task into another split"
        assert len(bench.series()) == manifest["series"]
        assert len(bench.nights()) == manifest["nights"]
        assert all(point["app"] == manifest["app"] for point in bench.series())
        # A state from before the parts were kept reads as having none.
        parts = manifest.get("parts", [{}] * manifest["series"])
        assert [point["parts"] for point in bench.series()] == parts
    finally:
        bench.close()
    raw = sqlite3.connect(path / "bench.db")
    assert raw.execute("PRAGMA user_version").fetchone()[0] == BENCH_SCHEMA.version
    raw.close()
    raw = sqlite3.connect(path / "params.db")
    assert raw.execute("PRAGMA user_version").fetchone()[0] == PARAMS_SCHEMA.version
    raw.close()


def test_the_loop_carries_on_from_the_frozen_state(home, monkeypatch) -> None:
    path, manifest = home
    store = params.install(path)
    registry = SelfChangeRegistry(path)
    registry.register_handler(Surface.PARAMETER, store)
    bench = BenchStore(path / "bench.db")
    night = nights.Night(
        registry, bench, lambda: {fakeworld.WORLD: object()}, sources=(Source.MADE,)
    )
    monkeypatch.setattr(dodaios, "__version__", "999.0.0")  # the app was updated since
    try:
        report = night.run()
        assert report.updated_from == manifest["app"] and report.app == "999.0.0"
        # After an update everything learned is checked again, and what still pays stays.
        checked = {row["target"]: row["outcome"] for row in report.settled}
        assert set(checked) == {entry["target"] for entry in manifest["stack"]}
        assert set(checked.values()) == {"kept"}
        assert params.learned().items() >= manifest["learned"].items()
        assert all(c.state in (State.LIVE, State.TRIAL) for c in registry.learned())
        latest = bench.series()[-1]
        assert latest["app"] == "999.0.0" and len(bench.nights()) == manifest["nights"] + 1
        # It can still be taken back to the exact value from before it was learned.
        first = registry.learned()[0]
        registry.rollback(first.id)
        assert params.get(first.target) == fakeworld.BLIND
    finally:
        registry.close()
        bench.close()
        params.release(store)


def test_a_frozen_state_is_never_regenerated(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="never regenerated"):
        upgrade_fixture.main("v1")
