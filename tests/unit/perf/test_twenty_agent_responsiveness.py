"""Twenty agents must not make the serving process slow (ADR-0049, item 17).

Drives the background sweep and the thread list over twenty simulated coding
agents and two hundred chat threads, built by the same code as
``scripts/bench/responsiveness.py``. The primary checks count file opens and
bytes read (exact, independent of machine speed); wall time is only checked
against a generous budget.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from scripts.bench import responsiveness as bench

#: Above task_state's 512 KB tail, so a full-tail re-read cannot hide as an increment.
TRANSCRIPT_BYTES = 640 * 1024
#: A warm 200-thread list is ~30 ms on a laptop. This only catches a disaster.
WARM_LIST_BUDGET_S = 2.0


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> bench.Environment:
    return bench.build_files(
        tmp_path_factory.mktemp("twenty-agents"), transcript_bytes=TRANSCRIPT_BYTES
    )


@pytest.fixture
def env(files: bench.Environment, monkeypatch: pytest.MonkeyPatch) -> Iterator[bench.Environment]:
    from dodaios import agent_accounts

    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(files.claude_home))
    monkeypatch.setenv("CODEX_HOME", str(files.codex_home))
    store_path = files.root / "home" / "agent_accounts.json"
    monkeypatch.setattr(agent_accounts, "_store_path", lambda: store_path)
    bench.prepare_account_store(files)
    bench.reset_module_caches()
    yield files
    bench.reset_module_caches()


def _ticks(env: bench.Environment, *, busy: bool, ticks: int = 3) -> bench.TickStats:
    registry, terms = bench.build_registry(env)

    async def drive() -> bench.TickStats:
        tick = bench.Tick(registry, terms)
        stats = await bench.measure_ticks(env, tick, ticks, busy=busy, rng=bench.seeded(3))
        # A sweep that saw no transcript would make every assertion below vacuous.
        assert tick.known() == len(terms)
        return stats

    return asyncio.run(drive())


def test_an_idle_tick_with_twenty_agents_reads_no_transcript(env: bench.Environment) -> None:
    stats = _ticks(env, busy=False)

    assert stats.transcript_opens_per_tick == 0
    assert stats.read_bytes_per_tick == 0
    assert stats.dir_scans_per_tick == 0


@pytest.mark.xfail(strict=False, reason="ADR-0049 items 1-2 pending")
def test_a_busy_tick_reads_about_what_the_agents_wrote(env: bench.Environment) -> None:
    stats = _ticks(env, busy=True)

    assert stats.appended_bytes_per_tick > 0
    # Each agent's new lines, plus one buffer of slack per file for re-syncing
    # to a line boundary. A tail re-read costs ~512 KB per agent instead.
    budget = 2 * stats.appended_bytes_per_tick + len(env.agents) * 16 * 1024
    assert stats.read_bytes_per_tick <= budget


@pytest.fixture
def thread_list(env: bench.Environment, tmp_path: Path) -> dict[str, Any]:
    store = bench.build_store(
        env, threads=bench.THREADS, events_per_thread=6, db_path=tmp_path / "chat.db"
    )
    return bench.measure_thread_list(env, store, warm_rounds=3)


def test_a_warm_thread_list_of_two_hundred_reads_no_transcript(
    thread_list: dict[str, Any],
) -> None:
    assert thread_list["threads"] == bench.THREADS
    assert thread_list["warm_transcript_opens_per_list"] == 0
    assert thread_list["warm_p50_ms"] / 1000 < WARM_LIST_BUDGET_S


@pytest.mark.xfail(strict=False, reason="ADR-0049 item 3 pending")
def test_a_warm_thread_list_reads_the_account_store_at_most_once(
    thread_list: dict[str, Any],
) -> None:
    assert thread_list["warm_account_store_opens_per_list"] <= 1


def test_the_io_counter_sees_bytes_read_through_path_open(tmp_path: Path) -> None:
    record = tmp_path / "record.jsonl"
    record.write_bytes(b"x" * 10_000)

    with bench.IoCounter([tmp_path]) as counter:
        with record.open("rb") as handle:
            handle.seek(4_000)
            handle.read()
        with record.open(encoding="utf-8") as handle:
            handle.readline()

    assert counter.opens == 2
    assert counter.bytes_read == 6_000 + 10_000


def test_a_moved_internal_api_fails_loudly() -> None:
    with pytest.raises(bench.BenchmarkApiError, match="lost parameter"):
        bench.require("dodaios.agentic_ide.task_state", "refresh", ("no_such_parameter",))
    with pytest.raises(bench.BenchmarkApiError, match="no longer exists"):
        bench.require("dodaios.agentic_ide.task_state", "no_such_function")
