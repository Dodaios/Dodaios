"""Tests for the worktree-scoped tools of the in-process API worker."""
from __future__ import annotations

import asyncio
import json
import os
import re
import shlex
import sys
import time
from pathlib import Path

import pytest

from dodaios.missions.workers import api_agent_tools as aat
from dodaios.missions.workers.api_agent_tools import (
    WORKER_TOOL_SPECS,
    execute_worker_tool,
    execute_worker_tool_async,
    tool_writes_file,
)


def test_specs_cover_the_core_tools() -> None:
    names = {t["name"] for t in WORKER_TOOL_SPECS}
    assert names == {"Write", "Read", "Edit", "RunCommand", "Ls"}
    # every spec is OpenAI/Anthropic-translatable
    for t in WORKER_TOOL_SPECS:
        assert t["description"]
        assert t["input_schema"]["type"] == "object"


def test_write_then_read_roundtrip(tmp_path: Path) -> None:
    out, err = execute_worker_tool(
        "Write", {"file_path": "a/b.txt", "content": "hi"}, worktree=tmp_path
    )
    assert err is False
    assert (tmp_path / "a" / "b.txt").read_text(encoding="utf-8") == "hi"
    out, err = execute_worker_tool("Read", {"file_path": "a/b.txt"}, worktree=tmp_path)
    assert err is False and out == "hi"


def test_edit_replaces_first_occurrence(tmp_path: Path) -> None:
    (tmp_path / "f.txt").write_text("foo bar foo", encoding="utf-8")
    out, err = execute_worker_tool(
        "Edit", {"file_path": "f.txt", "old_string": "foo", "new_string": "X"}, worktree=tmp_path
    )
    assert err is False
    assert (tmp_path / "f.txt").read_text(encoding="utf-8") == "X bar foo"


def test_edit_missing_old_string_is_error(tmp_path: Path) -> None:
    (tmp_path / "f.txt").write_text("abc", encoding="utf-8")
    out, err = execute_worker_tool(
        "Edit", {"file_path": "f.txt", "old_string": "zzz", "new_string": "X"}, worktree=tmp_path
    )
    assert err is True
    assert (tmp_path / "f.txt").read_text(encoding="utf-8") == "abc"  # unchanged


def test_read_missing_file_is_error(tmp_path: Path) -> None:
    out, err = execute_worker_tool("Read", {"file_path": "nope.txt"}, worktree=tmp_path)
    assert err is True


