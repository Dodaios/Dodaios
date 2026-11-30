"""Plan a Devin ACP turn after the local folder gate passes."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from dodaios.agent_chat.runner_cli.base import CliPlan, CliUnavailable
from dodaios.agent_runtimes.acp import AcpTurn
from dodaios.workspace.devin_cli import resolve_devin_binary


def plan_devin(*, prompt: str, cwd: Path, resume: str | None, turn_id: str, **_: Any) -> CliPlan:
    """Describe one local ACP turn without starting the CLI while planning."""
    binary = resolve_devin_binary()
    if binary is None:
        raise CliUnavailable("Devin CLI is not installed or not available to Dodaios.")
    return CliPlan(
        argv=[binary, "acp"], env=dict(os.environ), stdin_text=None, shape="acp",
        vendor_session=None, keep_stdin=True,
        acp=AcpTurn(turn_id=turn_id, cwd=str(cwd), prompt_text=prompt, resume=resume),
    )
