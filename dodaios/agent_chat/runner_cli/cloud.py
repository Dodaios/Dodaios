"""Provider cloud execution contract for coding-agent runners.

Some subscription-backed coding CLIs offer a native headless cloud execution
mode included with the user's account:

* ``claude-cli``: ``claude --cloud "<prompt>"`` creates a cloud session on
  ``claude.ai/code`` (interactive startup prompts bridged from PTY) and
  ``claude -p --output-format json --cloud <session_id>`` sends follow-ups.
  Mid-session tool approvals, questions, dialogs, elicitations and permission
  mode updates flow over ``/v1/code/sessions/{cse_id}/events``.
* ``codex-cli``: confirms environment provisioning or disambiguation before
  starting, attempts OpenAI's experimental durable Cloud App-Server WebSocket
  (with live approvals, user-input prompts, elicitations and permission policy)
  and falls back automatically to WHAM when pre-admission is unavailable.
* ``devin-cli``: ``devin --cloud -p "<prompt>"`` starts a Devin Cloud session
  and ``devin --cloud -r <session_id> -p "<prompt>"`` sends follow-ups.
  Genuine CLI limit: print mode exposes no live approval stream or cloud
  permission-mode switch (``supports_approvals=False``,
  ``supports_permission_mode=False``).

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
from dataclasses import asdict, dataclass, replace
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
_CAAS_V2_ENVS_BASE: Final[str] = "https://codex-cloud-backend.chatgpt.com/v2/environment-configs"
_CAAS_ENVS_URL: Final[str] = (
    "https://chatgpt.com/api/codex-cloud/v1/environment-configs?scope=user&limit=100&omitDraft=true"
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
    #: One cloud session's web page is this prefix plus the vendor's session id
    #: (``cloud_session_url``); the thread list's cloud mark links there.
    session_url_prefix: str = ""
    supports_apply: bool = False
    supports_diff: bool = False
    supports_model: bool = True
    supports_effort: bool = True
    supports_live_reattach: bool = False
    supports_approvals: bool = False
    supports_permission_mode: bool = False
    #: A cloud session can come to this computer with its conversation: the
    #: CLI's teleport checks out the session's branch here and resumes it
    #: (``dodaios.agent_chat.thread_moves``).
    continues_locally: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class CodexEnvResolution:
    """Outcome of automatically matching a Codex Cloud environment to a repo."""

    env_id: str = ""
    label: str = ""
    environments: tuple[dict[str, str], ...] = ()
    caas_only: bool = False
    caas_environments: tuple[dict[str, str], ...] = ()


#: Shared capability table across every coding-agent runner. Runners absent
#: from this map have no working headless CLI cloud execution mode.
RUNNER_CLOUD: Final[dict[str, CloudCapability]] = {
    "claude-cli": CloudCapability(
        label="Claude Cloud",
        mode="session",
        requires_env=False,
        supports_env=False,
        portal_url="https://claude.ai/code",
        session_url_prefix="https://claude.ai/code/",
        supports_apply=True,
        supports_diff=False,
        supports_model=True,
        supports_effort=True,
        supports_live_reattach=True,
        supports_approvals=True,
        supports_permission_mode=True,
        continues_locally=True,
    ),
    # The App-Server WebSocket (``codex_cloud_ws``) takes the thread's model on
    # ``thread/start`` and ``turn/start`` and its reasoning effort on
    # ``turn/start``. The WHAM ``/backend-api/wham/tasks`` fallback and
    # ``codex cloud exec`` take neither; a turn that falls back says so in the
    # thread. ``cloud_capability`` withdraws both when the WebSocket is off.
    "codex-cli": CloudCapability(
        label="Codex Cloud",
        mode="task",
        requires_env=False,
        supports_env=False,
        portal_url="https://chatgpt.com/codex",
        session_url_prefix="https://chatgpt.com/codex/tasks/",
        supports_apply=True,
        supports_diff=True,
        supports_model=True,
        supports_effort=True,
        supports_live_reattach=True,
        supports_approvals=True,
        supports_permission_mode=True,
    ),
    # ``devin --cloud -p`` returns a session URL immediately and offers no
    # headless event-stream endpoint for live progress or post-restart reattach.
    "devin-cli": CloudCapability(
        label="Devin Cloud",
        mode="session",
        requires_env=False,
        supports_env=False,
        portal_url="https://app.devin.ai",
        session_url_prefix="https://app.devin.ai/sessions/",
        supports_apply=False,
        supports_diff=False,
        supports_model=True,
        supports_effort=False,
        supports_live_reattach=False,
        supports_approvals=False,
        supports_permission_mode=False,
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


def handover_placement(computer_id: str | None, source_runner: str, target_runner: str) -> str:
    """Where a thread runs once its context is handed from ``source_runner`` to ``target_runner``.

    A provider cloud belongs to one provider: a Claude cloud session cannot
    host a Codex turn. A cloud thread therefore moves to the target's own cloud
    when the target has one (the environment id named the old provider's
    environment and is dropped), and back to this computer when it has none.
    A handover within one runner, or a thread on a machine, stays where it is.
    """
    current = (computer_id or "").strip()
    if not is_cloud_target(current) or source_runner == target_runner:
        return current
    return CLOUD_TARGET if supports_cloud(target_runner) else ""


def cloud_capability(runner: str) -> CloudCapability | None:
    """Return the cloud capability of ``runner``, or ``None`` when unsupported.

    Codex Cloud honours a model and an effort only over its App-Server
    WebSocket; with that switched off (``DODAIOS_CODEX_CLOUD_WS=0``) every turn
    goes through WHAM, so the composer shows the cloud's own default instead.
    """
    cap = RUNNER_CLOUD.get(runner)
    if cap is not None and runner == "codex-cli":
        # Imported here: codex_cloud_ws pulls in the prompt bridge, which this
        # low-level module must not load at import time.
        from dodaios.agent_chat.runner_cli.codex_cloud_ws import codex_cloud_ws_enabled

        if not codex_cloud_ws_enabled():
            return replace(cap, supports_model=False, supports_effort=False)
    return cap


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
    cap = RUNNER_CLOUD.get(runner)
    return f"{cap.session_url_prefix}{sid}" if cap and cap.session_url_prefix else ""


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
            task.get("environment_id") or task.get("env_id") or task.get("env") or ""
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
    try:
        return _get_cloud_json(url, access_token, account_id)
    except urllib.error.HTTPError as exc:
        log.debug("codex cloud GET %s returned HTTP %s", url, exc.code)
        return None


def _get_cloud_json(url: str, access_token: str, account_id: str) -> Any | None:
    """Let task monitors distinguish permanent HTTP failures from an offline host."""
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/json",
        "User-Agent": "dodaios/codex-cloud",
    }
    if account_id:
        headers["ChatGPT-Account-Id"] = account_id
    if url.startswith("https://codex-cloud-backend.chatgpt.com/"):
        headers["x-openai-product-sku"] = "codex"
    req = urllib.request.Request(url, headers=headers, method="GET")  # noqa: S310 — hardcoded https://chatgpt.com URL
    try:
        with urllib.request.urlopen(req, timeout=_DISCOVERY_TIMEOUT_S) as resp:  # noqa: S310
            body = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError:
        raise
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        log.debug("codex cloud HTTP GET %s failed: %s", url, exc)
        return None
    try:
        return json.loads(body)
    except ValueError:
        log.debug("codex cloud HTTP GET %s returned non-JSON", url)
        return None


def _chatgpt_post_json(
    url: str, access_token: str, account_id: str, payload: dict[str, Any]
) -> Any | None:
    """Issue a JSON POST to ChatGPT Codex endpoints using Codex OAuth tokens."""
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": "dodaios/codex-cloud",
    }
    if account_id:
        headers["ChatGPT-Account-Id"] = account_id
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")  # noqa: S310 — hardcoded https://chatgpt.com URL
    try:
        with urllib.request.urlopen(req, timeout=_DISCOVERY_TIMEOUT_S) as resp:  # noqa: S310
            body = resp.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        log.debug("codex cloud HTTP POST %s failed: %s", url, exc)
        return None
    try:
        return json.loads(body)
    except ValueError:
        log.debug("codex cloud HTTP POST %s returned non-JSON", url)
        return None


def _github_numeric_repo_id(repo: str) -> int | None:
    """Resolve the numeric GitHub repository ID for ``owner/repo``."""
    clean = (repo or "").strip()
    if "/" not in clean or not _REPO_PATTERN.match(clean):
        return None
    owner, name = clean.split("/", 1)
    url = (
        f"https://api.github.com/repos/"
        f"{urllib.parse.quote(owner, safe='')}/{urllib.parse.quote(name, safe='')}"
    )
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "dodaios/codex-cloud",
    }
    try:
        from dodaios.agentic_ide import github_link

        cred = github_link.credential()
        if cred and cred.token:
            headers["Authorization"] = f"Bearer {cred.token}"
    except (ImportError, OSError) as exc:
        log.debug("github credential lookup skipped for %s: %s", clean, exc)
    req = urllib.request.Request(url, headers=headers, method="GET")  # noqa: S310 — hardcoded https://api.github.com URL
    try:
        with urllib.request.urlopen(req, timeout=_DISCOVERY_TIMEOUT_S) as resp:  # noqa: S310
            body = resp.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        log.debug("github repo id lookup failed for %s: %s", clean, exc)
        return None
    try:
        parsed = json.loads(body)
    except ValueError:
        log.debug("github repo id lookup returned non-JSON for %s", clean)
        return None
    repo_id = parsed.get("id") if isinstance(parsed, dict) else None
    return int(repo_id) if isinstance(repo_id, int) and repo_id > 0 else None


def provision_codex_wham_environment(
    repo: str, access_token: str, account_id: str
) -> dict[str, str] | None:
    """Create a CLI-compatible Codex Cloud WHAM environment for ``owner/repo``.

    Works around the upstream ``openai/codex#50182`` split where accounts with
    new Settings -> Codex Cloud (CaaS) environments have an empty legacy WHAM
    catalog that ``codex cloud exec`` requires.
    """
    if not access_token or not repo or "/" not in repo:
        return None
    repo_id = _github_numeric_repo_id(repo)
    if repo_id is None:
        return None
    created = _chatgpt_post_json(
        f"{_WHAM_BASE}/environments",
        access_token,
        account_id,
        {
            "machine_id": "wham-public/wham-universal",
            "label": repo,
            "repos": [f"github-{repo_id}"],
        },
    )
    if not isinstance(created, dict):
        return None
    env_id = str(created.get("id") or created.get("environment_id") or "").strip()
    if not env_id:
        return None
    label = str(created.get("label") or repo).strip()
    log.info("provisioned Codex Cloud WHAM environment %s for %s", env_id, repo)
    return {"id": env_id, "label": label, "detail": repo}


def _extract_repo_hints(row: dict[str, Any]) -> list[str]:
    """Extract repository slug hints from one WHAM environment object."""
    hints: list[str] = []
    for key in ("repo_hints", "repos", "repositories"):
        val = row.get(key)
        if not isinstance(val, list):
            continue
        for item in val:
            if isinstance(item, str) and item.strip():
                hints.append(item.strip())
            elif isinstance(item, dict):
                slug = str(
                    item.get("full_name") or item.get("name") or item.get("repo") or ""
                ).strip()
                if slug:
                    hints.append(slug)
    return hints


def _parse_wham_environments(payload: Any) -> list[dict[str, str]]:
    """Normalize WHAM ``/environments`` list or dict into ``{id, label, detail, pinned}``."""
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
        detail = ", ".join(_extract_repo_hints(row))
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


def _configuration_repo_ids(row: dict[str, Any]) -> str:
    repositories = row.get("repositories")
    if not isinstance(repositories, list):
        return ""
    return ",".join(
        str(r["repositoryId"])
        for r in repositories
        if isinstance(r, dict) and r.get("repositoryId")
    )


def _parse_caas_environments(payload: Any, *, scope: str = "") -> list[dict[str, str]]:
    """Normalize Codex Cloud CaaS ``/environment-configs`` responses."""
    rows: list[Any]
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        inner = payload.get("data") or payload.get("items") or payload.get("environments") or []
        rows = inner if isinstance(inner, list) else []
    else:
        return []
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        status = str(row.get("status") or "").strip().lower()
        if status in ("draft", "deleted", "failed", "archived"):
            continue
        env_id = str(row.get("id") or row.get("environment_id") or "").strip()
        if not env_id or env_id in seen:
            continue
        seen.add(env_id)
        label = str(row.get("name") or row.get("label") or env_id).strip()
        hints = _extract_repo_hints(row)
        detail = (
            ", ".join(hints) if hints else ("workspace" if scope == "workspace" else "Codex Cloud")
        )
        entry = {"id": env_id, "label": label, "detail": detail, "provider": "caas"}
        ids = _configuration_repo_ids(row)
        if ids:
            entry["repository_ids"] = ids
        out.append(entry)
    return out


def _fetch_caas_environments(access: str, account_id: str) -> list[dict[str, str]]:
    """Fetch saved Codex Cloud CaaS environments (v2 user+workspace, v1 fallback)."""
    if not access:
        return []
    seen: set[str] = set()
    out: list[dict[str, str]] = []

    def _extend(entries: list[dict[str, str]]) -> None:
        for entry in entries:
            eid = entry["id"]
            if eid not in seen:
                seen.add(eid)
                out.append(entry)

    user_v2 = _chatgpt_get_json(
        f"{_CAAS_V2_ENVS_BASE}?scope=user&limit=100&omitDraft=true", access, account_id
    )
    if user_v2 is not None:
        _extend(_parse_caas_environments(user_v2, scope="user"))
        ws_v2 = _chatgpt_get_json(
            f"{_CAAS_V2_ENVS_BASE}?scope=workspace&limit=100&omitDraft=true",
            access,
            account_id,
        )
        if ws_v2 is not None:
            _extend(_parse_caas_environments(ws_v2, scope="workspace"))
    if not out:
        _extend(_parse_caas_environments(_chatgpt_get_json(_CAAS_ENVS_URL, access, account_id)))
    return out


def _has_caas_environments(access: str, account_id: str) -> bool:
    """Return True when the newer Codex Cloud CaaS endpoint reports environments."""
    return bool(_fetch_caas_environments(access, account_id))


def _pick_pinned_first(envs: list[dict[str, str]]) -> dict[str, str]:
    ordered = sorted(envs, key=lambda e: 0 if e.get("pinned") else 1)
    return ordered[0]


def resolve_codex_environment(
    repo: str = "",
    cwd: Path | None = None,
    *,
    auto_provision: bool = False,
) -> CodexEnvResolution:
    """Auto-discover Codex Cloud environments and match one to ``repo`` (``owner/repo``)."""
    from dodaios.agent_chat import runner_cli as _rc

    clean_repo = (repo or "").strip()
    env = _rc._account_env("codex")
    access, account_id = _codex_auth_tokens(env)

    by_repo_envs, all_envs = _fetch_wham_catalogs(clean_repo, access, account_id)
    caas_envs = tuple(_fetch_caas_environments(access, account_id))
    if by_repo_envs:
        picked = _pick_pinned_first(by_repo_envs)
        return CodexEnvResolution(
            env_id=picked["id"],
            label=picked["label"],
            environments=tuple(by_repo_envs),
            caas_environments=caas_envs,
        )

    if not all_envs:
        all_envs = _codex_cloud_environments(cwd)

    matched_res = _match_existing_wham(all_envs, clean_repo)
    if matched_res is not None:
        return CodexEnvResolution(
            env_id=matched_res.env_id,
            label=matched_res.label,
            environments=matched_res.environments,
            caas_environments=caas_envs,
        )

    if auto_provision and clean_repo and access:
        created = provision_codex_wham_environment(clean_repo, access, account_id)
        if created is not None:
            return CodexEnvResolution(
                env_id=created["id"],
                label=created["label"],
                environments=(created, *all_envs),
                caas_environments=caas_envs,
            )

    if all_envs:
        return CodexEnvResolution(environments=tuple(all_envs), caas_environments=caas_envs)
    return CodexEnvResolution(caas_only=bool(caas_envs), caas_environments=caas_envs)


def _fetch_wham_catalogs(
    clean_repo: str, access: str, account_id: str
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    if not access:
        return [], []
    by_repo_envs: list[dict[str, str]] = []
    if clean_repo and "/" in clean_repo:
        owner, name = clean_repo.split("/", 1)
        url = (
            f"{_WHAM_BASE}/environments/by-repo/github/"
            f"{urllib.parse.quote(owner, safe='')}/{urllib.parse.quote(name, safe='')}"
        )
        by_repo_envs = _parse_wham_environments(_chatgpt_get_json(url, access, account_id))
    if by_repo_envs:
        return by_repo_envs, []
    all_envs = _parse_wham_environments(
        _chatgpt_get_json(f"{_WHAM_BASE}/environments", access, account_id)
    )
    return [], all_envs


def _match_existing_wham(
    all_envs: list[dict[str, str]], clean_repo: str
) -> CodexEnvResolution | None:
    if not all_envs:
        return None
    if clean_repo:
        matched = [e for e in all_envs if _env_matches_repo(e, clean_repo)]
        if matched:
            picked = _pick_pinned_first(matched)
            return CodexEnvResolution(
                env_id=picked["id"], label=picked["label"], environments=tuple(all_envs)
            )
        return None
    if len(all_envs) == 1:
        return CodexEnvResolution(
            env_id=all_envs[0]["id"], label=all_envs[0]["label"], environments=tuple(all_envs)
        )
    return None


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
        seen_ids = {e["id"] for e in res.environments}
        envs = list(res.environments) + [
            e for e in res.caas_environments if e["id"] not in seen_ids
        ]
    return {
        "capability": cap.to_dict(),
        "environments": envs,
        "portal_url": cap.portal_url,
    }
