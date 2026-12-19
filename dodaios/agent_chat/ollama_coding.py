"""Model eligibility and per-process routing for local coding threads."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from dodaios.brain.ollama_inventory import OllamaServerError, coding_models, is_cloud_reference
from dodaios.core.ollama_endpoint import server_root

if TYPE_CHECKING:
    from dodaios.agent_chat.runner_cli.base import CliPlan
    from dodaios.brain.ollama_inventory import OllamaModelInfo


def coding_root() -> str:
    root = server_root()
    if urlsplit(root).hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise OllamaServerError("Select a local Ollama server for coding threads.")
    return root


def available(row: OllamaModelInfo) -> bool:
    # A remote alias without a cloud suffix could silently replace a saved local pick.
    return (
        row.probed
        and {"completion", "tools"}.issubset(row.capabilities)
        and row.cloud == is_cloud_reference(row.name)
    )


async def checked_root(model: str, images: bool) -> str:
    root = coding_root()
    if not model or model.startswith("-"):
        raise OllamaServerError("Select an Ollama coding model.")
    rows = await coding_models(root, model)
    if not rows or not available(rows[0]):
        raise OllamaServerError("The selected Ollama model is unavailable or lacks tool support.")
    if images and "vision" not in rows[0].capabilities:
        raise OllamaServerError("The selected Ollama model cannot read images.")
    return root


def bind_plan(plan: CliPlan, runner: str, root: str, model: str) -> None:
    """Keep the CLI's permission, MCP, resume and streaming options intact."""
    from dodaios.agent_chat.runner_cli.base import CliUnavailable, _json_flag_value

    args, env = plan.argv, plan.env
    plan.native_title = None
    if "--model" not in args or args[args.index("--model") + 1] != model:
        raise CliUnavailable("The selected runner did not bind the Ollama model.")
    if runner == "codex-cli":
        flags = {
            "model_provider": "dodaios_ollama",
            "model_providers.dodaios_ollama.name": "Ollama",
            "model_providers.dodaios_ollama.base_url": root + "/v1",
            "model_providers.dodaios_ollama.wire_api": "responses",
            "web_search": "disabled",
        }
        index = args.index("exec")
        args[index:index] = [
            part for key, value in flags.items() for part in ("-c", f"{key}={json.dumps(value)}")
        ]
    elif runner == "claude-cli":
        for key in list(env):
            if (
                key.startswith(("ANTHROPIC_", "CLAUDE_CODE_USE_"))
                or key == "CLAUDE_CODE_OAUTH_TOKEN"
            ):
                del env[key]
        route = dict(
            ANTHROPIC_BASE_URL=root,
            ANTHROPIC_AUTH_TOKEN="ollama",  # noqa: S106 - local protocol placeholder
            ANTHROPIC_API_KEY="",
            ANTHROPIC_MODEL=model,
            CLAUDE_CODE_SUBAGENT_MODEL=model,
            CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
        )
        for tier in ("HAIKU", "SONNET", "OPUS"):
            route[f"ANTHROPIC_DEFAULT_{tier}_MODEL"] = model
        env.update(route)
        if "--settings" in args:
            i = args.index("--settings") + 1
            settings = json.loads(args[i])
        else:
            args.extend(["--settings", ""])
            i, settings = len(args) - 1, {}
        settings["env"] = {**settings.get("env", {}), **route}
        args[i] = _json_flag_value(args, json.dumps(settings))
    elif runner == "opencode-cli":
        source = "dodaios-ollama"
        target = f"{source}/{model}"
        args[args.index("--model") + 1] = target
        config = json.loads(env.get("OPENCODE_CONFIG_CONTENT") or "{}")
        config.update(model=target, small_model=target, enabled_providers=[source])
        config.setdefault("provider", {})[source] = {
            "npm": "@ai-sdk/openai-compatible",
            "name": "Ollama",
            "options": {"baseURL": root + "/v1", "apiKey": "ollama"},
            "models": {model: {"name": model, "tool_call": True}},
        }
        env["OPENCODE_CONFIG_CONTENT"] = json.dumps(config)
    else:
        raise CliUnavailable("This runner cannot use Ollama.")
