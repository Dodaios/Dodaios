"""Provider cloud execution contract for coding-agent runners.

Some subscription-backed coding CLIs offer a native headless cloud execution
mode included with the user's account:

* ``claude-cli``: ``claude --cloud "<prompt>"`` creates a cloud session on
  ``claude.ai/code`` and ``claude -p --output-format json --cloud <session_id>``
  sends follow-up messages into the same cloud session.
* ``codex-cli``: ``codex cloud exec --env <env_id>`` submits an async cloud
  task against a connected GitHub repository; Dodaios resolves the matching
  environment automatically from the repository (via the Codex Cloud WHAM
  environments API or recent tasks). Progress, unified diff and local apply
  run via ``codex cloud status|diff|apply``.
* ``devin-cli``: ``devin --cloud -p "<prompt>"`` starts a Devin Cloud session
  and ``devin --cloud -r <session_id> -p "<prompt>"`` sends follow-ups.

Genuine CLI limits documented here (these runners report ``None``):

* ``agy-cli``: ``agy --remote-agent`` does not support headless print /
  ``stream-json`` mode yet (as of v1.5.22).
* ``opencode-cli``, ``kimi-cli``, ``grok-cli``, ``glm-cli``, ``cursor-cli``,
  ``dsh-cli``, ``custom-cli`` and ACP runtimes (``hermes-cli``,
  ``openclaw-cli``) have no headless subscription cloud execution flag.

Routes and UI views gate exclusively on :func:`cloud_capability` instead of
hardcoding runner names.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Final, Literal

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

log = logging.getLogger("dodaios.agent_chat.runner_cli.cloud")

#: Stored in ``Session.computer_id`` when a coding thread runs in its
#: provider's subscription cloud instead of this computer or an SSH computer.
CLOUD_TARGET: Final[str] = "cloud"

#: Prefix for a cloud target carrying an explicit environment or project id
#: (kept for backward compatibility with older stored sessions).
CLOUD_PREFIX: Final[str] = "cloud:"

#: Maximum length of a cloud environment or project identifier.
_MAX_ENV_LEN: Final[int] = 160

#: Allowed characters in a cloud environment or project identifier.
_ENV_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9._:/@-]{1,160}$")

#: Allowed ``owner/repo`` pattern for GitHub repositories in cloud mode.
_REPO_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$"
)

#: Subprocess and HTTP timeout for read-only cloud metadata queries.
_DISCOVERY_TIMEOUT_S: Final[float] = 12.0

_WHAM_BASE: Final[str] = "https://chatgpt.com/backend-api/wham"
_CAAS_ENVS_URL: Final[str] = (
    "https://chatgpt.com/api/codex-cloud/v1/environment-configs"
    "?scope=user&limit=100&omitDraft=true"
)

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


@dataclass(frozen=True)
class CodexEnvResolution:
    """Outcome of automatically matching a Codex Cloud environment to a repo."""

    env_id: str = ""
    label: str = ""
    environments: tuple[dict[str, str], ...] = ()
    caas_only: bool = False


#: Shared capability table across every coding-agent runner. Runners absent
#: from this map have no working headless CLI cloud execution mode.
RUNNER_CLOUD: Final[dict[str, CloudCapability]] = {
    "claude-cli": CloudCapability(
        label="Claude Cloud",
        mode="session",
        requires_env=False,
        supports_env=False,
        portal_url="https://claude.ai/code",
        supports_apply=True,
        supports_diff=False,
    ),
    "codex-cli": CloudCapability(
        label="Codex Cloud",
        mode="task",
        requires_env=False,
        supports_env=False,
        portal_url="https://chatgpt.com/codex",
        supports_apply=True,
        supports_diff=True,
    ),
    "devin-cli": CloudCapability(
        label="Devin Cloud",
        mode="session",
        requires_env=False,
        supports_env=False,
        portal_url="https://app.devin.ai",
        supports_apply=False,
        supports_diff=False,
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


def validate_cloud_repo(value: str | None) -> str:
    """Validate an optional ``owner/repo`` GitHub slug for cloud execution."""
    cleaned = (value or "").strip()
    if not cleaned:
        return ""
    if not _REPO_PATTERN.match(cleaned):
        raise ValueError(f"Invalid GitHub repository: {cleaned!r}")
    return cleaned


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
    if runner == "devin-cli":
        return f"https://app.devin.ai/sessions/{sid}"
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


def _codex_auth_tokens(env: dict[str, str]) -> tuple[str, str]:
    """Read ``(access_token, account_id)`` from ``$CODEX_HOME/auth.json``."""
    codex_home = env.get("CODEX_HOME") or os.environ.get("CODEX_HOME") or ""
    auth_path = (
        Path(codex_home) / "auth.json" if codex_home else Path.home() / ".codex" / "auth.json"
    )
    try:
        raw = auth_path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, ValueError) as exc:
        log.debug("codex auth.json not readable at %s: %s", auth_path, exc)
        return "", ""
    if not isinstance(data, dict):
        return "", ""
    tokens = data.get("tokens")
    if isinstance(tokens, dict):
        access = str(tokens.get("access_token") or "").strip()
        account_id = str(tokens.get("account_id") or "").strip()
        if access:
            return access, account_id
    access = str(data.get("access_token") or "").strip()
    account_id = str(data.get("account_id") or "").strip()
    return access, account_id


def _chatgpt_get_json(url: str, access_token: str, account_id: str) -> Any | None:
    """Issue a read-only GET to ChatGPT Codex endpoints using Codex OAuth tokens."""
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/json",
        "User-Agent": "dodaios/codex-cloud",
    }
    if account_id:
        headers["ChatGPT-Account-Id"] = account_id
    req = urllib.request.Request(url, headers=headers, method="GET")  # noqa: S310 — hardcoded https://chatgpt.com URL
    try:
        with urllib.request.urlopen(req, timeout=_DISCOVERY_TIMEOUT_S) as resp:  # noqa: S310
            body = resp.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        log.debug("codex cloud HTTP GET %s failed: %s", url, exc)
        return None
    try:
        return json.loads(body)
    except ValueError:
        log.debug("codex cloud HTTP GET %s returned non-JSON", url)
        return None


def _parse_wham_environments(payload: Any) -> list[dict[str, str]]:
    """Normalize WHAM ``/environments`` list or dict into ``{id, label, detail, pinned, repos}``."""
    rows: list[Any]
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        inner = payload.get("environments") or payload.get("items") or payload.get("data") or []
        rows = inner if isinstance(inner, list) else []
    else:
        return []
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        env_id = str(row.get("id") or row.get("environment_id") or "").strip()
        if not env_id or env_id in seen:
            continue
        seen.add(env_id)
        label = str(row.get("label") or row.get("name") or env_id).strip()
        repo_hints: list[str] = []
        for key in ("repo_hints", "repos", "repositories"):
            val = row.get(key)
            if isinstance(val, list):
                for item in val:
                    if isinstance(item, str) and item.strip():
                        repo_hints.append(item.strip())
                    elif isinstance(item, dict):
                        slug = str(
                            item.get("full_name") or item.get("name") or item.get("repo") or ""
                        ).strip()
                        if slug:
                            repo_hints.append(slug)
        detail = ", ".join(repo_hints) if repo_hints else ""
        entry: dict[str, str] = {"id": env_id, "label": label, "detail": detail}
        if row.get("is_pinned"):
            entry["pinned"] = "1"
        out.append(entry)
    return out


def _env_matches_repo(entry: dict[str, str], repo: str) -> bool:
    """Whether a discovered environment entry refers to ``owner/repo``."""
    target = repo.strip().lower()
    if not target:
        return False
    short = target.split("/")[-1]
    label = (entry.get("label") or "").strip().lower()
    detail = (entry.get("detail") or "").strip().lower()
    if target in label or target in detail:
        return True
    return label == short


def _codex_cloud_environments(cwd: Path | None) -> list[dict[str, str]]:
    """Ask ``codex cloud list --json`` for known environment ids (best-effort fallback)."""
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


def resolve_codex_environment(repo: str = "", cwd: Path | None = None) -> CodexEnvResolution:
    """Auto-discover Codex Cloud environments and match one to ``repo`` (``owner/repo``).

    Queries the same WHAM endpoints ``codex cloud`` CLI uses (authenticated via
    ``$CODEX_HOME/auth.json``), falling back to ``codex cloud list --json`` if
    direct HTTP is unavailable. When WHAM returns nothing, checks the newer
    CaaS environment-configs endpoint so callers can surface an honest message
    about the upstream CLI split instead of a dead-end error.
    """
    from dodaios.agent_chat import runner_cli as _rc

    clean_repo = (repo or "").strip()
    env = _rc._account_env("codex")
    access, account_id = _codex_auth_tokens(env)

    by_repo_envs: list[dict[str, str]] = []
    all_envs: list[dict[str, str]] = []

    if access:
        if clean_repo and "/" in clean_repo:
            owner, name = clean_repo.split("/", 1)
            url = (
                f"{_WHAM_BASE}/environments/by-repo/github/"
                f"{urllib.parse.quote(owner, safe='')}/{urllib.parse.quote(name, safe='')}"
            )
            payload = _chatgpt_get_json(url, access, account_id)
            by_repo_envs = _parse_wham_environments(payload)
        if not by_repo_envs:
            payload = _chatgpt_get_json(f"{_WHAM_BASE}/environments", access, account_id)
            all_envs = _parse_wham_environments(payload)

    if by_repo_envs:
        ordered = sorted(by_repo_envs, key=lambda e: 0 if e.get("pinned") else 1)
        picked = ordered[0]
        return CodexEnvResolution(
            env_id=picked["id"],
            label=picked["label"],
            environments=tuple(ordered),
        )

    if not all_envs:
        all_envs = _codex_cloud_environments(cwd)

    if all_envs:
        if clean_repo:
            matched = [e for e in all_envs if _env_matches_repo(e, clean_repo)]
            if matched:
                ordered = sorted(matched, key=lambda e: 0 if e.get("pinned") else 1)
                return CodexEnvResolution(
                    env_id=ordered[0]["id"],
                    label=ordered[0]["label"],
                    environments=tuple(all_envs),
                )
        if len(all_envs) == 1 and not clean_repo:
            return CodexEnvResolution(
                env_id=all_envs[0]["id"],
                label=all_envs[0]["label"],
                environments=tuple(all_envs),
            )
        return CodexEnvResolution(environments=tuple(all_envs))

    caas_only = False
    if access:
        caas_payload = _chatgpt_get_json(_CAAS_ENVS_URL, access, account_id)
        if isinstance(caas_payload, dict):
            items = caas_payload.get("items") or caas_payload.get("data") or []
            if isinstance(items, list) and len(items) > 0:
                caas_only = True
        elif isinstance(caas_payload, list) and len(caas_payload) > 0:
            caas_only = True

    return CodexEnvResolution(caas_only=caas_only)


def list_cloud_environments(
    runner: str,
    cwd: Path | None = None,
    *,
    repo: str = "",
) -> dict[str, Any]:
    """Return cloud capability + discovered environment metadata for ``runner``."""
    cap = cloud_capability(runner)
    if cap is None:
        return {"capability": None, "environments": [], "portal_url": ""}
    envs: list[dict[str, str]] = []
    if runner == "codex-cli":
        res = resolve_codex_environment(repo=repo, cwd=cwd)
        envs = list(res.environments)
    return {
        "capability": cap.to_dict(),
        "environments": envs,
        "portal_url": cap.portal_url,
    }
