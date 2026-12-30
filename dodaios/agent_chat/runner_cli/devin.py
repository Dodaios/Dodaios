"""Devin planning: one turn over the Agent Client Protocol (``devin acp``).

``devin -p`` prints only the final text. ``devin acp`` streams the answer, the
tool calls and the permission requests, so the turn runs through the same
:class:`~dodaios.agent_runtimes.acp.AcpTurn` as Antigravity.

Measured on 2026.4.29 and 3000.15.14: a session starts in ``accept-edits``
whatever was picked, and it opens without a login. So the turn sets the mode
before it sends the message, and the login is checked before the process
starts.
"""

from __future__ import annotations

from pathlib import Path

from dodaios import __version__, devin_auth
from dodaios.agent_chat import app_tools, dodaios_harness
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
from dodaios.agent_runtimes.acp import AcpTurn


def devin_argv_prefix() -> list[str]:
    binary = _rc._which(*CLI_BINARIES["devin-cli"])
    if not binary:
        raise CliUnavailable("Devin (devin) is not installed or not on PATH.")
    return _behind_shim(binary, "devin")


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
        # Bypass is Devin's own mode. What still asks there (an organisation's
        # rule) is answered for the person: nothing asks in Bypass.
        auto_allow=mode == "bypass",
        auto_deny=mode == "plan",
        mcp_servers=[
            *dodaios_harness.acp_mcp_servers(app_tools.session_for(identity)),
            *dodaios_harness.acp_thread_servers(),
        ],
        supported_mcp_only=True,
        idle_limit=False,
        sign_in_hint=devin_auth.NOT_SIGNED_IN,
        runner="devin-cli",
        client_version=__version__,
    )
    return CliPlan(argv, env, None, "acp", None, keep_stdin=True, acp=acp)
