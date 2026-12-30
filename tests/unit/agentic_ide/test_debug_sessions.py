"""The debugger against real programs: a Python script, a Python module, a Node script.

These tests start the test run's own interpreter (and Node, where it is
installed) with a small program from a temporary folder. They are the proof
that the tracer and the inspector client stop where they should and report
what the program holds.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import psutil
import pytest

from dodaios.agentic_ide.debugging import manager as debug_manager
from dodaios.agentic_ide.debugging.manager import DebugManager, describe, resolve_launch
from dodaios.agentic_ide.debugging.model import Breakpoint, DebugError
from dodaios.agentic_ide.debugging.python_session import find_python
from dodaios.agentic_ide.debugging.session import DebugSession
from dodaios.cli_ctl.client import (
    ASSISTANT,
    ASSISTANT_CALLER_ENV,
    ASSISTANT_IN_BYPASS,
    FROM_OUTSIDE_ENV,
    who_calls,
)
from dodaios.core import calling_program
from dodaios.core.app_call import BY_AGENT
from dodaios.safety.bypass import ORDER, OUTSIDE, asks_first

PY_PROGRAM = """\
import sys


class Post:
    def __init__(self, title, location=None):
        self.title = title
        self.location = location


def matches(post, query):
    normalized = query.strip().lower()
    return normalized in post.location.lower()


def main():
    posts = [Post("Kyoto", "Japan"), Post("Packing light")]
    print("args", sys.argv[1:])
    return [post.title for post in posts if matches(post, "Japan")]


main()
"""
PY_BREAK_LINE = 11  # normalized = ...

PY_LOOP = """\
import time

count = 0
print("ready", flush=True)
while True:
    count += 1
    time.sleep(0.01)
