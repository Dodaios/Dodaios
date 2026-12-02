"""Check the worker benchmark's accounting and local-only fake."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from scripts import measure_agent_workers as bench


def test_cpu_is_self_time_and_rss_is_weighted_by_elapsed_time():
    app = (101, 1000.0)
    worker = (102, 1001.0)

    def app_reading(cpu, rss):
        return bench.Reading("python", "dodaios", 100, cpu, rss)

    def worker_reading(cpu):
        return bench.Reading("python", "fake worker", app[0], cpu, 20_000_000)

    result = bench.summarize(
        [
            (0.0, {app: app_reading(4.0, 100_000_000), worker: worker_reading(2.0)}),
            (1.0, {app: app_reading(4.2, 200_000_000), worker: worker_reading(2.1)}),
            (4.0, {app: app_reading(4.5, 250_000_000)}),
        ]
    )

    app_row, worker_row = result["processes"]
    assert result["seconds"] == 4
    assert app_row["cpu_seconds"] == 0.5
    assert app_row["cpu_percent"] == 12.5
    assert app_row["mean_rss_mb"] == 175
    assert app_row["sustained"] is True
    assert worker_row["cpu_seconds"] == pytest.approx(0.1)
    assert worker_row["mean_rss_mb"] == 20
    assert worker_row["sustained"] is False


def test_busy_window_requires_the_workers_to_be_hosted_for_the_whole_window():
    row = {"role": "fake worker", "parent_pid": 10, "sustained": True}
    bench.check_workers({"processes": [row]}, 1, 10)
    with pytest.raises(RuntimeError, match="1 sustained hosted workers"):
        bench.check_workers({"processes": [row | {"sustained": False}]}, 1, 10)
    with pytest.raises(RuntimeError, match="1 sustained hosted workers"):
        bench.check_workers({"processes": [row]}, 1, 11)


def test_worker_uses_a_disposable_home_and_emits_a_complete_noop(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "outside-the-benchmark")
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path / "real-data"))
    env = bench.isolated_env(tmp_path)
    assert "OPENAI_API_KEY" not in env
    assert env["PYTHON_KEYRING_BACKEND"] == "keyring.backends.fail.Keyring"
    assert env["JARVIS_DATA_DIR"] == str(tmp_path / "data")
    assert env["HOME"] == env["APPDATA"] == env["LOCALAPPDATA"] == str(tmp_path / "home")
    files_before = set(tmp_path.rglob("*"))

    worker = subprocess.run(
        [
            getattr(sys, "_base_executable", sys.executable),
            os.fspath(bench.WORKER),
            "benchmark",
            "0",
        ],
        cwd=tmp_path,
        env=env,
        input="Synthetic benchmark prompt",
        capture_output=True,
        encoding="utf-8",
        creationflags=NO_WINDOW_CREATIONFLAGS,
        timeout=10,
        check=True,
    )

    frames = [json.loads(line) for line in worker.stdout.splitlines()]
    assert [frame["type"] for frame in frames] == [
        "thread.started",
        "turn.started",
        "item.completed",
        "turn.completed",
    ]
    assert frames[-1]["usage"] == {"input_tokens": 0, "output_tokens": 0}
    assert set(tmp_path.rglob("*")) == files_before
