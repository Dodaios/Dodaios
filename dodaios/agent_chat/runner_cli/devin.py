"""Devin planning: one turn over the Agent Client Protocol (``devin acp``).

``devin -p`` prints only the final text. ``devin acp`` streams the answer, the
tool calls and the permission requests, so the turn runs through the same
:class:`~dodaios.agent_runtimes.acp.AcpTurn` as Hermes and OpenClaw.

Measured on 2026.4.29 and 3000.15.14: a session starts in ``accept-edits``
whatever was picked, and it opens without a login. So the turn sets the mode
before it sends the message, and the login is checked before the process
starts.
"""

from __future__ import annotations

from pathlib import Path

from dodaios import __version__, devin_auth
from dodaios.agent_chat import dodaios_harness
from dodaios.agent_chat import runner_cli as _rc
from dodaios.agent_chat.permissions import normalize_permission
from dodaios.agent_chat.runner_cli.base import (
    _REMOTE_PLANNING,
    CLI_BINARIES,
    CliPlan,
    CliUnavailable,
    _behind_shim,
    _identity_message,
)
from dodaios.agent_runtimes.acp import AcpTurn, McpServer


def devin_argv_prefix() -> list[str]:
    binary = _rc._which(*CLI_BINARIES["devin-cli"])
    if not binary:
        raise CliUnavailable("Devin (devin) is not installed or not on PATH.")
    return _behind_shim(binary, "devin")


def _dodaios_tools(identity: dodaios_harness.Identity | None) -> list[McpServer]:
    """Dodaios' shared MCP hub, offered to both identity turns and coding threads."""
    url, key = dodaios_harness.endpoint(), dodaios_harness.control_key()
    if not url or not key:
        return []
    from dodaios.core.branding import MCP_TOOLS_SERVER_NAME

    headers = {
        # Travels inside the ACP frame on stdin, never on argv.
        "Authorization": f"Bearer {key}",
    }
    if identity is not None:
        headers[dodaios_harness.HEADER_NAME] = identity.session_id
        if span := dodaios_harness._turn_span(identity.session_id):  # noqa: SLF001
            headers[dodaios_harness.SPAN_HEADER_NAME] = span
    return [McpServer(name=MCP_TOOLS_SERVER_NAME, url=url, headers=headers)]


def plan_devin(
    *,
    prompt: str,
    cwd: Path,
    model: str,
    effort: str,
    permission_mode: str,
    resume: str | None,
    identity: dodaios_harness.Identity | None = None,
) -> CliPlan:
    del effort  # Part of Devin's model choice; it has no switch of its own.
    mode = normalize_permission("devin-cli", permission_mode)
    argv = [*_rc.devin_argv_prefix(), "acp"]
    if _REMOTE_PLANNING.get():
        # ACP names the working folder in its frames, and that one is local.
        raise CliUnavailable(
            "Devin works on this computer only. Choose another agent for the other computer."
        )
    if not devin_auth.login_present():
        raise CliUnavailable(devin_auth.NOT_SIGNED_IN)
    env = _rc._registry_env("devin", _rc._account_env("devin"))
    # The turn sets the mode itself; a leftover variable must not widen it.
    env.pop("DEVIN_PERMISSION_MODE", None)
    if model:
        # Also takes the short family names ("opus"), unlike the session option.
        env["DEVIN_MODEL"] = model
    acp = AcpTurn(
        turn_id="",  # the driver knows it and fills it in
        cwd=str(cwd),
        prompt_text=_identity_message("devin-cli", prompt, identity, resume),
        resume=resume,
        mode=mode,
        model=model,
        # Bypass is Devin's own mode. What still asks there is an
        # organisation's rule, and that stays a question for the person.
        auto_deny=mode == "plan",
        mcp_servers=_dodaios_tools(identity),
        supported_mcp_only=True,
        idle_limit=False,
        sign_in_hint=devin_auth.NOT_SIGNED_IN,
        client_version=__version__,
    )
    return CliPlan(argv, env, None, "acp", None, keep_stdin=True, acp=acp)
