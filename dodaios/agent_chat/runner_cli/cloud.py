"""Provider cloud execution contract for coding-agent runners.

Some subscription-backed coding CLIs offer a native cloud or remote execution
mode included with the user's account:

* ``agy-cli``: ``agy --remote-agent --output-format stream-json`` streams turns
  live from the user's default remote project (or ``--project <id>``) and
  resumes conversations natively via ``--conversation``.
* ``claude-cli``: ``claude -p --output-format json --cloud [session_id]``
  creates or sends follow-up messages to an async cloud session and returns
  ``{ok, session_id, url}`` (``--output-format stream-json`` is not supported
  with ``--cloud``).
* ``codex-cli``: ``codex cloud exec --env <env_id>`` submits an async cloud
  task; progress, unified diff and local apply run via ``codex cloud
  status|diff|apply``.

All other CLI runners (``opencode-cli``, ``kimi-cli``, ``grok-cli``,
``glm-cli``, ``devin-cli``, ``cursor-cli``, ``dsh-cli``, ``custom-cli``) and
ACP runtimes currently have no subscription cloud chat mode in their CLI and
report ``None`` here. Routes and UI views gate exclusively on
:func:`cloud_capability` instead of hardcoding runner names.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Final, Literal

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

log = logging.getLogger("dodaios.agent_chat.runner_cli.cloud")

#: Stored in ``Session.computer_id`` when a coding thread runs in its
#: provider's subscription cloud instead of this computer or an SSH computer.
CLOUD_TARGET: Final[str] = "cloud"

#: Prefix for a cloud target carrying an explicit environment or project id
#: (for example ``cloud:env_abc123`` for Codex Cloud).
CLOUD_PREFIX: Final[str] = "cloud:"

#: Maximum length of a cloud environment or project identifier.
_MAX_ENV_LEN: Final[int] = 160

#: Allowed characters in a cloud environment or project identifier.
_ENV_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9._:/@-]{1,160}$")

#: Subprocess timeout for read-only cloud metadata queries (``list``).
_DISCOVERY_TIMEOUT_S: Final[float] = 15.0

CloudMode = Literal["stream", "session", "task"]


@dataclass(frozen=True)
class CloudCapability:
    """What a runner's subscription cloud mode offers to the UI and dispatcher."""

    label: str
    mode: CloudMode
    requires_env: bool = False
    supports_env: bool = False
    portal_url: str = ""
    supports_apply: bool = False
    supports_diff: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


#: Shared capability table across every coding-agent runner. Runners absent
#: from this map have no CLI cloud chat execution mode.
RUNNER_CLOUD: Final[dict[str, CloudCapability]] = {
    "agy-cli": CloudCapability(
        label="Antigravity Cloud",
        mode="stream",
        requires_env=False,
        supports_env=True,
        portal_url="",
        supports_apply=False,
        supports_diff=False,
    ),
    "claude-cli": CloudCapability(
        label="Claude Cloud",
        mode="session",
        requires_env=False,
        supports_env=True,
        portal_url="https://claude.ai/code",
        supports_apply=True,
        supports_diff=False,
    ),
    "codex-cli": CloudCapability(
        label="Codex Cloud",
        mode="task",
        requires_env=True,
        supports_env=True,
        portal_url="https://chatgpt.com/codex",
        supports_apply=True,
        supports_diff=True,
    ),
}


def is_cloud_target(value: str | None) -> bool:
    """Whether ``value`` selects a provider cloud target rather than a machine."""
    raw = (value or "").strip()
    return raw == CLOUD_TARGET or raw.startswith(CLOUD_PREFIX)


def cloud_env_from_target(value: str | None) -> str:
    """Extract the optional environment/project id from ``cloud:<env>``."""
    raw = (value or "").strip()
    if not raw.startswith(CLOUD_PREFIX):
        return ""
    return raw[len(CLOUD_PREFIX) :].strip()


def make_cloud_target(env: str = "") -> str:
    """Normalize a cloud target string from an optional environment id."""
    cleaned = (env or "").strip()
    if not cleaned:
        return CLOUD_TARGET
    if len(cleaned) > _MAX_ENV_LEN or not _ENV_PATTERN.match(cleaned):
        raise ValueError("Invalid cloud environment identifier")
    return f"{CLOUD_PREFIX}{cleaned}"


