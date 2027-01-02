"""Behaviour of the CI orchestrator's scripts (lanes, gate, sharding, ratchet,
impact selection, conflict resolution, release cut)."""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from scripts.ci import (
    agent_integrate,
    classify_changes,
    cut_release,
    ratchet_tests,
    required_results,
    run_tests_parallel,
    select_tests,
)

# --------------------------------------------------------------------------- lanes


def test_empty_change_set_fails_open_to_every_lane():
    result = classify_changes.classify([])
    assert result["full"] is True
    assert all(result[lane] for lane in classify_changes.LANES)


def test_pipeline_change_runs_everything():
    result = classify_changes.classify(["scripts/ci/run_gates.py"])
    assert result["full"] and result["frontend"] and result["macos_desktop"]


def test_frontend_source_change_keeps_python_on_because_tests_read_it():
    result = classify_changes.classify(["dodaios/ui/web/frontend/src/lib/tasksApi.ts"])
    assert result["frontend"] is True
    assert result["python"] is True
    assert result["realtime"] is False
    assert result["full"] is False


def test_unrelated_subproject_skips_python():
    result = classify_changes.classify(["wiki-video/src/scene.tsx", "board-backend/x.ts"])
    assert result["python"] is False
    assert not any(result[lane] for lane in classify_changes.LANES)


def test_route_change_turns_on_cli_lane_and_windows_path_is_normalized():
    result = classify_changes.classify(["dodaios\\ui\\web\\update_routes.py"])
    assert result["cli"] is True
    assert result["python"] is True


def test_updater_change_turns_on_the_cross_os_updater_lane():
    for path in (
        "dodaios/core/installer_update.py",
        "dodaios\\ui\\relauncher.py",
        "dodaios/desktop_shell/relauncher.py",
        "packaging/windows/Dodaios.iss",
        "tests/unit/ui/web/test_update_routes_frozen.py",
    ):
        assert classify_changes.classify([path])["updater"] is True, path


def test_unrelated_python_change_leaves_the_updater_lane_off():
    result = classify_changes.classify(["dodaios/society/roster.py"])
    assert result["python"] is True
    assert result["updater"] is False


@pytest.mark.parametrize(
    "path",
    [
        # Packaging: the spec, the build script, the entitlements and the single
        # usage-string table both macOS bundles load.
        "packaging/dodaios.spec",
        "packaging/macos/build.sh",
        "packaging/macos/entitlements.plist",
        "packaging/macos/README.md",
        "dodaios/core/macos_privacy_strings.py",
        # The just-in-time permission service, its port and its HTTP surface.
        "dodaios/platform/permission_service.py",
        "dodaios/platform/permissions.py",
        "dodaios/ui/web/permissions_routes.py",
        # Every directory whose code asks for, or acts on, a macOS permission.
        "dodaios/audio/capture.py",
        "dodaios/cu/engine.py",
        "dodaios/vision/screenshot.py",
        "dodaios/screen_context/capture.py",
        "dodaios/dictation/insert.py",
        "dodaios/trigger/backends/quartz.py",
        "dodaios/platform/window_state.py",
        # The voice gates, the wake/mic routes, the shared events and protocols, and
        # the fakes and contract tests the macOS lane runs.
        "dodaios/speech/pipeline.py",
        "dodaios/speech/diagnose.py",
        "dodaios/ui/web/settings_routes/wake_keybinds.py",
        "dodaios/core/events.py",
        # Consumers that capture, type or relay: tools, appshot, routes, CLI, bundle ids.
        "dodaios/plugins/tool/screen_snapshot.py",
        "dodaios/plugins/tool/type_text.py",
        "dodaios/plugins/harness/computer_use.py",
        "dodaios/appshot/gesture.py",
        "dodaios/ui/web/screen_context_routes.py",
        "dodaios/cli_ctl/commands/permissions.py",
        "dodaios/core/branding.py",
        "dodaios/tasks/event_catalog.py",
        "dodaios/core/protocols.py",
        "tests/fakes/fake_tcc.py",
        "tests/fakes/fake_permission_service.py",
        "tests/contract/test_permission_service_contract.py",
        "tests/unit/core/test_permission_events.py",
        "tests/unit/ci/test_macos_desktop_permission_step.py",
        "tests/unit/ui/web/test_permissions_routes.py",
        "tests/unit/trigger/test_quartz_backend.py",
        "dodaios/plugins/wake/macos_output.py",
        "tests/unit/plugins/wake/test_macos_output.py",
        # The windows spelling of a path must classify the same way.
        "dodaios\\core\\macos_privacy_strings.py",
    ],
)
def test_macos_permission_and_packaging_paths_turn_on_the_macos_lane(path):
    result = classify_changes.classify([path])

    assert result["macos_desktop"] is True, path
    assert result["full"] is False, path


@pytest.mark.parametrize(
    "path",
    [
        "dodaios/society/roster.py",
        "dodaios/ui/web/society_browser_routes.py",
        "packaging/windows/Dodaios.iss",
        "packaging/linux/build.sh",
        "docs/macos-permissions.md",
    ],
)
def test_unrelated_paths_leave_the_macos_lane_off(path):
    assert classify_changes.classify([path])["macos_desktop"] is False, path


def test_the_macos_lane_gate_names_the_new_paths_it_adds_to_the_prefix_tables():
    """Guard the data, not just the outcome: a refactor must not drop an entry."""
    assert {
        "packaging/dodaios.spec",
        "dodaios/core/macos_privacy_strings.py",
    } <= classify_changes._MACOS_FILES
    assert "dodaios/ui/web/permissions_routes.py" in classify_changes._MACOS_FILES
    assert {
        "dodaios/plugins/tool/screen_snapshot.py",
        "dodaios/plugins/tool/type_text.py",
        "dodaios/plugins/wake/macos_output.py",
        "dodaios/speech/diagnose.py",
        "dodaios/ui/web/screen_context_routes.py",
        "dodaios/cli_ctl/commands/permissions.py",
        "dodaios/core/branding.py",
        "dodaios/tasks/event_catalog.py",
    } <= classify_changes._MACOS_FILES
    assert {
        "packaging/macos/",
        "dodaios/screen_context/",
        "dodaios/dictation/",
        "dodaios/appshot/",
        "tests/unit/plugins/wake/test_macos_output.py",
    } <= set(
        classify_changes._MACOS_PREFIXES
    )
    assert "tests/unit/plugins/wake/test_macos_output.py" in select_tests.mac_focus(
        ["tests/unit/plugins/wake/test_macos_output.py", "tests/unit/other/test_x.py"]
    )


def test_lockfile_change_reaches_deps_realtime_and_installer():
    result = classify_changes.classify(["requirements.txt"])
    assert result["deps"] and result["realtime"] and result["installer"]


# --------------------------------------------------------------------------- gate


def test_gate_passes_skips_but_fails_failures_and_cancellations():
    needs = {"a": {"result": "success"}, "b": {"result": "skipped"}}
    assert required_results.evaluate(needs)["ok"] is True
    needs["c"] = {"result": "cancelled"}
    verdict = required_results.evaluate(needs)
    assert verdict["ok"] is False and verdict["failed"] == ["c"]


def test_strict_gate_rejects_a_skip_outside_the_allow_list():
    needs = {"frontend": {"result": "skipped"}, "soak": {"result": "skipped"}}
    verdict = required_results.evaluate(needs, strict=True)
    assert verdict["failed"] == ["frontend"]


def test_gate_with_no_jobs_fails():
    assert required_results.evaluate({})["ok"] is False


# --------------------------------------------------------------------------- sharding


def test_shards_partition_the_suite_exactly_once():
    files = [f"tests/unit/m{i}/test_{i}.py" for i in range(40)]
    durations = {f: float(i % 7 + 1) for i, f in enumerate(files)}
    parts = [run_tests_parallel.shard(files, i, 4, durations) for i in range(1, 5)]
    flat = [f for part in parts for f in part]
    assert sorted(flat) == sorted(files)
    loads = [sum(run_tests_parallel.estimate(f, durations) for f in part) for part in parts]
    assert max(loads) - min(loads) <= 7  # LPT keeps shards within one file


