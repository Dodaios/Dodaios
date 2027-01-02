"""The harness itself: one seed is one world, nothing leaks out, the truth is as planted."""

from __future__ import annotations

import asyncio
import os
import socket
import subprocess
import sys
import time

import pytest

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.folio import builder
from dodaios.folio.choice import Choice
from dodaios.folio.context import BuildError
from dodaios.folio.store import Project, Proposal
from tests.folio_world import worlds
from tests.folio_world.clock import EPOCH_MS, SimClock, SimIds, WorldLeak, sealed
from tests.folio_world.driver import STEP_MS, Outage, Plan, World, production, prompt_lists
from tests.folio_world.truth import (
    DECAY_FLOOR,
    DECAY_TOP,
    LEARN_FROM,
    LEARN_STEP,
    LEARN_TO,
    MASTERED,
    NOISE,
    CellSpec,
    Truth,
)
from tests.folio_world.workshop import Change, Workshop


def _small(seed: int) -> Plan:
    plan = worlds.busy_life(seed)
    return Plan(
        projects=plan.projects,
        seed=seed,
        steps=60,
        corrected_share=plan.corrected_share,
        closed_share=plan.closed_share,
        seal_every=plan.seal_every,
        discard_every=plan.discard_every,
        outages=(Outage(20, 30),),
    )


def test_one_seed_is_one_world() -> None:
    """Run afresh, the same seed gives the same world byte for byte; another seed another."""
    first = World(_small(7)).run().digest()
    assert World(_small(7)).run().digest() == first
    assert World(_small(8)).run().digest() != first


def test_the_world_runs_on_its_own_clock() -> None:
    trace = World(_small(3)).run()
    assert trace.moments[0] >= EPOCH_MS
    gaps = [b - a for a, b in zip(trace.moments, trace.moments[1:], strict=False)]
    # Every reading of the clock moves it by a millisecond; a step moves it by STEP_MS.
    assert all(STEP_MS <= gap < STEP_MS + 10_000 for gap in gaps)


def test_the_seal_stops_sleeping_and_the_network() -> None:
    clock, ids = SimClock(EPOCH_MS), SimIds()
    real_sleep = time.sleep
    with sealed(clock, ids) as seal:
        with pytest.raises(WorldLeak):
            time.sleep(0.01)
        with pytest.raises(WorldLeak):
            socket.getaddrinfo("example.org", 443)
        with pytest.raises(WorldLeak):
            asyncio.run(asyncio.sleep(0.01))
    assert time.sleep is real_sleep
    assert len(seal.leaks) == 3


def test_the_seal_stops_processes() -> None:
    """No git, no test command and no coding CLI starts while the world runs."""
    real_popen, real_system = subprocess.Popen, os.system
    with sealed(SimClock(EPOCH_MS), SimIds()) as seal:
        with pytest.raises(WorldLeak):
            subprocess.run(
                [sys.executable, "-c", "pass"], check=False, creationflags=NO_WINDOW_CREATIONFLAGS
            )
        with pytest.raises(WorldLeak):
            os.system("exit 0")  # noqa: S605 - never runs: the seal refuses it
    assert subprocess.Popen is real_popen and os.system is real_system
    assert len(seal.leaks) == 2


def test_the_workshop_answers_only_what_a_run_asks_of_git() -> None:
    """A worktree is made once, read only after the agent worked in it, and removed once;
    git is asked nothing but the commit a worktree is at."""
    with sealed(SimClock(EPOCH_MS), SimIds()) as seal:
        shop = Workshop(seal)
        made = shop.make("/p", "folio/a", "main")
        path = made["worktree"]
        with pytest.raises(BuildError):
            shop.make("/p", "folio/a", "main")
        with pytest.raises(WorldLeak):
            shop.collect(path, "folio/a", made["base_sha"], "fix: a")
        shop.trees[path] = Change(files=("src/a.py",), named=("pytest tests/test_a.py",))
        assert shop.collect(path, "folio/a", made["base_sha"], "fix: a") == ["src/a.py"]
        assert shop.run_command(["pytest", "tests/test_a.py"], path, timeout=1)[0] == "passed"
        assert shop.head(["rev-parse", "HEAD"], path)
        with pytest.raises(WorldLeak):
            shop.head(["push", "origin"], path)
        assert shop.remove("/p", path, "folio/a")
        with pytest.raises(WorldLeak):
            shop.remove("/p", path, "folio/a")
        assert len(seal.leaks) == 3
        seal.leaks.clear()


