"""Hand a coding thread's conversation to its vendor's desktop app.

For a vendor whose app lists only its own conversations and whose CLI has a
command that moves one over (``WorkspaceAgent.app_resume_args``). It opens the
app, so it runs when the person asks for it and never after a turn. The app
takes over the conversation itself, not a copy.
"""

from __future__ import annotations

import asyncio
from typing import Any, Final

#: The command only asks the operating system to open the app.
_TIMEOUT_S: Final[float] = 30.0


class HandoffRefused(ValueError):
    """Why the conversation was not handed over, in a sentence for the person."""


def app_of(agent: str) -> str:
    """The desktop app ``agent``'s CLI can hand a chat to, "" when there is none."""
    from dodaios.workspace.agents import get_agent

    spec = get_agent(agent) if agent else None
    return spec.app_name if spec is not None and spec.app_resume_args else ""


async def open_in_app(svc: Any, session_id: str) -> None:
    """Open the thread's conversation in the vendor's app; raises ``HandoffRefused``."""
    from dodaios.agentic_ide import thread_voice

    session = await asyncio.to_thread(svc.store.get_session, session_id)
    if session is None:
        raise HandoffRefused("This thread no longer exists.")
    agent, conversation = _conversation(session)
    if svc.is_running(session_id) or thread_voice.holds(session_id):
        raise HandoffRefused("The agent is working in this thread. Try again when it is done.")
    argv, env = await asyncio.to_thread(_command, session, agent, conversation)
    code, said = await _run(argv, env, session.cwd)
    if code != 0:
        raise HandoffRefused(said or f"The {app_of(agent)} app could not be opened.")


def _conversation(session: Any) -> tuple[str, str]:
    from dodaios.agent_chat.catalog import provider_row
    from dodaios.agent_chat.thread_sessions import split_fork

    row = provider_row(session.provider)
    agent = row.agent if row is not None and session.surface == "agent" else ""
    if not app_of(agent):
        raise HandoffRefused("This coding agent cannot hand a chat to a desktop app.")
    if session.computer_id:
        raise HandoffRefused("This thread runs on another computer.")
    conversation, _ = split_fork(session.vendor_session or None)
    if not conversation:
        raise HandoffRefused("There is no conversation to open yet. Send a message first.")
    return agent, conversation


def _command(session: Any, agent: str, conversation: str) -> tuple[tuple[str, ...], dict[str, str]]:
    """The CLI's own command, on the login that holds the conversation."""
    from dodaios.agent_chat import runner_cli
    from dodaios.agent_chat.runner_cli.base import _carry_thread_conversation
    from dodaios.agent_chat.service import session_runner
    from dodaios.agentic_ide.session import agent_argv
    from dodaios.workspace.agents import get_agent

    base, spec = agent_argv(agent), get_agent(agent)
    if base is None or spec is None:
        raise HandoffRefused("The coding agent is not installed.")
    try:
        with runner_cli.cli_catalog_scope(account_id=session.account_id):
            env = runner_cli._account_env(agent)
    except runner_cli.CliUnavailable as exc:
        raise HandoffRefused(str(exc)) from exc
    _carry_thread_conversation(session_runner(session), conversation, env)
    return (*base, *spec.app_resume_args, conversation), env


async def _run(argv: tuple[str, ...], env: dict[str, str], cwd: str) -> tuple[int, str]:
    """Run it in a terminal, which it insists on: ``(exit code, its last words)``."""
    from dodaios.agentic_ide.transcript import Transcript
    from dodaios.terminal.pty_manager import PtyManager

    screen = Transcript(cols=200, rows=30)
    ended: asyncio.Future[int] = asyncio.get_running_loop().create_future()

    async def output(_tid: str, text: str) -> None:
        screen.feed(text)

    async def closed(_tid: str, code: int) -> None:
        if not ended.done():
            ended.set_result(code)

    manager = PtyManager()
    try:
        terminal = await manager.spawn(
            shell_argv=argv, shell_id="desktop-app", cwd=cwd, cols=200, rows=30,
            on_output=output, on_closed=closed, env=env,
        )
    except (OSError, RuntimeError) as exc:
        raise HandoffRefused(f"The desktop app could not be opened: {exc}") from exc
    try:
        code = await asyncio.wait_for(asyncio.shield(ended), timeout=_TIMEOUT_S)
    except TimeoutError:
        manager.close(terminal.terminal_id)
        raise HandoffRefused("The desktop app did not answer in time.") from None
    return code, " ".join(line.strip() for line in screen.tail(4) if line.strip())
