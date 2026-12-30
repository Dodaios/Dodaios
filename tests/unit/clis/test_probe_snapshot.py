"""The CLI registry shows its last probe results at once after a restart."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.clis import probe_snapshot
from dodaios.clis.registry import CliToolRegistry
from dodaios.clis.spec import CliStatus
from dodaios.core import boot_queue


def _binary(tmp_path: Path, name: str = "tool", body: bytes = b"x") -> Path:
    path = tmp_path / name
    path.write_bytes(body)
    return path


def _ready(path: Path) -> CliStatus:
    return CliStatus(
        installed=True, version="1.2.3", binary_path=str(path), auth_status="connected"
    )


def test_round_trip_keeps_status_fields(tmp_path: Path) -> None:
    binary = _binary(tmp_path)
    snap = tmp_path / "cache" / "snap.json"
    probe_snapshot.save(snap, {"gh": _ready(binary), "gone": CliStatus()})
    loaded = probe_snapshot.load(snap)
    status, probed_at = loaded["gh"]
    assert (status.installed, status.version, status.auth_status) == (True, "1.2.3", "connected")
    assert status.binary_path == str(binary)
    assert probed_at > 0
    assert loaded["gone"][0].installed is False
    assert not list(snap.parent.glob("*.tmp"))


def test_changed_binary_is_not_trusted(tmp_path: Path) -> None:
    binary = _binary(tmp_path)
    snap = tmp_path / "snap.json"
    probe_snapshot.save(snap, {"gh": _ready(binary)})
    binary.write_bytes(b"a longer replacement")
    assert "gh" not in probe_snapshot.load(snap)
    binary.unlink()
    assert "gh" not in probe_snapshot.load(snap)


def test_only_status_fields_reach_the_file(tmp_path: Path) -> None:
    binary = _binary(tmp_path)
    snap = tmp_path / "snap.json"
    leaky = _ready(binary)
    leaky.error = "token=sk-secret-123"
    probe_snapshot.save(snap, {"gh": _ready(binary), "bad": leaky})
    raw = json.loads(snap.read_text(encoding="utf-8"))
    assert "sk-secret-123" not in snap.read_text(encoding="utf-8")
    assert "bad" not in raw["entries"]
    assert set(raw["entries"]["gh"]) == {
        "installed", "version", "binary_path", "auth_status", "probed_at", "size", "mtime_ns",
    }


def test_damaged_or_foreign_file_is_ignored(tmp_path: Path) -> None:
    snap = tmp_path / "snap.json"
    assert probe_snapshot.load(snap) == {}
    snap.write_text("{not json", encoding="utf-8")
    assert probe_snapshot.load(snap) == {}
    snap.write_text(json.dumps({"version": 99, "entries": {"a": {}}}), encoding="utf-8")
    assert probe_snapshot.load(snap) == {}


class _Prober:
    def __init__(self, results: dict[str, CliStatus]) -> None:
        self.results = results
        self.probed: list[str] = []

    async def probe_all(self, specs: list[Any]) -> dict[str, CliStatus]:
        self.probed = [s.name for s in specs]
        return {s.name: self.results[s.name] for s in specs}


def _registry(snap: Path, prober: _Prober) -> CliToolRegistry:
    return CliToolRegistry(prober=prober, snapshot_path=snap)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_restart_seeds_status_then_reprobes_stale_entries(tmp_path: Path) -> None:
    snap = tmp_path / "snap.json"
    first = _registry(snap, _Prober({}))
    names = list(first.catalog().all())
    binary = _binary(tmp_path)
    results = {n: CliStatus() for n in names}
    results["gh"] = _ready(binary)
    first._prober = _Prober(results)  # type: ignore[assignment]
    await first.bootstrap()
    assert snap.exists()

    # Restart: the old probe is a minute old, so it must be probed again.
    raw = json.loads(snap.read_text(encoding="utf-8"))
    raw["entries"]["gh"]["probed_at"] -= 3600
    snap.write_text(json.dumps(raw), encoding="utf-8")
    prober = _Prober(results)
    second = _registry(snap, prober)
    assert second.seed_from_snapshot() == len(names)
    assert second.status_of("gh").version == "1.2.3"  # type: ignore[union-attr]
    assert not second.is_bootstrapped()
    await second.bootstrap()
    assert "gh" in prober.probed


@pytest.mark.asyncio
async def test_young_unchanged_entries_skip_the_probe(tmp_path: Path) -> None:
    snap = tmp_path / "snap.json"
    first = _registry(snap, _Prober({}))
    names = list(first.catalog().all())
    results = {n: CliStatus() for n in names}
    first._prober = _Prober(results)  # type: ignore[assignment]
    await first.bootstrap()
    prober = _Prober(results)
    second = _registry(snap, prober)
    second.seed_from_snapshot()
    await second.bootstrap()
    assert prober.probed == []
    assert set(second.all_status()) == set(names)


@pytest.mark.asyncio
async def test_changed_binary_is_probed_again(tmp_path: Path) -> None:
    snap = tmp_path / "snap.json"
    first = _registry(snap, _Prober({}))
    names = list(first.catalog().all())
    binary = _binary(tmp_path)
    results = {n: CliStatus() for n in names}
    results["gh"] = _ready(binary)
    first._prober = _Prober(results)  # type: ignore[assignment]
    await first.bootstrap()
    binary.write_bytes(b"upgraded binary")
    os.utime(binary, ns=(1, 1))
    prober = _Prober(results)
    second = _registry(snap, prober)
    second.seed_from_snapshot()
    assert second.status_of("gh") is None
    await second.bootstrap()
    assert prober.probed == ["gh"]


@pytest.mark.asyncio
async def test_bootstrap_goes_through_the_boot_queue_at_a_late_priority(monkeypatch) -> None:

    seen: list[tuple[str, int]] = []
    real_run = boot_queue.run

    async def spy(name: str, work: Any, *, priority: int = boot_queue.NORMAL) -> Any:
        seen.append((name, priority))
        return await real_run(name, work, priority=priority)

    monkeypatch.setattr(boot_queue, "run", spy)
    done = asyncio.Event()
    order: list[str] = []

    async def bootstrap() -> None:
        order.append("bootstrap")
        done.set()

    registry = SimpleNamespace(
        bootstrap=bootstrap, seed_from_snapshot=lambda: order.append("seed")
    )
    from tests.unit.ui.web.test_registry_bootstrap_shutdown import society_shutdown_server

    server, _ = society_shutdown_server(None)
    server._cli_registry = registry
    server._schedule_registry_bootstraps()
    try:
        await asyncio.wait_for(done.wait(), 5)
    finally:
        await server._stop_registry_bootstraps()
        await boot_queue.reset_boot_queue_for_tests()
    assert order == ["seed", "bootstrap"]
    assert seen == [("cli-registry", boot_queue.LATER)]


@pytest.mark.skipif(os.name == "nt", reason="POSIX shell stub")
@pytest.mark.parametrize(
    "script",
    ['echo "alice@corp.example: context not found" >&2; exit 1', 'echo "alice@corp.example"'],
)
async def test_probe_output_never_becomes_a_version(tmp_path: Path, monkeypatch, script) -> None:
    from dodaios.clis.catalog import CliCatalog
    from dodaios.clis.prober import CliStatusProber, clear_probe_cache

    clear_probe_cache()
    stub = tmp_path / "docker"
    stub.write_text(f"#!/bin/sh\n{script}\n", encoding="utf-8")
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    statuses = await CliStatusProber().probe_all([CliCatalog().all()["docker"]])
    snap = tmp_path / "snap.json"
    probe_snapshot.save(snap, statuses)
    assert "alice@corp.example" not in snap.read_text(encoding="utf-8")


@pytest.mark.parametrize("entries", ["null", "[]", '"x"'])
def test_a_damaged_file_is_probed_from_scratch(tmp_path: Path, entries: str) -> None:
    snap = tmp_path / "snap.json"
    snap.write_text(f'{{"version": 1, "entries": {entries}}}', encoding="utf-8")
    assert probe_snapshot.load(snap) == {}
