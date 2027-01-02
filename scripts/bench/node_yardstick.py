#!/usr/bin/env python
"""The node yardstick: the same real requests, built again, shown as pictures.

Whether the nodes the assistant makes got better is judged with the eyes, on
the same requests every time. A round builds each request of
``tests/fixtures/node_quality/requests.json`` the way the assistant's own chat
builds a node, keeps what it made and draws it. Two rounds side by side are
the before and after of a change (``docs/node-yardstick.md``).

What a build is made of:

* the assistant's own instructions: the system prompt of a recorded turn of
  the person's assistant (``--turns``, the newest row of ``lead_turns.db``) or
  a file (``--system``), and the message built as the chat builds it
  (``dodaios_harness.lead_message``);
* the assistant's tool list as the app's tool server gives it (``tools``
  writes it to a file), with ONE tool that runs: ``node``, from the code under
  test (``--code``), on a store of its own inside the round's folder. Every
  other tool answers that it is not available, so nothing here reaches the
  person's apps, accounts or library;
* the assistant's CLI, model and effort, signed in to its plan. A key in the
  environment would be billed per token, so the build refuses to start then.

A round costs real plan usage: one whole turn per request, never more. Run it
for a change that is meant to move the result, not in a loop.

    python scripts/bench/node_yardstick.py tools --session <id> --out tools.json
    python scripts/bench/node_yardstick.py build --out <round> --tools tools.json \\
        --turns <data>/lead_turns.db [--code <checkout>] [--only id,id]
    python scripts/bench/node_yardstick.py sheet <round> [<round>] --out sheet.html

Exit codes: 0 ok, 1 a build made no node, 2 wrong usage or a missing input.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import html
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

REPO: Final = Path(__file__).resolve().parents[2]
REQUESTS: Final = REPO / "tests" / "fixtures" / "node_quality" / "requests.json"

#: What a call of any tool but ``node`` gets back.
NOT_HERE: Final = (
    "Not available in this run: only the node tool runs here. Work with what the "
    "person gave you and what you know."
)
#: A build that has not ended by then is stopped and counted as failed.
TIMEOUT_S: Final = 1500.0
#: Environment variables that make the CLI bill a key instead of the plan.
KEY_VARS: Final = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
#: The CLI's own tools that change files: a build writes nodes, nothing else.
FILE_CHANGING: Final = ("Write", "Edit", "MultiEdit", "NotebookEdit")
#: The one variable of the CLI's family a build keeps: where its login lives.
KEPT_CLI_VAR: Final = "CLAUDE_CONFIG_DIR"
_WIRE_PREFIX: Final = "mcp__"


@dataclass(frozen=True, slots=True)
class Request:
    id: str
    language: str
    request: str


def load_requests(path: Path = REQUESTS) -> list[Request]:
    """The yardstick's requests, in file order. Raises ``ValueError`` on a bad file."""
    rows = json.loads(Path(path).read_text(encoding="utf-8")).get("requests")
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"{path} names no requests")
    found = [Request(str(r["id"]), str(r["language"]), str(r["request"])) for r in rows]
    ids = [r.id for r in found]
    if len(set(ids)) != len(ids) or not all(r.id and r.request.strip() for r in found):
        raise ValueError(f"{path}: every request needs a text and an id of its own")
    return found


def use_code(code: Path) -> None:
    """Import ``dodaios`` from ``code`` from here on (the checkout under test)."""
    sys.path.insert(0, str(code))


# ---------------------------------------------------------------- the tool list


async def fetch_tools(app: str, key: str, session_id: str) -> list[dict[str, Any]]:
    """The tool list the running app's tool server gives ``session_id``, as plain rows."""
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    from dodaios.agent_chat import dodaios_harness as harness

    headers = {"Authorization": f"Bearer {key}"}
    if session_id:
        headers[harness.HEADER_NAME] = session_id
    url = app.rstrip("/") + "/api/control/mcp/"
    rows: list[dict[str, Any]] = []
    async with streamablehttp_client(url, headers=headers) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            cursor = None
            while True:
                listed = await session.list_tools(cursor)
                for tool in listed.tools:
                    hints = tool.annotations
                    rows.append(
                        {
                            "name": tool.name,
                            "description": tool.description or "",
                            "inputSchema": tool.inputSchema,
                            "readOnly": bool(hints and hints.readOnlyHint),
                            "meta": tool.meta,
                        }
                    )
                cursor = listed.nextCursor
                if not cursor:
                    return rows