def test_batches_stay_in_one_directory_and_isolate_slow_files():
    durations = {"tests/a/test_slow.py": 200.0}
    files = ["tests/a/test_1.py", "tests/a/test_slow.py", "tests/a/test_2.py", "tests/b/test_3.py"]
    batches = run_tests_parallel.make_batches(files, durations)
    assert ["tests/a/test_slow.py"] in batches
    assert all(len({f.rsplit("/", 1)[0] for f in batch}) == 1 for batch in batches)
    assert sorted(f for batch in batches for f in batch) == sorted(files)

    # Pack known neighbors together across shards, isolate unknowns, and
    # start the most expensive batch first even when its name sorts last.
    a, b, new, slow = [f"tests/a/test_{n}.py" for n in ("a", "b", "new", "slow")]
    files = [new, slow, b, a]
    history = {a: 5.0, b: 4.0, slow: 50.0}
    assert run_tests_parallel.shard_batches(files, 1, 1, history) == [[slow], [new], [a, b]]
    assert run_tests_parallel.shard_batches(files, 1, 2, history) == [[slow]]
    assert run_tests_parallel.shard_batches(files, 2, 2, history) == [[new], [a, b]]
    assert run_tests_parallel.shard_batches(files, 1, 1, {}) == [sorted(files)]


def test_a_wedged_batch_is_killed_after_minutes_not_after_the_whole_job():
    # Twelve ordinary files: five minutes, not twelve five-minute floors.
    batch = [f"tests/unit/a/test_{i}.py" for i in range(12)]
    quick = dict.fromkeys(batch, 3.0)
    assert run_tests_parallel.batch_timeout(batch, quick) == run_tests_parallel.MIN_FILE_TIMEOUT
    # A batch with real load gets a multiple of its own history ...
    heavy = dict.fromkeys(batch, 100.0)
    assert run_tests_parallel.batch_timeout(batch, heavy) == run_tests_parallel.MAX_BATCH_TIMEOUT
    assert run_tests_parallel.batch_timeout(batch[:2], heavy) == 6 * 200.0
    # ... and never less than its slowest file would get alone.
    one_slow = {**quick, batch[0]: 280.0}
    assert run_tests_parallel.batch_timeout(batch, one_slow) >= run_tests_parallel.file_timeout(
        batch[0], one_slow
    )


def test_file_timeout_scales_with_history_but_is_bounded():
    assert run_tests_parallel.file_timeout("x", {}) == run_tests_parallel.MIN_FILE_TIMEOUT
    assert (
        run_tests_parallel.file_timeout("x", {"x": 10_000}) == run_tests_parallel.MAX_FILE_TIMEOUT
    )


def test_runner_reports_failures_and_passes(tmp_path, monkeypatch):
    # Sibling test processes may touch the shared checkout meanwhile; the
    # checkout guard has its own tests (test_checkout_guard.py).
    monkeypatch.setattr(run_tests_parallel, "checkout_changes", lambda before, outputs: [])
    repo = run_tests_parallel.REPO_ROOT
    rel = Path(f"tests/unit/ci/_runner_probe_{tmp_path.name}")
    probe = repo / rel
    # A run that was killed inside this test leaves its folder behind.
    shutil.rmtree(probe, ignore_errors=True)
    probe.mkdir()
    try:
        (probe / "test_probe_ok.py").write_text("def test_ok():\n    assert True\n")
        (probe / "test_probe_bad.py").write_text("def test_bad():\n    assert False\n")
        code = run_tests_parallel.main(
            [
                str(rel),
                "--workers",
                "2",
                "--markers",
                "",
                "--durations",
                str(tmp_path / "none.json"),
                "--report",
                str(tmp_path / "r.json"),
                "--junit-out",
                str(tmp_path / "r.xml"),
            ]
        )
    finally:
        shutil.rmtree(probe, ignore_errors=True)
    report = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
    assert code == 1
    assert report["counts"]["passed"] == 1
    assert any(fid.endswith("::test_bad") for fid in report["failed_ids"])


class _ScriptedRunner(run_tests_parallel.Runner):
    """A runner whose pytest processes are scripted: no process is started."""

    script: dict[str, list[str]] = {}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.calls: list[tuple[tuple[str, ...], float]] = []
        self.left = {file: list(steps) for file, steps in self.script.items()}

    def run(self, files, timeout):
        self.calls.append((tuple(files), timeout))
        step = self.left[files[0]].pop(0) if len(files) == 1 else "pass"
        return run_tests_parallel.RunResult(
            files=list(files),
            exit_code=0 if step == "pass" else 1,
            duration=12.0,
            timed_out=step == "timeout",
            failed_ids=[] if step == "pass" else [f"{files[0]}::<{step}>"],
            file_seconds={file: 7.0 for file in files} if step == "pass" else {},
            counts={"tests": 1, "passed": int(step == "pass"), "failed": 0, "skipped": 0},
        )


def _scripted(tmp_path, script, durations=None):
    runner_type = type("_Runner", (_ScriptedRunner,), {"script": script})
    return runner_type(None, durations or {}, tmp_path)


def test_a_file_that_runs_out_of_its_budget_gets_one_longer_attempt(tmp_path):
    # GitHub issue #574 follow-up: a Windows file without history started on
    # the 300 s floor, needed more on a loaded runner, and each timeout ejected
    # a pull request from the merge queue.
    runner = _scripted(tmp_path, {"t/test_slow.py": ["timeout", "pass"]})

    outcome = runner.run_unit(["t/test_slow.py"])

    floor = run_tests_parallel.MIN_FILE_TIMEOUT
    assert [timeout for _files, timeout in runner.calls] == [floor, 2 * floor]
    assert outcome["flaky"] == ["t/test_slow.py"]
    assert outcome["slow"] == ["t/test_slow.py"]
    assert [run.ok for run in outcome["runs"]] == [True]


def test_a_file_that_hangs_twice_still_fails_as_a_timeout(tmp_path):
    runner = _scripted(tmp_path, {"t/test_hang.py": ["timeout", "timeout"]})

    outcome = runner.run_unit(["t/test_hang.py"])

    assert len(runner.calls) == 2
    assert outcome["flaky"] == [] and outcome["slow"] == []
    (run,) = outcome["runs"]
    assert run.timed_out and not run.ok


def test_a_failed_file_is_retried_on_the_same_budget_and_is_not_slow(tmp_path):
    runner = _scripted(tmp_path, {"t/test_flaky.py": ["fail", "pass"]})

    outcome = runner.run_unit(["t/test_flaky.py"])

    floor = run_tests_parallel.MIN_FILE_TIMEOUT
    assert [timeout for _files, timeout in runner.calls] == [floor, floor]
    assert outcome["flaky"] == ["t/test_flaky.py"] and outcome["slow"] == []


def test_the_longer_attempt_never_exceeds_the_file_ceiling():
    ceiling = run_tests_parallel.MAX_FILE_TIMEOUT
    assert run_tests_parallel.retry_timeout("x", {"x": 10_000}) == ceiling
    assert run_tests_parallel.retry_timeout("x", {"x": 250.0}) == ceiling
    assert run_tests_parallel.retry_timeout("x", {}) < ceiling


def test_a_slow_file_enters_the_duration_history_and_the_run_stays_green(
    tmp_path, monkeypatch
):
    repo = run_tests_parallel.REPO_ROOT
    rel = f"tests/unit/ci/_runner_probe_{tmp_path.name}"
    probe = repo / rel
    probe.mkdir()
    slow, quick = f"{rel}/test_probe_slow.py", f"{rel}/test_probe_quick.py"
    script = {slow: ["timeout", "pass"], quick: ["pass"]}
    monkeypatch.setattr(
        run_tests_parallel, "Runner", type("_Runner", (_ScriptedRunner,), {"script": script})
    )
    # One file per batch, as a file with a long history runs.
    monkeypatch.setattr(run_tests_parallel, "BATCH_MAX_FILES", 1)
    monkeypatch.setattr(run_tests_parallel, "checkout_changes", lambda before, outputs: [])
    try:
        for name in (slow, quick):
            (repo / name).write_text("def test_ok():\n    assert True\n")
        code = run_tests_parallel.main(
            [
                rel,
                "--workers",
                "1",
                "--durations",
                str(tmp_path / "none.json"),
                "--report",
                str(tmp_path / "r.json"),
                "--junit-out",
                str(tmp_path / "r.xml"),
                "--durations-out",
                str(tmp_path / "d.json"),
            ]
        )
    finally:
        shutil.rmtree(probe, ignore_errors=True)
    report = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
    timings = json.loads((tmp_path / "d.json").read_text(encoding="utf-8"))
    assert code == 0
    assert report["failed_ids"] == [] and report["timeouts"] == []
    assert report["flaky_files"] == [slow]
    assert timings == {slow: 8.0, quick: 8.0}