def test_ls_lists_entries(tmp_path: Path) -> None:
    (tmp_path / "x.txt").write_text("1", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    out, err = execute_worker_tool("Ls", {}, worktree=tmp_path)
    assert err is False
    assert "x.txt" in out and "sub/" in out


@pytest.mark.asyncio
async def test_command_runs_directly_in_worktree(tmp_path: Path) -> None:
    (tmp_path / "show_cwd.py").write_text(
        "from pathlib import Path\nprint(Path.cwd().name)\n", encoding="utf-8"
    )
    out, err = await execute_worker_tool_async(
        "RunCommand",
        {"program": "python", "args": ["show_cwd.py"]},
        worktree=tmp_path,
    )
    assert err is False
    assert tmp_path.name in out


@pytest.mark.asyncio
async def test_command_nonzero_exit_is_error(tmp_path: Path) -> None:
    (tmp_path / "fail.py").write_text(
        "raise SystemExit(3)\n", encoding="utf-8"
    )
    out, err = await execute_worker_tool_async(
        "RunCommand",
        {"program": "python", "args": ["fail.py"]},
        worktree=tmp_path,
    )
    assert err is True
    assert "exit 3" in out


@pytest.mark.asyncio
async def test_command_arguments_reach_the_program_as_separate_words(tmp_path: Path) -> None:
    (tmp_path / "show_args.py").write_text(
        "import json, sys\nprint(json.dumps(sys.argv[1:]))\n", encoding="utf-8"
    )
    words = ["two words", "se\u00f1al", "--label=caf\u00e9 au lait", "-x"]
    out, err = await execute_worker_tool_async(
        "RunCommand",
        {"program": "python", "args": ["show_args.py", *words]},
        worktree=tmp_path,
    )
    assert err is False, out
    assert json.loads(out) == words


def test_windows_launcher_names_no_cmdlet() -> None:
    """A cmdlet sends PowerShell through module discovery before every command.

    With the mission-scoped profile there is no analysis cache, so on a machine
    with many installed modules that lookup cost tens of seconds per command.
    """
    assert re.findall(r"\b[A-Za-z]+-[A-Za-z]+\b", aat._WINDOWS_GATE_SCRIPT) == []


def test_path_escape_is_rejected_on_write(tmp_path: Path) -> None:
    """The model must never write outside the worktree (../ escape)."""
    out, err = execute_worker_tool(
        "Write", {"file_path": "../escape.txt", "content": "x"}, worktree=tmp_path
    )
    assert err is True
    assert "escape" in out.lower()
    assert not (tmp_path.parent / "escape.txt").exists()


def test_absolute_path_outside_worktree_rejected(tmp_path: Path) -> None:
    out, err = execute_worker_tool(
        "Write", {"file_path": str(tmp_path.parent / "x.txt"), "content": "x"}, worktree=tmp_path
    )
    assert err is True


def test_unknown_tool_is_error(tmp_path: Path) -> None:
    out, err = execute_worker_tool("Frobnicate", {}, worktree=tmp_path)
    assert err is True


def test_tool_writes_file_predicate() -> None:
    assert tool_writes_file("Write") and tool_writes_file("Edit")
    assert not tool_writes_file("Read") and not tool_writes_file("RunCommand")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool_input", "message"),
    [
        ({"program": "python", "args": ["../outside.py"]}, "escapes"),
        ({"program": "../python", "args": []}, "executable name"),
        ({"program": "python", "args": ["-c", "print('x')"]}, "inline"),
        ({"program": "py", "args": ["-c", "print('x')"]}, "inline"),
        ({"program": "bash", "args": ["-c", "echo x"]}, "shell"),
        ({"program": "env", "args": ["python", "build.py"]}, "shell"),
        ({"program": "pythonw", "args": ["build.py"]}, "shell"),
        ({"program": "npx", "args": ["vite"]}, "package-exec"),
        ({"program": "npm", "args": ["exec", "vite"]}, "package-exec"),
        ({"program": "git", "args": ["config", "alias.x", "!cmd"]}, "git"),
        ({"program": "git", "args": ["-c", "alias.x=!cmd", "x"]}, "git"),
        ({"program": "curl", "args": ["file:///etc/passwd"]}, "local-file"),
        ({"program": "curl", "args": ["--data", "@../secret"]}, "local-file"),
        ({"program": "python", "args": "script.py"}, "array"),
    ],
)
async def test_command_policy_rejects_unsafe_shapes(
    tmp_path: Path, tool_input: dict[str, object], message: str
) -> None:
    out, err = await execute_worker_tool_async(
        "RunCommand", tool_input, worktree=tmp_path
    )
    assert err is True
    assert message in out.lower()


def test_command_policy_keeps_reviewable_build_and_network_shapes(tmp_path: Path) -> None:
    assert aat._validated_command(
        "git", ["--no-pager", "status"], worktree=tmp_path
    ) == ("git", ("--no-pager", "status"))
    assert aat._validated_command(
        "npm", ["run", "build"], worktree=tmp_path
    ) == ("npm", ("run", "build"))
    assert aat._validated_command(
        "curl", ["https://example.com/status"], worktree=tmp_path
    ) == ("curl", ("https://example.com/status",))


@pytest.mark.asyncio
async def test_command_rejects_absolute_path_outside_worktree(tmp_path: Path) -> None:
    out, err = await execute_worker_tool_async(
        "RunCommand",
        {"program": "python", "args": [str(tmp_path.parent / "outside.py")]},
        worktree=tmp_path,
    )
    assert err is True
    assert "escapes" in out.lower()

    out, err = await execute_worker_tool_async(
        "RunCommand",
        {
            "program": "python",
            "args": [f"--unknown-output={tmp_path.parent / 'outside.txt'}"],
        },
        worktree=tmp_path,
    )
    assert err is True
    assert "escapes" in out.lower()


