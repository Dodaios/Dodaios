"""Keep working when this PC closes: move running panes to a computer on quit.

Opt-in, one setting: a connected computer's id (or nothing). When the app
quits while it is set, every open workspace with an agent running on THIS
machine is moved there first (``Registry.place_workspace``) — folder,
uncommitted edits and conversations included — so the agents carry on in tmux
on the server while the PC is off, and the next start shows them running there.

Bounded by the quit sequence's timeout: a quit is never held open for long,
and the result is available on next start, including any unconfirmed moves.

A Windows computer is never a target: it has no tmux, so its panes end with
the app's SSH connection (``dodaios.computers.remote_terminal``). Neither is a
computer the user switched off: nothing connects to it.
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any

from loguru import logger


def _path() -> Path:
    from dodaios.core.paths import user_data_dir

    return user_data_dir() / "agentic_ide" / "offload_on_quit.json"


def target() -> str | None:
    """The computer running panes move to on quit, or None (off)."""
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except FileNotFoundError:  # never set: the feature is off
        return None
    except (OSError, ValueError) as exc:
        logger.warning("Agentic IDE: unreadable offload-on-quit setting: {}", exc)
        return None
    value = data.get("computer_id") if isinstance(data, dict) else None
    return value if isinstance(value, str) and value else None


def _save(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".offload-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(data, file)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def set_target(computer_id: str | None) -> None:
    _save(_path(), {"computer_id": computer_id or None})


def last_run() -> dict[str, Any] | None:
    """Only counts and the target are stored. No paths, prompts or SSH errors."""
    try:
        record = json.loads(_path().with_name("last_offload.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        logger.warning("Agentic IDE: unreadable offload outcome: {}", exc)
        return None
    return record if isinstance(record, dict) else None


async def offload_before_quit(registry: Any, *, timeout_s: float = 170.0) -> list[str]:
    """Move running local panes within one budget, counting confirmed workspaces only."""
    from dodaios.computers.store import ComputerStore

    computer_id = target()
    if not computer_id:
        return []
    pending = [
        (workspace, [t for t in workspace.terminals if t.pty_id and not t.computer_id])
        for workspace in list(registry.sessions)
    ]
    pending = [(ws, terms) for ws, terms in pending if terms]
    if not pending:
        return []
    computer = ComputerStore().get(computer_id)
    moved: list[str] = []
    try:
        if (
            computer is None
            or not computer.enabled
            or computer.health.status == "provisioning"
            or (computer.facts and computer.facts.os_id == "windows")
        ):
            logger.warning("Agentic IDE: unavailable quit target {}", computer_id)
            return []
        async with asyncio.timeout(timeout_s):
            for workspace, terms in pending:
                try:
                    result = await registry.place_workspace(
                        workspace.id, computer_id=computer_id, running_only=True
                    )
                    if all(
                        term.key in result["moved"]
                        and term.computer_id == computer_id
                        and term.pty_id
                        for term in terms
                    ):
                        moved.append(workspace.id)
                except Exception as exc:  # noqa: BLE001 - attempt independent workspaces too
                    logger.warning(
                        "Agentic IDE: moving {} before quit failed: {}", workspace.id, exc
                    )
    except TimeoutError:
        logger.warning("Agentic IDE: reached quit transfer deadline")
    finally:
        try:
            await asyncio.to_thread(
                _save,
                _path().with_name("last_offload.json"),
                {
                    "computer_id": computer_id,
                    "at": time.time(),
                    "moved": len(moved),
                    "unconfirmed": len(pending) - len(moved),
                },
            )
        except OSError as exc:
            logger.warning("Agentic IDE: cannot save quit transfer outcome: {}", exc)
    return moved
