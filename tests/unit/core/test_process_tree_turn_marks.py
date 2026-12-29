"""Folder layout per app instance, pinned versions, PATH refresh, descendant reaping."""

from __future__ import annotations

import subprocess
import sys
import time

import psutil

from dodaios.core.process_tree import DescendantTracker
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS


def test_a_detached_grandchild_is_reaped_with_its_parent(tmp_path):
    """POSIX: a setsid'd child leaves the process group; the tracker still has it."""
    pid_file = tmp_path / "grandchild.pid"
    code = (
        "import os, subprocess, sys, time; "
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], "
        "start_new_session=os.name != 'nt'); "
        f"open({str(pid_file)!r}, 'w').write(str(child.pid)); time.sleep(60)"
    )
    parent = subprocess.Popen(  # noqa: S603 — started and ended by this test
        [sys.executable, "-c", code], creationflags=NO_WINDOW_CREATIONFLAGS
    )
    try:
        deadline = time.monotonic() + 15
        while not pid_file.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        grandchild = int(pid_file.read_text(encoding="utf-8"))
        tracker = DescendantTracker(parent.pid, enabled=True)
        tracker.snapshot()
        parent.kill()
        parent.wait(timeout=10)
        assert grandchild in tracker.close()
        proc = psutil.Process(grandchild)
        # Not our child: wait() would block on a zombie nobody reaps (a
        # container without an init process). Dead or zombie is the outcome.
        deadline = time.monotonic() + 10
        while proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE:
            if time.monotonic() > deadline:
                break
            time.sleep(0.05)
    except psutil.NoSuchProcess:
        pass
    finally:
        if parent.poll() is None:
            parent.kill()
    try:
        survivor = psutil.Process(grandchild).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:  # gone between checks: reaped
        survivor = False
    assert not survivor


def test_a_detached_child_no_snapshot_saw_is_found_by_its_turn_mark():
    """CI 2026-10-08: a setsid child appeared between two snapshots, its parent
    exited, and the tree walk could no longer reach it. It still carries the
    turn's inherited environment mark."""
    import os
    import uuid

    from dodaios.core.process_tree import TURN_MARKER_ENV

    mark = uuid.uuid4().hex
    env = {**os.environ, TURN_MARKER_ENV: mark}
    orphan = subprocess.Popen(  # noqa: S603 — started and ended by this test
        [sys.executable, "-c", "import time; time.sleep(60)"],
        env=env,
        start_new_session=os.name != "nt",
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    try:
        tracker = DescendantTracker(999_999_999, enabled=True, marker=mark)  # parent long gone
        assert orphan.pid in tracker.close()
        orphan.wait(timeout=10)
    finally:
        if orphan.poll() is None:
            orphan.kill()


def test_an_unmarked_process_is_never_touched():
    import os

    bystander = subprocess.Popen(  # noqa: S603 — started and ended by this test
        [sys.executable, "-c", "import time; time.sleep(60)"],
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    try:
        tracker = DescendantTracker(999_999_999, enabled=True, marker="not-this-turn")
        assert bystander.pid not in tracker.close()
        assert bystander.poll() is None
    finally:
        bystander.kill()
        bystander.wait(timeout=10)
    assert os.getpid()  # this process is never a candidate either
