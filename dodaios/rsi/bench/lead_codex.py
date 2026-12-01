"""Replay one lead turn on Codex and stop it at the first move.

The CLI gets what the lead's own turn gives it (``runner_cli.plan_codex``): the
message on stdin with the lead's instructions in front of it, the lead's model
and effort, and the same isolation from the person's own CLI setup
(``runner_cli.codex_identity_args``). What a replay changes:

* the app's tool server is replaced by :mod:`replay_tools`, which lists the same
  tools and runs none of them;
* **nothing can be run or changed.** The features in :data:`REPLAY_OFF` are off,
  above all ``shell_tool``: without it the model has no tool that runs a command.
  Codex's own ``apply_patch`` stays in its tool list; the read-only sandbox and
  the approval policy ``never`` refuse every patch;
* **no sub-agent starts**, which would make model calls of its own. Switching
  ``multi_agent`` off is not enough: on ``gpt-5.6-luna`` one still started.
  ``agents.max_depth=0`` takes that tool away there. On the other nine models
  measured the tool stays and a start fails, because ``--ephemeral`` keeps no
  session;
* **a switch that is gone stops the replay.** Codex ends before its first model
  request on a feature it does not know, and with ``--strict-config`` on a
  setting it does not know. It can also accept a switch and leave the feature on
  (``unified_exec`` in 0.172), so a round asks first what is really off
  (:func:`still_on`);
* ``project_root_markers=[]``: no rules of a folder above the working folder.

These were measured with codex-cli 0.172.0 against a stand-in for the model API
on 127.0.0.1, with an empty ``CODEX_HOME`` and no account, on the ten models the
maintainer's account offers and one Codex does not know. Planted shell commands
(four ways), patches (two ways) and sub-agent starts (two ways) all failed on
every one, and no start made a model request of its own.

**The first move.** On those ten models every tool is called from a script
(Codex's code mode), and the stream shows the calls, not the script. A call
shows as ``item.started`` before its answer. With ``never``, Codex itself refuses
a call of the replay's server unless the server's calls are approved up front,
and then asks the model again at once, before the replay can stop it. So they
are approved, because that server runs nothing: it waits for the answer the
driver writes (a replay with ``serve``), and it holds every other call until the
CLI is stopped (``replay_tools.HOLD``). Against the stand-in, a first move took
one model request that way and two without the hold (``gpt-6-luna`` and
``gpt-6.2-astra``). A model that looks through its tools in a script first, or
tries a patch, still makes more than one request in a replay, and the round's
budget counts the replay as one call. While the plan's windows can be read, the
share of them a round may use stops it before the next replay. While they
cannot, only the fixed number of replays and the time limit of each one do.

**What differs from the lead's own turn.** The lead may have a shell, depending
on the chat's permission mode, and the model is told about the read-only
sandbox. Both arms of a comparison run under the same limits, and a task whose
right first move is one of Codex's own tools cannot score. The stream names no
model, so a replay cannot see when another model answered.
"""

from __future__ import annotations

import json
import logging
import subprocess
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Final

from dodaios.codex_auth import OPENAI_BILLING_ENV_NAMES
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

from . import replay_tools
from .first_move import Move
from .lead_cli import Replay, _FirstMove, _Served
from .lead_replay import LeadInput, Platform

__all__ = ["REPLAY_OFF", "CodexReplay", "still_on"]

#: Codex's own features a replay goes without: what runs a command (a shell, the
#: person's hooks), starts more model calls (sub-agents, memories, goals, pictures)
#: or reads a file of the machine as it is today (``view_image``).
REPLAY_OFF: Final[tuple[str, ...]] = (
    "shell_tool",
    "hooks",
    "multi_agent",
    "image_generation",
    "view_image",
    "memories",
    "goals",
    "shell_snapshot",
)
_TEXT_KEEP: Final = 400

log = logging.getLogger(__name__)


def _off() -> list[str]:
    return [part for name in REPLAY_OFF for part in ("--disable", name)]