@pytest.mark.asyncio
async def test_command_environment_does_not_forward_credentials(tmp_path: Path) -> None:
    (tmp_path / "show_env.py").write_text(
        "import os\n"
        "print(os.environ.get('OPENAI_API_KEY', 'missing'))\n"
        "print(os.environ.get('HOME', ''))\n",
        encoding="utf-8",
    )
    runtime_dir = tmp_path / "runtime"
    out, err = await execute_worker_tool_async(
        "RunCommand",
        {"program": "python", "args": ["show_env.py"]},
        worktree=tmp_path,
        env={"PATH": os.environ.get("PATH", ""), "OPENAI_API_KEY": "secret"},
        runtime_dir=runtime_dir,
    )
    assert err is False
    assert out.splitlines()[0] == "missing"
    assert str(runtime_dir / "home") in out


def test_command_environment_keeps_safe_portability_without_proxy_credentials(
    tmp_path: Path,
) -> None:
    ca_bundle = tmp_path / "corporate-ca.pem"
    ca_bundle.write_text("PUBLIC CA\n", encoding="ascii")
    unsafe_bundle = tmp_path / "unsafe-ca.pem"
    unsafe_bundle.write_text("PRIVATE KEY\n", encoding="ascii")
    runtime_dir = tmp_path / "runtime"
    env = aat._command_environment(
        {
            "PATH": os.environ.get("PATH", ""),
            "JAVA_HOME": str(tmp_path / "jdk"),
            "HTTPS_PROXY": "http://proxy.example:8080",
            "HTTP_PROXY": "http://user:password@proxy.example:8080",
            "ALL_PROXY": "http://proxy.example:8080?token=secret",
            "REQUESTS_CA_BUNDLE": str(ca_bundle),
            "CURL_CA_BUNDLE": str(unsafe_bundle),
            "OPENAI_API_KEY": "must-not-cross",
        },
        runtime_dir=runtime_dir,
    )
    assert env["JAVA_HOME"] == str(tmp_path / "jdk")
    assert env["HTTPS_PROXY"] == "http://proxy.example:8080"
    assert "HTTP_PROXY" not in env
    assert "ALL_PROXY" not in env
    assert "OPENAI_API_KEY" not in env
    assert "CURL_CA_BUNDLE" not in env
    staged_ca = Path(env["REQUESTS_CA_BUNDLE"])
    assert staged_ca.parent == runtime_dir / "certificates"
    assert staged_ca.read_text(encoding="ascii") == "PUBLIC CA\n"


def test_frozen_python_never_resolves_to_jarvis_executable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    jarvis_exe = str(Path("C:/Program Files/Jarvis/Jarvis.exe"))
    monkeypatch.setattr(aat.sys, "frozen", True, raising=False)
    monkeypatch.setattr(aat.sys, "executable", jarvis_exe)
    monkeypatch.setattr(aat.shutil, "which", lambda *_args, **_kwargs: jarvis_exe)

    with pytest.raises(aat.CommandPolicyError, match="the app executable will never"):
        aat._resolve_program("python", {"PATH": "unused"})


def test_frozen_python_uses_a_distinct_path_interpreter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    jarvis_exe = str(Path("C:/Program Files/Jarvis/Jarvis.exe"))
    real_python = str(Path("C:/Python311/python.exe"))
    monkeypatch.setattr(aat.sys, "frozen", True, raising=False)
    monkeypatch.setattr(aat.sys, "executable", jarvis_exe)

    def _which(candidate: str, **_kwargs: object) -> str | None:
        if candidate == "python":
            return jarvis_exe
        if candidate == "python3":
            return real_python
        return None

    monkeypatch.setattr(aat.shutil, "which", _which)
    assert aat._resolve_program("python", {"PATH": "unused"}) == (real_python, ())


def test_command_timeout_allows_long_builds_but_remains_bounded() -> None:
    assert aat._command_timeout(None) == 120.0
    assert aat._command_timeout(600) == 600.0
    with pytest.raises(aat.CommandPolicyError, match="600"):
        aat._command_timeout(601)


