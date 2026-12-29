"""Unknown-name errors from manage-mcp-server must be actionable.

Forensic 2026-07-13 18:33: "reconnect the GitHub MCP" failed with a bare
"no MCP server named 'github'" — GitHub was a marketplace plugin, not an
mcp.json server — and the spoken outcome gave the user nothing to correct.
"""

from __future__ import annotations

import pytest

from dodaios.plugins.tool.manage_mcp_server import ManageMcpServerTool


class _FakeMcpState:
    def __init__(self, servers: dict | None = None) -> None:
        self._servers = servers or {}

    def load_config(self) -> dict:
        return {"mcpServers": dict(self._servers)}

    def get_server_entry(self, name: str) -> dict | None:
        return self._servers.get(name)

    def remove_server(self, name: str) -> bool:
        return self._servers.pop(name, None) is not None


@pytest.mark.asyncio
async def test_toggle_unknown_name_lists_configured_servers() -> None:
    state = _FakeMcpState({"notebooklm": {"enabled": True}, "blender": {}})
    result = await ManageMcpServerTool()._toggle(
        state, "github", enabled=True, reason="test"
    )
    assert result.success is False
    assert "github" in result.error
    assert "notebooklm" in result.error
    assert "blender" in result.error
    assert "plugin" in result.error.lower()


@pytest.mark.asyncio
async def test_remove_unknown_name_lists_configured_servers() -> None:
    state = _FakeMcpState({"notebooklm": {"enabled": True}})
    result = await ManageMcpServerTool()._remove(state, "github", "test")
    assert result.success is False
    assert "notebooklm" in result.error


@pytest.mark.asyncio
async def test_unknown_name_error_survives_a_broken_state() -> None:
    class _BrokenState:
        def load_config(self):
            raise RuntimeError("boom")

        def get_server_entry(self, _name):
            return None

    result = await ManageMcpServerTool()._toggle(
        _BrokenState(), "github", enabled=True, reason="test"
    )
    assert result.success is False
    assert "github" in result.error


@pytest.mark.asyncio
async def test_toggle_enable_uses_active_clients_and_notifies_brain(monkeypatch) -> None:
    """Issue #1189: ManageMcpServerTool._toggle must query registry.active_clients()
    (not the non-existent active_names()) and publish BrainToolsChanged on live start.
    """
    from types import SimpleNamespace

    from dodaios.core import runtime_refs
    from dodaios.core.events import BrainToolsChanged

    class _ToggleState(_FakeMcpState):
        def set_enabled(self, name: str, enabled: bool) -> None:
            self._servers.setdefault(name, {})["enabled"] = enabled

    state = _ToggleState({"tradingview": {"command": "python", "enabled": False}})
    active: dict[str, object] = {}

    class _LiveRegistry:
        def load_from_mcp_json(self) -> None:
            pass

        async def start_enabled(self, names: list[str]) -> None:
            for n in names:
                active[n] = SimpleNamespace(_tools_cache=[])

        def active_clients(self) -> dict[str, object]:
            return dict(active)

    published: list[object] = []

    class _Bus:
        async def publish(self, event: object) -> None:
            published.append(event)

    monkeypatch.setattr(runtime_refs, "get_mcp_registry", lambda: _LiveRegistry())
    monkeypatch.setattr(
        runtime_refs,
        "get_web_app",
        lambda: SimpleNamespace(state=SimpleNamespace(bus=_Bus(), tool_registry={})),
    )

    result = await ManageMcpServerTool()._toggle(
        state, "tradingview", enabled=True, reason="enable tradingview"
    )
    assert result.success is True
    assert result.output["applied_live"] is True
    assert result.output["requires_restart"] is False
    assert any(isinstance(e, BrainToolsChanged) for e in published)


KEY = "sk-ant-" + "FAKE0canary" * 4


@pytest.mark.parametrize(
    "spec",
    [
        {"command": "npx", "args": ["-y", "x", "--api-key", KEY]},
        {"command": "npx", "args": ["-y", "x", "--api-key", "opaque-value-1"]},
        {"command": "docker", "args": ["run", "-e", "CRM_TOKEN=opaque-value-1", "crm/mcp:1"]},
        # Names that may also stand for a mode or a file, one argument for both, a header.
        *(
            {"command": "npx", "args": ["-y", "x", flag, "opaque-value-1"]}
            for flag in ("--key", "-k", "--auth", "--credentials", "--pat")
        ),
        {"command": "npx", "args": ["-y", "x", "--token opaque-value-1"]},
        {"command": "npx", "args": ["--header", "Authorization: Bearer opaque-value-1"]},
        {"command": "docker", "args": ["run", "-e", "CRM_PAT=opaque-value-1", "crm/mcp:1"]},
        {"command": "npx", "args": ["--header", "Authorization: Basic dXNlcjpwYXNz"]},
        {"command": "npx", "args": ["--header", "Cookie: sid=opaque-value-1"]},
        {"command": "npx", "args": ['{"auth": {"token":"opaque-value-1"}}']},
        {"command": "npx", "args": ['--headers={"Authorization":"Basic dXNlcjpwYXNz"}']},
        *(
            {"command": "npx", "args": ["-y", "x", flag, "opaque-value-1"]}
            for flag in ("--pass", "--passphrase", "--jwt", "--creds", "--cookie", "--pwd")
        ),
        *(
            {"command": "npx", "args": ["-y", "x", flag, "opaque-value-1"]}
            for flag in ("--api-keys", "--tokens", "--secrets", "--session", "--secretkey")
        ),
        *(
            {"command": "npx", "args": ["-y", "x", flag, "opaque-value-1"]}
            for flag in ("--licensekey", "--appkey", "--passcode")
        ),
        {"command": "npx", "args": ["x", "--config", r'{\"apiKey\":\"opaque-value-1\"}']},
        {"command": "npx", "args": ["x", "--user", "me:opaque-value-1"]},
        # The usual way to start a database server.
        {"command": "npx", "args": ["db-mcp", "Server=db;User=me;Pwd=opaque-value-1"]},
        {"command": "npx", "args": ["db-mcp", "AccountName=me;AccountKey=opaque-value-1;"]},
        {"command": "npx", "args": ["-y", "pg-mcp", "postgresql://me:opaque-value-1@db.example/x"]},
        {"command": "npx", "args": ["mcp-remote", "https://opaque-value-1@mcp.example/sse"]},
        {"command": "docker", "args": ["-e", "DB=mysql://me:opaque-value-1@db.example/x"]},
        {"command": f"env K={KEY} npx"},
        {"command": "npx", "description": f"uses {KEY}"},
        {"transport": "http", "url": f"https://mcp.example/sse?api_key={KEY}"},
        {"transport": "http", "url": "https://mcp.example/sse?token=opaque-value-1"},
        {"transport": "http", "url": "https://mcp.example/sse#token=opaque-value-1"},
        {"transport": "http", "url": "https://u:opaque-value-1@mcp.example/sse"},
    ],
)
async def test_an_entry_that_holds_a_secret_itself_is_refused(tmp_path, monkeypatch, spec) -> None:
    path = tmp_path / "mcp.json"
    monkeypatch.setenv("JARVIS_MCP_CONFIG", str(path))
    result = await ManageMcpServerTool().execute(
        {"action": "add", "name": "crm", "reason": "test", **spec}, None
    )
    assert not result.success and "$SECRET_NAME" in result.error
    assert KEY not in result.error and "opaque-value-1" not in result.error
    assert not path.exists()


