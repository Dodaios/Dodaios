"""The node yardstick (``scripts/bench/node_yardstick.py``): what it builds with and what it shows.

No build is started here: a build is a real turn on the person's plan. The
tool server, the reading of a build's records and the sheet are run for real.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import mcp.types as types
import pytest

from dodaios.orchestrator import jobs
from dodaios.plugins.tool import node as node_module

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "bench" / "node_yardstick.py"
_spec = importlib.util.spec_from_file_location("node_yardstick", SCRIPT)
assert _spec is not None and _spec.loader is not None
yardstick = importlib.util.module_from_spec(_spec)
sys.modules["node_yardstick"] = yardstick
_spec.loader.exec_module(yardstick)


@pytest.fixture
def runner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """The build's node runner on a store of its own; the tool's seams are put back after."""
    monkeypatch.setattr(node_module, "post_card", node_module.post_card)
    try:
        yield yardstick.NodeRunner(tmp_path / "store", tmp_path / "calls.jsonl", "en")
    finally:
        jobs.set_ledger(None)


def _call(server: Any, name: str, arguments: dict[str, Any]) -> Any:
    request = types.CallToolRequest(
        params=types.CallToolRequestParams(name=name, arguments=arguments)
    )
    return asyncio.run(server.request_handlers[types.CallToolRequest](request)).root


def test_the_requests_are_a_fixed_set_a_person_could_have_asked() -> None:
    requests = yardstick.load_requests()
    assert 8 <= len(requests) <= 10
    assert len({request.id for request in requests}) == len(requests)
    assert {request.language for request in requests} >= {"de", "en"}
    assert all(len(request.request) > 60 for request in requests)


def test_a_request_file_with_a_double_id_is_refused(tmp_path: Path) -> None:
    rows = [{"id": "a", "language": "en", "request": "x"}] * 2
    bad = tmp_path / "requests.json"
    bad.write_text(json.dumps({"requests": rows}), encoding="utf-8")
    with pytest.raises(ValueError, match="id of its own"):
        yardstick.load_requests(bad)


def test_the_node_row_comes_from_the_code_under_test(runner: Any) -> None:
    listed = [{"name": "node", "description": "as the app lists it"}, {"name": "gmail"}]
    rows = yardstick.with_node_under_test(listed, runner.tool)
    assert [row["name"] for row in rows] == ["node", "gmail"]
    assert rows[0]["description"] == runner.tool.description
    assert rows[0]["inputSchema"] == runner.tool.schema
    added = yardstick.with_node_under_test([{"name": "gmail"}], runner.tool)
    assert [row["name"] for row in added] == ["gmail", "node"]


def test_only_the_node_tool_runs_and_it_writes_into_the_builds_own_store(
    runner: Any, tmp_path: Path
) -> None:
    server = yardstick.build_server([{"name": "gmail"}, {"name": "node"}], runner)

    refused = _call(server, "gmail", {"operation": "send", "to": "someone"})
    assert refused.isError and yardstick.NOT_HERE in refused.content[0].text

    made = _call(
        server,
        "node",
        {
            "operation": "create",
            "type": "docs",
            "title": "Plan",
            "spec": {"markdown": "# Plan\n\nThree steps.\n"},
        },
    )
    assert not made.isError and "Plan" in made.content[0].text
    (node,) = runner.tool._store.list_nodes()  # noqa: SLF001 - the store the build was given
    assert node.title == "Plan" and (tmp_path / "store").is_dir()
    (row,) = [json.loads(line) for line in (tmp_path / "calls.jsonl").read_text().splitlines()]
    assert (row["operation"], row["ok"]) == ("create", True)


def test_a_build_keeps_the_login_and_nothing_of_the_session_it_was_started_from() -> None:
    env = yardstick.cli_env(
        {
            "PATH": "/bin",
            "CLAUDE_CONFIG_DIR": "/accounts/second",
            "CLAUDECODE": "1",
            "CLAUDE_EFFORT": "low",
            "CLAUDE_CODE_SESSION_ID": "parent",
        }
    )
    assert env["PATH"] == "/bin" and env["CLAUDE_CONFIG_DIR"] == "/accounts/second"
    assert not {"CLAUDECODE", "CLAUDE_EFFORT", "CLAUDE_CODE_SESSION_ID"} & set(env)


def test_a_build_refuses_to_start_when_a_key_would_be_billed() -> None:
    with pytest.raises(ValueError, match="billed per token"):
        yardstick.cli_env({"ANTHROPIC_API_KEY": "set"})


def test_a_builds_records_say_what_it_did() -> None:
    stream = [
        {"type": "system", "subtype": "init", "model": "the-model"},
        {
            "type": "assistant",
            "message": {
                "content": [
                    {"type": "thinking", "thinking": "..."},
                    {"type": "tool_use", "name": "ToolSearch", "input": {}},
                    {"type": "tool_use", "name": "mcp__dodaios__node", "input": {}},
                    {"type": "tool_use", "name": "mcp__dodaios__search_web", "input": {}},
                ]
            },
        },
        # A sub-agent's own blocks are not the builder's.
        {
            "type": "assistant",
            "parent_tool_use_id": "t1",
            "message": {"content": [{"type": "thinking", "thinking": "..."}]},
        },
        {"type": "result", "duration_ms": 61_400, "total_cost_usd": 0.4567, "result": "Done."},
    ]
    calls = [
        {"operation": "guide", "ok": True},
        {"operation": "create", "ok": False},
        {"operation": "create", "ok": True},
        {"operation": "look", "ok": True},
    ]
    summary = yardstick.summarize(stream, calls)
    assert (summary["model"], summary["seconds"], summary["cost_usd"]) == ("the-model", 61, 0.46)
    assert summary["node_calls"] == ["guide", "create", "create", "look"]
    assert (summary["looks"], summary["failed_node_calls"], summary["thinking_blocks"]) == (1, 1, 1)
    assert summary["other_tools"] == ["ToolSearch", "search_web"]
    assert summary["reply"] == "Done."


def _round(folder: Path, request_id: str, *, title: str, empty: list[str]) -> None:
    work = folder / request_id
    (work / "pictures").mkdir(parents=True)
    (work / "pictures" / "n1-1.jpg").write_bytes(b"\xff\xd8picture")
    node = {
        "id": "n1",
        "type": "slides",
        "title": title,
        "version": 3,
        "slides": 7,
        "empty": empty,
        "pictures": ["n1-1.jpg"],
    }
    result = {"seconds": 212, "node_calls": ["create", "look"], "looks": 1, "nodes": [node]}
    (work / "result.json").write_text(json.dumps(result), encoding="utf-8")


def test_the_sheet_puts_the_rounds_side_by_side(tmp_path: Path) -> None:
    requests = yardstick.load_requests()
    first, second = requests[0].id, requests[1].id
    before, after = tmp_path / "before", tmp_path / "after"
    _round(before, first, title="Deck <old>", empty=["slide 2"])
    _round(after, first, title="Deck new", empty=[])
    _round(after, second, title="Report", empty=[])

    page = yardstick.sheet_html([before, after], requests)

    assert page.count('<div class="rounds" style="--n:2">') == 2  # only what a round built
    assert "Deck &lt;old&gt;" in page and "Deck new" in page
    assert "Still empty: slide 2" in page
    assert "212 s · 2 node calls · looked 1×" in page
    assert page.count("data:image/jpeg;base64,") == 3
    assert page.count("Not built.") == 1  # the second request, in the round before
    assert requests[2].id not in page
