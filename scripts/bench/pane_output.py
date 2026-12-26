#!/usr/bin/env python
"""Event-loop cost of twenty panes repainting their spinners (ADR-0049, item 15).

Each pane receives an Ink-style spinner frame (cursor up, rewrite the status
row and the prompt box) ``--rate`` times a second for ``--seconds``, through
the same steps the pane's output callback takes in
``dodaios.agentic_ide.session``: the readable screen, the replay buffer, the
terminal question watch, the background settle, and a viewer. A worker thread
reads every pane's tail once a second, like the state poll.

Two modes are measured:

* ``inline`` — every chunk is replayed onto both emulators on the loop as it
  arrives (what the callback did before item 15);
* ``batched`` — chunks are queued and replayed in one batch per pane at most
  ``SETTLE_DELAY_S`` later, on the settle worker (item 15).

Reported per mode: CPU seconds spent on the event-loop thread, CPU seconds of
the whole process, and the loop's lag (how late a 10 ms timer fires, p50/p99/
max). The screens of both modes are compared at the end: they must match.

Usage:
    python scripts/bench/pane_output.py
    python scripts/bench/pane_output.py --panes 20 --rate 10 --seconds 10
"""

from __future__ import annotations

import argparse
import asyncio
import statistics
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from dodaios.agentic_ide.pane_state import Terminal  # noqa: E402
from dodaios.agentic_ide.screen_settle import settle_now, settle_soon  # noqa: E402

_SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


def _frame(tick: int) -> str:
    """One repaint of an agent's status row and prompt box (~350 bytes)."""
    return (
        "\x1b[?2026h\x1b[3A\x1b[2K\r\x1b[38;5;214m"
        + _SPINNER[tick % len(_SPINNER)]
        + "\x1b[39m \x1b[1mThinking…\x1b[22m \x1b[2m("
        + str(tick // 10)
        + "s · esc to interrupt)\x1b[22m\r\n\x1b[2K\x1b[38;5;244m╭"
        + "─" * 96
        + "╮\x1b[39m\r\n\x1b[2K\x1b[38;5;244m│\x1b[39m > "
        + " " * 93
        + "\x1b[38;5;244m│\x1b[39m\r\n\x1b[?2026l"
    )


def _pane(index: int) -> Terminal:
    return Terminal(
        key=f"t{index}", name=f"T{index}", agent="claude", display_name="Agent", index=index
    )


async def _viewer(_text: str) -> None:
    return None


async def _output(term: Terminal, text: str, *, inline: bool) -> None:
    """The steps of the pane's output callback, minus the session bookkeeping."""
    term.transcript.feed(text)
    term.replay.feed(text)
    term.last_output_at = time.time()
    term.terminal_queries.feed(text, term.last_output_at)
    if inline:
        settle_now(term)
    else:
        settle_soon(term)
    term.output_seen.set()
    await _viewer(text)


async def _drive(term: Terminal, rate: float, seconds: float, inline: bool) -> None:
    interval = 1.0 / rate
    for tick in range(int(rate * seconds)):
        await _output(term, _frame(tick), inline=inline)
        await asyncio.sleep(interval)


async def _lag_probe(stop: asyncio.Event, lags: list[float]) -> None:
    while not stop.is_set():
        before = time.perf_counter()
        await asyncio.sleep(0.01)
        lags.append(time.perf_counter() - before - 0.01)


async def _poll_reads(panes: list[Terminal], stop: asyncio.Event) -> None:
    def read_all() -> None:
        for term in panes:
            term.transcript.tail(20)

    while not stop.is_set():
        await asyncio.to_thread(read_all)
        await asyncio.sleep(1.0)


async def _run(mode: str, panes: int, rate: float, seconds: float) -> dict[str, Any]:
    terms = [_pane(i) for i in range(panes)]
    for term in terms:
        term.transcript.resize(100, 30)
        term.replay.resize(100, 30)
    stop = asyncio.Event()
    lags: list[float] = []
    probe = asyncio.create_task(_lag_probe(stop, lags))
    reads = asyncio.create_task(_poll_reads(terms, stop))
    loop_cpu = time.thread_time()
    proc_cpu = time.process_time()
    await asyncio.gather(*(_drive(t, rate, seconds, mode == "inline") for t in terms))
    loop_cpu = time.thread_time() - loop_cpu
    proc_cpu = time.process_time() - proc_cpu
    stop.set()
    await asyncio.gather(probe, reads)
    lags.sort()
    return {
        "mode": mode,
        "loop_cpu_s": loop_cpu,
        "process_cpu_s": proc_cpu,
        "lag_p50_ms": statistics.median(lags) * 1e3,
        "lag_p99_ms": lags[int(len(lags) * 0.99)] * 1e3,
        "lag_max_ms": lags[-1] * 1e3,
        "screens": [(t.transcript.lines(), t.replay.text()) for t in terms],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--panes", type=int, default=20)
    parser.add_argument("--rate", type=float, default=10.0, help="frames per second per pane")
    parser.add_argument("--seconds", type=float, default=5.0)
    args = parser.parse_args()
    results = [
        asyncio.run(_run(mode, args.panes, args.rate, args.seconds))
        for mode in ("inline", "batched")
    ]
    print(f"{args.panes} panes x {args.rate:g} frames/s x {args.seconds:g} s")
    for row in results:
        print(
            f"{row['mode']:>8}: loop CPU {row['loop_cpu_s']:.3f} s"
            f" ({row['loop_cpu_s'] / args.seconds:.1%} of the loop), process CPU"
            f" {row['process_cpu_s']:.3f} s, lag p50 {row['lag_p50_ms']:.2f} ms"
            f" p99 {row['lag_p99_ms']:.2f} ms max {row['lag_max_ms']:.2f} ms"
        )
    same = all(
        inline[0] == batched[0] and inline[1] == batched[1]
        for inline, batched in zip(results[0]["screens"], results[1]["screens"], strict=True)
    )
    print("screens identical in both modes:", same)
    return 0 if same else 1


if __name__ == "__main__":
    raise SystemExit(main())