def test_memory_probe_reads_this_machine():
    free = run_tests_parallel.available_memory()
    assert free is None or free > 0


def test_memory_gate_never_holds_back_the_only_batch():
    gate = run_tests_parallel.MemoryGate(reserve=10, probe=lambda: 0, poll_seconds=0.01)
    gate.acquire()
    assert gate.running == 1
    assert gate.waits == 0


def test_memory_gate_holds_a_second_batch_until_memory_frees():
    free = {"bytes": 0}
    gate = run_tests_parallel.MemoryGate(reserve=10, probe=lambda: free["bytes"], poll_seconds=0.01)
    gate.acquire()
    entered = threading.Event()

    def second() -> None:
        gate.acquire()
        entered.set()

    worker = threading.Thread(target=second, daemon=True)
    worker.start()
    assert not entered.wait(0.2)
    assert gate.waits == 1
    free["bytes"] = 100
    assert entered.wait(2)
    worker.join(2)
    assert gate.running == 2


def test_memory_gate_lets_a_waiting_batch_in_when_the_others_finish():
    gate = run_tests_parallel.MemoryGate(reserve=10, probe=lambda: 0, poll_seconds=0.01)
    gate.acquire()
    entered = threading.Event()
    worker = threading.Thread(target=lambda: (gate.acquire(), entered.set()), daemon=True)
    worker.start()
    assert not entered.wait(0.2)
    gate.release()
    assert entered.wait(2)
    worker.join(2)


def test_memory_gate_is_open_where_memory_cannot_be_read():
    gate = run_tests_parallel.MemoryGate(reserve=10, probe=lambda: None)
    gate.acquire()
    gate.acquire()
    assert gate.running == 2
    assert gate.waits == 0


# --------------------------------------------------------------------------- sharing the machine


def test_a_local_run_uses_half_the_threads_and_ci_uses_all():
    """Two agents landing at once ran 16 processes each on a 16-thread desktop."""
    assert run_tests_parallel.default_workers(16, env={}) == 8
    assert run_tests_parallel.default_workers(16, env={"CI": "true"}) == 16
    assert run_tests_parallel.default_workers(16, env={"GITHUB_ACTIONS": "true"}) == 16
    assert run_tests_parallel.default_workers(2, env={}) == 2


def test_ci_and_a_run_inside_a_running_run_do_not_wait_for_the_slot():
    ci = run_tests_parallel.share_the_machine(env={"CI": "true"})
    nested = run_tests_parallel.share_the_machine(env={"JARVIS_TEST_RUNNER_ISOLATED": "1"})
    assert not isinstance(ci, run_tests_parallel.LocalSlot)
    assert not isinstance(nested, run_tests_parallel.LocalSlot)
    local = run_tests_parallel.share_the_machine(env={})
    assert isinstance(local, run_tests_parallel.LocalSlot)


def test_a_second_local_run_waits_until_the_first_one_ends(tmp_path, capsys):
    path = tmp_path / "slot.lock"
    first = run_tests_parallel.LocalSlot(path, poll_seconds=0.01)
    first.acquire()
    entered = threading.Event()
    second = run_tests_parallel.LocalSlot(path, poll_seconds=0.01, notice_seconds=60)
    worker = threading.Thread(target=lambda: (second.acquire(), entered.set()), daemon=True)
    worker.start()
    try:
        assert not entered.wait(0.3)
        assert f"process {os.getpid()}" in capsys.readouterr().out
        first.release()
        assert entered.wait(5)
        assert second.waited > 0
    finally:
        first.release()
        worker.join(5)
        second.release()