def with_node_under_test(rows: list[dict[str, Any]], tool: Any) -> list[dict[str, Any]]:
    """``rows`` with the ``node`` row taken from the code under test (added when missing)."""
    own = {
        "name": str(tool.name),
        "description": str(tool.description),
        "inputSchema": dict(tool.schema),
        "readOnly": False,
        "meta": None,
    }
    if any(row.get("name") == own["name"] for row in rows):
        return [own if row.get("name") == own["name"] else row for row in rows]
    return [*rows, own]


# -------------------------------------------------------------- the tool server


class NodeRunner:
    """Runs ``node`` calls on a store of its own and keeps a line per call."""

    def __init__(self, store_root: Path, log_file: Path, language: str) -> None:
        from dodaios.nodes.store import NodeStore
        from dodaios.orchestrator import jobs
        from dodaios.plugins.tool import node as node_module

        async def no_card(session_id: str, payload: Any) -> bool:
            return True  # no chat to post a card into

        node_module.post_card = no_card
        jobs.set_ledger(jobs.JobLedger(":memory:"))
        self.tool = node_module.NodeTool(store=NodeStore(root=store_root))
        self.log_file = log_file
        self.language = language

    async def call(self, arguments: dict[str, Any]) -> Any:
        from dodaios.core.protocols import ExecutionContext

        ctx = ExecutionContext(
            trace_id=uuid.uuid4(),
            user_utterance="",
            config={
                "approval_ref": "agent-chat:yardstick",
                "output_language": self.language,
                "tool_origin": "agent-chat",
            },
            memory_read=None,
        )
        started = time.monotonic()
        result = await self.tool.execute(arguments, ctx)
        row = {
            "operation": str(arguments.get("operation") or ""),
            "ok": bool(result.success),
            "ms": round((time.monotonic() - started) * 1000),
            "chars": len(json.dumps(arguments, ensure_ascii=False, default=str)),
        }
        with self.log_file.open("a", encoding="utf-8") as out:
            out.write(json.dumps(row) + "\n")
        return result


def build_server(rows: list[dict[str, Any]], runner: NodeRunner) -> Any:
    """The build's tool server: the assistant's list, and ``node`` is the one that runs."""
    import mcp.types as types
    from mcp.server.lowlevel import Server

    from dodaios.core.branding import MCP_TOOLS_SERVER_NAME

    server: Any = Server(MCP_TOOLS_SERVER_NAME)
    listed = with_node_under_test(rows, runner.tool)

    @server.list_tools()
    async def _list_tools() -> list[Any]:
        return [
            types.Tool(
                name=str(row["name"]),
                description=str(row.get("description") or ""),
                inputSchema=row.get("inputSchema") or {"type": "object", "properties": {}},
                annotations=types.ToolAnnotations(readOnlyHint=bool(row.get("readOnly"))),
                _meta=dict(row["meta"]) if isinstance(row.get("meta"), dict) else None,
            )
            for row in listed
        ]

    @server.call_tool()
    async def _call_tool(name: str, arguments: dict[str, Any] | None) -> Any:
        if name != runner.tool.name:
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=NOT_HERE)], isError=True
            )
        result = await runner.call(dict(arguments or {}))
        text = str(result.output or "") if result.success else str(result.error or "")
        content: list[Any] = [types.TextContent(type="text", text=text)]
        for picture in result.artifacts or ():
            if isinstance(picture, dict) and picture.get("type") == "image":
                content.append(
                    types.ImageContent(
                        type="image",
                        data=str(picture.get("data") or ""),
                        mimeType=str(picture.get("mime") or "image/jpeg"),
                    )
                )
        return types.CallToolResult(content=content, isError=not result.success)

    return server


async def _serve(rows: list[dict[str, Any]], runner: NodeRunner) -> None:
    from mcp.server.stdio import stdio_server

    server = build_server(rows, runner)
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


# ------------------------------------------------------------------- one build