@pytest.mark.parametrize(
    "spec",
    [
        {"command": "npx", "args": ["-y", "@scope/mcp@1.2.0", "--token", "$CRM_TOKEN"]},
        {"command": "npx", "args": ["--api-key=$X_API_KEY", "--api-key=${X_API_KEY}"]},
        {"command": "npx", "args": ["--header", "Authorization: Bearer ${CRM_TOKEN}"]},
        {"command": "npx", "args": ["pg-mcp", "postgresql://me:$DB_PASSWORD@db.example/x"]},
        {"command": "npx", "args": ["pg-mcp", "postgresql://me@localhost/x?sslmode=require"]},
        {"command": "docker", "args": ["run", "-i", "--rm", "-e", "CRM_TOKEN", "crm/mcp:1"]},
        {"command": "docker", "args": ["run", "-i", "crm/mcp@sha256:" + "0123456789abcdef" * 4]},
        {"command": "uvx", "args": ["x", "--auth", "none", "--key", "tls.pem", "--credentials"]},
        {"command": "uvx", "args": ["--credentials", "/home/me/creds", "git+ssh://git@h.example/x"]},
        {"command": "npx", "args": ["--header", "Cookie: sid=$SID", '{"token":"${CRM_TOKEN}"}']},
        *(
            {"command": "npx", "args": ["-y", "x", *option.split()]}
            for option in (
                "--auth oauth2",
                "--auth api-key",
                "--auth=azure_ad",
                "--auth oauth2-client-credentials",
                "--auth bearer 8080",
                "--top-k 10",
                "-k 5",
                "--sort-key created_at",
                "--primary-key customer_address_id",
                "--key cert-2024-prod.pem",
                "--max-token 4096",
                "--pwd /home/u",
                # A file or the name of a secret, a placeholder, a number.
                "--private-key /home/me/key.pem",
                "--private-key key.pem",
                "--ssh-private-key ~/.ssh/id_ed25519",
                "--token /run/secrets/token",
                "--api-key env:X_API_KEY",
                "--api-key none",
                "--secret my-secret-name",
                "--secret projects/p/secrets/s/versions/latest",
                "--secret-id arn:aws:secretsmanager:eu-west-1:123456789012:secret:x-AbCdEf",
                "--primary-key=customer_id_2024",
                "--foreign-key order2customer",
                "--context-token 8000",
                "--context-tokens 128000",
                "--max-context-tokens 1000000",
                "--figma-api-key=YOUR-KEY",
                "--app-key my-app",
                "-Djavax.net.ssl.trustStorePassword=changeit",
                "--pass 2",
                "--user me:staff",
                "--cookie cookies.txt",
            )
        ),
        {"command": "uvx", "args": ["--token-file", "token.txt", "--password", "--verbose"]},
        {"command": "docker", "args": ["run", "--user", "1000:1000", "--user", "app:web2", "x"]},
        {"transport": "http", "url": "https://mcp.example/mcp?project=shop"},
        {"transport": "http", "url": "https://mcp.example/mcp?api_key={API_KEY}"},
        {"transport": "http", "url": "https://mcp.example/mcp?token=<token>"},
        {"command": "npx", "args": ["figma-mcp", "--figma-api-key=<your key>", "--stdio"]},
        {"command": "docker", "args": ["-e", "REQUIRE_TOKEN=yes", "-e", "REQUIRE_PASSWORD=no"]},
    ],
)
async def test_an_entry_that_names_its_secrets_is_saved(tmp_path, monkeypatch, spec) -> None:
    path = tmp_path / "mcp.json"
    monkeypatch.setenv("JARVIS_MCP_CONFIG", str(path))
    result = await ManageMcpServerTool().execute(
        {"action": "add", "name": "crm", "reason": "test", **spec}, None
    )
    assert result.success, result.error
    assert path.exists()
