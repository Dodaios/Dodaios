"""Open Google's interactive voice session with the local Dodaios MCP bridge."""

from __future__ import annotations

import json
import threading
from pathlib import Path

from dodaios.agent_runtimes.base import write_json_if_changed
from dodaios.core.config import DATA_DIR
from dodaios.core.interactive_terminal import launch_interactive_terminal
from dodaios.core.runtime_refs import get_api_base_url
from dodaios.google_cli.auth_service import GoogleCliAuthService
from dodaios.google_cli.isolated_home import real_gemini_dir
from dodaios.google_cli.resolver import voice_cli_path
from dodaios.mcp.agents.export import stdio_entry

_plugin_lock = threading.Lock()

_VOICE_GUIDANCE = (
    "This workspace connects the voice conversation to Dodaios. "
    "Use the connected Dodaios MCP tools for requests about the assistant, its agents, "
    "rooms, quests, or routines. For an agent list or count, call the tool ending in "
    "agents_list and answer from its result. If the tool is unavailable, tell the user "
    "that the Dodaios tools are not ready. Do not substitute shell commands or guess a count.\n"
)


def open_voice_terminal() -> None:
    cli = voice_cli_path()
    if not cli:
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
    base_url = get_api_base_url()
    if not base_url:
        raise RuntimeError("The voice tool bridge is still starting.")
    plugin = workspace / ".agents" / "plugins" / "dodaios"
    with _plugin_lock:
        write_json_if_changed(plugin / "plugin.json", {"name": "dodaios"})
        write_json_if_changed(
            plugin / "mcp_config.json", {"mcpServers": {"dodaios": stdio_entry(base_url=base_url)}}
        )
        try:
            with (workspace / "AGENTS.md").open("x", encoding="utf-8") as guidance:
                guidance.write(_VOICE_GUIDANCE)
        except FileExistsError:
            pass  # Keep the user's existing workspace instructions.
    launch_interactive_terminal(
        [cli],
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