def cli_env(source: dict[str, str]) -> dict[str, str]:
    """The CLI's environment: its own login, nothing of a session this was started from.

    Raises ``ValueError`` when a key would be billed instead of the plan.
    """
    if any(source.get(name) for name in KEY_VARS):
        raise ValueError("an API key is in the environment; a build would be billed per token")
    from dodaios.agent_chat.runner_cli.claude import SILENT_TURN_REMINDER_ENV

    env = {
        name: value
        for name, value in source.items()
        if not name.startswith("CLAUDE") or name == KEPT_CLI_VAR
    }
    return {**env, SILENT_TURN_REMINDER_ENV: "0", "PYTHONIOENCODING": "utf-8"}


def cli_argv(work: Path, system_file: Path, model: str, effort: str) -> list[str]:
    """The CLI as the assistant's own turn starts it, with the build's tool server."""
    from dodaios.agent_chat import dodaios_harness
    from dodaios.agent_chat.runner_cli import claude_argv_prefix, identity_turn_flags
    from dodaios.claude_auth import claude_cli_supports_thinking_display

    identity = dodaios_harness.Identity("yardstick", "", "", path=system_file)
    flags = list(identity_turn_flags("claude-cli", identity))
    at = flags.index("--disallowedTools") + 1
    flags[at] = ",".join([*flags[at].split(","), *FILE_CHANGING])
    prefix = claude_argv_prefix()
    argv = [
        *prefix,
        "--print",
        "--output-format",
        "stream-json",
        "--verbose",
        "--no-session-persistence",
        "--permission-mode",
        "bypassPermissions",
        "--mcp-config",
        str(work / "mcp.json"),
        *flags,
        "--append-system-prompt-file",
        str(system_file),
    ]
    if model:
        argv += ["--model", model]
    if effort:
        argv += ["--effort", "xhigh" if effort == "ultracode" else effort]
    if claude_cli_supports_thinking_display(prefix):
        argv += ["--thinking-display", "summarized"]  # as the chat asks: thinking stays readable
    return [*argv, "--session-id", str(uuid.uuid4())]


def _write_server_config(work: Path, code: Path, tools: Path, language: str) -> None:
    from dodaios.core.branding import MCP_TOOLS_SERVER_NAME

    args = [str(Path(__file__).resolve()), "serve", "--code", str(code), "--tools", str(tools)]
    args += ["--store", str(work / "store"), "--log", str(work / "calls.jsonl")]
    args += ["--language", language]
    server = {
        "type": "stdio",
        "command": sys.executable,
        "args": args,
        "env": {"PYTHONPATH": str(code), "JARVIS_DATA_DIR": str(work / "data")},
    }
    config = {"mcpServers": {MCP_TOOLS_SERVER_NAME: server}}
    (work / "mcp.json").write_text(json.dumps(config), encoding="utf-8")


