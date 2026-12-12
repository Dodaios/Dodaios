"""Resolve the model named in a coding-agent launch against the CLI catalogs."""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from dodaios.agent_chat.catalog import ProviderRow, rows_for
from dodaios.agent_chat.speed import normalize_speed, speed_args

ModelCatalogs = dict[str, list[dict[str, Any]]]

_MODEL_FAMILY_FILLER = frozenset({"agent", "agents", "agenten", "cli", "model", "models", "code"})


def cli_names_model_family(spoken: str, model: str) -> bool:
    """True when an unknown ``cli`` names ``model``'s family (e.g. 'gemini' + 'gemini-4-neon')."""
    if not spoken or not model:
        return False
    spoken_tokens = [t for t in _tokens(spoken) if t not in _MODEL_FAMILY_FILLER]
    if not spoken_tokens or any(len(t) < 2 for t in spoken_tokens):
        return False
    model_tokens = set(_tokens(model))
    return bool(model_tokens) and all(t in model_tokens for t in spoken_tokens)


def catalog_scope_for_launch(
    args: Mapping[str, Any],
    installed: Mapping[str, bool],
    resolve_cli: Any,
) -> dict[str, bool]:
    """Limit live model discovery to the explicitly requested CLI(s)."""
    raw = args.get("agents")
    entries = raw if isinstance(raw, list) and raw else [args]
    requested: set[str] = set()
    for entry in entries:
        if not isinstance(entry, Mapping):
            continue
        spoken = str(entry.get("cli") or args.get("cli") or "").strip()
        if not spoken:
            return dict(installed)
        cli = resolve_cli(spoken)
        if cli is None:
            return dict(installed)
        requested.add(cli)
    if not requested:
        return dict(installed)
    return {cli: bool(installed.get(cli, False)) for cli in requested}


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


def check_launch_login(row: ProviderRow) -> None:
    """Reject a signed-out managed login where the CLI has a verified local reader."""
    from dodaios import agent_accounts

    if row.runner == "devin-cli":
        from dodaios.devin_auth import login_present

        connected = login_present()
    elif row.runner in {"claude-cli", "codex-cli", "grok-cli"}:
        account = agent_accounts.active_account(row.agent)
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


def project_catalog_models(
    row: ProviderRow, live: ModelCatalogs | None, folder: str
) -> list[dict[str, Any]]:
    """Read model choices using the launch account and project scope."""
    from dodaios.agent_chat.runner_cli import cli_catalog_scope

    with cli_catalog_scope(cwd=Path(folder) if folder else None):
        return catalog_models(row, live)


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