def test_a_run_that_dies_never_leaves_the_next_one_waiting(tmp_path):
    """The lock belongs to the operating system: a killed holder frees it."""
    path = tmp_path / "slot.lock"
    holder = subprocess.Popen(  # noqa: S603 - our own interpreter and code
        [
            sys.executable,
            "-c",
            "import os, sys, time\n"
            "from scripts.ci import run_tests_parallel as r\n"
            # Kept in a name: a slot nothing refers to is collected, which frees it.
            f"slot = r.LocalSlot(r.Path({str(path)!r}))\n"
            "slot.acquire()\n"
            "print('held', os.getpid(), flush=True)\n"
            "time.sleep(120)\n",
        ],
        cwd=run_tests_parallel.REPO_ROOT,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        assert holder.stdout is not None
        # The venv's python.exe is a launcher: Popen.pid is its pid, while the
        # lock records the re-executed interpreter's, so compare against what
        # the holder reports, not the wrapper's pid.
        holder_pid = holder.stdout.readline().strip().split()[-1]
        entered = threading.Event()
        slot = run_tests_parallel.LocalSlot(path, poll_seconds=0.02)
        worker = threading.Thread(target=lambda: (slot.acquire(), entered.set()), daemon=True)
        worker.start()
        assert not entered.wait(0.5)
        assert slot.holder() == holder_pid
        holder.kill()
        holder.wait(10)
        assert entered.wait(10)
        worker.join(5)
        slot.release()
    finally:
        if holder.poll() is None:
            holder.kill()
            holder.wait(10)
        if holder.stdout is not None:
            holder.stdout.close()



# --------------------------------------------------------------------------- ratchet


def _report(path: Path, failed: list[str], passed: int = 10) -> Path:
    path.write_text(
        json.dumps(
            {
                "failed_ids": failed,
                "files": 1,
                "counts": {"passed": passed, "tests": passed + len(failed)},
                "elapsed_seconds": 1,
            }
        ),
        encoding="utf-8",
    )
    return path


def test_ratchet_blocks_only_new_failures(tmp_path):
    baseline = tmp_path / "b.json"
    baseline.write_text(json.dumps({"known_failures": ["t.a::x"]}), encoding="utf-8")
    known = _report(tmp_path / "r1.json", ["t.a::x"])
    new = _report(tmp_path / "r2.json", ["t.a::x", "t.b::y"])
    assert ratchet_tests.main(["check", "--baseline", str(baseline), str(known)]) == 0
    assert ratchet_tests.main(["check", "--baseline", str(baseline), str(new)]) == 1


def test_nothing_starts_after_the_shard_deadline(tmp_path):
    from types import SimpleNamespace

    runner = run_tests_parallel.Runner(SimpleNamespace(deadline_minutes=1), {}, tmp_path)
    runner.deadline = 0.0  # long past

    result = runner.run(["t/test_late.py"], 300.0)

    assert result.timed_out and not result.ok
    assert result.failed_ids == ["t/test_late.py::<shard deadline>"]
    assert not list(tmp_path.glob("run-*.log"))  # no process was started


def test_a_hang_is_stopped_at_the_shard_deadline_not_its_batch_budget(tmp_path):
    """The batch budget (up to 30 min) plus retries outlasted the job timeout;
    the shard deadline stops the process so the report names the file."""
    import time
    from types import SimpleNamespace

    repo = run_tests_parallel.REPO_ROOT
    rel = Path(f"tests/unit/ci/_runner_hang_{tmp_path.name}")
    probe = repo / rel
    probe.mkdir()
    try:
        (probe / "test_probe_hang.py").write_text(
            "import time\n\ndef test_hang():\n    time.sleep(120)\n"
        )
        args = SimpleNamespace(deadline_minutes=1, markers="", pytest_args="")
        runner = run_tests_parallel.Runner(args, {}, tmp_path)
        runner.deadline = time.monotonic() + 3
        started = time.monotonic()
        result = runner.run([(rel / "test_probe_hang.py").as_posix()], 1800.0)
    finally:
        shutil.rmtree(probe, ignore_errors=True)
    assert result.timed_out
    assert time.monotonic() - started < 60


def test_every_ci_shard_deadline_ends_before_its_job_timeout():
    import re

    import yaml

    path = run_tests_parallel.REPO_ROOT / ".github" / "workflows" / "ci.yml"
    jobs = yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"]
    seen = 0
    for name, job in jobs.items():
        for step in job.get("steps", []):
            run = str(step.get("run", ""))
            if "run_tests_parallel.py" not in run:
                continue
            match = re.search(r"--deadline-minutes\s+([0-9.]+)", run)
            assert match, f"{name}: the shard has no --deadline-minutes"
            # Room for checkout, install, the ratchet and the report upload.
            assert float(match.group(1)) <= job["timeout-minutes"] - 6, name
            seen += 1
    assert seen >= 4


def test_ratchet_matches_timeouts_regardless_of_budget(tmp_path):
    baseline = tmp_path / "b.json"
    baseline.write_text(
        json.dumps({"known_failures": ["tests/x.py::<timeout 300s>"]}), encoding="utf-8"
    )
    report = _report(tmp_path / "r.json", ["tests/x.py::<timeout 900s>"])
    assert ratchet_tests.main(["check", "--baseline", str(baseline), str(report)]) == 0


def test_missing_baseline_rejects_unapproved_failures(tmp_path):
    report = _report(tmp_path / "r.json", ["t::new"])
    assert ratchet_tests.main(["check", "--baseline", str(tmp_path / "no.json"), str(report)]) == 1


def test_update_writes_a_baseline_the_check_accepts(tmp_path):
    report = _report(tmp_path / "test-report-1.json", ["t::a", "t::b"])
    out = tmp_path / "base.json"
    assert ratchet_tests.main(["update", "--out", str(out), str(report)]) == 0
    assert ratchet_tests.main(["check", "--baseline", str(out), str(report)]) == 0


def _junit(run_dir: Path, cases: dict[str, str]) -> Path:
    run_dir.mkdir(parents=True, exist_ok=True)
    body = {"passed": "", "failed": "<failure/>", "skipped": "<skipped/>"}
    xml = ""
    for fid, outcome in cases.items():
        module, name = fid.split("::")
        xml += f'<testcase classname="{module}" name="{name}">{body[outcome]}</testcase>'
    (run_dir / "junit-linux-1.xml").write_text(f"<testsuite>{xml}</testsuite>", encoding="utf-8")
    return run_dir


def test_prune_drops_only_entries_that_passed_in_every_run(tmp_path):
    baseline = tmp_path / "b.json"
    known = ["t.a::stable", "t.a::flips", "t.a::skipped", "t.a::still_fails", "t.a::gone"]
    baseline.write_text(json.dumps({"known_failures": known}), encoding="utf-8")
    first = {"stable": "passed", "flips": "passed", "skipped": "skipped", "still_fails": "failed"}
    second = {"stable": "passed", "flips": "failed", "skipped": "passed", "still_fails": "failed"}
    run1 = _junit(tmp_path / "r1", {f"t.a::{k}": v for k, v in first.items()})
    run2 = _junit(tmp_path / "r2", {f"t.a::{k}": v for k, v in second.items()})
    args = ["prune", "--baseline", str(baseline), "--os", "linux", str(run1), str(run2)]
    assert ratchet_tests.main(args) == 0
    remaining = json.loads(baseline.read_text(encoding="utf-8"))["known_failures"]
    assert remaining == ["t.a::flips", "t.a::skipped", "t.a::still_fails", "t.a::gone"]


def test_prune_refuses_a_run_without_evidence(tmp_path):
    baseline = tmp_path / "b.json"
    baseline.write_text(json.dumps({"known_failures": ["t.a::x"]}), encoding="utf-8")
    (tmp_path / "empty").mkdir()
    args = ["prune", "--baseline", str(baseline), "--os", "linux", str(tmp_path / "empty")]
    assert ratchet_tests.main(args) == 1
    assert json.loads(baseline.read_text(encoding="utf-8"))["known_failures"] == ["t.a::x"]


# --------------------------------------------------------------------------- selection


def test_selection_maps_a_module_to_the_tests_that_import_it():
    others = [f"tests/unit/b/test_other{i}.py" for i in range(9)]
    tests = ["tests/unit/a/test_widget.py", *others]
    texts = dict.fromkeys(others, "import json")
    texts["tests/unit/a/test_widget.py"] = "from dodaios.core.widget import Widget"
    mode, chosen = select_tests.select(["dodaios/core/widget.py"], tests, texts)
    assert mode == "selected"
    assert chosen == ["tests/unit/a/test_widget.py"]


def test_selection_falls_back_to_everything_for_shared_fixtures():
    tests = ["tests/unit/a/test_x.py"]
    mode, chosen = select_tests.select(["tests/conftest.py"], tests, {tests[0]: ""})
    assert mode == "all" and chosen == tests


# --------------------------------------------------------------------------- integration


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.invalid")
    _git(root, "config", "user.name", "t")
    _git(root, "config", "core.autocrlf", "false")
    (root / "CHANGELOG.md").write_text("# Changelog\n\n- base\n", encoding="utf-8")
    (root / "test_durations.json").write_text('{"a": 1}\n', encoding="utf-8")
    (root / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "base")
    return root


def _diverge(repo: Path, main_edit: dict[str, str], branch_edit: dict[str, str]) -> None:
    _git(repo, "checkout", "-q", "-b", "feature")
    for name, text in branch_edit.items():
        (repo / name).write_text(text, encoding="utf-8")
    _git(repo, "commit", "-q", "-am", "feature work")
    _git(repo, "checkout", "-q", "main")
    for name, text in main_edit.items():
        (repo / name).write_text(text, encoding="utf-8")
    _git(repo, "commit", "-q", "-am", "main work")
    _git(repo, "checkout", "-q", "feature")


@pytest.mark.parametrize("mode", ["merge", "rebase"])
def test_generated_and_append_only_conflicts_resolve_themselves(repo, mode):
    _diverge(
        repo,
        {
            "CHANGELOG.md": "# Changelog\n\n- main entry\n- base\n",
            "test_durations.json": '{"a": 2}\n',
        },
        {
            "CHANGELOG.md": "# Changelog\n\n- branch entry\n- base\n",
            "test_durations.json": '{"a": 3}\n',
        },
    )
    report = agent_integrate.update("main", mode, "", repo)
    assert report["status"] == "updated", report
    changelog = (repo / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "main entry" in changelog and "branch entry" in changelog
    assert json.loads((repo / "test_durations.json").read_text(encoding="utf-8")) == {"a": 2}
    assert _git(repo, "status", "--porcelain").strip() == ""


@pytest.mark.parametrize("mode", ["merge", "rebase"])
def test_semantic_conflict_aborts_cleanly_without_a_resolver(repo, mode):
    _diverge(repo, {"app.py": "VALUE = 2\n"}, {"app.py": "VALUE = 3\n"})
    head = _git(repo, "rev-parse", "HEAD")
    report = agent_integrate.update("main", mode, "", repo)
    assert report["status"] == "conflict"
    assert report["unresolved"] == ["app.py"]
    assert _git(repo, "rev-parse", "HEAD") == head
    assert (repo / "app.py").read_text(encoding="utf-8") == "VALUE = 3\n"


def test_up_to_date_branch_is_left_alone(repo):
    assert agent_integrate.update("main", "merge", "", repo) == {"status": "up-to-date"}


def test_train_eligibility():
    base = {"baseRefName": "main", "isDraft": False, "labels": [], "isCrossRepository": False}
    # Strict opt-in: branch prefixes alone never enroll a PR before explicit approval.
    assert not agent_integrate.eligible({**base, "headRefName": "codex/fix"})
    assert not agent_integrate.eligible({**base, "headRefName": "feature/x"})
    assert agent_integrate.eligible(
        {**base, "headRefName": "codex/fix", "labels": [{"name": "auto-merge"}]}
    )
    assert agent_integrate.eligible(
        {**base, "headRefName": "feature/x", "labels": [{"name": "auto-merge"}]}
    )
    assert not agent_integrate.eligible(
        {
            **base,
            "headRefName": "codex/x",
            "labels": [{"name": "auto-merge"}, {"name": "needs-human"}],
        }
    )
    assert not agent_integrate.eligible(
        {
            **base,
            "headRefName": "codex/x",
            "labels": [{"name": "auto-merge"}],
            "isCrossRepository": True,
        }
    )
    assert not agent_integrate.eligible({**base, "headRefName": "dependabot/pip/x"})


def _run(event, status, conclusion, created, run_id=1):
    return {
        "event": event,
        "status": status,
        "conclusion": conclusion,
        "created_at": created,
        "id": run_id,
    }


def test_train_reads_a_running_ci_as_pending():
    runs = [_run("pull_request", "in_progress", None, "2")]
    assert agent_integrate.run_state(runs) == ("pending", None)


def test_train_ignores_dispatch_runs_because_the_pr_never_sees_them():
    runs = [_run("workflow_dispatch", "completed", "success", "3")]
    assert agent_integrate.run_state(runs) == ("missing", None)


def test_train_approves_a_parked_bot_run_and_reruns_a_cancelled_one():
    parked = _run("pull_request", "completed", "action_required", "4", 7)
    assert agent_integrate.run_state([parked]) == ("approve", 7)
    cancelled = _run("pull_request", "completed", "cancelled", "5", 8)
    assert agent_integrate.run_state([parked, cancelled]) == ("rerun", 8)


def test_train_uses_the_newest_pull_request_verdict():
    old = _run("pull_request", "completed", "failure", "1", 1)
    new = _run("pull_request", "completed", "success", "2", 2)
    assert agent_integrate.run_state([new, old]) == ("success", 2)
    assert agent_integrate.run_state([old]) == ("failure", 1)


def test_train_never_reads_a_pull_request_from_the_runs_of_a_fork(monkeypatch):
    """A fork can open a pull request at the very commit of an eligible one.

    GitHub lists its runs under the same head commit. The train must not take
    the fork's parked run for the eligible pull request's verdict, and so
    never approves or re-runs it.
    """
    repo = "example/project"

    def run(run_id: int, conclusion: str, created: str, origin: object) -> dict:
        own = _run("pull_request", "completed", conclusion, created, run_id)
        return {**own, "head_repository": origin}

    listed = [
        run(1, "success", "1", {"full_name": "Example/Project"}),
        run(2, "action_required", "2", {"full_name": "stranger/project"}),
        run(3, "cancelled", "3", None),
        run(4, "failure", "4", {}),
    ]
    asked: list[str] = []

    def fake_gh_json(*args: str) -> object:
        asked.append(args[1])
        return {"workflow_runs": listed}

    monkeypatch.setattr(agent_integrate, "gh_json", fake_gh_json)

    assert [r["id"] for r in agent_integrate.gate_runs(repo, "abc")] == [1]
    assert agent_integrate.gate_state(repo, "abc") == ("success", 1)
    assert [r["id"] for r in agent_integrate.queue_group_runs(repo)] == [1]
    assert all(path.startswith(f"repos/{repo}/actions/workflows/ci.yml/runs?") for path in asked)


def test_train_updates_only_conflicting_or_stale_red_branches():
    decide = agent_integrate.decide
    assert decide("CONFLICTING", "success", True) == "update"
    assert decide("MERGEABLE", "success", True) == "merge"  # behind main is fine
    assert decide("MERGEABLE", "pending", True) == "wait"
    assert decide("MERGEABLE", "approve", False) == "approve"
    assert decide("MERGEABLE", "rerun", True) == "rerun"
    assert decide("MERGEABLE", "missing", False) == "wait"
    assert decide("MERGEABLE", "failure", True) == "update"
    assert decide("MERGEABLE", "failure", False) == "wait"
    assert decide("UNKNOWN", "success", False) == "wait"
    assert decide("UNKNOWN", "approve", False) == "approve"


def test_train_gives_its_update_slots_to_the_pull_requests_that_can_land():
    wanted = [
        # The oldest ones: an unresolved conflict and a pull request with red CI.
        {"number": 1, "labels": ["needs-rebase"], "state": "success"},
        {"number": 2, "labels": [], "state": "failure"},
        {"number": 3, "labels": ["needs-rebase"], "state": "failure"},
        # Green pull requests that only conflict with main.
        {"number": 4, "labels": ["auto-merge"], "state": "success"},
        {"number": 5, "labels": [], "state": "success"},
        {"number": 6, "labels": [], "state": "success"},
    ]
    assert agent_integrate.grant_updates(wanted, 3) == {4, 5, 6}
    # A free slot still goes to the red one before the conflict nobody resolved.
    assert agent_integrate.grant_updates(wanted, 4) == {2, 4, 5, 6}
    assert agent_integrate.grant_updates(wanted, 6) == {1, 2, 3, 4, 5, 6}
    # `priority` moves a pull request to the front, whatever its state.
    urgent = [*wanted, {"number": 9, "labels": ["priority", "needs-rebase"], "state": "failure"}]
    assert agent_integrate.grant_updates(urgent, 1) == {9}
    assert agent_integrate.grant_updates(wanted, 0) == set()


def test_train_asks_again_while_github_computes_mergeability(monkeypatch):
    def listing(state: str) -> list[dict]:
        own = {"baseRefName": "main", "isDraft": False, "labels": [], "mergeable": state}
        return [
            {**own, "number": 1, "headRefName": "claude/a", "labels": [{"name": "auto-merge"}]},
            {**own, "number": 2, "headRefName": "feature/not-on-the-train", "mergeable": "UNKNOWN"},
        ]

    answers = [listing("UNKNOWN"), listing("UNKNOWN"), listing("CONFLICTING")]
    asked: list[tuple[str, ...]] = []
    naps: list[float] = []

    def fake_gh_json(*args: str) -> object:
        asked.append(args)
        return answers[min(len(asked), len(answers)) - 1]

    monkeypatch.setattr(agent_integrate, "gh_json", fake_gh_json)
    prs = agent_integrate.open_pull_requests("example/project", pause=7.0, sleep=naps.append)
    # An ineligible pull request never keeps the train waiting.
    assert prs[0]["mergeable"] == "CONFLICTING" and len(asked) == 3 and naps == [7.0, 7.0]

    asked.clear(), naps.clear()
    answers[:] = [listing("UNKNOWN")]
    prs = agent_integrate.open_pull_requests("example/project", attempts=3, sleep=naps.append)
    assert prs[0]["mergeable"] == "UNKNOWN" and len(asked) == 3 and len(naps) == 2


def test_train_leaves_a_queued_pull_request_to_the_queue():
    decide = agent_integrate.decide
    assert decide("MERGEABLE", "success", True, queued=True) == "queued"
    assert decide("CONFLICTING", "failure", True, queued=True) == "queued"


def test_train_never_re_enqueues_a_head_the_queue_already_failed():
    decide = agent_integrate.decide
    # Behind main: a newer main may be the fix, so update and re-test.
    assert decide("MERGEABLE", "success", True, queue_failed=True) == "update"
    # Already contains main: re-adding it unchanged would fail the same way.
    assert decide("MERGEABLE", "success", False, queue_failed=True) == "held"
    assert decide("MERGEABLE", "success", False, queue_failed=False) == "merge"


def _queue_run(number, conclusion, created, status="completed"):
    return {
        "event": "merge_group",
        "head_branch": f"gh-readonly-queue/main/pr-{number}-{'b' * 40}",
        "status": status,
        "conclusion": conclusion,
        "created_at": created,
    }


def test_queue_runs_are_mapped_to_their_pull_request():
    runs = [
        _queue_run(7, "failure", "2026-10-07T10:00:00Z"),
        _queue_run(7, "success", "2026-10-07T11:00:00Z"),
        _queue_run(9, "failure", "2026-10-07T09:00:00Z"),
        {"event": "push", "head_branch": "main", "created_at": "2026-10-07T12:00:00Z"},
        {"event": "merge_group", "head_branch": "gh-readonly-queue/main/odd"},
    ]
    newest = agent_integrate.queue_runs_by_pr(runs)
    assert set(newest) == {7, 9}
    assert newest[7]["conclusion"] == "success"


def test_queue_failure_holds_only_until_a_newer_green_pull_request_run():
    green = _run("pull_request", "completed", "success", "2026-10-07T10:00:00Z")
    failed = _queue_run(5, "failure", "2026-10-07T10:30:00Z")
    assert agent_integrate.queue_rejected(failed, [green])
    newer = _run("pull_request", "completed", "success", "2026-10-07T11:00:00Z")
    assert not agent_integrate.queue_rejected(failed, [green, newer])
    # A cancelled or still-running queue run is not a verdict.
    cancelled = _queue_run(5, "cancelled", "2026-10-07T10:30:00Z")
    assert not agent_integrate.queue_rejected(cancelled, [green])
    running = _queue_run(5, None, "2026-10-07T10:30:00Z", status="in_progress")
    assert not agent_integrate.queue_rejected(running, [green])
    assert not agent_integrate.queue_rejected(None, [green])


class _FakeGh:
    """Records gh calls instead of reaching GitHub."""

    def __init__(self):
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, *args: str) -> int:
        self.calls.append(args)
        return 0


def _origin_with_feature(tmp_path, repo, main_edit, branch_edit):
    _diverge(repo, main_edit, branch_edit)
    origin = tmp_path / "origin.git"
    _git(tmp_path, "clone", "-q", "--bare", str(repo), str(origin))
    machines = []
    for name in ("integrate", "apply"):
        clone = tmp_path / name
        _git(tmp_path, "clone", "-q", str(origin), str(clone))
        _git(clone, "config", "user.email", "t@example.invalid")
        _git(clone, "config", "user.name", "t")
        _git(clone, "config", "core.autocrlf", "false")
        machines.append(clone)
    plan = {
        "repo": "example/project",
        "main": _git(origin, "rev-parse", "main").strip(),
        "queue": True,
        "entries": [
            {
                "number": 3,
                "branch": "feature",
                "head": _git(origin, "rev-parse", "feature").strip(),
                "id": "PR_node",
                "action": "update",
                "run_id": None,
                "note": "",
            }
        ],
    }
    return origin, machines[0], machines[1], plan


def test_train_phases_update_a_branch_across_separate_machines(tmp_path, repo, monkeypatch):
    origin, integrate, applier, plan = _origin_with_feature(
        tmp_path,
        repo,
        {"CHANGELOG.md": "# Changelog\n\n- main entry\n- base\n"},
        {"CHANGELOG.md": "# Changelog\n\n- branch entry\n- base\n"},
    )
    work = tmp_path / "train"
    assert agent_integrate.integrate_merge(work, plan, integrate) == 0
    agent_integrate.integrate_finish(work, plan)
    agent_integrate.cleanup_worktrees(work, integrate)
    state = json.loads((work / "state" / "pr-3.json").read_text(encoding="utf-8"))
    assert state["status"] == "ready", state
    assert state["resolved"] == ["CHANGELOG.md"]

    fake = _FakeGh()
    monkeypatch.setattr(agent_integrate, "gh", fake)
    outcome = agent_integrate.apply_update(work, plan, plan["entries"][0], False, applier)
    assert outcome.startswith("updated with main"), outcome
    pushed = _git(origin, "rev-parse", "feature").strip()
    assert pushed == state["sha"]
    changelog = _git(origin, "show", "feature:CHANGELOG.md")
    assert "main entry" in changelog and "branch entry" in changelog
    unlabel = ("pr", "edit", "3", "--repo", "example/project", "--remove-label", "needs-rebase")
    assert unlabel in fake.calls


def test_train_resolver_runs_between_merge_and_finish(tmp_path, repo, monkeypatch):
    origin, integrate, applier, plan = _origin_with_feature(
        tmp_path, repo, {"app.py": "VALUE = 2\n"}, {"app.py": "VALUE = 3\n"}
    )
    work = tmp_path / "train"
    assert agent_integrate.integrate_merge(work, plan, integrate) == 1
    resolver = tmp_path / "resolver.py"
    resolver.write_text(
        "from pathlib import Path\nPath('app.py').write_text('VALUE = 5\\n')\n", encoding="utf-8"
    )
    command = f"{shlex.quote(sys.executable)} {shlex.quote(str(resolver))}"
    agent_integrate.integrate_resolve(work, plan, command)
    agent_integrate.integrate_finish(work, plan)
    agent_integrate.cleanup_worktrees(work, integrate)
    state = json.loads((work / "state" / "pr-3.json").read_text(encoding="utf-8"))
    assert state["status"] == "ready" and state["ai_resolved"] == ["app.py"], state

    fake = _FakeGh()
    monkeypatch.setattr(agent_integrate, "gh", fake)
    agent_integrate.apply_update(work, plan, plan["entries"][0], False, applier)
    assert _git(origin, "show", "feature:app.py") == "VALUE = 5\n"
    assert any(call[:2] == ("pr", "comment") for call in fake.calls)


def test_push_rejections_are_told_apart():
    github = (
        "! [remote rejected] abc -> claude/x (refusing to allow a GitHub App to create or "
        "update workflow `.github/workflows/ci.yml` without `workflows` permission)"
    )
    assert agent_integrate.push_rejection(github) == "workflows"
    assert agent_integrate.push_rejection("! [rejected] abc -> x (non-fast-forward)") == "moved"


def test_a_workflow_permission_refusal_is_reported_once(tmp_path, repo, monkeypatch):
    origin, integrate, applier, plan = _origin_with_feature(
        tmp_path,
        repo,
        {"CHANGELOG.md": "# Changelog\n\n- main entry\n- base\n"},
        {"CHANGELOG.md": "# Changelog\n\n- branch entry\n- base\n"},
    )
    hook = origin / "hooks" / "pre-receive"
    hook.write_text(
        "#!/bin/sh\necho 'refusing to allow a GitHub App to create or update workflow "
        "`.github/workflows/ci.yml` without `workflows` permission' >&2\nexit 1\n",
        encoding="utf-8",
        newline="\n",
    )
    hook.chmod(0o755)
    work = tmp_path / "train"
    agent_integrate.integrate_merge(work, plan, integrate)
    agent_integrate.integrate_finish(work, plan)
    agent_integrate.cleanup_worktrees(work, integrate)
    fake = _FakeGh()
    monkeypatch.setattr(agent_integrate, "gh", fake)
    outcome = agent_integrate.apply_update(work, plan, plan["entries"][0], False, applier)
    assert "workflows" in outcome, outcome
    assert any(c[:2] == ("pr", "comment") for c in fake.calls)
    told = {**plan["entries"][0], "labels": ["needs-rebase"]}
    quiet = _FakeGh()
    monkeypatch.setattr(agent_integrate, "gh", quiet)
    agent_integrate.apply_update(work, plan, told, False, applier)
    assert not quiet.calls  # already labelled: no comment on every tick


def test_train_reports_a_conflict_without_a_resolver(tmp_path, repo, monkeypatch):
    origin, integrate, applier, plan = _origin_with_feature(
        tmp_path, repo, {"app.py": "VALUE = 2\n"}, {"app.py": "VALUE = 3\n"}
    )
    head = plan["entries"][0]["head"]
    work = tmp_path / "train"
    assert agent_integrate.integrate_merge(work, plan, integrate) == 1
    agent_integrate.integrate_finish(work, plan)
    agent_integrate.cleanup_worktrees(work, integrate)
    fake = _FakeGh()
    monkeypatch.setattr(agent_integrate, "gh", fake)
    outcome = agent_integrate.apply_update(work, plan, plan["entries"][0], False, applier)
    assert outcome == "conflict - app.py"
    assert _git(origin, "rev-parse", "feature").strip() == head
    label = ("pr", "edit", "3", "--repo", "example/project", "--add-label", "needs-rebase")
    assert label in fake.calls


def test_apply_rejects_a_bundle_not_built_on_the_planned_head(tmp_path, repo, monkeypatch):
    origin, integrate, applier, plan = _origin_with_feature(
        tmp_path,
        repo,
        {"CHANGELOG.md": "# Changelog\n\n- main entry\n- base\n"},
        {"CHANGELOG.md": "# Changelog\n\n- branch entry\n- base\n"},
    )
    work = tmp_path / "train"
    agent_integrate.integrate_merge(work, plan, integrate)
    agent_integrate.integrate_finish(work, plan)
    agent_integrate.cleanup_worktrees(work, integrate)
    # A head the bundle does not build on (an unrelated commit in the applier).
    _git(applier, "checkout", "-q", "--orphan", "elsewhere")
    _git(applier, "commit", "-q", "--allow-empty", "-m", "unrelated")
    forged = {**plan["entries"][0], "head": _git(applier, "rev-parse", "HEAD").strip()}
    monkeypatch.setattr(agent_integrate, "gh", _FakeGh())
    outcome = agent_integrate.apply_update(work, plan, forged, False, applier)
    assert outcome.startswith("update bundle rejected"), outcome
    assert _git(origin, "rev-parse", "feature").strip() == plan["entries"][0]["head"]


def test_apply_rejects_an_update_without_main_whatever_stopping_point_its_state_names(
    tmp_path, repo, monkeypatch
):
    """The state file comes from the job that ran pull-request code.

    It may name the commit of main an update stops at (a branch from before
    the package move stops one commit early). The apply job works that commit
    out itself: a state that names an older commit of main must not get an
    update pushed that leaves main out.
    """
    origin, integrate, applier, plan = _origin_with_feature(
        tmp_path, repo, {"app.py": "VALUE = 2\n"}, {"CHANGELOG.md": "# Changelog\n\n- b\n"}
    )
    head, main = plan["entries"][0]["head"], plan["main"]
    base = _git(integrate, "merge-base", head, main).strip()
    forged = tmp_path / "forged"
    _git(integrate, "worktree", "add", "-q", "--detach", str(forged), head)
    _git(forged, "commit", "-q", "--allow-empty", "-m", "not an update with main")
    sha = _git(forged, "rev-parse", "HEAD").strip()
    _git(forged, "update-ref", "refs/train/pr-3", "HEAD")
    work = tmp_path / "train"
    (work / "bundles").mkdir(parents=True)
    (work / "state").mkdir()
    bundle = work / "bundles" / "pr-3.bundle"
    _git(forged, "bundle", "create", str(bundle), "refs/train/pr-3", "--not", head, main)
    monkeypatch.setattr(agent_integrate, "gh", _FakeGh())

    for claim in ({"onto": base}, {}):
        state = {"status": "ready", "sha": sha, "resolved": [], **claim}
        (work / "state" / "pr-3.json").write_text(json.dumps(state), encoding="utf-8")
        outcome = agent_integrate.apply_update(work, plan, plan["entries"][0], False, applier)
        assert outcome.startswith("update bundle rejected"), (claim, outcome)
        assert _git(origin, "rev-parse", "feature").strip() == head


def test_apply_reads_the_files_of_the_integrate_job_as_data(tmp_path, monkeypatch):
    """Whatever that job wrote, the apply job neither crashes nor repeats it raw."""
    fake = _FakeGh()
    monkeypatch.setattr(agent_integrate, "gh", fake)
    plan = {"repo": "example/project", "main": "m" * 40}
    entry = {"number": 3, "branch": "feature", "head": "h" * 40, "labels": []}
    state_file = tmp_path / "state" / "pr-3.json"
    state_file.parent.mkdir()

    def outcome_for(text: str) -> str:
        state_file.write_text(text, encoding="utf-8")
        return agent_integrate.apply_update(tmp_path, plan, entry, False, tmp_path)

    for not_a_state in ("[1, 2]", '"ready"', "not json", "null"):
        assert outcome_for(not_a_state).startswith("update was not prepared")
    assert "unexpected state" in outcome_for('{"status": "ready"}')
    assert "unexpected state" in outcome_for('{"status": "ready", "sha": "--upload-pack=x"}')
    assert "unexpected state" in outcome_for('{"status": ["ready"], "sha": 7}')
    assert fake.calls == []

    names = ["app.py", "a`b\nc\r\n- [x](http://example.invalid)", 7, None, "y" * 500, " "]
    outcome = outcome_for(json.dumps({"status": "conflict", "unresolved": [*names, *["z"] * 99]}))
    listed = outcome.removeprefix("conflict - ").split(", ")
    assert listed[:3] == ["app.py", "abc- [x](http://example.invalid)", "y" * 200]
    assert len(listed) == 3 + 44, "at most fifty names are read, and only strings count"
    comment = next(call for call in fake.calls if call[:2] == ("pr", "comment"))
    body = comment[comment.index("--body") + 1]
    assert "- `abc- [x](http://example.invalid)`" in body
    starts = ("- `", "The merge train", "Resolve locally")
    assert all(not line or line.startswith(starts) for line in body.splitlines()), body


def test_apply_takes_the_plan_and_the_updates_from_separate_folders(tmp_path, monkeypatch):
    """The workflow unpacks the integrate job's files apart from the plan."""
    plan_dir, updates_dir = tmp_path / "train", tmp_path / "train-updates"
    plan_dir.mkdir()
    updates_dir.mkdir()
    plan = {"repo": "example/project", "main": "m" * 40, "entries": []}
    (plan_dir / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    forged = {**plan, "entries": [{"number": 9, "action": "merge", "id": "x", "head": "f" * 40}]}
    (updates_dir / "plan.json").write_text(json.dumps(forged), encoding="utf-8")
    seen: list[tuple[Path, dict]] = []
    monkeypatch.setattr(
        agent_integrate, "apply", lambda root, data, *_flags: seen.append((root, data)) or 0
    )

    argv = ["apply", "--dir", str(plan_dir), "--updates-dir", str(updates_dir)]
    assert agent_integrate.main(argv) == 0
    assert seen == [(updates_dir, plan)]

    # Without the option one folder serves both, as in a local run.
    assert agent_integrate.main(["apply", "--dir", str(plan_dir)]) == 0
    assert seen[-1] == (plan_dir, plan)


def test_a_resolution_is_recorded_before_the_phase_that_runs_pull_request_code(tmp_path, repo):
    """The workflow saves git's rerere cache between `resolve` and `finish`."""
    _origin, integrate, _applier, plan = _origin_with_feature(
        tmp_path, repo, {"app.py": "VALUE = 2\n"}, {"app.py": "VALUE = 3\n"}
    )
    work = tmp_path / "train"
    assert agent_integrate.integrate_merge(work, plan, integrate) == 1
    recorded = integrate / ".git" / "rr-cache"
    assert not list(recorded.glob("*/postimage*"))
    resolver = tmp_path / "resolver.py"
    resolver.write_text(
        "from pathlib import Path\nPath('app.py').write_text('VALUE = 5\\n')\n", encoding="utf-8"
    )
    command = f"{shlex.quote(sys.executable)} {shlex.quote(str(resolver))}"

    agent_integrate.integrate_resolve(work, plan, command)

    assert list(recorded.glob("*/postimage*")), "the resolution would be lost with the cache"
    agent_integrate.cleanup_worktrees(work, integrate)


def test_apply_enqueues_green_pull_requests_and_reports_the_rest(tmp_path, monkeypatch):
    fake = _FakeGh()
    monkeypatch.setattr(agent_integrate, "gh", fake)
    plan = {
        "repo": "example/project",
        "main": "m" * 40,
        "queue": True,
        "entries": [
            {"number": 1, "branch": "claude/a", "head": "a" * 40, "id": "PR_a", "action": "merge"},
            {"number": 2, "branch": "claude/b", "head": "b" * 40, "id": "PR_b", "action": "merge"},
            {"number": 3, "branch": "claude/c", "head": "c" * 40, "id": "PR_c", "action": "queued"},
            {"number": 4, "branch": "claude/d", "head": "d" * 40, "id": "PR_d", "action": "held"},
        ],
    }
    assert agent_integrate.apply(tmp_path, plan, False, False) == 0  # merge bot token
    enqueued = [c for c in fake.calls if c[:2] == ("api", "graphql")]
    assert len(enqueued) == 2  # a queue takes every green PR, not one per tick
    assert "head=" + "a" * 40 in enqueued[0] and "id=PR_a" in enqueued[0]
    assert not any(c[:2] == ("pr", "merge") or c[:2] == ("workflow", "run") for c in fake.calls)


def test_github_token_never_enqueues_because_the_queue_would_stall(tmp_path, monkeypatch):
    fake = _FakeGh()
    monkeypatch.setattr(agent_integrate, "gh", fake)
    plan = {
        "repo": "example/project",
        "main": "m" * 40,
        "queue": True,
        "entries": [
            {"number": 1, "branch": "claude/a", "head": "a" * 40, "id": "PR_a", "action": "merge"}
        ],
    }
    assert agent_integrate.apply(tmp_path, plan, False, True) == 0
    assert not fake.calls  # no enqueue, no direct merge past the queue


def test_apply_reruns_only_the_failed_jobs_of_a_cancelled_run(tmp_path, monkeypatch):
    fake = _FakeGh()
    monkeypatch.setattr(agent_integrate, "gh", fake)
    plan = {
        "repo": "example/project",
        "main": "m" * 40,
        "queue": True,
        "entries": [{"number": 1, "branch": "claude/a", "head": "a" * 40, "id": "PR_a",
                     "action": "rerun", "run_id": 77}],
    }
    agent_integrate.apply(tmp_path, plan, False, True)
    assert ("run", "rerun", "77", "--failed", "--repo", "example/project") in fake.calls


def test_apply_without_a_queue_merges_directly_and_pins_the_head(tmp_path, monkeypatch):
    fake = _FakeGh()
    monkeypatch.setattr(agent_integrate, "gh", fake)
    plan = {
        "repo": "example/project",
        "main": "m" * 40,
        "queue": False,
        "entries": [
            {"number": 1, "branch": "claude/a", "head": "a" * 40, "id": "PR_a", "action": "merge"}
        ],
    }
    agent_integrate.apply(tmp_path, plan, False, True)
    merge = next(c for c in fake.calls if c[:2] == ("pr", "merge"))
    assert merge[-2:] == ("--match-head-commit", "a" * 40) and "--squash" in merge
    dispatch = ("workflow", "run", "ci.yml", "--ref", "main", "-f", "full=false")
    assert dispatch + ("-f", "include_macos=false") in fake.calls  # no macOS lanes per merge


# --------------------------------------------------------------------------- release


@pytest.mark.parametrize("status,conclusion,expected", [
    ("completed", "failure", "failure"),
    ("completed", "cancelled", "failure"),
    ("completed", "success", "success"),
    ("in_progress", None, "pending"),
    ("queued", None, "pending"),
])
def test_release_admission_uses_newest_run(status, conclusion, expected):
    from scripts.ci.release_admit import latest_gate_state

    old = {"id": 10, "status": "completed", "conclusion": "success"}
    new = {"id": 11, "status": status, "conclusion": conclusion}
    assert latest_gate_state([old, new]) == expected
    assert latest_gate_state([new, old]) == expected
    assert latest_gate_state([]) == "missing"


@pytest.mark.parametrize("filename,job", [
    ("release.yml", "publish"),
    ("sign-installer.yml", "provenance"),
    ("sign-installer.yml", "release"),
])
def test_publication_requires_a_tag(filename, job):
    import yaml

    workflow = yaml.safe_load(
        (Path(__file__).resolve().parents[3] / ".github/workflows" / filename).read_text(
            encoding="utf-8"
        )
    )
    condition = workflow["jobs"][job]["if"]
    assert "github.ref_type == 'tag'" in condition.split(" && ")
    assert "||" not in condition


def test_bump_and_commit_notes():
    assert cut_release.bump("2.3.2", "patch") == "2.3.3"
    assert cut_release.bump("2.3.2", "minor") == "2.4.0"
    assert cut_release.bump("2.3.2", "major") == "3.0.0"
    notes = cut_release.notes_from_commits(
        ["feat(ide): drag folders", "fix: stale backend", "chore: tidy", "feat!: new config"]
    )
    assert "### Added\n\n- Drag folders" in notes
    assert "### Fixed\n\n- Stale backend" in notes
    assert "### Breaking" in notes and "Tidy" not in notes


def test_previous_tag_is_the_newest_release_at_or_below_the_current_version():
    tags = ["v4.2.0", "v5.9.0", "v5.10.0", "v5.11.0", "v5.10.0-rc1", "wallpaper-library-v1", ""]
    assert cut_release.previous_tag("5.10.0", tags) == "v5.10.0"
    assert cut_release.previous_tag("5.10.1", tags) == "v5.10.0"
    assert cut_release.previous_tag("5.0.0", tags) == "v4.2.0"
    assert cut_release.previous_tag("1.0.0", tags) == ""


def test_commit_notes_start_after_a_release_tag_that_is_not_on_main(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.invalid")
    _git(root, "config", "user.name", "t")

    def commit(subject: str) -> None:
        _git(root, "commit", "-q", "--allow-empty", "-m", subject)

    commit("feat: before the first release")
    _git(root, "tag", "-a", "v1.0.0", "-m", "v1.0.0")
    commit("feat: shipped in 1.1.0")
    commit("chore(release): publish v1.1.0")
    # release-cut.yml tags the frontend bundle commit on top of the release
    # commit; main never gets that commit.
    _git(root, "checkout", "-q", "--detach")
    commit("chore(release): frontend bundle for v1.1.0")
    _git(root, "tag", "-a", "v1.1.0", "-m", "v1.1.0")
    _git(root, "checkout", "-q", "main")
    commit("feat: new since 1.1.0")
    commit("fix: repaired since 1.1.0")

    subjects = cut_release.commits_since_release("1.1.0", root)
    assert subjects == ["fix: repaired since 1.1.0", "feat: new since 1.1.0"]
    notes = cut_release.notes_from_commits(subjects)
    assert "- New since 1.1.0" in notes and "- Repaired since 1.1.0" in notes
    assert "Shipped in 1.1.0" not in notes and "Before the first release" not in notes


def test_apply_moves_notes_under_a_dated_section(tmp_path):
    (tmp_path / "dodaios").mkdir()
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "personal-jarvis"\nversion = "1.0.0"\n', encoding="utf-8"
    )
    (tmp_path / "dodaios" / "__init__.py").write_text('__version__ = "1.0.0"\n', encoding="utf-8")
    (tmp_path / "uv.lock").write_text(
        '[[package]]\nname = "dependency"\nversion = "1.0.0"\n\n'
        '[[package]]\nname = "personal-jarvis"\nversion = "1.0.0"\n'
        'source = { editable = "." }\n',
        encoding="utf-8",
    )
    (tmp_path / "CHANGELOG.md").write_text(
        "# Changelog\n\n## [Unreleased]\n\n---\n\n## [1.0.0] — 2026-01-01\n\n- old\n",
        encoding="utf-8",
    )
    inventory = tmp_path / "external-licenses" / "inventory.json"
    inventory.parent.mkdir()
    original = (tmp_path / "uv.lock").read_text(encoding="utf-8")
    sha = hashlib.sha256(original.encode()).hexdigest()
    record = {"inputs": {"uv.lock": sha}, "packages": {"example": {"verified": True}}}
    inventory.write_text(json.dumps(record), encoding="utf-8")

    # A release may not silently bless dependency edits made since the last review.
    (tmp_path / "uv.lock").write_text(original + "# changed\n", encoding="utf-8")
    with pytest.raises(ValueError, match="inventory"):
        cut_release.apply("1.1.0", "notes", "2026-09-28", tmp_path)
    assert 'version = "1.0.0"' in (tmp_path / "pyproject.toml").read_text(encoding="utf-8")
    assert json.loads(inventory.read_text(encoding="utf-8")) == record
    (tmp_path / "uv.lock").write_text(original, encoding="utf-8")

    cut_release.apply("1.1.0", "### Added\n\n- thing", "2026-09-28", tmp_path)
    updated = (tmp_path / "uv.lock").read_text(encoding="utf-8")
    record["inputs"]["uv.lock"] = hashlib.sha256(updated.encode()).hexdigest()
    assert json.loads(inventory.read_text(encoding="utf-8")) == record
    text = (tmp_path / "CHANGELOG.md").read_text(encoding="utf-8")
    assert text.index("## [Unreleased]") < text.index("## [1.1.0] — 2026-09-28")
    assert text.index("## [1.1.0]") < text.index("## [1.0.0]")
    assert cut_release.section_notes(text, "1.1.0") == "### Added\n\n- thing"
    lock = (tmp_path / "uv.lock").read_text(encoding="utf-8")
    assert 'name = "personal-jarvis"\nversion = "1.1.0"' in lock
    assert 'name = "dependency"\nversion = "1.0.0"' in lock
    from scripts.ci import release_admit

    assert release_admit.versions(tmp_path) == ("1.1.0", "1.1.0")
    assert release_admit.check_identity("v1.1.0", tmp_path) == []
    assert release_admit.check_identity("v1.2.0", tmp_path)


def test_flaky_file_metadata_cannot_waive_new_failures(tmp_path):
    baseline = tmp_path / "b.json"
    baseline.write_text(
        json.dumps({"flaky_files": ["tests/unit/x/test_timing.py"], "known_failures": []}),
        encoding="utf-8",
    )
    flip = _report(tmp_path / "r1.json", ["tests.unit.x.test_timing::test_ramp"])
    crash = _report(tmp_path / "r2.json", ["tests/unit/x/test_timing.py::<timeout 300s>"])
    other = _report(tmp_path / "r3.json", ["tests.unit.x.test_timing_other::test_a"])
    assert ratchet_tests.main(["check", "--baseline", str(baseline), str(flip)]) == 1
    assert ratchet_tests.main(["check", "--baseline", str(baseline), str(crash)]) == 1
    assert ratchet_tests.main(["check", "--baseline", str(baseline), str(other)]) == 1
    out = tmp_path / "b.json"
    assert ratchet_tests.main(["update", "--out", str(out), str(other)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["flaky_files"] == [
        "tests/unit/x/test_timing.py"
    ]