@pytest.mark.asyncio
async def test_command_pid_is_assigned_to_mission_container(tmp_path: Path) -> None:
    (tmp_path / "ok.py").write_text("print('ok')\n", encoding="utf-8")

    class _Job:
        def __init__(self) -> None:
            self.assigned: list[int] = []

        def assign(self, pid: int) -> None:
            self.assigned.append(pid)

    job = _Job()
    out, err = await execute_worker_tool_async(
        "RunCommand",
        {"program": "python", "args": ["ok.py"]},
        worktree=tmp_path,
        job=job,
    )
    assert err is False and out == "ok"
    assert len(job.assigned) == 1
    assert job.assigned[0] > 0


def _tree_script(tmp_path: Path, *, fast_leader: bool = False) -> Path:
    script = tmp_path / "spawn_tree.py"
    script.write_text(
        "import subprocess, sys, time\n"
        "from pathlib import Path\n"
        "flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)\n"
        "child = subprocess.Popen(\n"
        "    [sys.executable, str(Path(__file__).with_name('sleep.py'))],\n"
        "    creationflags=flags,\n"
        ")\n"
        "Path('child.pid').write_text(str(child.pid), encoding='utf-8')\n"
        + ("pass\n" if fast_leader else "time.sleep(60)\n"),
        encoding="utf-8",
    )
    (tmp_path / "sleep.py").write_text("import time\ntime.sleep(60)\n", encoding="utf-8")
    return script


# Bounds for event-driven waits below; each returns as soon as its condition
# holds. On Windows a command runs behind a PowerShell containment launcher,
# and a hosted runner starts a process far slower than a desktop does, so a
# short bound measures the runner, not the containment.
_TREE_START_TIMEOUT_S = 120.0
_TREE_REAP_TIMEOUT_S = 30.0


async def _wait_for_pid_file(path: Path) -> int:
    deadline = time.monotonic() + _TREE_START_TIMEOUT_S
    while time.monotonic() < deadline:
        if path.is_file():  # noqa: ASYNC240 - tiny test synchronization probe
            return int(
                path.read_text(encoding="utf-8")  # noqa: ASYNC240 - tiny pid file
            )
        await asyncio.sleep(0.02)
    raise AssertionError("child pid file was not created")


async def _assert_pid_gone(pid: int) -> None:
    psutil = pytest.importorskip("psutil")
    deadline = time.monotonic() + _TREE_REAP_TIMEOUT_S
    while time.monotonic() < deadline:
        if not psutil.pid_exists(pid):
            return
        await asyncio.sleep(0.05)
    with pytest.raises(psutil.NoSuchProcess):
        process = psutil.Process(pid)
        if process.is_running():
            raise AssertionError(f"descendant process {pid} survived command cleanup")


