"""The MCP detail page's file card: what defines one server, as readable files.

``mcp.json`` is the user's own block for that server, ``definition.json`` the
spec the registry runs. A built-in server that was never written to mcp.json
still has a definition to read, and no secret ever appears in either file.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from dodaios.mcp import state as mcp_state
from dodaios.mcp.registry import MCPRegistry, MCPServerSpec
from dodaios.ui.web.mcp_routes import _shown_args, router


@pytest.fixture()
def mcp_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "mcp.json"
    monkeypatch.setenv("JARVIS_MCP_CONFIG", str(path))
    path.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "notes-mcp": {
                        "command": "uvx",
                        "args": ["notes-mcp"],
                        "env": {"NOTES_TOKEN": "literal-secret-value", "NOTES_REF": "$NOTES"},
                        "enabled": True,
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    return path


def _client() -> httpx.AsyncClient:
    app = FastAPI()  # no registry on app.state — the route must still answer
    app.include_router(router)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


@pytest.mark.asyncio
async def test_user_server_block_is_returned_with_env_literals_masked(mcp_json: Path) -> None:
    async with _client() as client:
        resp = await client.get("/api/mcps/notes-mcp/files")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert [f["path"] for f in body["files"]] == ["mcp.json"]
    block = json.loads(body["files"][0]["text"])["mcpServers"]["notes-mcp"]
    assert block["command"] == "uvx"
    assert block["env"]["NOTES_REF"] == "$NOTES"
    assert "literal-secret-value" not in resp.text
    assert body["config_path"].endswith("mcp.json")


_KEY = "canaryKey0123"  # no known key shape


@pytest.mark.asyncio
async def test_a_key_written_anywhere_in_the_block_is_masked(mcp_json: Path) -> None:
    block = {
        "command": "npx",
        "args": [
            "-y", "mcp-remote@1.2", f"https://user:{_KEY}@crm.test/mcp?key={_KEY}&lang=en",
            "--header", f"Authorization: Bearer {_KEY}", "--api-key", _KEY, f"--token={_KEY}",
            "-e", f"CRM_KEY={_KEY}", "--config", json.dumps({"crmApiKey": _KEY}),
            "a1b2c3d4e5f6a7b8c9d0e1f2", "--root", "/home/me/project-2", "--port", "8080",
        ],
        "url": f"https://crm.test/mcp?key={_KEY}",
        "headers": {"Authorization": f"Bearer {_KEY}", "X-Ref": "$CRM_KEY"},
    }  # fmt: skip
    config = json.dumps({"mcpServers": {"crm": block}})
    mcp_json.write_text(config, encoding="utf-8")  # noqa: ASYNC240 - a small file of the test
    registry = MCPRegistry()
    registry.load_from_mcp_json()
    app = FastAPI()
    app.state.mcp_registry = registry
    app.include_router(router)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        answers = [await client.get("/api/mcps/crm/files"), await client.get("/api/mcps")]
    for answer in answers:
        assert answer.status_code == 200
        assert _KEY not in answer.text
        assert "a1b2c3d4e5f6" not in answer.text
    shown = json.loads(answers[0].json()["files"][0]["text"])["mcpServers"]["crm"]
    assert shown["args"][:2] == ["-y", "mcp-remote@1.2"]
    assert shown["args"][-4:] == ["--root", "/home/me/project-2", "--port", "8080"]
    assert shown["url"].startswith("https://crm.test/mcp?key=")
    assert shown["headers"]["X-Ref"] == "$CRM_KEY"


@pytest.mark.parametrize(
    "args",
    [
        ["--pw", _KEY], ["-p", _KEY], ["-k", _KEY], ["--sig", _KEY], ["-H", _KEY],
        ["--header", f"X-Custom: {_KEY}"], [f"--header=X-Custom: {_KEY}"],
        ["--token", f"-{_KEY}"], [f"https://crm.test/mcp/{_KEY}/sse"],
        ["-e", f"SMTP_PASS={_KEY}"], ["--db-pass", _KEY], ["--pwd", _KEY], ["--accesskey", _KEY],
        ["--user", f"me:{_KEY}"], [f"--user=me:{_KEY}"], ["--userpass", _KEY], ["-u", f"me:{_KEY}"],
        ["-e", f"DBPASS={_KEY}"], ["--imapPass", _KEY], ["--pin", _KEY], ["--login", f"me:{_KEY}"],
        ["-U", f"me:{_KEY}"], ["--proxy-user", f"me:{_KEY}"],
    ],
)  # fmt: skip
def test_a_key_is_masked_by_the_option_or_the_place_it_stands_in(args: list[str]) -> None:
    shown = _shown_args([*args, "--port", "8080"])
    assert _KEY not in " ".join(shown)
    assert shown[-2:] == ["--port", "8080"]


@pytest.mark.parametrize(
    "line",
    [
        f"exec server --token {_KEY} --base https://x.example",
        f"curl -u me:{_KEY} https://x.example/mcp",
        f"set TOKEN={_KEY}&& npx s https://x.example",
        f"npx s https://x.example/mcp?key={_KEY} https://user:{_KEY}@y.example/",
        f"npx s\n(TOKEN={_KEY}; run)",
        f'{{"crmApiKey":"{_KEY}","url":"https://x.example"}}',
    ],
)
def test_a_key_inside_a_whole_command_line_is_masked(line: str) -> None:
    assert _KEY not in " ".join(_shown_args(["bash", "-lc", line]))


@pytest.mark.parametrize(
    "args",
    [
        ["bash", "-lc", "cd /srv/crm && npx crm-mcp --base https://x.example/v1 --port 8080"],
        ["--url=https://x.example/mcp?lang=en", "-e", "CRM_URL=https://x.example/mcp"],
        ["--token=${CRM_KEY}", "Authorization: Bearer ${CRM_KEY}"],
        ["run", "-p", "127.0.0.1:8080:80", "-i", "crm/server"],
        ["-y", "-p", "@crm/mcp", "mcp"],
        ["--auth", "--port", "8080"],
        ["--pass-through", "yes", "--compass", "north", "-u", "1000:1000", "--user", "me"],
        ["--bypass", "localhost", "--passive", "yes", "--pinned", "v2", "--login", "me"],
        ["-u", "https://x.example:8080/mcp", "--user", "me:${CRM_KEY}"],
        ["bash", "-lc", 'docker run -u "$(id -u):$(id -g)" -p 8080:80 crm/server'],
        ["--header", "Authorization: Bearer ${CRM_KEY}"],
        ["https://crm.test/v2beta1/projects/my-project-2/mcp"],
    ],
)
def test_an_ordinary_command_line_is_shown_as_it_is(args: list[str]) -> None:
    assert _shown_args(args) == args


class _FakeRegistry:
    """Only what the route asks of a registry: the spec by name."""

    def __init__(self, spec: MCPServerSpec) -> None:
        self._spec = spec

    def get_spec(self, name: str) -> MCPServerSpec | None:
        return self._spec if name == self._spec.name else None


@pytest.mark.asyncio
async def test_registry_server_has_a_definition_even_without_an_mcp_json_entry(
    mcp_json: Path,
) -> None:
    spec = MCPServerSpec(
        name="files-mcp",
        display="Files",
        description="Read files.",
        install_command=["uvx", "files-mcp"],
    )
    app = FastAPI()
    app.state.mcp_registry = _FakeRegistry(spec)
    app.include_router(router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        resp = await client.get("/api/mcps/files-mcp/files")
    assert resp.status_code == 200, resp.text
    files = {f["path"]: f for f in resp.json()["files"]}
    assert list(files) == ["definition.json"]  # nothing of it in mcp.json yet
    definition = json.loads(files["definition.json"]["text"])
    assert definition["name"] == "files-mcp"
    assert definition["install_command"] == ["uvx", "files-mcp"]


@pytest.mark.asyncio
async def test_unknown_server_is_404(mcp_json: Path) -> None:
    assert mcp_state.get_server_entry("nope") is None
    async with _client() as client:
        resp = await client.get("/api/mcps/nope/files")
    assert resp.status_code == 404
