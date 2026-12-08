"""Freeze what an installation has learned, so every later version can be tested against it.

``python -m tests.unit.rsi.upgrade_fixture v3`` builds a small installation on
the made-up world (:mod:`fakeworld`), lets it run three nights from a plainly
bad value, stores a coding policy, and writes its files as SQL text plus a
manifest of what it had learned into ``tests/fixtures/rsi/upgrade/v3/``.

Run it ONCE for a change of a kernel schema, with the next folder name, and
never regenerate a folder that is on main: the point of a frozen state is that
it was written by the code of its time. ``test_upgrade.py`` opens every frozen
state with today's code, and fails when the newest one lacks today's schema.

``lead_turns.db`` and ``verification.db`` are not part of it. They hold what a
learner works from, not what was learned, and a recorded lead turn is dropped
after 90 days, so a frozen one would be gone when the test opens it.
"""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import Any

import dodaios
from dodaios.rsi import night as nights
from dodaios.rsi import params
from dodaios.rsi.bench import run
from dodaios.rsi.bench.model import Domain, Source
from dodaios.rsi.policy import ACTIVE, Policy, PolicyStore, target_for
from dodaios.self_change import Surface

from . import fakeworld

ROOT = Path(__file__).resolve().parents[2] / "fixtures" / "rsi" / "upgrade"
FILES = ("params.db", "self_changes.db", "bench.db", "rsi.db")
#: A coding policy with every field except the text away from its default.
POLICY_TARGET = target_for("fake-cell", ACTIVE)
POLICY = Policy(p_max=1, evidence_wait_s=600, hold=True)
#: What the person locked before this state was frozen (``v3``): the cell of the policy, and
#: a parameter no night touches.
LOCKS = ((Surface.CODING_POLICY, "fake-cell"), (Surface.PARAMETER, "recall.fetch_factor"))
#: Enough tasks for the gate to decide (60 select, 36 guard), few enough for a small fixture.
TASKS = 240


def dump(path: Path) -> str:
    """A database as SQL text, with its schema version (``iterdump`` leaves that out)."""
    conn = sqlite3.connect(path)
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        lines = list(conn.iterdump())
    finally:
        conn.close()
    return "\n".join([*lines, f"PRAGMA user_version = {int(version)};", ""])


def restore(folder: Path, target: Path) -> None:
    """Rebuild the frozen files of ``folder`` in ``target`` (``v1`` has no ``rsi.db``)."""
    target.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        if not (folder / f"{name}.sql").exists():
            continue
        conn = sqlite3.connect(target / name)
        try:
            conn.executescript((folder / f"{name}.sql").read_text(encoding="utf-8"))
            conn.commit()
        finally:
            conn.close()


def build(home: Path) -> dict[str, Any]:
    """Three nights on the made-up world; returns the manifest of what was learned."""
    before = run._RUNNERS[Domain.RECALL]
    run._RUNNERS[Domain.RECALL] = fakeworld.scorer
    box = nights.sandbox(
        home,
        plant={fakeworld.SCORE: fakeworld.BLIND},
        tasks=fakeworld.tasks(TASKS),
        worlds={fakeworld.WORLD: object()},
        sources=(Source.MADE,),
    )
    try:
        for _ in range(3):
            box.night.run()
        policies = PolicyStore(home / "rsi.db")
        try:
            policies.write(POLICY_TARGET, POLICY.to_text())
            # The person's locks (v3): one on the cell of the policy, one on a setting that
            # was never learned, so the later nights of the other tests are not held back.
            box.registry.register_handler(Surface.CODING_POLICY, policies)
            for surface, target in LOCKS:
                box.registry.lock(surface, target)
        finally:
            policies.close()
        manifest = {
            "app": dodaios.__version__,
            "learned": params.learned(),
            "stack": [
                {"id": c.id, "target": c.target, "state": c.state.value}
                for c in box.registry.learned()
            ],
            "changes": len(box.registry.store.list(limit=1000)),
            "tasks": box.bench.counts(),
            "series": len(box.bench.series()),
            "parts": [point["parts"] for point in box.bench.series()],
            "policies": {POLICY_TARGET: {"id": POLICY.id, "text": POLICY.to_text()}},
            "nights": len(box.bench.nights()),
            "locks": [
                {"surface": row["surface"], "target": row["target"]} for row in box.registry.locks()
            ],
        }
    finally:
        box.close()
        run._RUNNERS[Domain.RECALL] = before
    return manifest


def main(name: str) -> None:
    folder = ROOT / name
    if folder.exists():
        raise SystemExit(f"{folder} exists: a frozen state is never regenerated")
    with tempfile.TemporaryDirectory() as raw:
        home = Path(raw)
        manifest = build(home)
        folder.mkdir(parents=True)
        for file in FILES:
            (folder / f"{file}.sql").write_text(dump(home / file), encoding="utf-8", newline="\n")
        text = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
        (folder / "manifest.json").write_text(text, encoding="utf-8", newline="\n")
    print(json.dumps(manifest, indent=2, sort_keys=True))


if __name__ == "__main__":
    main(sys.argv[1])