def build_one(
    request: Request, work: Path, *, code: Path, tools: Path, system: str, model: str, effort: str
) -> dict[str, Any]:
    """Build one request in ``work`` and return its summary (also ``result.json``)."""
    from dodaios.agent_chat import dodaios_harness
    from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

    for name in ("store", "data", "cwd"):
        (work / name).mkdir(parents=True, exist_ok=True)
    system_file = work / "system.md"
    system_file.write_text(system, encoding="utf-8")
    _write_server_config(work, code, tools, request.language)
    message = dodaios_harness.lead_message(
        request.request, continuation=False, output_language=request.language
    )
    started = time.monotonic()
    with (work / "stream.jsonl").open("wb") as stream:
        try:
            done = subprocess.run(  # noqa: S603 - the CLI's own argv
                cli_argv(work, system_file, model, effort),
                input=message.encode("utf-8"),
                stdout=stream,
                stderr=subprocess.PIPE,
                cwd=work / "cwd",
                env=cli_env(dict(os.environ)),
                timeout=TIMEOUT_S,
                check=False,
                creationflags=NO_WINDOW_CREATIONFLAGS,
            )
            fault = "" if done.returncode == 0 else done.stderr.decode("utf-8", "replace")[-400:]
        except subprocess.TimeoutExpired:
            fault = f"stopped after {TIMEOUT_S:.0f} s"
    subprocess.run(  # noqa: S603 - this script, drawing with the code under test
        [sys.executable, str(Path(__file__).resolve()), "pictures", "--code", str(code), str(work)],
        env={**os.environ, "PYTHONPATH": str(code), "JARVIS_DATA_DIR": str(work / "data")},
        timeout=600,
        check=False,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    summary = summarize(_lines(work / "stream.jsonl"), _lines(work / "calls.jsonl"))
    summary.update(
        id=request.id,
        request=request.request,
        wall_s=round(time.monotonic() - started),
        fault=fault,
        nodes=_json(work / "nodes.json") or [],
    )
    (work / "result.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    return summary


def _lines(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:  # a line the CLI cut off: the others still count
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # not written: the build made nothing to read
        return None


def summarize(stream: list[dict[str, Any]], calls: list[dict[str, Any]]) -> dict[str, Any]:
    """What one build did: how long it took, what it called, what it answered."""
    summary: dict[str, Any] = {"model": "", "seconds": 0, "cost_usd": 0.0, "reply": ""}
    thinking = 0
    other_tools: list[str] = []
    for row in stream:
        kind = row.get("type")
        if kind == "system" and row.get("subtype") == "init":
            summary["model"] = str(row.get("model") or "")
        elif kind == "assistant" and not row.get("parent_tool_use_id"):
            message = row.get("message")
            content = message.get("content") if isinstance(message, dict) else None
            for block in content if isinstance(content, list) else ():
                if block.get("type") == "thinking":
                    thinking += 1
                elif block.get("type") == "tool_use":
                    name = str(block.get("name") or "")
                    short = name.rsplit("__", 1)[-1] if name.startswith(_WIRE_PREFIX) else name
                    if short != "node":
                        other_tools.append(short)
        elif kind == "result":
            summary["seconds"] = round(float(row.get("duration_ms") or 0) / 1000)
            summary["cost_usd"] = round(float(row.get("total_cost_usd") or 0), 2)
            summary["reply"] = str(row.get("result") or "")
    operations = [str(call.get("operation") or "?") for call in calls]
    summary.update(
        thinking_blocks=thinking,
        node_calls=operations,
        failed_node_calls=sum(1 for call in calls if not call.get("ok")),
        looks=operations.count("look"),
        other_tools=other_tools,
    )
    return summary


# -------------------------------------------------------------------- pictures


def draw_nodes(work: Path) -> list[dict[str, Any]]:
    """Draw every node of a build's store into ``work/pictures`` and describe it."""
    from dodaios.nodes.look import MAX_SLIDES, LookError, look
    from dodaios.nodes.store import NodeStore

    try:
        from dodaios.nodes.gaps import gaps
    except ImportError:  # the code under test is older than the reader of empty places
        gaps = None
    store = NodeStore(root=work / "store")
    out = work / "pictures"
    out.mkdir(exist_ok=True)
    described = []
    for node in sorted(store.list_nodes(), key=lambda n: n.created_at):
        page = store.dir_of(node.id) / node.page_path  # type: ignore[operator]
        slides = node.spec.get("slides") if isinstance(node.spec, dict) else None
        count = len(slides) if isinstance(slides, list) and node.type == "slides" else 0
        starts = range(1, count + 1, MAX_SLIDES)
        # A deck is drawn a handful of slides at a time; a page in one go (``None``).
        rounds: list[list[int] | None] = [
            list(range(a, min(a + MAX_SLIDES, count + 1))) for a in starts
        ]
        files: list[str] = []
        fault = ""
        try:
            for wanted in rounds or [None]:
                pictures, _ = look(node, page.read_bytes(), slides=wanted)
                for data in pictures:
                    name = f"{node.id}-{len(files) + 1}.jpg"
                    (out / name).write_bytes(base64.b64decode(data))
                    files.append(name)
        except (LookError, OSError) as exc:  # not drawn: the sheet says so for this node
            fault = str(exc)
        described.append(
            {
                "id": node.id,
                "type": node.type,
                "title": node.title,
                "version": node.version,
                "slides": count,
                "chars": len(json.dumps(node.spec, ensure_ascii=False)),
                "empty": list(gaps(node.type, node.spec)) if gaps else None,
                "pictures": files,
                "fault": fault,
            }
        )
    (work / "nodes.json").write_text(json.dumps(described, indent=1), encoding="utf-8")
    return described


# ----------------------------------------------------------------------- sheet

_PAGE: Final = """<!doctype html><meta charset="utf-8"><title>Node yardstick</title>
<style>
:root{color-scheme:light dark;--line:#8884;--muted:#888}
body{font:14px/1.45 system-ui,sans-serif;margin:24px;max-width:1500px}
h1{font-size:20px} h2{font-size:15px;margin:36px 0 4px}
.request{color:var(--muted);max-width:110ch;margin:0 0 12px}
.rounds{display:grid;gap:20px;grid-template-columns:repeat(var(--n),minmax(0,1fr))}
.round{border:1px solid var(--line);border-radius:10px;padding:12px}
.facts{font-variant-numeric:tabular-nums;margin:0 0 4px} .name{font-weight:600}
.weak{color:#c2410c} img{width:100%;border:1px solid var(--line);border-radius:6px;margin-top:8px}
</style>"""


def _facts(result: dict[str, Any]) -> str:
    calls = result.get("node_calls") or []
    parts = [
        f"{result.get('seconds') or result.get('wall_s') or 0} s",
        f"{len(calls)} node calls",
        f"looked {result.get('looks') or 0}×",
        f"{result.get('thinking_blocks') or 0} thinking blocks",
        f"{float(result.get('cost_usd') or 0):.2f} USD of plan usage",
    ]
    return " · ".join(parts)


def _round_cell(name: str, folder: Path, request_id: str) -> str:
    result = _json(folder / request_id / "result.json")
    if not isinstance(result, dict):
        return f'<div class="round"><p class="name">{html.escape(name)}</p><p>Not built.</p></div>'
    out = [f'<div class="round"><p class="name">{html.escape(name)}</p>']
    out.append(f'<p class="facts">{html.escape(_facts(result))}</p>')
    if result.get("fault"):
        out.append(f'<p class="weak">Build fault: {html.escape(str(result["fault"])[:300])}</p>')
    nodes = result.get("nodes") or []
    if not nodes:
        out.append('<p class="weak">No node was made.</p>')
    for node in nodes:
        size = f"{node.get('chars', 0)} characters"
        if node.get("slides"):
            size = f"{node['slides']} slides"
        line = f"{node.get('type')}: {node.get('title')} (version {node.get('version')}, {size})"
        out.append(f"<p>{html.escape(line)}</p>")
        if node.get("empty"):
            empty = ", ".join(str(place) for place in node["empty"])
            out.append(f'<p class="weak">Still empty: {html.escape(empty)}</p>')
        if node.get("fault"):
            out.append(f'<p class="weak">Not drawn: {html.escape(str(node["fault"]))}</p>')
        for picture in node.get("pictures") or []:
            data = base64.b64encode((folder / request_id / "pictures" / picture).read_bytes())
            out.append(f'<img alt="" src="data:image/jpeg;base64,{data.decode("ascii")}">')
    out.append("</div>")
    return "".join(out)


def sheet_html(rounds: list[Path], requests: list[Request]) -> str:
    """One page: every request with what each round made of it, side by side."""
    out = [_PAGE, "<h1>Node yardstick</h1>"]
    for request in requests:
        if not any((folder / request.id).is_dir() for folder in rounds):
            continue
        out.append(f"<h2>{html.escape(request.id)}</h2>")
        out.append(f'<p class="request">{html.escape(request.request)}</p>')
        out.append(f'<div class="rounds" style="--n:{len(rounds)}">')
        out.extend(_round_cell(folder.name, folder, request.id) for folder in rounds)
        out.append("</div>")
    return "\n".join(out)


# ---------------------------------------------------------------------- command


def _newest_turn(turns_file: Path) -> Any:
    """The newest recorded turn, read from a copy: opening the record tidies it,
    and the running app's own file is never written from here."""
    from dodaios.rsi.lead_turns import LeadTurnStore

    with tempfile.TemporaryDirectory(prefix="node-yardstick-") as folder:
        for part in turns_file.parent.glob(turns_file.name + "*"):
            shutil.copy2(part, Path(folder) / part.name)
        store = LeadTurnStore(Path(folder) / turns_file.name)
        try:
            found = store.turns(limit=1)
        finally:
            store.close()
    if not found:
        raise ValueError(f"{turns_file} holds no recorded turn")
    return found[0]


def _build(args: argparse.Namespace) -> int:
    code = Path(args.code).resolve()
    out = Path(args.out).resolve()
    os.environ.setdefault("JARVIS_DATA_DIR", str(out / "data"))
    use_code(code)
    turn = _newest_turn(Path(args.turns)) if args.turns else None
    system = Path(args.system).read_text(encoding="utf-8") if args.system else ""
    system = system or (str(turn.system) if turn else "")
    if not system.strip():
        print("no instructions: give --turns or --system", file=sys.stderr)
        return 2
    model = args.model or (str(turn.model) if turn else "")
    effort = args.effort or (str(turn.effort) if turn else "")
    wanted = set(args.only.split(",")) if args.only else None
    made_none = False
    for request in load_requests():
        if wanted is not None and request.id not in wanted:
            continue
        print(f"[{request.id}] building on {model or 'the default model'} ...", flush=True)
        result = build_one(
            request, out / request.id, code=code, tools=Path(args.tools).resolve(),
            system=system, model=model, effort=effort,
        )  # fmt: skip
        nodes = result["nodes"]
        made_none = made_none or not nodes
        print(f"[{request.id}] {_facts(result)}; {len(nodes)} node(s)", flush=True)
    return 1 if made_none else 0


def _tools(args: argparse.Namespace) -> int:
    use_code(Path(args.code).resolve())
    from dodaios.agent_chat import dodaios_harness as harness

    key = os.environ.get(harness.KEY_ENV_VAR) or harness.control_key()
    if not key:
        print("no control key: the app's tool list cannot be read", file=sys.stderr)
        return 2
    rows = asyncio.run(fetch_tools(args.app, key, args.session))
    Path(args.out).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(rows)} tools written to {args.out}")
    return 0 if rows else 2


def _sheet(args: argparse.Namespace) -> int:
    page = sheet_html([Path(folder).resolve() for folder in args.rounds], load_requests())
    Path(args.out).write_text(page, encoding="utf-8")
    print(f"written: {args.out}")
    return 0


def _serve_command(args: argparse.Namespace) -> int:
    use_code(Path(args.code).resolve())
    rows = json.loads(Path(args.tools).read_text(encoding="utf-8"))
    runner = NodeRunner(Path(args.store), Path(args.log), args.language)
    asyncio.run(_serve(rows, runner))
    return 0


def _pictures(args: argparse.Namespace) -> int:
    use_code(Path(args.code).resolve())
    draw_nodes(Path(args.work))
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    tools = commands.add_parser("tools", help="write the running app's tool list to a file")
    tools.add_argument("--app", default="http://127.0.0.1:47821")
    tools.add_argument("--session", default="", help="the assistant's chat session id")
    tools.add_argument("--out", required=True)
    tools.set_defaults(run=_tools)
    build = commands.add_parser("build", help="build the requests into a round folder")
    build.add_argument("--out", required=True)
    build.add_argument("--tools", required=True)
    build.add_argument("--turns", default="", help="lead_turns.db: the newest turn's instructions")
    build.add_argument("--system", default="", help="a file with the instructions instead")
    build.add_argument("--model", default="")
    build.add_argument("--effort", default="")
    build.add_argument("--only", default="", help="request ids, comma separated")
    build.set_defaults(run=_build)
    sheet = commands.add_parser("sheet", help="one page with the rounds side by side")
    sheet.add_argument("rounds", nargs="+")
    sheet.add_argument("--out", required=True)
    sheet.set_defaults(run=_sheet)
    serve = commands.add_parser("serve", help="(internal) a build's tool server")
    for name in ("--tools", "--store", "--log"):
        serve.add_argument(name, required=True)
    serve.add_argument("--language", default="en")
    serve.set_defaults(run=_serve_command)
    pictures = commands.add_parser("pictures", help="(internal) draw a build's nodes")
    pictures.add_argument("work")
    pictures.set_defaults(run=_pictures)
    for command in (tools, build, serve, pictures):
        command.add_argument("--code", default=str(REPO), help="the checkout under test")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        return int(args.run(args))
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
