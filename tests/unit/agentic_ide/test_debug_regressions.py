"""Cases a review of the debugger found, each against a real program where it needs one."""

from __future__ import annotations

import re
import shutil
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from dodaios.agentic_ide.debugging import manager as debug_manager
from dodaios.agentic_ide.debugging import prompt
from dodaios.agentic_ide.debugging.manager import DebugManager, describe
from dodaios.agentic_ide.debugging.model import Breakpoint, DebugError, Launch
from dodaios.agentic_ide.debugging.node_session import url_pattern
from dodaios.agentic_ide.debugging.session import DebugSession
from tests.fakes.fake_debug_session import FakeDebugSession

TIMEOUT_S = 40.0
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")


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


def write(root: Path, name: str, text: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def start_python(manager: DebugManager, root: Path, program: str, **options) -> DebugSession:
    return manager.start(
        workspace_id="w", root=root, program=program, runtime=sys.executable, **options
    )


def test_python_step_out_stops_in_a_caller_whose_file_has_no_breakpoint(manager, tmp_path) -> None:
    root = tmp_path.resolve()
    util = write(root, "util.py", "def helper(x):\n    y = x + 1\n    return y\n")
    write(
        root,
        "main.py",
        "from util import helper\n\n\n"
        "def run():\n    value = helper(1)\n    doubled = value * 2\n    return doubled\n\n\n"
        "print(run())\n",
    )
    session = start_python(manager, root, "main.py", breakpoints=[Breakpoint(str(util), 2)])
    wait_for(session, "paused")
    first = describe(session)["pause"]
    assert (first["frames"][0]["name"], first["seq"]) == ("helper", 1)

    session.resume("out")
    # The first pause can clear between reads while the program steps out.
    wait_until(
        lambda: (pause := describe(session)["pause"]) is not None and pause["seq"] == 2,
        "the stop in the caller",
    )
    second = describe(session)["pause"]
    assert (second["frames"][0]["name"], second["frames"][0]["path"]) == ("run", "main.py")
    assert second["reason"] == "step"

    session.resume("continue")
    wait_for(session, "exited")
    assert session.state().exit_code == 0
    assert [line.text for line in session.state().output] == ["4"]


def test_python_program_is_compiled_as_it_wrote_itself(manager, tmp_path) -> None:
    root = tmp_path.resolve()
    write(root, "notes.py", "def f(x: int):\n    pass\n\n\nprint(f.__annotations__['x'] is int)\n")
    session = start_python(manager, root, "notes.py")
    wait_for(session, "exited")
    # With the tracer's own "from __future__ import annotations" the annotation
    # would be the text 'int', and only under the debugger.
    assert [line.text for line in session.state().output] == ["True"]


def test_python_value_that_fails_on_inspection_does_not_end_the_program(manager, tmp_path) -> None:
    root = tmp_path.resolve()
    program = write(
        root,
        "lazy.py",
        "class Lazy:\n"
        "    @property\n"
        "    def __class__(self):\n"
        "        raise RuntimeError('not configured')\n\n\n"
        "def main():\n"
        "    settings = Lazy()\n"
        "    marker = 1\n"
        "    return marker\n\n\n"
        "main()\nprint('done')\n",
    )
    session = start_python(manager, root, "lazy.py", breakpoints=[Breakpoint(str(program), 10)])
    wait_for(session, "paused")
    variables = {item.name: item for item in session.state().pause.frames[0].scopes[0].variables}
    assert variables["marker"].value == "1"
    assert "cannot be read" in variables["settings"].value

    session.resume("continue")
    wait_for(session, "exited")
    assert session.state().exit_code == 0
    assert [line.text for line in session.state().output] == ["done"]


@needs_node
def test_node_stop_while_paused_runs_none_of_the_next_lines(manager, tmp_path) -> None:
    root = tmp_path.resolve()
    proof = root / "written.txt"
    program = write(
        root,
        "save.js",
        "const fs = require('fs');\nconst target = process.argv[2];\n"
        "fs.writeFileSync(target, 'written');\nconsole.log('saved');\n",
    )
    session = manager.start(
        workspace_id="w",
        root=root,
        program="save.js",
        args=[str(proof)],
        breakpoints=[Breakpoint(str(program), 3)],
    )
    wait_for(session, "paused")
    session.stop()
    wait_for(session, "exited")
    time.sleep(0.5)
    assert not proof.exists()


@needs_node
def test_node_program_that_forks_itself_runs_to_its_end(manager, tmp_path) -> None:
    root = tmp_path.resolve()
    write(
        root,
        "parent.js",
        "const { fork } = require('child_process');\n"
        "if (process.argv[2] === 'child') {\n  console.log('child ran');\n  process.exit(0);\n}\n"
        "const child = fork(__filename, ['child']);\n"
        "child.on('exit', (code) => console.log('child exit ' + code));\n",
    )
    session = manager.start(workspace_id="w", root=root, program="parent.js")
    wait_for(session, "exited")
    assert session.state().exit_code == 0
    assert [line.text for line in session.state().output] == ["child ran", "child exit 0"]


@needs_node
def test_node_breakpoint_binds_in_a_folder_with_brackets_and_spaces(manager, tmp_path) -> None:
    root = tmp_path.resolve()
    program = write(
        root,
        "app (v2)/[id]/@scope page.js",
        "const answer = 41;\nconst next = answer + 1;\nconsole.log(next);\n",
    )
    session = manager.start(
        workspace_id="w",
        root=root,
        program="app (v2)/[id]/@scope page.js",
        breakpoints=[Breakpoint(str(program), 2)],
    )
    wait_for(session, "paused")
    told = describe(session)
    assert told["pause"]["frames"][0]["path"] == "app (v2)/[id]/@scope page.js"
    assert told["pause"]["frames"][0]["line"] == 2
    assert told["breakpoints"][0]["verified"] is True
    session.resume("continue")
    wait_for(session, "exited")
    assert session.state().exit_code == 0


@pytest.mark.parametrize(
    ("path", "addresses"),
    [
        (
            "/home/me/app (v2)/[id]/a.js",
            [
                "file:///home/me/app%20(v2)/[id]/a.js",
                "file:///home/me/app%20%28v2%29/%5Bid%5D/a.js",
            ],
        ),
        (
            "C:/Users/me/@scope/a+b.js",
            [
                "file:///C:/Users/me/@scope/a+b.js",
                "file:///c:/Users/me/%40scope/a%2Bb.js",
            ],
        ),
        ("/srv/straße/ä.mjs", ["file:///srv/stra%C3%9Fe/%C3%A4.mjs", "file:///srv/straße/ä.mjs"]),
    ],
)
def test_a_script_address_matches_however_its_characters_are_escaped(path, addresses) -> None:
    pattern = url_pattern(path)
    for address in addresses:
        assert re.search(pattern, address), address
    assert not re.search(pattern, addresses[0] + "x")
    assert not re.search(pattern, addresses[0].replace("a", "b", 1))


def test_a_failed_start_leaves_no_session(manager, tmp_path, monkeypatch) -> None:
    class Broken(FakeDebugSession):
        def start(self) -> None:
            raise RuntimeError("the system refused")

    root = tmp_path.resolve()
    write(root, "blog.py", "print(1)\n")
    monkeypatch.setitem(debug_manager.LANGUAGES, ".py", Broken)
    with pytest.raises(DebugError) as refused:
        manager.start(workspace_id="w", root=root, program="blog.py")
    assert refused.value.code == "start_failed"
    assert "the system refused" in str(refused.value)
    assert manager.sessions() == []


def test_a_session_that_never_got_a_process_ends_on_stop(tmp_path) -> None:
    class Idle(DebugSession):
        def _close_channel(self) -> None:
            return None

    session = Idle(
        session_id="s",
        workspace_id="w",
        root=tmp_path,
        launch=Launch(program="x.py", cwd=tmp_path, label="x.py"),
        breakpoints=[],
        on_change=lambda: None,
    )
    assert session.live
    session.stop()
    assert not session.live


def test_a_value_whose_own_text_repeats_a_credential_is_hidden(tmp_path) -> None:
    program = write(tmp_path, "blog.py", "print(1)\n")
    session = FakeDebugSession(
        session_id="s1",
        workspace_id="w",
        root=tmp_path,
        launch=Launch(program=str(program), cwd=tmp_path, label="blog.py"),
        breakpoints=[],
        on_change=lambda: None,
    )
    session.start()
    text = prompt.build_context(session, {"kind": "session"})["text"]

    assert "sk-live-SECRET" not in text
    assert f"- config: dict = {prompt.HIDDEN_INSIDE}" in text
    assert f"  - 'api_key': str = {prompt.HIDDEN}" in text
    assert "  - 'retries': int = 3" in text
    # A plain text value is the value itself: a word like "token" in it hides nothing.
    plain = prompt.Variable("message", "str", "'the token expired'")
    assert prompt._value(plain) == "'the token expired'"
