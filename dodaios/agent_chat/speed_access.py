"""Fresh, subscription-only speed choices for the composer and CLI launch."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import subprocess
from pathlib import Path
from typing import Any

from dodaios.agent_chat.cli_catalog import _codex_models
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

log = logging.getLogger(__name__)
Choices = list[dict[str, str]]
PLATFORMS = {"codex-cli": "codex", "claude-cli": "claude", "grok-cli": "grok-build"}
#: These pick their tier through their own protocol, from the plan's allowance.
OWN_TIER_RUNNERS = frozenset({"devin-cli", "devin-cloud-cli"})


def _choice(model: str, tier: str, identity: list[str], *, extra: bool = False) -> dict[str, str]:
    # Bind the pick to the account, plan, model and price class. Never expose
    # login details, and never forward the binding itself to the executable.
    scope = json.dumps([model, tier, identity, extra]).encode()
    return {
        "id": tier + "." + hashlib.sha256(scope).hexdigest()[:20],
        "label": "Ultra Fast" if tier == "ultrafast" else "Fast",
        "cost": "extra" if extra else "allowance",
    }


def _codex(rows: list[dict[str, Any]], model: str) -> Choices:
    row = next((item for item in rows if item["id"] == model), {})
    account = row.get("account") or {}
    plan = account.get("planType")
    email = account.get("email")
    if account.get("type") != "chatgpt" or not email or not plan or plan in {"free", "unknown"}:
        return []
    return [
        _choice(model, t["id"], [email, plan, account.get("workspaceId", "")])
        for t in row.get("speeds", [])
        if t["id"] in {"priority", "ultrafast"}
    ]


def _claude(data: dict[str, Any], model: str) -> Choices:
    account = data.get("account") or {}
    email, plan = account.get("email"), account.get("subscriptionType")
    if not email or not plan or account.get("apiProvider") != "firstParty":
        return []
    if data.get("fast_mode_state") != "on" or data.get("fast_mode_disabled_reason"):
        return []
    for item in data.get("models", []):
        if (
            model in (item.get("value"), item.get("resolvedModel"))
            and item.get("supportsFastMode") is True
        ):
            return [
                _choice(
                    model,
                    "fast",
                    [email, plan, data.get("stored_login_organization_uuid", "")],
                    extra=True,
                )
            ]
    return []


def _metadata(argv: list[str], env: dict[str, str], payload: str = "") -> str:
    return subprocess.run(
        argv,
        env=env,
        cwd=Path.home(),
        input=payload,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        encoding="utf-8",
        timeout=20,
        check=True,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    ).stdout


def _probe_claude(env: dict[str, str], model: str) -> Choices:
    from dodaios.agent_chat.runner_cli import claude_argv_prefix
    from dodaios.agent_usage import claude_extra_enabled

    home = Path(env.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    if not claude_extra_enabled(home):
        return []
    # Only a control frame. No user message, tools, hooks or persistent session.
    argv = [
        *claude_argv_prefix(),
        "-p",
        "--verbose",
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--no-session-persistence",
        "--strict-mcp-config",
        "--settings",
        '{"disableAllHooks":true}',
        "--fast-mode",
        "on",
        "--model",
        model,
    ]
    request = {"type": "control_request", "request_id": "1", "request": {"subtype": "initialize"}}
    for line in _metadata(argv, env, json.dumps(request) + "\n").splitlines():
        frame = json.loads(line)
        if frame.get("type") == "control_response":
            return _claude(frame["response"]["response"], model)
    return []


def _probe_grok(env: dict[str, str], model: str) -> Choices:
    from dodaios.agent_chat.runner_cli import grok_argv_prefix
    from dodaios.agent_chat.runner_cli.grok import parse_grok_models
    from dodaios.grok_build_auth import GrokBuildAuthService

    if model != "grok-4.7" or env.get("GROK_AUTH_PATH"):
        return []
    home = Path(env.get("GROK_HOME") or Path.home() / ".grok")
    status = GrokBuildAuthService(grok_home_dir=home).status()
    if not status.connected or status.mode != "subscription" or not status.user_email:
        return []
    ids = parse_grok_models(_metadata([*grok_argv_prefix(), "models"], env)) or []
    if model not in ids or "grok-4.7-build-fast" not in ids:
        return []
    return [_choice(model, "build-fast", [status.user_email, str(home)])]


async def available(runner: str, model: str, env: dict[str, str]) -> Choices:
    """Never infer access from a model suffix, cached catalog or reasoning level."""
    if (
        not model
        or model.startswith("-")
        or any(
            env.get(k)
            for k in (
                "OPENAI_API_KEY",
                "CODEX_API_KEY",
                "ANTHROPIC_API_KEY",
                "ANTHROPIC_AUTH_TOKEN",
                "XAI_API_KEY",
                "GROK_API_KEY",
            )
        )
    ):
        return []
    try:
        if runner == "codex-cli":
            from dodaios.agent_chat.runner_cli import codex_argv_prefix

            # Executable discovery walks PATH and can stall on a busy disk.
            # Include it in the same deadline as the subscription query.
            async with asyncio.timeout(25):
                argv = await asyncio.to_thread(codex_argv_prefix)
                rows = await _codex_models(argv, env, Path.home(), subscription=True)
            return _codex(rows, model)
        if runner in {"claude-cli", "grok-cli"}:
            probe = _probe_claude if runner == "claude-cli" else _probe_grok
            return await asyncio.to_thread(probe, env, model)
    except (
        OSError,
        ValueError,
        RuntimeError,
        subprocess.SubprocessError,
        KeyError,
        TypeError,
        AttributeError,
    ) as exc:
        log.debug("Speed discovery failed for %s (%s)", runner, type(exc).__name__)
    return []


def require_speed_runner(runner: str, speed: str) -> None:
    """A changed subscription must never redirect a speed request to an API seat."""
    if speed and runner not in PLATFORMS and runner not in OWN_TIER_RUNNERS:
        raise ValueError("This runner cannot use the selected speed. Select standard speed.")


async def check_speed(plan: Any, runner: str, model: str, speed: str) -> str:
    from dodaios.agent_chat.runner_cli.base import CliUnavailable

    choices = await available(runner, model, plan.env)
    if not any(choice["id"] == speed for choice in choices):
        raise CliUnavailable("Speed unavailable for this account or model. Choose standard speed.")
    if runner == "grok-cli":
        index = plan.argv.index("-m") + 1
        if plan.argv[index] != model:
            raise CliUnavailable("Speed unavailable for this model.")
        plan.argv[index] = "grok-4.7-build-fast"
        return ""
    return speed.partition(".")[0]


def speed_rejected(runner: str, event: dict[str, Any], speed: str) -> bool:
    """Only trust runner metadata, never tool output or assistant prose."""
    if not speed:
        return False
    if runner == "claude-cli" and event.get("request_id") == "jarvis-init":
        response = event.get("response")
        info = response.get("response") if isinstance(response, dict) else None
        return isinstance(info, dict) and (
            bool(info.get("fast_mode_disabled_reason")) or info.get("fast_mode_state", "on") != "on"
        )
    if runner == "codex-cli" and event.get("type") in {"turn.started", "turn.completed"}:
        actual = event.get("service_tier")
        return actual is not None and actual != speed.partition(".")[0]
    if runner == "grok-cli" and event.get("type") == "system" and event.get("subtype") == "init":
        return event.get("model") == "grok-4.7"
    return False
