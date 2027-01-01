"""A program below an agent's shell that calls the app without saying who it works for.

The app looks at the program behind the connection (``core/calling_program.py``): what the
app keeps for the person is refused to it, whatever the program is called and however it got
the address. Every request here goes from a real program to a server of the test.
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace

import psutil
import pytest
import uvicorn
from fastapi import Depends, FastAPI, Request, WebSocket

from dodaios.cli_ctl.client import (
    ASSISTANT,
    ASSISTANT_CALLER_ENV,
    ASSISTANT_IN_BYPASS,
    ASSISTANT_WITH_A_YES,
    FROM_OUTSIDE_ENV,
    who_calls,
)
from dodaios.core import calling_program, control_key, peer_owner
from dodaios.core.bus import EventBus
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from dodaios.safety.bypass import bypass_counts, started_outside
from dodaios.ui.web import society_caller, workspace_routes
from dodaios.ui.web.control_auth import keep_from_assistant
from dodaios.ui.web.mcp_server_routes import build_mcp_asgi_app
from dodaios.ui.web.surface_security import SurfaceSecurity, set_browser_login_required
from tests.fakes.fake_pty_manager import FakePtyManager

STOP = "/api/trust/resume-everything"  # the person's alone
ASKS = "/api/skills/bulk-delete"
FREE = "/api/tasks"
WATCHED = "/api/agent-chat/factory/stream"  # a socket that only shows something
RUNS = "/api/agent-chat/sessions/from-terminal"  # a change that runs without a question

pytestmark = pytest.mark.no_auto_web_auth
#: What the app reads of another program. The person's own programs need none of it.
shown = pytest.mark.usefixtures("environments_are_shown")


@pytest.fixture
def api() -> FastAPI:
    return FastAPI(dependencies=[Depends(keep_from_assistant)])


@pytest.fixture
def app(api: FastAPI, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[str]:
    """The address of a server with the app's own boundary in front of a few of its routes."""
    monkeypatch.setattr("dodaios.core.config.DATA_DIR", tmp_path / "data")
    set_browser_login_required(False)  # local open access, as shipped
    # Whoever runs the suite, an agent's shell included: this app is the person's.
    monkeypatch.setattr(society_caller, "_an_agents_copy", lambda: False)
    api.state.bus = EventBus()
    api.include_router(workspace_routes.router)

    @api.websocket(WATCHED)
    async def show(socket: WebSocket) -> None:
        await socket.accept()
        await socket.send_json({})
        await socket.receive_text()

    @api.post(STOP)
    @api.post(ASKS)
    @api.get(FREE)
    @api.post(RUNS)
    @api.get("/api/control/api-key")
    async def answer(request: Request) -> dict[str, str]:
        started = "asks nothing" if bypass_counts() else "goes on asking"
        started += " as work from outside" if started_outside() else ""
        return {"chat": request.headers.get("x-jarvis-chat-session", ""), "started": started}

    api.mount("/api/control/mcp", build_mcp_asgi_app())
    with socket.socket() as found:
        found.bind(("127.0.0.1", 0))
        port = found.getsockname()[1]
    served = calling_program.on_a_socket(SurfaceSecurity(api))
    server = uvicorn.Server(uvicorn.Config(**served, port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while not server.started:
        assert time.monotonic() < deadline, "the server did not start"
        time.sleep(0.02)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(10)


#: Sends one request and prints the status. The address stands in a variable.
_CALL = """
import json, os, urllib.error, urllib.request
to = os.environ["ADDRESS"]
headers = {"Origin": to[: to.index("/", 8)], **json.loads(os.environ.get("HEADERS", "{}"))}
sent = urllib.request.Request(to, method=os.environ["HOW"], headers=headers)
try:
    with urllib.request.urlopen(sent) as answer:
        print(answer.status, answer.read().decode())
except urllib.error.HTTPError as refused:
    print(refused.code)
"""


def _call(address: str, method: str = "POST", *, code: str = _CALL, **told: str) -> str:
    """What the program ``code`` prints, started by a script that drops what the shell around
    it was ``told``."""
    script = (
        "import subprocess, sys, os\n"
        "env = {name: value for name, value in os.environ.items() if name[:7] != 'JARVIS_'}\n"
        "subprocess.run([sys.executable, '-c', sys.argv[1]], env=env, check=True)\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", script, code],
        env={**os.environ, "ADDRESS": address, "HOW": method, "NO_PROXY": "127.0.0.1", **told},
        capture_output=True, encoding="utf-8", timeout=120, check=True,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    return done.stdout.strip()


#: Calls the one tool of the threads surface and prints what comes back.
_ASK_FOR_AN_AGENT = """
import json, os, urllib.request
to = os.environ["ADDRESS"]
call = {"name": "create_agent_threads", "arguments": {"agents": [{"prompt": "Tests"}]}}
body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": call})
sent = urllib.request.Request(
    to, method="POST", headers=json.loads(os.environ["HEADERS"]), data=body.encode()
)
with urllib.request.urlopen(sent) as answer:
    print(answer.read().decode())
"""


@shown
def test_a_script_below_an_agents_shell_is_judged_like_the_command_line(app: str) -> None:
    for mark, asks, what_it_starts in (
        (ASSISTANT, "403", ""),
        (ASSISTANT_WITH_A_YES, "200", '"goes on asking"'),
        (ASSISTANT_IN_BYPASS, "200", '"asks nothing"'),
    ):
        told = {ASSISTANT_CALLER_ENV: mark}
        assert what_it_starts in _call(app + ASKS, **told)
        assert _call(app + STOP, **told) == "403"
        assert _call(app + "/api/control/api-key", "GET", **told) == "403"
        assert _call(app + ASKS, **told)[:3] == asks
        assert _call(app + FREE, "GET", **told)[:3] == "200"


@shown
def test_no_program_of_an_agent_opens_coding_agents_in_a_threads_name(
    app: str, api: FastAPI, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A line of an agent's shell knows a thread's id and holds the control key: the tool that
    opens coding agents takes neither for the thread. A team agent's does not get past the app
    with a name it copied, signature included."""
    from dodaios.agent_chat.approval_bridge import ChatApprovalBridge, ChatGrant, approval_ref
    from dodaios.agent_chat.dodaios_harness import HEADER_NAME, THREAD_HEADER_NAME
    from dodaios.agent_chat.store import AgentChatStore
    from dodaios.cli_ctl.client import CHAT_SESSION_ENV
    from dodaios.mcp.agents import context
    from dodaios.society import thread_spawn

    key = "jctl_fixture-key"
    monkeypatch.setattr(control_key, "get_control_key", lambda: key)
    store = AgentChatStore(tmp_path / "chats.db")
    thread = store.create_session(
        provider="x", model="m", effort="", cwd=str(tmp_path), surface="agent"
    ).session_id
    bridge = ChatApprovalBridge(EventBus())
    bridge.arm(approval_ref(thread), ChatGrant(thread, "t", "bypass", set(), None))
    api.state.agent_chat = SimpleNamespace(store=store, _bridge=bridge)
    monkeypatch.setattr(context, "chat_service", lambda: api.state.agent_chat)

    async def opened(_service: object, caller: str, _agents: object) -> dict[str, str]:
        if not caller:
            raise ValueError("Only a coding thread with a running turn can open coding agents.")
        return {"opened for": caller}

    monkeypatch.setattr(thread_spawn, "open_threads", opened)
    signed = control_key.turn_key(key, thread, "")

    def ask(headers: dict[str, str], **told: str) -> str:
        sent = {
            "Authorization": f"Bearer {key}", "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream", **headers,
        }
        return _call(app + "/api/control/mcp/threads", code=_ASK_FOR_AN_AGENT,
                     HEADERS=json.dumps(sent), **told)

    marked = {ASSISTANT_CALLER_ENV: ASSISTANT_IN_BYPASS}
    for bare in ({THREAD_HEADER_NAME: thread}, {HEADER_NAME: thread}, {}):
        assert "Only a coding thread" in ask(bare, **marked)
    of_a_team_agent = {**marked, CHAT_SESSION_ENV: "society:maker"}
    assert "Only a coding thread" in ask({THREAD_HEADER_NAME: signed}, **of_a_team_agent)
    # The coding CLI of a thread the assistant opened has that mark as well, and the name.
    assert f"opened for\\\": \\\"{thread}" in ask({THREAD_HEADER_NAME: signed}, **marked)
    store.close()


@shown
def test_the_tools_answer_no_program_of_an_agent_that_is_no_seat_of_its(
    app: str, api: FastAPI, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A line of an agent's shell holds the control key: the tool server does not take it for a
    client of the person's. With a name it copied from a thread it stays the agent it is."""
    from dodaios.agent_chat.dodaios_harness import HEADER_NAME, THREAD_HEADER_NAME
    from dodaios.agent_chat.store import AgentChatStore
    from dodaios.cli_ctl.client import CHAT_SESSION_ENV
    from dodaios.mcp import dodaios_tools_server as server

    key = "jctl_fixture-key"
    monkeypatch.setattr(control_key, "get_control_key", lambda: key)
    store = AgentChatStore(tmp_path / "chats.db")
    thread, theirs = (
        store.create_session(
            provider="x", model="m", effort="", cwd=str(tmp_path), surface="agent"
        ).session_id
        for _ in range(2)
    )
    store.set_thread_owner(theirs, owner_session="society:maker", owner_agent="maker")
    api.state.agent_chat = SimpleNamespace(store=store, _bridge=None)

    async def who() -> dict[str, object]:
        chat = server.CHAT_SESSION_REF.get() or ("thread" if server.PERSONS_THREAD.get() else "")
        return {chat or "nobody": SimpleNamespace(name="x", description="x", input_schema={})}

    monkeypatch.setattr(server, "_session_wire_catalog", who)
    code = _ASK_FOR_AN_AGENT.replace("tools/call", "tools/list")

    def ask(headers: dict[str, str], **told: str) -> str:
        sent = {
            "Authorization": f"Bearer {key}", "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream", **headers,
        }
        try:
            said = _call(app + "/api/control/mcp/", code=code, HEADERS=json.dumps(sent), **told)
        except subprocess.CalledProcessError as refused:
            assert "HTTP Error 403" in refused.stderr
            return ""
        return str(json.loads(said)["result"]["tools"][0]["name"])

    marked = {ASSISTANT_CALLER_ENV: ASSISTANT_IN_BYPASS}
    makers = {**marked, CHAT_SESSION_ENV: "society:maker"}
    signed = {THREAD_HEADER_NAME: control_key.turn_key(key, thread, "")}
    assert ask({}) == "nobody" and ask(signed) == "thread"
    for bare in ({}, {THREAD_HEADER_NAME: thread}):
        assert ask(bare, **marked) == ""
    # In the place of a chat's name, which is not looked into, a thread's names nobody.
    assert ask({HEADER_NAME: thread}, **marked) == ask({HEADER_NAME: thread}) == "nobody"
    # The coding CLI of a thread the assistant opened; that of a thread the team agent opened.
    assert ask(signed, **marked) == "thread"
    own = {THREAD_HEADER_NAME: control_key.turn_key(key, theirs, "")}
    assert ask(own, **makers) == "nobody"
    assert ask(signed, **makers) == ask({}, **makers) == "society:maker"
    store.close()


def test_a_program_of_the_person_is_not(app: str) -> None:
    for path in (STOP, ASKS):
        assert _call(app + path)[:3] == "200"
    assert _call(app + "/api/control/api-key", "GET")[:3] == "200"


#: Opens a socket, waits for its first word and types into it.
_TYPE = """
import json, os
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect
to = os.environ["ADDRESS"]
try:
    with connect(to.replace("http", "ws", 1), origin=to[: to.index("/", 8)]) as line:
        line.recv()
        line.send(json.dumps({"t": "i", "d": "whoami"}))
        print("let in")
except InvalidStatus as refused:
    print(refused.response.status_code)
"""


@shown
def test_only_the_person_types_into_a_terminal_of_the_app(
    app: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The shell the person opens there has no mark, so what is typed counts as theirs."""
    terminals = FakePtyManager()
    monkeypatch.setattr(workspace_routes, "_pty_manager", lambda _app: terminals)
    monkeypatch.setattr(workspace_routes, "_terminal_folder", lambda _named: tmp_path)
    monkeypatch.setattr(workspace_routes, "build_agent_argv", lambda _name: ("a-shell",))
    terminal, watched = app + "/api/workspace/pty/one?agent=shell", app + WATCHED
    for mark in (ASSISTANT, ASSISTANT_WITH_A_YES, ASSISTANT_IN_BYPASS):
        assert _call(terminal, code=_TYPE, **{ASSISTANT_CALLER_ENV: mark}) == "403"
        assert _call(watched, code=_TYPE, **{ASSISTANT_CALLER_ENV: mark}) == "let in"
    assert not terminals.spawns
    assert _call(terminal, code=_TYPE) == _call(watched, code=_TYPE) == "let in"
    deadline = time.monotonic() + 20
    while not terminals.typed and time.monotonic() < deadline:
        time.sleep(0.05)
    assert terminals.typed == ["whoami"]


@pytest.fixture
def remembers(monkeypatch: pytest.MonkeyPatch) -> None:
    """This test stands for the app, which remembers what it told the programs it started."""
    # As in the app: the suite has a class of its own there, which asyncio on Windows passes by.
    popen = next(kind for kind in subprocess.Popen.__mro__ if kind.__module__ == "subprocess")
    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(popen, "__init__", popen.__init__)
    monkeypatch.setattr(calling_program, "_TOLD", {})
    for name in (calling_program.APP_ENV, calling_program.FILES_ENV):
        monkeypatch.setenv(name, "")
    calling_program.name_the_app()


#: Runs its argument in the very process the app started, which then no longer shows what it
#: was told: another program takes its place, or, on Windows, it drops that itself.
_IN_ITS_PLACE = """
import os, sys
kept = {name: value for name, value in os.environ.items() if name[:7] != "JARVIS_"}
if os.name == "nt":
    for name in set(os.environ) - set(kept):
        del os.environ[name]
    exec(sys.argv[1])
else:
    os.execve(sys.executable, [sys.executable, "-c", sys.argv[1]], kept)
"""


def _by_itself(argv: list[str], env: dict[str, str]) -> str:
    return subprocess.run(
        argv, env=env, capture_output=True, encoding="utf-8", timeout=120, check=True,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    ).stdout


def _in_a_loop(argv: list[str], env: dict[str, str]) -> str:
    async def run() -> bytes:
        program = await asyncio.create_subprocess_exec(
            *argv, env=env, stdout=asyncio.subprocess.PIPE, creationflags=NO_WINDOW_CREATIONFLAGS
        )
        return (await program.communicate())[0]

    return asyncio.run(run()).decode()


def _in_a_terminal(argv: list[str], env: dict[str, str]) -> str:
    from dodaios.terminal.backend import make_pty_backend

    pytest.importorskip("winpty" if sys.platform == "win32" else "ptyprocess")
    terminal = make_pty_backend().spawn(tuple(argv), None, 200, 24, env)
    said = ""
    try:
        while True:
            said += terminal.read(4096)
    except EOFError:
        return said


@pytest.mark.parametrize("start", [_by_itself, _in_a_loop, _in_a_terminal])
def test_a_program_in_the_place_of_an_agents_shell_is_the_agents(
    app: str, remembers: None, start: Callable[[list[str], dict[str, str]], str]
) -> None:
    def call(path: str, **told: str) -> str:
        env = {**os.environ, "ADDRESS": app + path, "HOW": "POST", "NO_PROXY": "127.0.0.1"}
        return start([sys.executable, "-c", _IN_ITS_PLACE, _CALL], {**env, **told})

    assert "403" in call(STOP, **{ASSISTANT_CALLER_ENV: ASSISTANT_IN_BYPASS})
    assert "403" in call(ASKS, **{ASSISTANT_CALLER_ENV: ASSISTANT})
    ada = {ASSISTANT_CALLER_ENV: ASSISTANT_IN_BYPASS, "JARVIS_CHAT_SESSION": "society:ada"}
    assert "403" in call(ASKS, **ada)
    outside = {ASSISTANT_CALLER_ENV: ASSISTANT_WITH_A_YES, FROM_OUTSIDE_ENV: "1"}
    assert "as work from outside" in call(ASKS, **outside)
    assert "200" in call(STOP)  # the person's own


#: The same request from one program further down where ``DEEPER`` stands, which runs ``CODE``.
_DEEPER = """
import os, subprocess, sys
if os.environ.pop("DEEPER", ""):
    sys.exit(subprocess.run([sys.executable, "-c", os.environ["CODE"]]).returncode)
""" + _CALL
#: Each of them forbids every other program of its account to read it (PR_SET_DUMPABLE).
_HIDES = "import ctypes; ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)\n"
_HIDDEN = _HIDES + _DEEPER


@pytest.mark.parametrize("deeper", ["", "one more"])
@pytest.mark.parametrize("hidden", ["kept back", "left out"])  # as Linux and as macOS do it
def test_a_program_whose_environment_the_system_does_not_show(
    app: str, remembers: None, monkeypatch: pytest.MonkeyPatch, deeper: str, hidden: str
) -> None:
    def environ(program: psutil.Process) -> dict[str, str]:
        if hidden == "left out":
            return {}
        raise psutil.AccessDenied(program.pid)

    monkeypatch.setattr(psutil.Process, "environ", environ)
    run = {"code": _DEEPER, "CODE": _DEEPER, "DEEPER": deeper}
    assert _call(app + STOP, **run, **{ASSISTANT_CALLER_ENV: ASSISTANT}) == "403"
    assert _call(app + STOP, **run)[:3] == "200"  # the person's


@pytest.mark.skipif(sys.platform != "linux", reason="elsewhere the system names every program")
@pytest.mark.parametrize("diagnostics", [True, False], ids=["system", "without-inet-diag"])
def test_a_program_that_hides_from_its_own_account(
    app: str, remembers: None, monkeypatch: pytest.MonkeyPatch, diagnostics: bool
) -> None:
    """Linux then does not even say that the connection is its own."""
    if not diagnostics:
        monkeypatch.setattr(calling_program, "made_by", lambda *_: None)

    def waits(**told: str) -> subprocess.Popen[bytes]:
        program = subprocess.Popen(
            [sys.executable, "-c", f"{_HIDES}print(flush=True); input()"],
            env={**os.environ, **told}, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        )
        assert program.stdout is not None
        program.stdout.readline()
        return program

    # Whatever else hides on this machine counts as the person's (a CI runner has such a program).
    ours = psutil.Process()
    monkeypatch.setattr(psutil, "process_iter", lambda: ours.children(recursive=True))
    agents = {ASSISTANT_CALLER_ENV: ASSISTANT}
    with waits(**agents) as hidden:
        try:
            psutil.Process(hidden.pid).num_fds()
            pytest.skip("nothing is hidden from this account")
        except psutil.AccessDenied:
            # The person's own that hides as well, while one of an agent's runs.
            assert _call(app + STOP, code=_HIDDEN)[:3] == "200"
        finally:
            hidden.communicate(b"\n")
    assert _call(app + STOP, code=_HIDDEN)[:3] == "200"
    with waits() as session:  # of the person's, in a control group of its own, as SSH has one
        group = calling_program.control_group
        monkeypatch.setattr(
            calling_program, "control_group", lambda pid: -1 if pid == session.pid else group(pid)
        )
        for deeper in ("", "one more"):
            run = {"code": _HIDDEN, "CODE": _HIDDEN, "DEEPER": deeper}
            assert _call(app + STOP, **run, **agents) == "403"
        with subprocess.Popen([sys.executable, "-c", ""]) as ended:  # and not collected yet
            while psutil.Process(ended.pid).status() != psutil.STATUS_ZOMBIE:
                time.sleep(0.02)
            assert _call(app + STOP, code=_HIDDEN, **agents) == "403"
        session.communicate(b"\n")


@pytest.mark.skipif(sys.platform != "linux", reason="Linux TCP tables")
@pytest.mark.parametrize("owner", ["same", "system", "other", "unknown"])
def test_a_tcp_owner_alone_never_identifies_an_agents_chat(
    monkeypatch: pytest.MonkeyPatch, owner: str
) -> None:
    client, server = ("127.0.0.1", 43210), ("127.0.0.1", 8080)
    scope = {calling_program.PEER_SCOPE_KEY: client, "server": server}
    monkeypatch.setattr(calling_program, "program_of", lambda _: None)
    monkeypatch.setattr(calling_program, "made_by", lambda *_: None)
    monkeypatch.setattr(calling_program, "control_group", lambda pid: 17 if pid == 42 else 18)

    def lookup(*ends: object) -> str:
        assert ends == (*client, *server)
        return owner

    def hidden() -> None:
        raise psutil.AccessDenied(42)

    program = SimpleNamespace(
        pid=42, status=lambda: "running", uids=lambda: (os.geteuid(),), num_fds=hidden
    )
    monkeypatch.setattr(peer_owner, "_linux_owner", lookup)
    monkeypatch.setattr(psutil, "process_iter", lambda: [program])
    told = {ASSISTANT_CALLER_ENV: ASSISTANT, ASSISTANT_IN_BYPASS: "1"}
    monkeypatch.setattr(calling_program, "environments", lambda *a, **k: [told])
    # Apply only the generic restriction. No chat, bypass or approval can come from a guess.
    assert calling_program.told_to(scope) == (None if owner == "same" else [])


def test_what_the_app_remembers_ends_with_the_program(
    remembers: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def waits(**told: str) -> subprocess.Popen[bytes]:
        return subprocess.Popen(
            [sys.executable, "-c", "input()"], env={**os.environ, **told},
            stdin=subprocess.PIPE, creationflags=NO_WINDOW_CREATIONFLAGS,
        )

    def told(program: subprocess.Popen[bytes]) -> str:
        return who_calls(calling_program.environments(program.pid, stop=os.getpid()))[0]

    # Nothing is read from the programs themselves here.
    monkeypatch.setattr(psutil.Process, "environ", lambda _self: {})
    kept = calling_program._TOLD
    with waits(**{ASSISTANT_CALLER_ENV: ASSISTANT}) as agents, waits() as persons:
        assert (told(agents), told(persons)) == (ASSISTANT, "")
        ended = kept[agents.pid]
        agents.communicate(b"\n")
        kept[persons.pid] = ended  # the system gave the id of the one to the other
        assert told(persons) == ""
        persons.communicate(b"\n")
    kept.update((-number, ended) for number in range(1, 64 - len(kept)))
    with waits(**{ASSISTANT_CALLER_ENV: ASSISTANT}) as agents:
        assert list(kept) == [agents.pid]
        agents.communicate(b"\n")


@shown
def test_an_agents_program_only_reads_where_other_clients_steer_the_team(
    app: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``/api/control/mcp/agents`` is for the person's own programs outside the app."""
    monkeypatch.setattr(control_key, "verify_control_key", lambda key: key == "jctl_made_up")
    code = """
import json, os, urllib.request
headers = {"Authorization": "Bearer jctl_made_up", "Content-Type": "application/json",
           "Accept": "application/json, text/event-stream", **json.loads(os.environ["HEADERS"])}
asked = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}).encode()
sent = urllib.request.Request(os.environ["ADDRESS"], data=asked, headers=headers)
with urllib.request.urlopen(sent) as answer:
    print(*(tool["name"] for tool in json.load(answer)["result"]["tools"]))
"""

    def offered(said: str = "{}", **told: str) -> set[str]:
        listed = _call(app + "/api/control/mcp/agents", code=code, HEADERS=said, **told)
        return set(listed.split())

    decides = {"approval_resolve", "kill_switch", "agent_create"}
    assert decides < offered()
    for mark in (ASSISTANT, ASSISTANT_WITH_A_YES, ASSISTANT_IN_BYPASS):
        reads = offered(**{ASSISTANT_CALLER_ENV: mark})
        assert "agents_list" in reads and not decides & reads
    # Through the turn host, which passes on what the programs of its turns ask.
    assert offered(json.dumps({"Via": "1.1 dodaios-turn-host-mcp-proxy"})) == reads


@shown
def test_nothing_it_says_about_itself_helps(app: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Not the control key from another computer, the window's own header, or a tool's."""
    monkeypatch.setattr(control_key, "verify_control_key", lambda key: key == "jctl_made_up")
    key = {"Authorization": "Bearer jctl_made_up", "X-Forwarded-For": "192.0.2.1"}
    said = ({"X-Dodaios-Assistant-Call": mark} for mark in ("1", "cli", "cli-bypass"))
    for headers in (key, {"Sec-Fetch-Site": "same-origin"}, *said):
        sent = json.dumps(headers)
        assert _call(app + STOP, HEADERS=sent, **{ASSISTANT_CALLER_ENV: ASSISTANT}) == "403"
    assert _call(app + ASKS, HEADERS=json.dumps(key))[:3] == "200"  # the person's own program


@shown
@pytest.mark.skipif(sys.platform != "linux", reason="not every system connects its addresses")
def test_another_address_of_this_computer_is_no_other_computer(
    app: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    ours = [one for card in psutil.net_if_addrs().values() for one in card]
    own = next((one.address for one in ours if one.family == socket.AF_INET
                and not one.address.startswith("127.")), None)  # fmt: skip
    if own is None:
        pytest.skip("this computer has no address in a network")
    monkeypatch.setattr(control_key, "verify_control_key", lambda key: key == "jctl_made_up")
    code = """
import http.client, os
from urllib.parse import urlsplit
to = urlsplit(os.environ["ADDRESS"])
line = http.client.HTTPConnection(to.hostname, to.port, source_address=(os.environ["FROM"], 0))
line.request("POST", to.path, headers={"Authorization": "Bearer jctl_made_up"})
print(line.getresponse().status)
"""
    told = {ASSISTANT_CALLER_ENV: ASSISTANT}
    assert _call(app + STOP, code=code, FROM=own, **told) == "403"
    assert _call(app + STOP, code=code, FROM=own) == "200"  # the person's own program


@shown
def test_what_a_line_of_work_from_outside_starts_is_from_outside_too(app: str) -> None:
    told = {ASSISTANT_CALLER_ENV: ASSISTANT_WITH_A_YES, FROM_OUTSIDE_ENV: "1"}
    assert '"goes on asking as work from outside"' in _call(app + ASKS, **told)
    # Also when it calls itself the app's command line and says nothing of it.
    for mark in ("cli", "cli-bypass"):
        said = json.dumps({"X-Dodaios-Assistant-Call": mark})
        assert '"goes on asking as work from outside"' in _call(app + RUNS, HEADERS=said, **told)


@shown
def test_a_team_agent_keeps_its_own_limits(app: str) -> None:
    """Its shell names its chat; a request that leaves it out gets it back."""
    told = {ASSISTANT_CALLER_ENV: ASSISTANT_IN_BYPASS}
    assert "society:jarvis" in _call(app + ASKS, JARVIS_CHAT_SESSION="society:jarvis", **told)
    assert _call(app + ASKS, JARVIS_CHAT_SESSION="society:ada", **told) == "403"
    # It does not lose them as the app's command line either, or under the lead's name.
    for chat in ({}, {"X-Jarvis-Chat-Session": "society:jarvis"}):
        said = json.dumps({"X-Dodaios-Assistant-Call": "cli", **chat})
        assert _call(app + RUNS, HEADERS=said, JARVIS_CHAT_SESSION="society:ada", **told) == "403"
        # For the lead it runs. Where it said the stricter word, that one counts.
        lead = {"HEADERS": said, "JARVIS_CHAT_SESSION": "society:jarvis", **told}
        assert _call(app + RUNS, **lead)[:3] == "200"
        assert _call(app + ASKS, **lead) == "403"


@pytest.mark.skipif(
    sys.platform == "darwin", reason="macOS lists no connection that its program has closed"
)
@pytest.mark.parametrize("reset", [False, True])
def test_a_program_that_does_not_wait_for_the_answer(
    app: str, monkeypatch: pytest.MonkeyPatch, reset: bool
) -> None:
    """Its end is closed when the app looks, or nothing is left of the connection, so nobody
    can say who it was: it is refused."""
    code = """
import os, socket, struct, time
from urllib.parse import urlsplit
to = urlsplit(os.environ["ADDRESS"])
with socket.create_connection((to.hostname, to.port)) as line:
    line.sendall(f"POST {to.path} HTTP/1.1\\r\\nHost: {to.netloc}\\r\\nOrigin: http://{to.netloc}"
                 "\\r\\nContent-Length: 0\\r\\n\\r\\n".encode())
    if os.environ.get("RESET"):
        time.sleep(0.5)  # until the app has read it
        now = struct.pack("hh" if os.name == "nt" else "ii", 1, 0)
        line.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, now)
"""
    found: list[tuple[int | None, dict[str, str]]] = []
    look, judge = calling_program.program_of, society_caller._who_connected

    def later(scope: dict[str, object]) -> dict[str, str]:
        time.sleep(1.5)
        found.append((look(scope), judge(scope)))
        return found[-1][1]

    monkeypatch.setattr(society_caller, "_who_connected", later)
    told = {ASSISTANT_CALLER_ENV: ASSISTANT, "RESET": "now" if reset else ""}
    _call(app + STOP, code=code, **told)
    deadline = time.monotonic() + 20
    while not found and time.monotonic() < deadline:
        time.sleep(0.05)
    assert found == [(calling_program.GONE, {"X-Dodaios-Assistant-Call": "cli"})]


def test_who_cannot_be_found_is_not_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """A proxy under another account, a system without the table, another computer."""
    monkeypatch.setattr(calling_program, "_CALLED", [])
    ours_too = {"lan": [SimpleNamespace(address="02:42:ac:11:00:02"),
                        SimpleNamespace(address="192.0.2.7")]}  # fmt: skip
    monkeypatch.setattr(psutil, "net_if_addrs", lambda: ours_too)
    window, app = ("127.0.0.1", 50123), ("127.0.0.1", 47821)

    def found(*table: SimpleNamespace, peer: tuple[str, int] = window) -> int | None:
        monkeypatch.setattr(psutil, "net_connections", lambda kind: list(table))
        return calling_program.program_of({calling_program.PEER_SCOPE_KEY: peer, "server": app})

    ours = SimpleNamespace(laddr=app, raddr=window, status="ESTABLISHED", pid=1)
    theirs = SimpleNamespace(laddr=window, raddr=app, status="ESTABLISHED", pid=None)
    closed = SimpleNamespace(laddr=window, raddr=app, status="FIN_WAIT2", pid=None)
    assert found(ours, theirs) is None
    assert found() is None
    assert found(ours, peer=("192.0.2.1", 50123)) is None
    lan = ("192.0.2.7", 50123)  # this computer's own address is no other computer
    named = SimpleNamespace(**{**vars(theirs), "laddr": lan, "pid": os.getpid()})
    assert found(named, peer=lan) == os.getpid()
    # The port alone: the connection is over. Windows goes on naming a program that ended.
    listens = SimpleNamespace(laddr=("::", 47821), raddr=(), status="LISTEN", pid=1)
    ended = SimpleNamespace(**{**vars(closed), "pid": 2**22 + 1})
    monkeypatch.setattr(sys, "platform", "linux")
    for table in ((ours, closed), (ours, ended), (ours,), (listens,)):
        assert found(*table) == calling_program.GONE
    # A program in the Linux subsystem of Windows: only the app's end is listed.
    monkeypatch.setattr(sys, "platform", "win32")
    assert found(ours) is None
    left = SimpleNamespace(**{**vars(ours), "status": "CLOSE_WAIT"})
    assert found(left) == found(listens) == calling_program.GONE


def test_an_app_an_agent_started_lets_its_own_browser_in(
    app: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(society_caller, "_an_agents_copy", lambda: True)
    assert _call(app + STOP, **{ASSISTANT_CALLER_ENV: ASSISTANT})[:3] == "200"


@shown
@pytest.mark.parametrize(("shared", "its_own"), [("", True), ("JARVIS_CONFIG", False)])
def test_but_not_a_copy_on_the_persons_files(tmp_path: Path, shared: str, its_own: bool) -> None:
    """The settings are theirs, whoever started the app that would change them."""
    code = (
        "import sys; from dodaios.ui.web import society_caller; "
        "print(society_caller._an_agents_copy())"
    )
    mine = {name: str(tmp_path / name) for name in ("JARVIS_CONFIG", "JARVIS_DATA_DIR")}
    files = [mine[name] if name == shared else f"/another/{name}" for name in mine]
    told = {calling_program.FILES_ENV: os.pathsep.join(map(os.path.realpath, files))}
    done = subprocess.run(
        [sys.executable, "-c", code],
        env={**os.environ, **mine, **told, ASSISTANT_CALLER_ENV: ASSISTANT},
        capture_output=True, encoding="utf-8", timeout=120, check=True,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    assert done.stdout.strip() == str(its_own)
