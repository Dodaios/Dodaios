"""Temporary safe planner boundary for the Devin ACP runners.

The executable registration must expose both picker rows before the ACP task
adds a turn plan.  This planner deliberately starts no process; it keeps the
catalog's runner invariant true while the later task wires trust and ACP.
"""

from __future__ import annotations

from typing import Any

from dodaios.agent_chat.runner_cli.base import CliPlan, CliUnavailable
from dodaios.workspace.devin_cli import resolve_devin_binary


def plan_devin(**_: Any) -> CliPlan:
    """Reject turns safely until the ACP plan and folder-trust gate are wired."""
    if resolve_devin_binary() is None:
        raise CliUnavailable("Devin CLI is not installed or not available to Dodaios.")
    raise CliUnavailable("Devin ACP setup is not available yet.")
