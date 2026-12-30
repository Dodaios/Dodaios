"""actions: search the app's own actions and run one, through the app's permission gate.

The same two tools a coding agent gets over MCP (``find-app-action``,
``run-app-action``), for one whose CLI reads no tool server: the call goes to the app's
tool server, so the person's choice per action, the action's class and the log apply, which
``dodaios api`` does not ask. In a coding thread the app hands over a key of the turn in the
environment, and an action that asks first waits for that thread's approval card. Outside
a thread nobody could answer a card, so ``run`` needs ``--yes`` there. Any other program of the
assistant or another agent gets no answer: it has these tools itself, or not on purpose.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Annotated, Any
from urllib.parse import urlsplit

import typer

from dodaios.cli_ctl import options, render, safety
from dodaios.cli_ctl.client import TOOL_SERVER, ApiError

app = typer.Typer(
    no_args_is_help=True,
    help="App actions: find one by keywords and run it (asks first where the app does).",
)

#: Longer than the ten minutes an approval card stays open.
_TIMEOUT_S = 660.0


@app.command()
def find(
    keywords: Annotated[list[str], typer.Argument(help="English keywords, e.g. rename chat.")],
    area: str = typer.Option("", "--area", help="Optional area hint, e.g. skills."),
) -> None:
    """Search the app's actions: ids, what each does, its parameters, whether it asks."""
    from dodaios.app_actions.catalog import FIND_TOOL

    arguments = {"query": " ".join(keywords), **({"area": area} if area else {})}
    _call(FIND_TOOL, arguments, assume_yes=True)


@app.command()
def run(
    action_id: str = typer.Argument(..., help="Id from `actions find`."),
    params: str = typer.Option(
        "{}", "--params", help="Parameters as JSON ('-' reads stdin); request body under 'body'."
    ),
    yes: bool = options.yes_opt(),
    dry_run: bool = options.dry_opt(),
) -> None:
    """Run one action found with `actions find`."""
    from dodaios.app_actions.catalog import RUN_TOOL

    try:
        given = json.loads(sys.stdin.read() if params == "-" else params)
    except ValueError as exc:
        render.error(f"--params is not valid JSON: {exc}")
        raise typer.Exit(code=2) from exc
    _call(RUN_TOOL, {"action_id": action_id, "params": given}, assume_yes=yes, dry_run=dry_run)


def _call(
    tool: str, arguments: dict[str, Any], *, assume_yes: bool, dry_run: bool = False
) -> None:
    from dodaios.agent_chat.app_tools import TOOLS_URL_ENV, TURN_KEY_ENV
    from dodaios.cli_ctl.__main__ import as_json, make_client

    turn_key = os.environ.get(TURN_KEY_ENV, "").strip() or None
    server = urlsplit(os.environ.get(TOOLS_URL_ENV, "") if turn_key else "")
    url = f"{server.scheme}://{server.netloc}" if server.netloc else None
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": tool, "arguments": arguments},
    }
    with make_client(url=url, key=turn_key) as client:
        if not safety.gate_request(
            "POST",
            TOOL_SERVER,
            body=body,
            assume_yes=assume_yes or bool(turn_key),
            dry_run=dry_run,
            dangerous=True,
            auth_attached=client.has_auth,
            as_json=as_json(),
        ):
            return
        headers = {"Accept": "application/json, text/event-stream"}
        try:
            reply = client.request(
                "POST", TOOL_SERVER, json=body, headers=headers, timeout_s=_TIMEOUT_S
            )
        except ApiError as exc:
            from dodaios.cli_ctl import doctor

            unreachable = exc.status_code is None
            render.error(doctor.unreachable_message(exc.base_url) if unreachable else exc.message)
            raise typer.Exit(code=1) from exc
    text, failed = _answer(reply)
    if failed:
        render.error(text)
        raise typer.Exit(code=1)
    try:
        render.emit(json.loads(text), as_json=as_json())
    except ValueError:  # a sentence, not a payload
        typer.echo(text)


def _answer(reply: Any) -> tuple[str, bool]:
    """The tool's text and whether it failed, out of the server's JSON-RPC reply."""
    reply = reply if isinstance(reply, dict) else {}
    result = reply.get("result")
    if not isinstance(result, dict):
        error = reply.get("error")
        message = error.get("message") if isinstance(error, dict) else ""
        return str(message or "The app's tool server gave no answer."), True
    text = "\n".join(str(c.get("text") or "") for c in result.get("content") or ())
    return text, bool(result.get("isError"))
