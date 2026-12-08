"""Resolve the model named in a coding-agent launch against the CLI catalogs."""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from dodaios.agent_chat.catalog import ProviderRow, rows_for
from dodaios.agent_chat.speed import normalize_speed, speed_args

log = logging.getLogger(__name__)

ModelCatalogs = dict[str, list[dict[str, Any]]]


async def live_catalog(
    cwd: str,
    installed: Mapping[str, bool] | None = None,
    *,
    account_id: str = "",
) -> ModelCatalogs:
    """The same bounded, account- and folder-scoped discovery the picker uses."""
    from dodaios.agent_chat.runner_cli import cli_catalog_scope
    from dodaios.workspace.launch_picks import live_models

    runners: set[str] = {
        r.runner
        for r in rows_for("agent")
        if r.agent and (installed is None or installed.get(r.agent, False))
    }
    with cli_catalog_scope(cwd=Path(cwd) if cwd else None, account_id=account_id):
        return await live_models(runners=runners, prefer_cached=True)


class LaunchModelError(ValueError):
    kind = "model"

    def __init__(self, message: str, *, choices: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.choices = choices

    def receipt(self) -> dict[str, Any]:
        return {
            "status": "needs_clarification" if self.choices else "not_accepted",
            "success": False,
            "kind": self.kind,
            "reason": str(self),
            "candidates": list(self.choices),
        }


def coding_runner(row: ProviderRow) -> str:
    """A coding-agent launch needs the selected CLI, including on dual API/CLI rows."""
    from dodaios.agent_chat.service import resolve_runner

    runner = resolve_runner(row.id, surface="agent")
    if runner != row.runner:
        raise ValueError(f"{row.label}'s coding runner is unavailable. Select an installed CLI.")
    return runner


def check_launch_login(row: ProviderRow, *, account_id: str = "") -> None:
    """Reject a signed-out managed login where the CLI has a verified local reader."""
    from dodaios import agent_accounts

    if row.runner == "devin-cli":
        from dodaios.devin_auth import login_present

        connected = login_present()
    elif row.runner in {"claude-cli", "codex-cli", "grok-cli"}:
        account = (
            agent_accounts.resolve(account_id)
            if account_id
            else agent_accounts.active_account(row.agent)
        )
        if account is None:
            raise ValueError(f"{row.label}'s selected account could not be found.")
        if account.builtin:
            # A native login can be kept outside the app-managed directory,
            # including in the OS credential store.
            return
        connected = agent_accounts.describe(account).connected
    else:
        # A self-managed runner can use its own login, environment or keyring.
        return
    if not connected:
        raise ValueError(f"{row.label}'s selected account is signed out. Sign in before launching.")


def _tokens(text: str) -> tuple[str, ...]:
    return tuple(re.findall(r"[^\W_]+", text.casefold()))


def _score(words: str, model: dict[str, Any]) -> int:
    """Prefer the exact id, then label, then an unambiguous shortened name."""
    model_id = model["id"]
    if model_id.casefold() == words.casefold():
        return 4
    want = _tokens(words)
    if not want:
        return 0
    names = [_tokens(model_id), _tokens(model.get("label") or model_id)]
    if want in names:
        return 3
    if any(want == name[-len(want) :] for name in names):
        return 2
    # A spoken name can omit a generation ("Gemini Neon" / "Gemini 4 Neon").
    # Removing numbers alone keeps "Orchestrator (Neon)" a different model.
    return int(any(want == tuple(t for t in name if not t.isdecimal()) for name in names))


def catalog_models(row: ProviderRow, live: ModelCatalogs | None = None) -> list[dict[str, Any]]:
    """The CLI's scoped model ids, preferring its own answer over the shipped list."""
    from dodaios.agent_chat import model_lists
    from dodaios.workspace.launch_picks import offered_models

    # A runner with account-defined ids can have a saved list and no shipped
    # models. The account and project are scoped by the caller.
    if live is not None and row.runner in live:
        return live[row.runner]
    return model_lists.recall(row.runner) or offered_models(row.agent)


def check_stored_model(session: Any) -> None:
    """Refuse a known cross-runner pick saved by an earlier release."""
    from dodaios.agent_chat.catalog import provider_row
    from dodaios.agent_chat.runner_cli import cli_catalog_scope
    from dodaios.agent_chat.service import session_runner

    row = provider_row(session.provider)
    if not row or not row.agent or session_runner(session) != row.runner:
        return
    with cli_catalog_scope(cwd=Path(session.cwd), account_id=session.account_id):
        local = catalog_models(row)
        if not local or any(model["id"] == session.model for model in local):
            return
        # A saved alias can be valid even when it is absent from a partial
        # catalog. Only a positive match on another CLI establishes a conflict.
        if any(_score(session.model, model) for model in local):
            return
        for other in rows_for("agent"):
            if (
                other.agent
                and other.id != row.id
                and any(_score(session.model, model) for model in catalog_models(other))
            ):
                raise LaunchModelError(
                    f"{row.label} does not offer {session.model!r}. Select a model for "
                    f"{row.label} or start a new thread with {other.label}."
                )


def _choose_model(
    words: str, found: list[tuple[int, ProviderRow, str]], installed: Mapping[str, bool] | None
) -> tuple[ProviderRow, str]:
    # A bridge may also offer the exact native id with a provider namespace.
    # Keep an explicit fully qualified id, even if a native label also matched.
    native = {model_id for _, _, model_id in found if "/" not in model_id}
    found = [
        (score, r, m)
        for score, r, m in found
        if m.casefold() == words.casefold() or m.partition("/")[2] not in native
    ]
    best = max(score for score, _, _ in found)
    closest = [(r, m) for score, r, m in found if score == best]
    matches = list(
        dict.fromkeys(
            (r, m) for r, m in closest if installed is None or installed.get(r.agent, False)
        )
    )
    if not matches:
        runners = ", ".join(sorted({r.label for r, _ in closest}))
        raise LaunchModelError(f"{words!r} requires an available coding runner ({runners}).")
    if len(matches) == 1:
        return matches[0]
    choices = tuple(f"{r.agent}: {m}" for r, m in matches)
    raise LaunchModelError(
        f"Several coding-agent choices match {words!r}. Choose a runner and model.", choices=choices
    )


def resolve_model(
    words: str,
    *,
    row: ProviderRow | None = None,
    installed: Mapping[str, bool] | None = None,
    cwd: str = "",
    account_id: str = "",
    live: ModelCatalogs | None = None,
) -> tuple[ProviderRow, str]:
    """Return one available CLI and its actual model id, or an actionable refusal."""
    from dodaios.agent_chat.runner_cli import cli_catalog_scope
    from dodaios.workspace.launch_picks import normalize_model

    words = words.strip()
    rows = (row,) if row else tuple(r for r in rows_for("agent") if r.agent)
    found: list[tuple[int, ProviderRow, str]] = []
    with cli_catalog_scope(cwd=Path(cwd) if cwd else None, account_id=account_id):
        for candidate in rows:
            models = catalog_models(candidate, live)
            for model in models:
                if score := _score(words, model):
                    found.append((score, candidate, model["id"]))
            if (
                row
                and not models
                and (live is None or candidate.runner not in live)
                and normalize_model(candidate.agent, words)
            ):
                # This CLI accepts its own configured aliases and has no list.
                found.append((1, candidate, words))
    if found:
        return _choose_model(words, found, installed)
    if row:
        raise LaunchModelError(
            f"{row.label} does not offer {words!r}. Choose a listed model for {row.label} "
            "or omit the runner to resolve it by model."
        )
    raise LaunchModelError(
        f"No coding-agent catalog offers {words!r}. Choose a listed coding model."
    )


class LaunchSpeedError(LaunchModelError):
    kind = "speed"


_SPOKEN_SPEED = re.compile(r"[ -]+(ultrafast|fast)(?: mode)?$", re.IGNORECASE)


def resolve_chat_model(
    model: str,
    speed: str,
    *,
    row: ProviderRow | None,
    installed: Mapping[str, bool] | None,
    cwd: str,
    live: ModelCatalogs | None,
) -> tuple[ProviderRow, str, str]:
    """Resolve the model and speed separately, also accepting a spoken suffix."""
    from dodaios.agent_chat.runner_cli import cli_catalog_scope

    if model:
        try:
            row, model = resolve_model(model, row=row, installed=installed, cwd=cwd, live=live)
        except LaunchModelError as exc:
            suffix = _SPOKEN_SPEED.search(model)
            if exc.choices or suffix is None:
                raise
            row, model = resolve_model(
                model[:suffix.start()], row=row, installed=installed, cwd=cwd, live=live,
            )
            speed = speed or suffix[1]
    assert row is not None  # The caller selects the default provider for a model-less launch.
    if speed.casefold() in {"", "standard", "default"}:
        return row, model, ""

    model_id = model or row.default_model
    with cli_catalog_scope(cwd=Path(cwd) if cwd else None):
        models = catalog_models(row, live)
    offered = next((entry.get("speeds", []) for entry in models if entry["id"] == model_id), [])
    for tier in offered:
        tier_id = normalize_speed(tier["id"])
        matches = speed.casefold() in {tier_id, tier["label"].casefold()}
        if matches and speed_args(row.runner, tier_id):
            return row, model, tier_id
    raise LaunchSpeedError(
        f"{row.label} does not offer {speed!r} speed for {model_id or 'its default model'}. "
        "Choose a listed speed for this model or request standard speed."
    )


class LaunchEffortError(LaunchModelError):
    kind = "effort"


class LaunchComputerError(LaunchModelError):
    kind = "computer"


class LaunchCloudRepoError(LaunchModelError):
    kind = "cloud_repo"


class LaunchPermissionError(LaunchModelError):
    kind = "permission_mode"


class LaunchAccountError(LaunchModelError):
    kind = "account"


_LOCAL_COMPUTER_WORDS: frozenset[str] = frozenset(
    {
        "local",
        "localhost",
        "this computer",
        "this machine",
        "this pc",
        "here",
        "lokal",
        "dieser computer",
        "dieser rechner",
        "hier",
    }
)

_CLOUD_PHRASES: frozenset[str] = frozenset(
    {
        "cloud",
        "provider cloud",
        "cloud environment",
        "cloud-environment",
        "cloud umgebung",
        "cloud-umgebung",
        "in the cloud",
        "in der cloud",
        "anthropic cloud",
        "claude cloud",
        "codex cloud",
        "openai cloud",
        "devin cloud",
    }
)

#: Vendor brand aliases that identify a cloud-capable runner when spoken with "cloud".
_CLOUD_BRAND_TOKENS: dict[str, str] = {
    "anthropic": "claude-cli",
    "claude": "claude-cli",
    "codex": "codex-cli",
    "openai": "codex-cli",
    "devin": "devin-cli",
}

_EFFORT_SYNONYMS: dict[str, str] = {
    "none": "none",
    "off": "none",
    "aus": "none",
    "keine": "none",  # i18n-allow: spoken alias
    "minimal": "minimal",
    "min": "minimal",
    "minimum": "minimal",
    "low": "low",
    "niedrig": "low",
    "leicht": "low",
    "medium": "medium",
    "med": "medium",
    "mid": "medium",
    "mittel": "medium",
    "normal": "medium",
    "high": "high",
    "hoch": "high",
    "xhigh": "xhigh",
    "extra high": "xhigh",
    "extra-high": "xhigh",
    "extrahigh": "xhigh",
    "very high": "xhigh",
    "sehr hoch": "xhigh",
    "max": "max",
    "maximum": "max",
    "maximal": "max",
    "highest": "max",
    "höchste": "max",  # i18n-allow: spoken alias
    "ultra": "ultra",
    "ultracode": "ultracode",
    "ultra code": "ultracode",
    "ultra-code": "ultracode",
}

_PERMISSION_SYNONYMS: dict[str, str] = {
    "plan": "plan",
    "plan mode": "plan",
    "plan-mode": "plan",
    "read-only": "plan",
    "read only": "plan",
    "readonly": "plan",
    "nur lesen": "plan",
    "ask": "ask",
    "ask before edits": "ask",
    "manual": "ask",
    "fragen": "ask",
    "nachfragen": "ask",
    "default": "default",
    "auto": "auto",
    "accept edits": "accept-edits",
    "accept-edits": "accept-edits",
    "acceptedits": "accept-edits",
    "auto-accept": "accept-edits",
    "auto accept": "accept-edits",
    "auto-accept edits": "accept-edits",
    "bypass": "bypass",
    "bypass permissions": "bypass",
    "bypasspermissions": "bypass",
    "full access": "bypass",
    "full-access": "bypass",
    "skip permissions": "bypass",
    "skip-permissions": "bypass",
    "yolo": "bypass",
    "vollzugriff": "bypass",
}


def is_cloud_phrase(spoken: str) -> bool:
    """Whether ``spoken`` asks for provider cloud execution."""
    from dodaios.agent_chat.runner_cli.cloud import is_cloud_target

    text = (spoken or "").strip()
    if not text:
        return False
    if is_cloud_target(text):
        return True
    lower = re.sub(r"\s+", " ", text.casefold())
    if lower in _CLOUD_PHRASES:
        return True
    tokens = _tokens(lower)
    return "cloud" in tokens and len(tokens) <= 3


def infer_cloud_cli(spoken: str) -> str | None:
    """If ``spoken`` names a specific provider's cloud, return its agent slug."""
    from dodaios.agent_chat.runner_cli.cloud import RUNNER_CLOUD

    if not is_cloud_phrase(spoken):
        return None
    tokens = set(_tokens(spoken))
    matched_runner = ""
    for word, runner_id in _CLOUD_BRAND_TOKENS.items():
        if word in tokens and runner_id in RUNNER_CLOUD:
            matched_runner = runner_id
            break
    if not matched_runner:
        for runner_id, cap in RUNNER_CLOUD.items():
            label_tokens = set(_tokens(cap.label)) - {"cloud"}
            if label_tokens and label_tokens <= tokens:
                matched_runner = runner_id
                break
    if not matched_runner:
        return None
    for row in rows_for("agent"):
        if row.runner == matched_runner and row.agent:
            return row.agent
    return None


def _load_enabled_computers(computers: Iterable[Any] | None) -> list[Any]:
    if computers is None:
        try:
            from dodaios.computers.service import get_service

            computers = get_service().all()
        except (OSError, RuntimeError, ValueError, ImportError) as exc:
            log.debug("launch_models: computers lookup unavailable: %s", exc)
            computers = ()
    return [c for c in computers if getattr(c, "enabled", True)]


def _match_ssh_computer(text: str, enabled: list[Any], runner: str) -> str:
    from dodaios.agent_chat.runner_cli.cloud import supports_cloud

    folded = text.casefold()
    exact_id = [c for c in enabled if str(getattr(c, "id", "")).casefold() == folded]
    if len(exact_id) == 1:
        return str(exact_id[0].id)
    exact_name = [
        c
        for c in enabled
        if folded
        in {str(getattr(c, "name", "")).casefold(), str(getattr(c, "host", "")).casefold()}
    ]
    if len(exact_name) == 1:
        return str(exact_name[0].id)
    want = set(_tokens(text))
    fuzzy = [
        c
        for c in enabled
        if want and want <= set(_tokens(f"{getattr(c, 'name', '')} {getattr(c, 'host', '')}"))
    ]
    if len(fuzzy) == 1:
        return str(fuzzy[0].id)
    if len(fuzzy) > 1:
        raise LaunchComputerError(
            f"Several connected computers match {text!r}. Choose one.",
            choices=tuple(f"{c.name} ({c.id})" for c in fuzzy),
        )
    candidates: list[str] = ["local"]
    if supports_cloud(runner):
        candidates.append("cloud")
    candidates.extend(f"{c.name} ({c.id})" for c in enabled)
    raise LaunchComputerError(
        f"Unknown computer {text!r}. Choose local, cloud (when supported) or a connected computer.",
        choices=tuple(candidates),
    )


def resolve_computer(
    spoken: str,
    *,
    row: ProviderRow,
    runner: str,
    computers: Iterable[Any] | None = None,
) -> str:
    """Resolve ``computer`` to ``''`` (local), ``'cloud[:env]'`` or a connected computer id."""
    from dodaios.agent_chat.runner_cli.cloud import (
        CLOUD_TARGET,
        RUNNER_CLOUD,
        is_cloud_target,
        supports_cloud,
        validate_cloud_target,
    )

    text = (spoken or "").strip()
    if not text or re.sub(r"\s+", " ", text.casefold()) in _LOCAL_COMPUTER_WORDS:
        return ""
    if is_cloud_phrase(text):
        if not supports_cloud(runner):
            capable = ", ".join(cap.label for cap in RUNNER_CLOUD.values())
            raise LaunchComputerError(
                f"{row.label} does not support provider cloud execution. "
                f"Cloud-capable runners: {capable}."
            )
        target = text if is_cloud_target(text) else CLOUD_TARGET
        try:
            return validate_cloud_target(target, "agent", runner)
        except ValueError as exc:
            raise LaunchComputerError(str(exc)) from exc
    return _match_ssh_computer(text, _load_enabled_computers(computers), runner)


def resolve_cloud_repo(raw: str, *, computer_id: str, cwd: str) -> str:
    """Validate an explicit ``owner/repo`` or auto-detect it from ``cwd`` in cloud mode."""
    from dodaios.agent_chat.runner_cli.cloud import is_cloud_target, validate_cloud_repo

    text = (raw or "").strip()
    if text:
        try:
            return validate_cloud_repo(text)
        except ValueError as exc:
            raise LaunchCloudRepoError(str(exc)) from exc
    if not is_cloud_target(computer_id) or not cwd:
        return ""
    folder = Path(cwd)
    if not folder.is_dir():
        return ""
    try:
        from dodaios.agentic_ide import github_link

        detected = github_link.folder_repository(folder)
        return validate_cloud_repo(detected) if detected else ""
    except (OSError, RuntimeError, ValueError, ImportError) as exc:
        log.debug("launch_models: github repo detection skipped for %s: %s", folder, exc)
        return ""


def resolve_effort(
    spoken: str,
    *,
    row: ProviderRow,
    model: str = "",
    cwd: str = "",
    live: ModelCatalogs | None = None,
) -> str:
    """Resolve spoken reasoning effort onto the provider/model's supported ladder."""
    from dodaios.agent_chat.effort import ORDER, effort_for_model, effort_levels
    from dodaios.agent_chat.runner_cli import cli_catalog_scope

    text = (spoken or "").strip()
    if not text or text.casefold() in {"default", "standard"}:
        return ""
    folded = re.sub(r"\s+", " ", text.casefold())
    canonical = _EFFORT_SYNONYMS.get(folded, folded)
    model_id = model or row.default_model
    model_ladder: tuple[str, ...] | list[str] | None = None
    with cli_catalog_scope(cwd=Path(cwd) if cwd else None):
        models = catalog_models(row, live)
    entry = next((m for m in models if m.get("id") == model_id), None)
    if entry is not None and "efforts" in entry:
        model_ladder = entry.get("efforts") or ()
    offered = [
        lvl
        for lvl in (model_ladder if model_ladder is not None else effort_levels(row.id))
        if lvl
    ]
    if canonical not in ORDER and canonical not in offered:
        if offered:
            raise LaunchEffortError(
                f"Unknown reasoning effort {text!r} for {row.label}. "
                f"Offered levels: {', '.join(offered)}.",
                choices=tuple(offered),
            )
        raise LaunchEffortError(
            f"{row.label} does not offer reasoning effort levels for "
            f"{model_id or 'its default model'}."
        )
    if not offered:
        return ""
    return effort_for_model(row.id, canonical, model_ladder)


def resolve_permission_mode(spoken: str, *, runner: str) -> tuple[str, str]:
    """Resolve a spoken permission mode into ``(permission_mode, build_mode)`` for ``runner``."""
    from dodaios.agent_chat.permissions import (
        PLAN_MODES,
        is_permission_mode,
        ladder_key,
        normalize_permission,
        permission_ids,
        permission_modes,
    )
    from dodaios.society.coding_threads import access_mode

    text = (spoken or "").strip()
    if not text:
        return access_mode(runner, "build"), ""
    ladder = ladder_key("agent", runner)
    if is_permission_mode(ladder, text):
        build = access_mode(runner, "build") if text in PLAN_MODES else ""
        return text, build
    folded = re.sub(r"\s+", " ", text.casefold())
    for mode in permission_modes(ladder):
        if folded in {mode.id.casefold(), mode.label.casefold()}:
            build = access_mode(runner, "build") if mode.id in PLAN_MODES else ""
            return mode.id, build
    mapped = _PERMISSION_SYNONYMS.get(folded)
    if mapped is not None:
        if mapped == "auto" and is_permission_mode(ladder, "auto"):
            return "auto", ""
        normalized = normalize_permission(ladder, mapped)
        build = access_mode(runner, "build") if normalized in PLAN_MODES else ""
        return normalized, build
    ids = permission_ids(ladder)
    raise LaunchPermissionError(
        f"Unknown permission mode {text!r}. Offered modes: {', '.join(ids)}.",
        choices=ids,
    )


def resolve_account(spoken: str, *, row: ProviderRow) -> str:
    """Resolve an optional subscription account by id or label for ``row``."""
    from dodaios import agent_accounts

    text = (spoken or "").strip()
    if not text or text.casefold() in {"default", "active"}:
        return ""
    if row.agent not in agent_accounts.platforms():
        raise LaunchAccountError(f"{row.label} does not use switchable subscription accounts.")
    accounts = agent_accounts.list_accounts(row.agent)
    folded = text.casefold()
    exact_id = [a for a in accounts if a.id.casefold() == folded]
    if len(exact_id) == 1:
        return exact_id[0].id
    exact_label = [a for a in accounts if a.label.casefold() == folded]
    if len(exact_label) == 1:
        return exact_label[0].id
    want = set(_tokens(text))
    fuzzy = [a for a in accounts if want and want <= set(_tokens(a.label))]
    if len(fuzzy) == 1:
        return fuzzy[0].id
    if len(fuzzy) > 1:
        raise LaunchAccountError(
            f"Several {row.label} accounts match {text!r}. Choose one.",
            choices=tuple(f"{a.label} ({a.id})" for a in fuzzy),
        )
    raise LaunchAccountError(
        f"Unknown {row.label} account {text!r}.",
        choices=tuple(f"{a.label} ({a.id})" for a in accounts),
    )