def still_on(prefix: Sequence[str], env: dict[str, str]) -> str:
    """Why this Codex cannot be trusted with a replay; ``""`` when every switch works.

    ``codex features list`` with the replay's own switches: it starts no turn.
    A feature that is missing, still on, or only kept as a name ("removed")
    means the switch does not do what a replay needs.
    """
    try:
        done = subprocess.run(  # noqa: S603 - the CLI's own argv
            [*prefix, *_off(), "features", "list"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            env=env,
            check=False,
            # Normal priority: below it, a busy machine does not answer in time.
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.info("replay: codex features list could not run", exc_info=True)
        return f"its features could not be read ({type(exc).__name__})"
    if done.returncode != 0:
        return "it does not know one of the switches a replay needs"
    rows = {line.split()[0]: line.split()[1:] for line in done.stdout.splitlines() if line.strip()}
    for name in REPLAY_OFF:
        row = rows.get(name)
        if not row or row[-1] != "false" or "removed" in row:
            return f"its switch for {name} does not work"
    return ""


class CodexReplay(Replay):
    """A :data:`~dodaios.rsi.bench.lead_replay.Driver` for Codex."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        # No key that could be billed per token reaches the CLI.
        keys = OPENAI_BILLING_ENV_NAMES
        self.env = {k: v for k, v in self.env.items() if k.upper() not in keys}

    def _argv(self, platform: Platform, answers: Path | None = None) -> list[str]:
        from dodaios.agent_chat.runner_cli import (
            codex_argv_prefix,
            codex_effort,
            codex_identity_args,
        )
        from dodaios.core.branding import MCP_TOOLS_SERVER_NAME

        prefix = self._prefix if self._prefix is not None else codex_argv_prefix()
        server = f"mcp_servers.{MCP_TOOLS_SERVER_NAME}"
        # A JSON string or list of strings is the same in TOML.
        settings = [
            'sandbox_mode="read-only"',
            'approval_policy="never"',
            "agents.max_depth=0",
            "project_root_markers=[]",
            "model_reasoning_summary=auto",
            f"{server}.command={json.dumps(self.server[0])}",
            f"{server}.args={json.dumps([*self._server_args(answers), replay_tools.HOLD])}",
            f"{server}.env={{PYTHONPATH={json.dumps(self._server_path())}}}",
            f"{server}.required=true",
            f"{server}.tool_timeout_sec=600",
            # Codex asks nobody here. This server runs nothing, so its calls may reach it.
            f'{server}.default_tools_approval_mode="approve"',
        ]
        effort = codex_effort(platform.model, platform.effort) if platform.model else ""
        if effort:
            settings.append(f"model_reasoning_effort={effort}")
        argv = [
            *prefix,
            "exec",
            "--json",
            "--ephemeral",
            "--strict-config",
            "--skip-git-repo-check",
            "--cd",
            str(self.cwd),
            *codex_identity_args(),
            *_off(),
            *(part for setting in settings for part in ("-c", setting)),
        ]
        if platform.model:
            argv += ["--model", platform.model]
        return [*argv, "-"]

    def _replay(
        self, lead: LeadInput, platform: Platform, work: Path, served: _Served
    ) -> Move:
        from dodaios.agent_chat.runner_cli import (
            _CodexState,  # noqa: PLC2701 - the live chat's own stream state
            identity_block,
            translate_codex_line,
        )

        head = identity_block(lead.system) if lead.system else ""
        text = (head + lead.message).encode("utf-8")
        proc = self._popen(self._argv(platform, served.answers), subprocess.PIPE)
        state = _CodexState(turn_id="replay")
        found = _FirstMove(served)

        def begin() -> None:
            # Through a pipe: the person's words are never in a file that a CLI
            # being stopped could still hold open. From a thread: a CLI that is
            # slow to read cannot hold up the halt.
            threading.Thread(target=_hand_over, args=(proc, text), daemon=True).start()

        def read(obj: dict[str, Any]) -> None:
            for event in translate_codex_line(obj, state):
                found.event(_named(event, obj))
            if found.move is not None:
                return
            if obj.get("type") == "turn.completed":
                found.move = Move(text=found.opening[:_TEXT_KEEP])
            elif obj.get("type") == "turn.failed":
                found.move = Move(error=(state.error or "the turn failed")[:300])
            elif obj.get("type") == "error":
                found.note_error(str(obj.get("message") or ""))  # the CLI may still retry

        return self._follow(proc, found, read, begin)


def _hand_over(proc: subprocess.Popen[bytes], text: bytes) -> None:
    """Write the whole message and close the pipe, which tells Codex it is complete."""
    try:
        assert proc.stdin is not None  # noqa: S101 - opened with PIPE
        proc.stdin.write(text)
        proc.stdin.close()
    except (OSError, ValueError):  # the CLI ended or was stopped before it read everything
        log.debug("replay: the CLI did not take the whole message", exc_info=True)


def _named(event: dict[str, Any], obj: dict[str, Any]) -> dict[str, Any]:
    """``event`` with a server's tool named as the other CLIs name it (``mcp__<server>__<tool>``).

    Codex gives the bare name, the same for one of its own tools and a server's.
    Only a call of the app's server may be answered (:class:`_Served`).
    """
    item = obj.get("item")
    if event.get("kind") != "tool_call" or not isinstance(item, dict):
        return event
    if item.get("type") != "mcp_tool_call" or not item.get("server"):
        return event
    payload = dict(event.get("payload") or {})
    payload["name"] = f"mcp__{item['server']}__{payload.get('name')}"
    return {**event, "payload": payload}