class _TimeoutClockStartsWithTree:
    """Stands in for ``asyncio`` inside ``api_agent_tools`` for one command.

    The command's timeout clock normally starts when the launcher gate opens.
    On a loaded runner the launcher can take longer than any short timeout to
    start the target, so the timeout fired before the descendant under test
    existed. This proxy delays only the FIRST ``wait_for`` — the command's own
    timeout wait — until the descendant has written its pid file; the real
    timeout, kill and Job/process-group cleanup then run unchanged. Every other
    attribute is the real ``asyncio``.
    """

    def __init__(self, pid_file: Path) -> None:
        self._pid_file = pid_file
        self._armed = True

    def __getattr__(self, name: str) -> object:
        return getattr(asyncio, name)

    async def wait_for(
        self,
        aw: object,
        timeout: float | None,  # noqa: ASYNC109 - mirrors asyncio.wait_for
    ) -> object:
        if self._armed:
            self._armed = False
            try:
                await _wait_for_pid_file(self._pid_file)
            except BaseException:
                close = getattr(aw, "close", None)
                if callable(close):
                    close()
                raise
        return await asyncio.wait_for(aw, timeout)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_command_timeout_reaps_descendant_tree(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _tree_script(tmp_path)
    monkeypatch.setattr(aat, "asyncio", _TimeoutClockStartsWithTree(tmp_path / "child.pid"))
    out, err = await execute_worker_tool_async(
        "RunCommand",
        {"program": "python", "args": ["spawn_tree.py"], "timeout_s": 2.0},
        worktree=tmp_path,
    )
    child_pid = await _wait_for_pid_file(tmp_path / "child.pid")
    assert err is True
    assert "timed out" in out.lower()
    await _assert_pid_gone(child_pid)


@pytest.mark.asyncio
async def test_command_cancellation_reaps_descendant_tree(tmp_path: Path) -> None:
    _tree_script(tmp_path)
    task = asyncio.create_task(
        execute_worker_tool_async(
            "RunCommand",
            {"program": "python", "args": ["spawn_tree.py"]},
            worktree=tmp_path,
        )
    )
    child_pid = await _wait_for_pid_file(tmp_path / "child.pid")
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await _assert_pid_gone(child_pid)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Job Object guarantee")
@pytest.mark.asyncio
async def test_windows_fast_leader_cannot_leave_descendant(tmp_path: Path) -> None:
    _tree_script(tmp_path, fast_leader=True)
    out, err = await execute_worker_tool_async(
        "RunCommand",
        {"program": "python", "args": ["spawn_tree.py"]},
        worktree=tmp_path,
    )
    child_pid = await _wait_for_pid_file(tmp_path / "child.pid")
    assert err is False, out
    await _assert_pid_gone(child_pid)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Job Object guarantee")
@pytest.mark.asyncio
async def test_windows_noop_job_fails_before_target_start(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    marker = tmp_path / "started.txt"
    (tmp_path / "target.py").write_text(
        "from pathlib import Path\nPath('started.txt').write_text('bad')\n",
        encoding="utf-8",
    )
    from dodaios.missions.isolation.job_object import AlwaysOpenJobObject

    monkeypatch.setattr(
        aat,
        "WindowsJobObject",
        lambda name, **_kwargs: AlwaysOpenJobObject(name),
    )
    out, err = await execute_worker_tool_async(
        "RunCommand",
        {"program": "python", "args": ["target.py"]},
        worktree=tmp_path,
    )
    assert err is True
    assert "containment" in out.lower()
    assert not marker.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Job Object guarantee")
@pytest.mark.asyncio
async def test_windows_assignment_failure_never_opens_target_gate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    marker = tmp_path / "started.txt"
    (tmp_path / "target.py").write_text(
        "from pathlib import Path\nPath('started.txt').write_text('bad')\n",
        encoding="utf-8",
    )

    class _FailingJob:
        handle = object()
        closed = False

        def assign(self, _pid: int) -> None:
            raise OSError("simulated assignment failure")

        async def close(self) -> None:
            self.closed = True

    monkeypatch.setattr(aat, "WindowsJobObject", lambda *_args, **_kwargs: _FailingJob())
    out, err = await execute_worker_tool_async(
        "RunCommand",
        {"program": "python", "args": ["target.py"]},
        worktree=tmp_path,
    )
    assert err is True
    assert "assignment failed" in out.lower()
    assert not marker.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Job Object guarantee")
@pytest.mark.asyncio
async def test_windows_breakaway_retry_is_contained_or_fails_before_target(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The generic worker retry cannot bypass the strict command gate."""
    from dodaios.missions.workers import process_utils

    marker = tmp_path / "started.txt"
    (tmp_path / "target.py").write_text(
        "from pathlib import Path\nPath('started.txt').write_text('ok')\n",
        encoding="utf-8",
    )
    breakaway = 0x01000000
    original_create = asyncio.create_subprocess_exec
    seen_flags: list[int] = []

    async def _deny_first_breakaway(*cmd: str, **kwargs: object):  # noqa: ANN202
        flags = int(kwargs.get("creationflags", 0))
        seen_flags.append(flags)
        if len(seen_flags) == 1 and flags & breakaway:
            raise PermissionError(5, "simulated parent Job breakaway denial")
        return await original_create(*cmd, **kwargs)

    monkeypatch.setattr(process_utils.asyncio, "create_subprocess_exec", _deny_first_breakaway)
    out, err = await execute_worker_tool_async(
        "RunCommand",
        {"program": "python", "args": ["target.py"]},
        worktree=tmp_path,
    )

    assert len(seen_flags) == 2
    assert seen_flags[0] & breakaway
    assert not seen_flags[1] & breakaway
    if err:
        # Some ambient Windows jobs reject nested assignment. The trusted
        # launcher still cannot open its target gate in that case.
        assert "assignment failed" in out.lower()
        assert not marker.exists()
    else:
        assert marker.read_text(encoding="utf-8") == "ok"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process-group guarantee")
@pytest.mark.asyncio
async def test_posix_assignment_failure_never_opens_target_gate(tmp_path: Path) -> None:
    marker = tmp_path / "started.txt"
    (tmp_path / "target.py").write_text(
        "from pathlib import Path\nPath('started.txt').write_text('bad')\n",
        encoding="utf-8",
    )

    class _FailingJob:
        def assign(self, _pid: int) -> None:
            raise OSError("simulated assignment failure")

    out, err = await execute_worker_tool_async(
        "RunCommand",
        {"program": "python", "args": ["target.py"]},
        worktree=tmp_path,
        job=_FailingJob(),
    )
    assert err is True
    assert "assignment failed" in out.lower()
    assert not marker.exists()


@pytest.mark.parametrize(
    ("program", "args"),
    [
        ("python3.12", ["-c", "print(1)"]),
        ("python", ["-Sc", "print(1)"]),
        ("python", ["-W", "ignore", "-cprint(1)"]),
        ("node", ["--eval=1"]),
        ("node", ["--require", "./x.js", "-pe", "1"]),
        ("perl", ["-we", "1"]),
        ("timeout", ["5", "sh", "-c", "true"]),
        ("nohup", ["sh", "-c", "true"]),
        ("uv", ["run", "python", "-c", "1"]),
        ("uv", ["run", "sh", "-c", "true"]),
        ("npm", ["--offline", "exec", "-c", "true"]),
        ("npm", ["--prefix", "web", "x", "vite"]),
        ("pnpm", ["dlx", "vite"]),
        ("git", ["ls-remote", "--upload-pack=true;", "."]),
        ("git", ["ls-remote", "--upload-p=true;", "."]),
        ("git", ["clone", "ext::sh -c true", "x"]),
        ("git", ["rebase", "-x", "true", "HEAD~1"]),
        ("git", ["grep", "-Otrue", "x"]),
        ("git", ["submodule", "foreach", "true"]),
        ("dd", ["if={outside}", "of=copy"]),
        ("make", ["PREFIX={outside_dir}", "install"]),
        ("sort", ["-T{outside_dir}", "a.txt"]),
        ("curl", ["-T{outside}", "http://localhost:9/"]),
        ("osascript", ["-e", "beep"]),
        ("deno", ["eval", "1"]),
        ("tar", ["-cf", "copy", "-C{outside_dir}", "outside.txt"]),
        ("tar", ["-xf{outside}"]),
        ("make", ["-C../x"]),
        ("tar", ["-xvzf{outside}"]),
        ("tar", ["-xzvUf{outside}"]),
        ("tar", ["-C/", "-xf", "a.tar"]),
        ("tar", ["-xC//", "-f", "a.tar"]),
        ("docker", ["run", "-itv/:/h", "image"]),
        ("curl", ["-sSLo{outside}", "http://localhost/a"]),
        ("docker", ["run", "-v/:/h", "img"]),
    ],
)
def test_command_policy_refuses_other_spellings(
    tmp_path: Path, program: str, args: list[str]
) -> None:
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    argv = [a.replace("{outside}", str(outside)).replace("{outside_dir}", str(tmp_path))
            for a in args]
    with pytest.raises((aat.CommandPolicyError, aat.WorktreeEscapeError)):
        aat._validated_command(program, argv, worktree=worktree)


@pytest.mark.parametrize(
    "line",
    [
        "python -m pytest -c pytest.ini tests",
        "python script.py -c config.json",
        "python -Werror -m unittest discover",
        "node -r ./setup.js index.js -p 3000",
        "npm --prefix web run build",
        "npm run exec-tests",
        "yarn test",
        "uv run pytest -q",
        "git clone --recurse-submodules https://example.com/a.git sub",
        "git diff --no-ext-diff --exclude-standard",
        "git push -u origin feature",
        "git grep --extended-regexp foo",
        "make PREFIX=build install",
        "sed -n s/a/b/ a.txt",
        'grep -rn "href=/" src',
        "tar -xzf in.tgz -C out",
        "cut -d/ -f2 a.txt",
        "sort -t/ -k2 a.txt",
        "awk -F/ '{print $2}' a.txt",
        "curl -d next=/dashboard http://localhost:3000/login",
        "python script.py base=/api",
        "git grep -n foreach src",
        "grep -rn href=/about src",
        "poetry add bash",
        "pip install -rrequirements/dev.txt",
        "pip install -ihttps://example.com/simple x",
        "python -m pytest -ctests/pytest.ini",
        "make -Csub/dir test",
        "pytest -ka/b",
        "rg -e..x src",
        "tar -xfdist/app.tar",
        "sed -es/a/b/ a.txt",
        "docker run -e A=/x img",
        "docker run -vdata:/data img",
        "sed -es/:/-/ a.txt",
        "pip install -rconf/dev",
    ],
)
def test_command_policy_keeps_ordinary_work(tmp_path: Path, line: str) -> None:
    program, *args = shlex.split(line)
    assert aat._validated_command(program, args, worktree=tmp_path) == (program, tuple(args))


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")
@pytest.mark.parametrize(
    ("output", "own", "then", "answer"),
    [
        ("subprocess.DEVNULL", "process_group=0", "", ("done", False)),
        # A child that holds the output keeps the command open.
        ("None", "process_group=0", "", ("Command timed out after 5s", True)),
        # Its own session: found only below its parent, which still runs.
        (
            "subprocess.DEVNULL",
            "start_new_session=True",
            "child.wait()",
            ("Command timed out after 5s", True),
        ),
    ],
    ids=["finished", "timed-out", "own-session"],
)
async def test_command_reaps_a_child_that_left_its_process_group(
    tmp_path: Path, output: str, own: str, then: str, answer: tuple[str, bool]
) -> None:
    psutil = pytest.importorskip("psutil")
    # process_group=0 is what coreutils `timeout` and shell job control do.
    (tmp_path / "leader.py").write_text(
        "import subprocess\nfrom pathlib import Path\n"
        f"child = subprocess.Popen(['sleep', '60'], {own}, "
        f"stdout={output}, stderr={output})\n"
        f"Path('child.pid').write_text(str(child.pid))\nprint('done')\n{then}\n",
        encoding="utf-8",
    )
    call = {"program": "python", "args": ["leader.py"], "timeout_s": 5}
    got = await asyncio.wait_for(
        execute_worker_tool_async("RunCommand", call, worktree=tmp_path), timeout=20
    )
    await asyncio.sleep(0.3)
    try:
        child = psutil.Process(int((tmp_path / "child.pid").read_text()))
        running = child.status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        running = False
    if running:
        child.kill()
    assert not running, "the child outlived its command"
    assert got == answer


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform == "win32", reason="POSIX launcher")
async def test_a_command_never_writes_over_what_an_earlier_one_left(tmp_path: Path) -> None:
    runtime, victim = tmp_path / "rt", tmp_path / "mine.txt"
    victim.write_text("mine", encoding="utf-8")
    (tmp_path / "ok.py").write_text("print('ok')", encoding="utf-8")
    call = {"program": "python", "args": ["ok.py"]}
    for _ in range(2):
        out, err = await execute_worker_tool_async(
            "RunCommand", call, worktree=tmp_path, runtime_dir=runtime
        )
        assert (out, err) == ("ok", False)
        for script in (runtime / "posix-launch").glob("*.sh"):
            script.unlink()
            script.symlink_to(victim)
    assert victim.read_text(encoding="utf-8") == "mine"


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["a\x00b", "loop/x"])
async def test_an_unusable_path_is_a_tool_error_the_model_can_correct(
    tmp_path: Path, path: str
) -> None:
    if sys.platform != "win32":
        (tmp_path / "loop").symlink_to(tmp_path / "loop")
    _out, err = await execute_worker_tool_async("Read", {"file_path": path}, worktree=tmp_path)
    assert err is True
