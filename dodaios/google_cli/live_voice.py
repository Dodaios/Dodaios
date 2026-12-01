"""Open Google's interactive voice session with the local Dodaios MCP bridge."""

from __future__ import annotations

import json
from pathlib import Path

from dodaios.core.config import DATA_DIR
from dodaios.core.config_writer import _atomic_write_text
from dodaios.core.interactive_terminal import launch_interactive_terminal
from dodaios.google_cli.auth_service import GoogleCliAuthService
from dodaios.google_cli.isolated_home import real_gemini_dir
from dodaios.google_cli.resolver import resolve_google_cli
from dodaios.mcp.agents.export import stdio_entry


def open_voice_terminal() -> None:
    cli = resolve_google_cli()
    if cli is None or cli.kind != "agy":
        raise FileNotFoundError("agy")
    account = GoogleCliAuthService().status()
    if account.cli_kind != "agy" or not account.connected or account.mode != "oauth-personal":
        raise PermissionError("google_account_required")
    settings = Path(real_gemini_dir()) / "antigravity-cli" / "settings.json"
    if settings.is_file():
        try:
            config = json.loads(settings.read_text(encoding="utf-8-sig"))
        except (ValueError, OSError) as exc:
            raise PermissionError("google_account_required") from exc
        if not isinstance(config, dict) or config.get("modelProvider"):
            raise PermissionError("google_account_required")

    workspace = DATA_DIR / "antigravity-voice"
    plugin = workspace / ".agents" / "plugins" / "dodaios"
    plugin.mkdir(parents=True, exist_ok=True)
    _atomic_write_text(plugin / "plugin.json", json.dumps({"name": "dodaios"}))
    _atomic_write_text(
        plugin / "mcp_config.json",
        json.dumps({"mcpServers": {"dodaios": stdio_entry()}}),
    )
    launch_interactive_terminal(
        [*cli.argv_prefix, "--prompt-interactive", "/voice live"],
        cwd=workspace,
        title="Gemini Live",
        env=dict.fromkeys(
            (
                "GOOGLE_API_KEY",
                "GEMINI_API_KEY",
                "GOOGLE_AISTUDIO_API_KEY",
                "GOOGLE_APPLICATION_CREDENTIALS",
                "GOOGLE_GENAI_USE_VERTEXAI",
                "GOOGLE_GEMINI_BASE_URL",
            ),
            "",
        ),
    )