"""

JS_PROGRAM = """\
function matches(post, query) {
  const normalized = query.trim().toLowerCase();
  return post.location.toLowerCase().includes(normalized);
}
const posts = [{ title: 'Kyoto', location: 'Japan' }, { title: 'Packing light' }];
console.log('args', process.argv.slice(2).join(','));
console.log(posts.filter((post) => matches(post, 'Japan')).length);
"""
JS_BREAK_LINE = 2

TIMEOUT_S = 40.0


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "blog.py").write_text(PY_PROGRAM, encoding="utf-8")
    (tmp_path / "loop.py").write_text(PY_LOOP, encoding="utf-8")
    (tmp_path / "blog.js").write_text(JS_PROGRAM, encoding="utf-8")
    return tmp_path.resolve()


@pytest.fixture
def manager() -> Iterator[DebugManager]:
    made = DebugManager()
    yield made
    made.stop_all()


def wait_until(check: Callable[[], bool], what: str) -> None:
    deadline = time.monotonic() + TIMEOUT_S
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.02)
    raise AssertionError(f"timed out waiting for {what}")


def wait_for(session: DebugSession, status: str) -> None:
    wait_until(lambda: session.state().status == status, f"status {status}: {session.state()}")


def start_python(manager: DebugManager, project: Path, program: str, **options) -> DebugSession:
    return manager.start(
        workspace_id="w", root=project, program=program, runtime=sys.executable, **options
    )


def test_python_stops_at_a_breakpoint_with_its_stack_and_variables(manager, project) -> None:
    spot = Breakpoint(str(project / "blog.py"), PY_BREAK_LINE)
    session = start_python(manager, project, "blog.py", args=["a1"], breakpoints=[spot])
    wait_for(session, "paused")

    told = describe(session)
    pause = told["pause"]
    assert told["runtime"].startswith("Python 3.")
    assert pause["reason"] == "breakpoint"
    assert (pause["frames"][0]["name"], pause["frames"][0]["path"]) == ("matches", "blog.py")
    assert pause["frames"][0]["line"] == PY_BREAK_LINE
    assert pause["frames"][-1]["name"] == "<module>"
    assert told["breakpoints"] == [
        {"path": "blog.py", "line": PY_BREAK_LINE, "condition": "", "verified": True, "message": ""}
    ]
    variables = {item["name"]: item for item in pause["frames"][0]["scopes"][0]["variables"]}
    assert variables["query"]["value"] == "'Japan'"
    assert variables["post"]["type"] == "Post"

    inside = {item.name: item.value for item in session.expand(variables["post"]["ref"])}
    assert inside == {"title": "'Kyoto'", "location": "'Japan'"}
    assert session.evaluate(0, "post.title.upper()").value == "'KYOTO'"
    with pytest.raises(DebugError, match="NameError"):
        session.evaluate(0, "nothing_by_this_name")
    assert any(line["text"] == "args ['a1']" for line in told["output"])


def test_a_program_an_agent_debugs_tells_the_app_so(manager, project, monkeypatch) -> None:
    """What it asks of the app counts as the agent's, not as the person's. The app remembers
    that (``core.calling_program``), so it also holds for a program that shows nothing of it."""
    monkeypatch.setattr(subprocess.Popen, "__init__", subprocess.Popen.__init__)
    monkeypatch.setattr(calling_program, "_TOLD", {})
    for name in (calling_program.APP_ENV, calling_program.FILES_ENV):
        monkeypatch.setenv(name, "")
    calling_program.name_the_app()
    monkeypatch.setattr(psutil.Process, "environ", lambda _self: {})

    def works_for() -> str:
        session = start_python(manager, project, "loop.py")
        above = calling_program.environments(session._process.pid, stop=os.getpid())
        session.stop()
        wait_for(session, "exited")
        return who_calls(above)[0]

    token = BY_AGENT.set(True)
    try:
        assert works_for() == ASSISTANT_IN_BYPASS
        with asks_first():
            assert works_for() == ASSISTANT
    finally:
        BY_AGENT.reset(token)
    assert works_for() == ""


def test_python_steps_then_pauses_on_the_error_nothing_caught(manager, project) -> None:
    spot = Breakpoint(str(project / "blog.py"), PY_BREAK_LINE)
    session = start_python(manager, project, "blog.py", breakpoints=[spot])
    wait_for(session, "paused")

    session.resume("next")
    wait_until(
        lambda: (
            (session.state().pause is not None)
            and session.state().pause.frames[0].line == PY_BREAK_LINE + 1
        ),
        "the step to the next line",
    )
    assert session.state().pause.reason == "step"

    session.set_breakpoints([])
    session.resume("continue")
    wait_until(
        lambda: (session.state().pause is not None) and session.state().pause.reason == "exception",
        "the pause on the uncaught error",
    )
    pause = session.state().pause
    assert pause.exception_type == "AttributeError"
    assert "lower" in pause.exception_message
    assert pause.frames[0].name == "matches"
    assert pause.frames[0].line == PY_BREAK_LINE + 1

    session.resume("continue")
    wait_for(session, "exited")
    state = session.state()
    assert state.exit_code == 1
    assert state.stopped is False
    assert any("AttributeError" in line.text for line in state.output if line.stream == "stderr")


def test_python_module_runs_like_dash_m(manager, project) -> None:
    package = project / "tools"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "hello.py").write_text("name = __name__\nprint('module', name)\n", encoding="utf-8")
    spot = Breakpoint(str(package / "hello.py"), 2)
    session = start_python(manager, project, "tools.hello", module=True, breakpoints=[spot])
    wait_for(session, "paused")
    variables = session.state().pause.frames[0].scopes[0].variables
    assert ("name", "'__main__'") in {(item.name, item.value) for item in variables}
    session.resume("continue")
    wait_for(session, "exited")
    assert session.state().exit_code == 0
    assert [line.text for line in session.state().output] == ["module __main__"]


@pytest.mark.parametrize(
    ("work", "told"),
    [
        (None, "- -"),  # the person's own click
        ("", f"{ASSISTANT_IN_BYPASS} -"),
        (ORDER, f"{ASSISTANT} -"),
        (OUTSIDE, f"{ASSISTANT} 1"),
    ],
)
def test_a_program_is_told_whose_work_starts_it(
    manager, project, monkeypatch, work: str | None, told: str
) -> None:
    """As a shell line of that work is; the first look at the interpreter as well."""
    names = (ASSISTANT_CALLER_ENV, FROM_OUTSIDE_ENV)
    for name in names:
        monkeypatch.delenv(name, raising=False)
    (project / "who.py").write_text(
        f"import os\nprint(*(os.environ.get(name, '-') for name in {names!r}))\n", encoding="utf-8"
    )
    runtime, log = Path(sys.executable), project / "told.txt"
    if sys.platform != "win32":
        runtime = project / "python"
        runtime.write_text(
            f'#!/bin/sh\necho "${{{names[0]}:--}} ${{{names[1]}:--}}" >> "{log}"\n'
            f'exec "{sys.executable}" "$@"\n',
            encoding="utf-8",
        )
        runtime.chmod(0o755)
    by_agent = BY_AGENT.set(work is not None)
    try:
        with asks_first(work or ""):
            session = manager.start(
                workspace_id="w", root=project, program="who.py", runtime=str(runtime)
            )
    finally:
        BY_AGENT.reset(by_agent)
    wait_for(session, "exited")
    assert [line.text for line in session.state().output if line.stream == "stdout"] == [told]
    assert sys.platform == "win32" or log.read_text(encoding="utf-8").splitlines() == [told, told]


def test_python_pause_then_stop_ends_the_program(manager, project) -> None:
    session = start_python(manager, project, "loop.py")
    # Wait until the program is in its loop: only then does `count` exist.
    wait_until(lambda: any(line.text == "ready" for line in session.state().output), "the loop")
    session.pause()
    wait_for(session, "paused")
    pause = session.state().pause
    assert pause.reason == "pause"
    assert int(session.evaluate(pause.frames[-1].id, "count").value) >= 0

    process = session._process
    assert describe(session)["stopped"] is False
    session.stop()
    wait_for(session, "exited")
    assert process is not None and process.poll() is not None
    # Ended by the person: the window says "Stopped", not the system's exit code.
    assert describe(session)["stopped"] is True


def test_python_pause_asked_before_the_first_line_is_not_lost(manager, project) -> None:
    session = start_python(manager, project, "loop.py")
    # "running" is reported as soon as the tracer answers, before the program's first line.
    wait_for(session, "running")
    session.pause()
    wait_for(session, "paused")
    assert session.state().pause.reason == "pause"
    assert session.evaluate(session.state().pause.frames[0].id, "1 + 1").value == "2"


def test_a_breakpoint_on_a_line_that_does_not_exist_is_reported(manager, project) -> None:
    session = start_python(
        manager, project, "blog.py", breakpoints=[Breakpoint(str(project / "blog.py"), 999)]
    )
    wait_until(lambda: session.state().breakpoints[0].verified is False, "the refused breakpoint")
    assert session.state().breakpoints[0].message


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_node_stops_at_a_breakpoint_then_on_the_error(manager, project) -> None:
    spot = Breakpoint(str(project / "blog.js"), JS_BREAK_LINE)
    session = manager.start(
        workspace_id="w", root=project, program="blog.js", args=["a1"], breakpoints=[spot]
    )
    wait_for(session, "paused")
    told = describe(session)
    pause = told["pause"]
    assert told["runtime"].startswith("Node.js v")
    assert pause["reason"] == "breakpoint"
    assert (pause["frames"][0]["name"], pause["frames"][0]["path"]) == ("matches", "blog.js")
    assert pause["frames"][0]["line"] == JS_BREAK_LINE
    local = next(scope for scope in pause["frames"][0]["scopes"] if scope["name"] == "local")
    variables = {item["name"]: item for item in local["variables"]}
    assert variables["query"]["value"] == '"Japan"'
    inside = {item.name: item.value for item in session.expand(variables["post"]["ref"])}
    assert inside == {"title": '"Kyoto"', "location": '"Japan"'}
    assert session.evaluate(0, "post.title.length").value == "5"
    with pytest.raises(DebugError):
        session.evaluate(0, "nothingByThisName")

    session.set_breakpoints([])
    session.resume("continue")
    wait_until(
        lambda: (session.state().pause is not None) and session.state().pause.reason == "exception",
        "the pause on the uncaught error",
    )
    assert session.state().pause.exception_type == "TypeError"
    session.resume("continue")
    wait_for(session, "exited")
    state = session.state()
    assert state.exit_code not in (0, None)
    assert "args a1" in [line.text for line in state.output]
    assert not any("Debugger listening" in line.text for line in state.output)


def test_only_a_supported_file_inside_the_workspace_is_started(project: Path) -> None:
    (project / "notes.txt").write_text("x", encoding="utf-8")
    outside = project.parent / "elsewhere.py"
    outside.write_text("print(1)\n", encoding="utf-8")
    refusals = {
        "": "bad_target",
        "missing.py": "bad_target",
        str(outside): "bad_target",
        "../elsewhere.py": "bad_target",
        "notes.txt": "unsupported",
    }
    for program, code in refusals.items():
        with pytest.raises(DebugError) as refused:
            resolve_launch(project, program, (), False, "")
        assert refused.value.code == code, program
    with pytest.raises(DebugError) as refused:
        resolve_launch(project, "not a module", (), True, "")
    assert refused.value.code == "bad_target"

    kind, launch = resolve_launch(project, "blog.py", ("x",), False, "")
    assert kind.language == "python"
    assert (launch.label, launch.args, launch.cwd) == ("blog.py", ("x",), project)


def test_no_more_programs_than_the_limit_run_at_once(manager, project, monkeypatch) -> None:
    monkeypatch.setattr(debug_manager, "MAX_LIVE_SESSIONS", 1)
    first = start_python(manager, project, "loop.py")
    with pytest.raises(DebugError) as refused:
        start_python(manager, project, "loop.py")
    assert refused.value.code == "too_many"
    manager.remove(first.id)
    assert manager.sessions() == []


def test_the_workspace_environment_is_the_first_interpreter(tmp_path: Path) -> None:
    binary = ("Scripts", "python.exe") if sys.platform == "win32" else ("bin", "python")
    interpreter = tmp_path.joinpath(".venv", *binary)
    interpreter.parent.mkdir(parents=True)
    interpreter.write_text("", encoding="utf-8")
    assert find_python(tmp_path) == str(interpreter)
    with pytest.raises(DebugError) as refused:
        find_python(tmp_path, "no-such-python-anywhere")
    assert refused.value.code == "no_runtime"
