"""Plan a Devin ACP turn after the local folder gate passes."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from dodaios.agent_chat.devin_acp import DevinAcpTurn, DevinThreadSettings
from dodaios.agent_chat.devin_gates import (
    DevinFolderGate,
    DevinFolderGateStatus,
    check_local_devin_folder,
)
from dodaios.agent_chat.runner_cli.base import CliPlan, CliUnavailable
from dodaios.workspace.devin_cli import resolve_devin_binary

_FOLDER_CHANGED = "Devin project settings changed; review them again."


class LocalFolderGuard:
    """Refuse a local Devin turn unless its folder gate holds until the spawn.

    Ask once before planning and once right before the process starts. Any
    other runner is never refused.
    """

    def __init__(self, handle: Any, runner: str) -> None:
        self._handle = handle
        self._applies = runner == "devin-cli"
        self._passed: DevinFolderGate | None = None

    def refusal(self) -> str:
        """Why the turn may not go on, or an empty string."""
        if not self._applies:
            return ""
        store = getattr(getattr(self._handle, "control_service", None), "store", None)
        if store is None:
            return "Devin folder trust is unavailable."
        gate = check_local_devin_folder(store, self._handle.session.cwd)
        if self._passed is not None and gate != self._passed:
            return _FOLDER_CHANGED
        if gate.status is DevinFolderGateStatus.FOLDER_REQUIRED:
            return "Choose an existing project folder for Devin."
        if gate.status is DevinFolderGateStatus.SETTINGS_UNREADABLE:
            return "Devin project settings cannot be read."
        if gate.status is DevinFolderGateStatus.TRUST_REQUIRED:
            return "Review and trust the current Devin project settings before sending."
        if gate.status is not DevinFolderGateStatus.READY:
            return _FOLDER_CHANGED
        self._passed = gate
        return ""


def plan_devin_cloud(**_: Any) -> CliPlan:
    """Refuse Cloud turns until their own planner and send gates exist."""
    raise CliUnavailable("Devin Cloud turns are not available yet.")


def plan_devin(
    *,
    prompt: str,
    cwd: Path,
    resume: str | None,
    turn_id: str,
    thread: DevinThreadSettings,
    **_: Any,
) -> CliPlan:
    """Describe one local ACP turn without starting the CLI while planning."""
    binary = resolve_devin_binary()
    if binary is None:
        raise CliUnavailable("Devin CLI is not installed or not available to Dodaios.")
    return CliPlan(
        argv=[binary, "acp"],
        env=dict(os.environ),
        stdin_text=None,
        shape="acp",
        vendor_session=None,
        keep_stdin=True,
        acp=DevinAcpTurn(
            turn_id=turn_id, cwd=str(cwd), prompt_text=prompt, resume=resume, thread=thread
        ),
    )