def validate_cloud_target(value: str, surface: str, runner: str = "") -> str:
    """Validate a ``cloud[:env]`` target for ``surface`` and ``runner``."""
    if surface != "agent":
        raise ValueError("Only coding threads can run in provider cloud")
    if runner and not supports_cloud(runner):
        raise ValueError("This coding agent does not support provider cloud")
    return make_cloud_target(cloud_env_from_target(value))


def cloud_capability(runner: str) -> CloudCapability | None:
    """Return the cloud capability of ``runner``, or ``None`` when unsupported."""
    return RUNNER_CLOUD.get(runner)


def cloud_capability_dict(runner: str) -> dict[str, Any] | None:
    """Wire-format dict for ``GET /api/agent-chat/catalog``."""
    cap = cloud_capability(runner)
    return cap.to_dict() if cap is not None else None


def supports_cloud(runner: str) -> bool:
    """Whether ``runner`` supports executing turns in its provider cloud."""
    return runner in RUNNER_CLOUD


def cloud_session_url(runner: str, vendor_session: str | None) -> str:
    """Web URL for an async cloud session/task when the runner has one."""
    sid = (vendor_session or "").strip()
    if not sid:
        return ""
    if sid.startswith(("https://", "http://")):
        return sid
    if runner == "claude-cli":
        return f"https://claude.ai/code/{sid}"
    if runner == "codex-cli":
        return f"https://chatgpt.com/codex/tasks/{sid}"
    return ""


def _parse_codex_environments(payload: Any) -> list[dict[str, str]]:
    """Extract unique ``{id, label, detail}`` environment entries from task JSON."""
    if not isinstance(payload, dict):
        return []
    tasks = payload.get("tasks")
    if not isinstance(tasks, list):
        return []
    seen: dict[str, dict[str, str]] = {}
    for task in tasks:
        if not isinstance(task, dict):
            continue
        env_id = str(
            task.get("environment_id")
            or task.get("env_id")
            or task.get("env")
            or ""
        ).strip()
        if not env_id or env_id in seen:
            continue
        label = str(
            task.get("environment_label")
            or task.get("environment_name")
            or task.get("repo")
            or env_id
        ).strip()
        detail = str(task.get("branch") or task.get("title") or "").strip()
        seen[env_id] = {"id": env_id, "label": label, "detail": detail}
    return list(seen.values())


def _codex_cloud_environments(cwd: Path | None) -> list[dict[str, str]]:
    """Ask ``codex cloud list --json`` for known environment ids (best-effort)."""
    from dodaios.agent_chat import runner_cli as _rc

    try:
        argv = [*_rc.codex_argv_prefix(), "cloud", "list", "--json", "--limit", "20"]
        env = _rc._account_env("codex")
        proc = subprocess.run(  # noqa: S603 — fixed argv, no shell
            argv,
            cwd=str(cwd) if cwd and cwd.is_dir() else None,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_DISCOVERY_TIMEOUT_S,
            creationflags=NO_WINDOW_CREATIONFLAGS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError, _rc.CliUnavailable) as exc:
        log.debug("codex cloud environment discovery unavailable: %s", exc)
        return []
    if proc.returncode != 0 or not proc.stdout.strip():
        return []
    try:
        payload = json.loads(proc.stdout)
    except ValueError:
        log.debug("codex cloud list returned non-JSON output")
        return []
    return _parse_codex_environments(payload)


def list_cloud_environments(runner: str, cwd: Path | None = None) -> dict[str, Any]:
    """Return cloud capability + discovered environment suggestions for ``runner``."""
    cap = cloud_capability(runner)
    if cap is None:
        return {"capability": None, "environments": [], "portal_url": ""}
    envs: list[dict[str, str]] = []
    if runner == "codex-cli":
        envs = _codex_cloud_environments(cwd)
    return {
        "capability": cap.to_dict(),
        "environments": envs,
        "portal_url": cap.portal_url,
    }