def test_the_world_reads_the_prompt_as_the_agent_gets_it() -> None:
    """The warnings, established entries and kept checks the world reads from a prompt are
    exactly the lists ``builder.compose_prompt`` was given, whatever the task text holds."""
    proposal = Proposal(
        id="p",
        project="k",
        source="issue",
        kind="fix",
        title="t",
        prompt="Do this:\n- one\n- two",
    )
    lists = (["a warning", "- dash"], ["a fact"], ["pytest tests/test_a.py", "ruff check src"])
    prompt = builder.compose_prompt(
        proposal=proposal,
        project=Project(key="k", folder="/p"),
        worktree="/p/.worktrees/x",
        branch="x",
        base="main",
        host="local",
        mode=1,
        brief_text="- not a list of the three",
        lessons=lists[0],
        facts=lists[1],
        known_checks=lists[2],
        tests=["python -m pytest"],
    )
    assert prompt_lists(prompt) == tuple(tuple(items) for items in lists)
    bare = builder.compose_prompt(
        proposal=proposal,
        project=Project(key="k", folder="/p"),
        worktree="/p/.worktrees/x",
        branch="x",
        base="main",
        host="local",
        mode=1,
        brief_text="",
        lessons=[],
        facts=[],
        known_checks=[],
        tests=[],
    )
    assert prompt_lists(bare) == ((), (), ())


def test_a_swallowed_leak_still_fails_the_world() -> None:
    """A leak caught and ignored inside the world still fails the run at its end."""

    def sleepy(world: World) -> Choice | None:
        try:
            time.sleep(0.001)
        except WorldLeak:
            pass  # the code under test swallowing the error must not hide the leak
        return production(world)

    plan = Plan(projects={"main": worlds.grid(["noise"])}, seed=1, steps=2)
    with pytest.raises(WorldLeak):
        World(plan, sleepy).run()


def test_ids_and_moments_come_from_the_world() -> None:
    trace = World(Plan(projects={"main": worlds.grid(["noise"])}, seed=1, steps=3)).run()
    assert trace.starts
    assert all(len(start.run) == 12 and int(start.run, 16) > 0 for start in trace.starts)


def test_the_truth_is_as_planted() -> None:
    cells = [
        CellSpec("issue", "fix", 1, "learnable"),
        CellSpec("issue", "test", 1, "noise"),
        CellSpec("issue", "docs", 1, "mastered"),
        CellSpec("scout", "fix", 1, "decaying"),
        CellSpec("scout", "test", 1, "impossible"),
    ]
    truth = Truth(cells, seed=1)
    learn, noise, mastered, decay, never = (cell.key for cell in cells)
    assert truth.chance(learn) == pytest.approx(LEARN_FROM)
    truth.practise(learn)
    assert truth.chance(learn) == pytest.approx(LEARN_FROM + LEARN_STEP)
    for _ in range(20):
        truth.practise(learn)
    assert truth.chance(learn) == pytest.approx(LEARN_TO)
    assert truth.chance(noise) == NOISE and truth.chance(mastered) == MASTERED
    assert truth.chance(never) == 0.0
    assert truth.chance(decay) == pytest.approx(DECAY_TOP)
    for _ in range(1000):
        truth.rest(decay)
    assert truth.chance(decay) == pytest.approx(DECAY_FLOOR)
    truth.practise(decay)
    assert DECAY_FLOOR < truth.chance(decay) < DECAY_TOP
    assert truth.competence() == pytest.approx(sum(truth.chance(c.key) for c in cells) / 5)


def test_each_cell_has_its_own_luck() -> None:
    """The k-th run of a cell meets the same luck whatever ran before it elsewhere."""
    cells = [CellSpec("issue", "fix", 1, "noise"), CellSpec("issue", "test", 1, "noise")]
    one, two = Truth(cells, seed=5), Truth(cells, seed=5)
    for _ in range(7):
        one.luck(cells[1].key).random()
    assert [one.luck(cells[0].key).random() for _ in range(5)] == [
        two.luck(cells[0].key).random() for _ in range(5)
    ]


def test_two_cells_of_one_project_cannot_share_a_key() -> None:
    with pytest.raises(ValueError, match="share a key"):
        Truth(
            [CellSpec("issue", "fix", 1, "noise"), CellSpec("issue", "fix", 1, "mastered")], seed=1
        )


def test_the_frozen_rule_is_the_rule_on_main() -> None:
    """The frozen baseline is a copy of ``choice.py`` as it stood when the harness was
    written. Today Folio's rule must start exactly the same runs. #2346 replaces the rule
    on purpose: it deletes this test, and the frozen copy stays as the baseline."""
    for name in ("learn_or_noise", "busy_life"):
        own = [(s.step, s.proposal) for s in worlds.run(name, 1).starts]
        frozen = [(s.step, s.proposal) for s in worlds.run(name, 1, "frozen").starts]
        assert own == frozen, name


def test_the_facts_cache_never_serves_stale_rows() -> None:
    """The driver reads a project's history again only after a write to it; at every step
    what it serves is what ``folio.db`` holds."""
    served: list[bool] = []

    def honest(world: World) -> Choice | None:
        for key in world.names:
            served.append(world.folio._facts(key) == world._read_facts(key))
        return production(world)

    World(_small(4), honest).run()
    assert served and all(served)
