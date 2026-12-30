"""Smart, subscription- and quota-aware default coding-agent selection.

When the user asks Dodaios to spawn a coding agent without naming a CLI or
model, selection must not blindly pick the first installed binary or walk into
a subscription whose usage limit is exhausted. This module ranks every
installed coding-agent CLI using four local, zero-network signals:

1. **Active subscriptions & auth** — signed-in subscriptions (via
   :mod:`dodaios.agent_accounts`, :mod:`dodaios.devin_auth`, GLM config, local
   Google OAuth credentials) outrank per-token API keys and unverified CLIs;
   signed-out managed accounts are ranked last.
2. **Usage & history** — recent Agentic-IDE chat threads (recency-weighted)
   and the local CLI usage index (:mod:`dodaios.costs.cli_usage_index`,
   read-only SQLite) show which CLIs and models the owner works with most.
3. **Memory & standing preferences** — cached notes from the owner's notebooks
   (:mod:`dodaios.memory.learning.notebook`) and standing instructions
   (:mod:`dodaios.brain.agent_instructions`) lift explicitly preferred CLIs
   and demote avoided ones.
4. **Live quota, cooldown & model-fallback state** — passive seat verdicts
   (:mod:`dodaios.brain.seat_health`), multi-seat exhaustion
   (:mod:`dodaios.agentic_ide.seat_switch`), cached subscription usage windows
   (:func:`dodaios.agent_usage.cached_usage`), and per-model limit cooldowns
   (:mod:`dodaios.agent_chat.model_fallback`) skip exhausted or rate-limited
   providers in favor of healthy frontier peers (or step down to a healthy
   model on the same subscription when only one model family is spent).

Explicit user CLI or model choices bypass this module completely.
"""

from __future__ import annotations

import logging
import math
import os
import re
import sqlite3
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

log = logging.getLogger(__name__)

#: Auth states, strongest to weakest.
AUTH_SUBSCRIPTION: Final[str] = "subscription"
AUTH_SELF_MANAGED: Final[str] = "self_managed"
AUTH_API_KEY: Final[str] = "api_key"
AUTH_SIGNED_OUT: Final[str] = "signed_out"

#: What a screen says about a CLI's login (:func:`login_state`).
LOGIN_READY: Final[str] = "ready"
LOGIN_NEEDED: Final[str] = "needs_login"
LOGIN_UNVERIFIED: Final[str] = "unverified"

#: Live health states, healthiest to most impaired.
HEALTH_HEALTHY: Final[str] = "healthy"
HEALTH_DEGRADED: Final[str] = "degraded"
HEALTH_RATE_LIMITED: Final[str] = "rate_limited"
HEALTH_QUOTA_EXHAUSTED: Final[str] = "quota_exhausted"
HEALTH_BLOCKED: Final[str] = "blocked"

_HEALTH_BUCKET: Final[dict[str, int]] = {
    HEALTH_HEALTHY: 0,
    HEALTH_DEGRADED: 0,
    HEALTH_RATE_LIMITED: 1,
    HEALTH_QUOTA_EXHAUSTED: 2,
    HEALTH_BLOCKED: 3,
}

_AUTH_BONUS: Final[dict[str, float]] = {
    AUTH_SUBSCRIPTION: 30.0,
    AUTH_SELF_MANAGED: 15.0,
    AUTH_API_KEY: 10.0,
    AUTH_SIGNED_OUT: 0.0,
}

#: Primary frontier coding-agent CLIs favored on ties when all signals are equal.
_FRONTIER_CLIS: Final[frozenset[str]] = frozenset(
    {"claude", "codex", "antigravity", "grok-build"}
)
_SECONDARY_CLIS: Final[frozenset[str]] = frozenset({"opencode", "kimi", "glm", "devin"})

#: Maps ``cli_usage_index.db`` agent column values back to workspace CLI names.
_INDEX_AGENT_TO_CLI: Final[dict[str, str]] = {
    "claude-cli": "claude",
    "codex-cli": "codex",
    "agy-cli": "antigravity",
    "grok-cli": "grok-build",
    "kimi-cli": "kimi",
    "opencode-cli": "opencode",
}

#: Rolling lookback window for SQLite usage history and session decay.
_USAGE_LOOKBACK_DAYS: Final[float] = 30.0
_SESSION_HALF_LIFE_DAYS: Final[float] = 7.0
_MAX_USAGE_SCORE: Final[float] = 40.0

#: Preference cue patterns for mining memory/instructions lines.
_POSITIVE_PREF_RE = re.compile(
    r"\b(?:prefer\w*|default\w*|favou?rite|primary|usually\s+use|always\s+use|"
    r"go[- ]to|main\s+(?:coding|agent|cli)|"
    r"bevorzug\w*|standard\w*|lieblings\w*|meistens|haupt\w*)\b",  # i18n-allow
    re.IGNORECASE,
)
_NEGATIVE_PREF_RE = re.compile(
    r"\b(?:avoid\w*|never\s+use|don['’]?t\s+use|do\s+not\s+use|stop\s+using|"
    r"skip\b|"
    r"nicht\s+(?:verwenden|nutzen|nehmen)|vermeid\w*|kein(?:en|e)?\s+\w*\s*agent)\b",  # i18n-allow
    re.IGNORECASE,
)

#: Carries an already-probed ``installed`` map across callers whose public
#: signature cannot be widened without breaking monkeypatched test doubles.
_INSTALLED_SCOPE: ContextVar[Mapping[str, bool] | None] = ContextVar(
    "dodaios_default_selection_installed", default=None
)


@contextmanager
def selection_scope(*, installed: Mapping[str, bool] | None = None) -> Iterator[None]:
    """Expose an already-computed ``installed`` map to :func:`rank_coding_agents`."""
    token = _INSTALLED_SCOPE.set(installed)
    try:
        yield
    finally:
        _INSTALLED_SCOPE.reset(token)


@dataclass(frozen=True, slots=True)
class ProviderAuth:
    """Authentication and subscription status for one coding CLI."""

    state: str
    connected_subscriptions: tuple[str, ...] = ()
    active_account_id: str = ""
    total_accounts: int = 0


@dataclass(frozen=True, slots=True)
class ProviderHealth:
    """Live quota, cooldown, and model-fallback health for one coding CLI."""

    state: str
    reason: str = ""
    resets_at: float | None = None
    quota_percent: float | None = None
    fallback_model: str = ""


@dataclass(slots=True)
class UsageStats:
    """Aggregated recent usage for one coding CLI."""

    session_weight: float = 0.0
    recent_sessions: int = 0
    indexed_turns: int = 0
    model_weights: dict[str, float] | None = None

    def score(self) -> float:
        session_pts = min(24.0, math.log1p(self.session_weight) * 8.0)
        turn_pts = min(20.0, math.log1p(self.indexed_turns) * 3.0)
        return min(_MAX_USAGE_SCORE, session_pts + turn_pts)

    def top_model(self) -> str:
        if not self.model_weights:
            return ""
        best_model, best_weight = max(self.model_weights.items(), key=lambda kv: kv[1])
        return best_model if best_weight >= 1.0 else ""


@dataclass(frozen=True, slots=True)
class CodingAgentCandidate:
    """One evaluated coding-agent CLI candidate with its score and diagnostics."""

    cli: str
    provider_id: str
    runner: str
    label: str
    row: Any | None
    installed: bool
    auth_state: str
    health_state: str
    health_reason: str = ""
    quota_percent: float | None = None
    resets_at: float | None = None
    usage_score: float = 0.0
    memory_affinity: float = 0.0
    preferred_model: str = ""
    deprecated: bool = False
    score: float = 0.0
    reasons: tuple[str, ...] = ()

    @property
    def healthy(self) -> bool:
        return self.health_state in (HEALTH_HEALTHY, HEALTH_DEGRADED)

    def to_status_dict(self, *, recommended: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "cli": self.cli,
            "provider": self.provider_id,
            "name": self.label,
            "auth": self.auth_state,
            "health": self.health_state,
            "recommended": recommended,
        }
        if self.quota_percent is not None:
            payload["quota_percent"] = round(self.quota_percent, 1)
        if self.preferred_model:
            payload["preferred_model"] = self.preferred_model
        if self.health_reason:
            payload["reason"] = self.health_reason
        return payload


# ------------------------------------------------------------------ auth probes


def _antigravity_has_local_login() -> bool:
    """True when Google/Antigravity local OAuth credentials exist on disk."""
    roots: list[Path] = []
    override = os.environ.get("GEMINI_HOME", "").strip()
    if override:
        roots.append(Path(override).expanduser())
    roots.append(Path.home() / ".gemini")
    for root in roots:
        for marker in ("oauth_creds.json", "antigravity-cli/oauth_creds.json"):
            try:
                if (root / marker).is_file():
                    return True
            except OSError:  # missing or unreadable path simply means no local login
                continue
    return False


def probe_auth(cli: str) -> ProviderAuth:
    """Read-only, zero-network subscription/auth state for ``cli``."""
    from dodaios import agent_accounts

    try:
        managed = set(agent_accounts.platforms())
    except Exception as exc:  # broad-except: unavailable account registry degrades gracefully
        log.debug("default_selection: agent_accounts platforms unreadable (%s)", exc)
        managed = set()

    if cli in managed:
        try:
            snaps = agent_accounts.snapshots(cli)
            active = agent_accounts.active_account(cli)
        except Exception as exc:  # broad-except: corrupted account store degrades to self_managed
            log.debug("default_selection: account snapshots failed for %s (%s)", cli, exc)
            return ProviderAuth(AUTH_SELF_MANAGED)
        subs = tuple(s.account.id for s in snaps if s.connected and s.mode == "subscription")
        if subs:
            return ProviderAuth(AUTH_SUBSCRIPTION, subs, active.id, len(snaps))
        if any(s.connected and s.mode == "api_key" for s in snaps):
            return ProviderAuth(AUTH_API_KEY, (), active.id, len(snaps))
        return ProviderAuth(AUTH_SIGNED_OUT, (), active.id, len(snaps))

    if cli == "devin":
        try:
            from dodaios.devin_auth import login_present

            return ProviderAuth(AUTH_SUBSCRIPTION if login_present() else AUTH_SIGNED_OUT)
        except Exception as exc:  # broad-except: optional reader never breaks selection
            log.debug("default_selection: devin login check failed (%s)", exc)
            return ProviderAuth(AUTH_SELF_MANAGED)

    if cli == "glm":
        try:
            from dodaios.workspace.agents import glm_spawn_env

            state = AUTH_SUBSCRIPTION if glm_spawn_env() is not None else AUTH_SIGNED_OUT
            return ProviderAuth(state)
        except Exception as exc:  # broad-except: optional config check never breaks selection
            log.debug("default_selection: glm env check failed (%s)", exc)
            return ProviderAuth(AUTH_SELF_MANAGED)

    if cli == "antigravity":
        from dodaios.google_cli.auth_service import agy_login_present

        signed_in = _antigravity_has_local_login() or agy_login_present()
        return ProviderAuth(AUTH_SUBSCRIPTION if signed_in else AUTH_SELF_MANAGED)

    return ProviderAuth(AUTH_SELF_MANAGED)


def login_state(cli: str) -> str:
    """Whether ``cli`` is signed in, for a screen that must not guess.

    :data:`LOGIN_UNVERIFIED` is a CLI that keeps its own login where nothing
    here can read it: it may answer, but nobody may call it ready.
    """
    state = probe_auth(cli).state
    if state == AUTH_SELF_MANAGED:
        return LOGIN_UNVERIFIED
    return LOGIN_NEEDED if state == AUTH_SIGNED_OUT else LOGIN_READY


# ----------------------------------------------------------------- health probes


def _verdict_for(
    health: Any, provider_id: str, cli: str, account_id: str, *, include_blank: bool = True
) -> Any | None:
    """Look up the strongest seat_health verdict for this provider/account."""
    keys: list[tuple[str, str]] = []
    if provider_id:
        if account_id:
            keys.append((provider_id, account_id))
        if include_blank:
            keys.append((provider_id, ""))
    if cli and cli != provider_id:
        if account_id:
            keys.append((cli, account_id))
        if include_blank:
            keys.append((cli, ""))
    for prov, acc in keys:
        verdict = health.verdict(prov, acc)
        if verdict is not None:
            return verdict
    return None


def _verdict_state(verdict: Any, now: float) -> tuple[str, str, float | None]:
    from dodaios.brain import seat_health as sh

    cls = verdict.cls
    reason = verdict.reason(now=now)
    until = float(verdict.until) if getattr(verdict, "until", 0.0) else None
    if cls in (sh.CLASS_AUTH, sh.CLASS_MODEL):
        return HEALTH_BLOCKED, reason, until
    if cls == sh.CLASS_QUOTA:
        return HEALTH_QUOTA_EXHAUSTED, reason, until
    if cls == sh.CLASS_RATE:
        return HEALTH_RATE_LIMITED, reason, until
    return HEALTH_DEGRADED, reason, until


def _seat_quota_reading(
    account_id: str, *, now: float
) -> tuple[float | None, float | None]:
    """Return ``(spent_percent, resets_at)`` from cached usage only (zero network)."""
    from dodaios import agent_accounts, agent_usage
    from dodaios.agentic_ide import seat_switch

    account = agent_accounts.resolve(account_id)
    if account is None:
        return None, None
    usage = agent_usage.cached_usage(account)
    if usage is None or usage.status != "ok":
        return None, None
    spent = seat_switch.spent_percent(usage, now=now, scoped=False)
    resets: float | None = None
    if spent is not None:
        for window in usage.windows:
            if window.kind == "weekly_scoped":
                continue
            ts = agent_usage.epoch_of_iso(window.resets_at)
            if ts is not None and ts > now and float(window.percent) >= spent - 0.5:
                resets = ts if resets is None else max(resets, ts)
    return spent, resets


def _evaluate_seat(
    cli: str,
    provider_id: str,
    account_id: str,
    *,
    is_active: bool,
    health: Any,
    threshold: float,
    now: float,
) -> ProviderHealth:
    """Evaluate live quota and cooldown state for one subscription seat."""
    from dodaios import agent_usage
    from dodaios.agentic_ide import seat_switch

    verdict = _verdict_for(
        health, provider_id, cli, account_id, include_blank=is_active or not account_id
    )
    if verdict is not None:
        state, reason, until = _verdict_state(verdict, now)
        return ProviderHealth(state=state, reason=reason, resets_at=until)

    if account_id and seat_switch.is_exhausted(account_id, now=now):
        return ProviderHealth(
            state=HEALTH_QUOTA_EXHAUSTED,
            reason="subscription usage limit reached",
        )

    if account_id:
        try:
            spent, resets = _seat_quota_reading(account_id, now=now)
        except Exception as exc:  # broad-except: cached usage read never breaks selection
            log.debug("default_selection: cached usage failed for %s (%s)", account_id, exc)
            spent, resets = None, None
        if spent is not None:
            if spent >= threshold:
                return ProviderHealth(
                    state=HEALTH_QUOTA_EXHAUSTED,
                    reason=f"subscription at {spent:.0f}% of plan limit",
                    resets_at=resets,
                    quota_percent=spent,
                )
            if spent >= agent_usage.WARNING_PERCENT:
                return ProviderHealth(
                    state=HEALTH_DEGRADED,
                    reason=f"subscription at {spent:.0f}% of plan limit",
                    quota_percent=spent,
                )
            return ProviderHealth(state=HEALTH_HEALTHY, quota_percent=spent)

    return ProviderHealth(state=HEALTH_HEALTHY)


def _model_chain_health(
    runner: str, seat: str, provider_id: str, health: Any, *, now: float
) -> tuple[bool, str, float | None]:
    """Inspect ``model_fallback`` cooldowns for ``runner``.

    Returns ``(all_exhausted, fallback_model, earliest_reset)``.
    """
    from dodaios.agent_chat import model_fallback as mf

    chain = mf.chain_for(runner) if runner else ()
    if not chain:
        return False, "", None

    limited_resets: list[float] = []
    healthy_models: list[str] = []
    for model in chain:
        until = mf.limited_until(runner, seat, model) or (
            mf.limited_until(runner, "", model) if seat else None
        )
        if until is None and provider_id:
            verdict = health.verdict(provider_id, seat, model=model) or (
                health.verdict(provider_id, "", model=model) if seat else None
            )
            if verdict is not None and verdict.until > now:
                until = float(verdict.until)
        if until is not None and until > now:
            limited_resets.append(until)
        else:
            healthy_models.append(model)

    if not healthy_models:
        return True, "", min(limited_resets) if limited_resets else None
    if limited_resets and healthy_models[0] != chain[0]:
        return False, healthy_models[0], None
    return False, "", None


def probe_health(
    cli: str,
    provider_id: str,
    runner: str,
    auth: ProviderAuth,
    *,
    now: float | None = None,
) -> ProviderHealth:
    """Combine seat health, seat switch, cached quota, and model-fallback state."""
    from dodaios import agent_accounts
    from dodaios.brain.seat_health import get_seat_health

    moment = time.time() if now is None else now
    health = get_seat_health()
    try:
        sw = agent_accounts.auto_switch()
        auto_enabled = bool(sw.enabled)
        threshold = float(sw.at_percent) if auto_enabled else 100.0
    except Exception as exc:  # broad-except: broken account config keeps safe defaults
        log.debug("default_selection: auto_switch read failed (%s)", exc)
        auto_enabled = True
        threshold = 97.0

    seats_to_check = (
        list(auth.connected_subscriptions)
        if auth.connected_subscriptions and auto_enabled
        else [auth.active_account_id]
    )
    seat_results = [
        _evaluate_seat(
            cli,
            provider_id,
            acc_id,
            is_active=(acc_id == auth.active_account_id or len(seats_to_check) == 1),
            health=health,
            threshold=threshold,
            now=moment,
        )
        for acc_id in seats_to_check
    ]
    # Pick the healthiest available seat for this provider.
    best = min(
        seat_results,
        key=lambda item: (
            _HEALTH_BUCKET[item.state],
            item.quota_percent if item.quota_percent is not None else 50.0,
        ),
    )
    if best.state not in (HEALTH_HEALTHY, HEALTH_DEGRADED):
        return best

    all_models_limited, fallback_model, earliest_reset = _model_chain_health(
        runner, auth.active_account_id, provider_id, health, now=moment
    )
    if all_models_limited:
        return ProviderHealth(
            state=HEALTH_QUOTA_EXHAUSTED,
            reason="all fallback models on this CLI are at their usage limit",
            resets_at=earliest_reset,
            quota_percent=best.quota_percent,
        )
    if fallback_model:
        from dodaios.agent_chat.model_fallback import model_label

        note = f"primary model limited; using {model_label(fallback_model)}"
        reason = f"{best.reason}; {note}" if best.reason else note
        return ProviderHealth(
            state=best.state,
            reason=reason,
            resets_at=best.resets_at,
            quota_percent=best.quota_percent,
            fallback_model=fallback_model,
        )
    return best


# --------------------------------------------------------------- usage signals


def _add_model_weight(stats: UsageStats, model: str, weight: float) -> None:
    clean = (model or "").strip()
    if not clean or weight <= 0:
        return
    if stats.model_weights is None:
        stats.model_weights = {}
    stats.model_weights[clean] = stats.model_weights.get(clean, 0.0) + weight


def _collect_session_usage(
    service: Any | None, out: dict[str, UsageStats], *, now: float
) -> None:
    if service is None:
        return
    store = getattr(service, "store", None)
    list_sessions = getattr(store, "list_sessions", None)
    if not callable(list_sessions):
        return
    from dodaios.agent_chat.catalog import provider_row

    try:
        sessions = list_sessions(limit=60, surface="agent")
    except Exception as exc:  # broad-except: unreadable session store degrades to no weight
        log.debug("default_selection: session listing failed (%s)", exc)
        return

    half_life_s = _SESSION_HALF_LIFE_DAYS * 86400.0
    for idx, session in enumerate(sessions):
        row = provider_row(getattr(session, "provider", "") or "")
        if row is None or not row.agent:
            continue
        ts_ms = float(
            getattr(session, "updated_ms", 0) or getattr(session, "created_ms", 0) or 0
        )
        if ts_ms > 0:
            age_s = max(0.0, now - ts_ms / 1000.0)
            decay = max(0.25, 0.5 ** (age_s / half_life_s))
        else:
            decay = max(0.25, 0.92 ** idx)
        stats = out.setdefault(row.agent, UsageStats())
        stats.session_weight += decay
        stats.recent_sessions += 1
        _add_model_weight(stats, str(getattr(session, "model", "") or ""), decay)


def _collect_index_usage(out: dict[str, UsageStats], *, now: float) -> None:
    """Read already-indexed CLI turn counts from SQLite (never triggers a scan)."""
    from urllib.parse import quote

    try:
        from dodaios.costs.cli_usage_index import index_db_path

        db_path = index_db_path()
    except Exception as exc:  # broad-except: missing data dir simply means no index
        log.debug("default_selection: usage index path unavailable (%s)", exc)
        return
    if not db_path.is_file():
        return
    since_ms = int((now - _USAGE_LOOKBACK_DAYS * 86400.0) * 1000.0)
    uri = f"file:{quote(db_path.as_posix(), safe='/:')}?mode=ro"
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=0.5)
        rows = conn.execute(
            "SELECT agent, model, COUNT(*) AS turns FROM cli_turns "
            "WHERE ts_ms >= ? GROUP BY agent, model",
            (since_ms,),
        ).fetchall()
    except sqlite3.Error as exc:
        log.debug("default_selection: usage index read failed (%s)", exc)
        return
    finally:
        if conn is not None:
            conn.close()

    for agent_key, model_id, turns in rows:
        cli = _INDEX_AGENT_TO_CLI.get(str(agent_key or ""))
        if not cli or not turns:
            continue
        count = int(turns)
        stats = out.setdefault(cli, UsageStats())
        stats.indexed_turns += count
        _add_model_weight(stats, str(model_id or ""), math.log1p(count))


def collect_usage(
    service: Any | None = None, *, now: float | None = None
) -> dict[str, UsageStats]:
    """Gather recency-weighted coding-CLI usage from chat sessions and the CLI index."""
    moment = time.time() if now is None else now
    stats: dict[str, UsageStats] = {}
    _collect_session_usage(service, stats, now=moment)
    _collect_index_usage(stats, now=moment)
    return stats


# ------------------------------------------------------------ memory preferences


def _memory_preference_texts() -> list[str]:
    """Read cached memory & standing-instruction blocks (mtime-cached, cheap)."""
    texts: list[str] = []
    try:
        from dodaios.memory.learning.notebook import snapshot_block

        block = snapshot_block()
        if block:
            texts.append(block)
    except Exception as exc:  # broad-except: missing notebook never breaks selection
        log.debug("default_selection: notebook unavailable (%s)", exc)
    try:
        from dodaios.brain import agent_instructions

        instructions = agent_instructions.render_for_prompt(None)
        if instructions:
            texts.append(instructions)
    except Exception as exc:  # broad-except: missing standing instructions never break selection
        log.debug("default_selection: standing instructions unavailable (%s)", exc)
    return texts


def _cli_match_patterns() -> dict[str, re.Pattern[str]]:
    """Word-boundary matchers for every registered coding CLI (name + display + aliases)."""
    from dodaios.workspace import agents as workspace_agents

    patterns: dict[str, re.Pattern[str]] = {}
    for entry in workspace_agents.coding_agents():
        names = {entry.name, entry.display_name}
        for alias in getattr(entry, "spoken_aliases", ()) or ():
            if len(alias) >= 3:
                names.add(alias)
        escaped = sorted(
            (re.escape(n.strip()) for n in names if n and n.strip()),
            key=len,
            reverse=True,
        )
        if escaped:
            patterns[entry.name] = re.compile(r"\b(?:" + "|".join(escaped) + r")\b", re.IGNORECASE)
    return patterns


def collect_memory_preferences(texts: Sequence[str] | None = None) -> dict[str, float]:
    """Extract positive/negative coding-CLI preference scores from memory and instructions."""
    blocks = list(_memory_preference_texts()) if texts is None else list(texts)
    if not blocks:
        return {}
    patterns = _cli_match_patterns()
    affinities: dict[str, float] = {}
    for block in blocks:
        for line in re.split(r"[\r\n]+|(?<=[.!?])\s+", block):
            clean = line.strip()
            if not clean:
                continue
            positive = bool(_POSITIVE_PREF_RE.search(clean))
            negative = bool(_NEGATIVE_PREF_RE.search(clean))
            if not positive and not negative:
                continue
            for cli, pattern in patterns.items():
                if not pattern.search(clean):
                    continue
                if negative and not positive:
                    delta = -35.0
                elif positive and not negative:
                    delta = 25.0
                else:
                    delta = 0.0
                if delta:
                    affinities[cli] = max(-40.0, min(30.0, affinities.get(cli, 0.0) + delta))
    return affinities


# --------------------------------------------------------------- model picking


def _catalog_model_ids(
    row: Any,
    *,
    live: Mapping[str, list[dict[str, Any]]] | None = None,
    folder: str = "",
) -> set[str]:
    from dodaios.agent_chat.agent_provider_prefs import offered_models as filter_hidden
    from dodaios.agent_chat.launch_models import project_catalog_models

    try:
        models = project_catalog_models(row, dict(live) if live is not None else None, folder)
        visible = filter_hidden(row.id, models)
        return {str(m["id"]) for m in visible if isinstance(m, dict) and m.get("id")}
    except Exception as exc:  # broad-except: unavailable catalog falls back to CLI default
        log.debug("default_selection: catalog read failed for %s (%s)", row.id, exc)
        return set()


def _model_is_limited(runner: str, provider_id: str, seat: str, model: str, *, now: float) -> bool:
    from dodaios.agent_chat import model_fallback as mf
    from dodaios.brain.seat_health import get_seat_health

    if not model:
        return False
    if mf.limited_until(runner, seat, model) or (seat and mf.limited_until(runner, "", model)):
        return True
    health = get_seat_health()
    verdict = health.verdict(provider_id, seat, model=model) or (
        health.verdict(provider_id, "", model=model) if seat else None
    )
    return verdict is not None and verdict.until > now


def select_default_model(
    row: Any,
    *,
    service: Any | None = None,
    live: Mapping[str, list[dict[str, Any]]] | None = None,
    folder: str = "",
    health: ProviderHealth | None = None,
    usage: UsageStats | None = None,
    seat: str = "",
    now: float | None = None,
) -> str:
    """Choose a healthy model id for ``row``, or ``""`` for the CLI's own default.

    Returns a non-empty model id only when it is known-valid for ``row``:
    - If the primary model on ``row`` is currently limited, picks the first
      healthy fallback model from :mod:`dodaios.agent_chat.model_fallback`.
    - Otherwise, if the owner consistently uses a healthy catalog model on
      this provider, selects it.
    - Otherwise returns ``""`` so the CLI uses its own frontier default.
    """
    moment = time.time() if now is None else now
    available = _catalog_model_ids(row, live=live, folder=folder)

    if health is None:
        auth = probe_auth(row.agent)
        seat = seat or auth.active_account_id
        health = probe_health(row.agent, row.id, row.runner, auth, now=moment)

    if health.fallback_model:
        if not available or health.fallback_model in available:
            return health.fallback_model

    if usage is None:
        usage = collect_usage(service, now=moment).get(row.agent)
    preferred = usage.top_model() if usage is not None else ""
    if preferred and (not available or preferred in available):
        if not _model_is_limited(row.runner, row.id, seat, preferred, now=moment):
            return preferred
        from dodaios.agent_chat import model_fallback as mf

        for alt in mf.candidates(row.runner, preferred, seat=seat):
            if not available or alt in available:
                return alt
    return ""


# --------------------------------------------------------------- main ranking


def _detect_installed(chat_only: bool) -> dict[str, bool]:
    from dodaios.agentic_ide.session import accepts_prompts, agent_argv
    from dodaios.workspace import agents as workspace_agents

    found: dict[str, bool] = {}
    for entry in workspace_agents.coding_agents():
        ok = agent_argv(entry.name) is not None
        if not chat_only:
            ok = ok and accepts_prompts(entry.name)
        found[entry.name] = ok
    return found


def _runner_ready_for_chat(row: Any) -> bool:
    """True when ``row`` can actually launch its coding CLI runner."""
    from dodaios.agent_chat.service import resolve_runner

    try:
        return resolve_runner(row.id, surface="agent") == row.runner
    except Exception as exc:  # broad-except: runner probe fault treats row as unavailable
        log.debug("default_selection: resolve_runner failed for %s (%s)", row.id, exc)
        return False


def _score_candidate(
    cli: str,
    auth: ProviderAuth,
    health: ProviderHealth,
    usage_score: float,
    memory_affinity: float,
    *,
    deprecated: bool,
    order_index: int,
) -> tuple[float, tuple[str, ...]]:
    reasons: list[str] = [auth.state]
    score = _AUTH_BONUS.get(auth.state, 0.0)
    if usage_score > 0:
        score += usage_score
        reasons.append(f"usage:{usage_score:.1f}")
    if memory_affinity:
        score += memory_affinity
        reasons.append("memory_preferred" if memory_affinity > 0 else "memory_avoided")
    if health.quota_percent is not None:
        if health.quota_percent >= 80.0:
            penalty = min(15.0, ((health.quota_percent - 75.0) / 25.0) * 15.0)
            score -= penalty
            reasons.append(f"quota_high:{health.quota_percent:.0f}%")
        elif health.quota_percent <= 50.0:
            score += 3.0
    if health.state != HEALTH_HEALTHY:
        reasons.append(health.state)
    if health.fallback_model:
        reasons.append(f"model_fallback:{health.fallback_model}")
    if cli in _FRONTIER_CLIS:
        score += 8.0
    elif cli in _SECONDARY_CLIS:
        score += 4.0
    if deprecated:
        score -= 10.0
        reasons.append("deprecated")
    # Small deterministic tie-breaker preserving catalog order on identical scores.
    score -= order_index * 0.05
    return round(score, 3), tuple(reasons)


def _candidate_entries(chat_only: bool) -> list[tuple[str, str, str, str, Any | None, bool]]:
    """``(cli, provider_id, runner, label, row, deprecated)`` for every eligible coding CLI."""
    from dodaios.agent_chat.catalog import rows_for
    from dodaios.workspace import agents as workspace_agents

    by_agent: dict[str, Any] = {
        row.agent: row for row in rows_for("agent") if getattr(row, "agent", "")
    }
    entries: list[tuple[str, str, str, str, Any | None, bool]] = []
    seen: set[str] = set()
    for info in workspace_agents.coding_agents():
        row = by_agent.get(info.name)
        if chat_only and row is None:
            continue
        seen.add(info.name)
        entries.append(
            (
                info.name,
                row.id if row is not None else "",
                row.runner if row is not None else "",
                info.display_name,
                row,
                bool(getattr(row, "successor", "")),
            )
        )
    for agent_name, row in by_agent.items():
        if agent_name in seen:
            continue
        entries.append(
            (agent_name, row.id, row.runner, row.label, row, bool(getattr(row, "successor", "")))
        )
    return entries


def _evaluate_candidate(
    cli: str,
    provider_id: str,
    runner: str,
    label: str,
    row: Any | None,
    *,
    deprecated: bool,
    order_index: int,
    usage: Mapping[str, UsageStats],
    prefs: Mapping[str, float],
    auth_by_cli: Mapping[str, ProviderAuth] | None,
    health_by_cli: Mapping[str, ProviderHealth] | None,
    now: float,
) -> CodingAgentCandidate:
    auth = (
        auth_by_cli[cli]
        if auth_by_cli is not None and cli in auth_by_cli
        else probe_auth(cli)
    )
    health = (
        health_by_cli[cli]
        if health_by_cli is not None and cli in health_by_cli
        else probe_health(cli, provider_id, runner, auth, now=now)
    )
    u_stats = usage.get(cli)
    u_score = u_stats.score() if u_stats is not None else 0.0
    mem = float(prefs.get(cli, 0.0))
    score, reasons = _score_candidate(
        cli, auth, health, u_score, mem, deprecated=deprecated, order_index=order_index
    )
    preferred_model = health.fallback_model
    if not preferred_model and u_stats is not None:
        top = u_stats.top_model()
        if top and not _model_is_limited(
            runner, provider_id, auth.active_account_id, top, now=now
        ):
            preferred_model = top
    return CodingAgentCandidate(
        cli=cli,
        provider_id=provider_id,
        runner=runner,
        label=label,
        row=row,
        installed=True,
        auth_state=auth.state,
        health_state=health.state,
        health_reason=health.reason,
        quota_percent=health.quota_percent,
        resets_at=health.resets_at,
        usage_score=round(u_score, 2),
        memory_affinity=mem,
        preferred_model=preferred_model,
        deprecated=deprecated,
        score=score,
        reasons=reasons,
    )


def rank_coding_agents(
    *,
    service: Any | None = None,
    installed: Mapping[str, bool] | None = None,
    chat_only: bool = True,
    usage_by_cli: Mapping[str, UsageStats] | None = None,
    memory_prefs: Mapping[str, float] | None = None,
    auth_by_cli: Mapping[str, ProviderAuth] | None = None,
    health_by_cli: Mapping[str, ProviderHealth] | None = None,
    now: float | None = None,
) -> list[CodingAgentCandidate]:
    """Return every installed coding-agent CLI ranked from best to worst default."""
    moment = time.time() if now is None else now
    scoped_installed = installed if installed is not None else _INSTALLED_SCOPE.get()
    inst = dict(scoped_installed) if scoped_installed is not None else _detect_installed(chat_only)
    usage = dict(usage_by_cli) if usage_by_cli is not None else collect_usage(service, now=moment)
    prefs = dict(memory_prefs) if memory_prefs is not None else collect_memory_preferences()

    candidates: list[CodingAgentCandidate] = []
    for order_index, (cli, provider_id, runner, label, row, deprecated) in enumerate(
        _candidate_entries(chat_only)
    ):
        if not inst.get(cli, False):
            continue
        if (
            chat_only
            and row is not None
            and scoped_installed is None
            and not _runner_ready_for_chat(row)
        ):
            continue
        candidates.append(
            _evaluate_candidate(
                cli,
                provider_id,
                runner,
                label,
                row,
                deprecated=deprecated,
                order_index=order_index,
                usage=usage,
                prefs=prefs,
                auth_by_cli=auth_by_cli,
                health_by_cli=health_by_cli,
                now=moment,
            )
        )

    candidates.sort(
        key=lambda c: (
            _HEALTH_BUCKET.get(c.health_state, 3),
            1 if c.auth_state == AUTH_SIGNED_OUT else 0,
            -c.score,
            c.deprecated,
        )
    )
    return candidates


def select_default_coding_agent(
    *,
    service: Any | None = None,
    fallback_cli: str | None = None,
    installed: Mapping[str, bool] | None = None,
    chat_only: bool = True,
) -> CodingAgentCandidate | None:
    """Pick the single best healthy default coding-agent candidate, or ``None``."""
    ranked = rank_coding_agents(
        service=service, installed=installed, chat_only=chat_only
    )
    if ranked:
        chosen = ranked[0]
        if chosen.health_state not in (HEALTH_HEALTHY, HEALTH_DEGRADED):
            log.info(
                "default_selection: all installed coding CLIs are limited; falling back to %s (%s)",
                chosen.cli,
                chosen.health_state,
            )
        return chosen
    if fallback_cli:
        from dodaios.agentic_ide.chat_threads import chat_provider

        row = chat_provider(fallback_cli) if chat_only else None
        if not chat_only or row is not None:
            return CodingAgentCandidate(
                cli=fallback_cli,
                provider_id=row.id if row is not None else "",
                runner=row.runner if row is not None else "",
                label=row.label if row is not None else fallback_cli,
                row=row,
                installed=True,
                auth_state=AUTH_SELF_MANAGED,
                health_state=HEALTH_HEALTHY,
            )
    return None


# ----------------------------------------------------------- lead visibility


def coding_providers_summary(
    *,
    service: Any | None = None,
    installed: Mapping[str, bool] | None = None,
    chat_only: bool = True,
) -> list[dict[str, Any]]:
    """Structured health/auth summary of installed coding providers for tool outputs."""
    ranked = rank_coding_agents(service=service, installed=installed, chat_only=chat_only)
    return [c.to_status_dict(recommended=(idx == 0)) for idx, c in enumerate(ranked)]


def _format_candidate_brief(c: CodingAgentCandidate) -> str:
    tags: list[str] = []
    if c.auth_state == AUTH_SUBSCRIPTION:
        tags.append("subscription")
    elif c.auth_state == AUTH_API_KEY:
        tags.append("api-key")
    elif c.auth_state == AUTH_SIGNED_OUT:
        tags.append("signed out")
    if c.quota_percent is not None:
        tags.append(f"{c.quota_percent:.0f}% used")
    if c.preferred_model:
        tags.append(f"model {c.preferred_model}")
    if c.health_reason and not c.healthy:
        tags.append(f"{c.health_state}: {c.health_reason}")
    elif c.health_reason and c.health_state == HEALTH_DEGRADED:
        tags.append(c.health_reason)
    return f"{c.label} ({', '.join(tags)})" if tags else c.label


def coding_agents_health_note(
    *,
    service: Any | None = None,
    installed: Mapping[str, bool] | None = None,
    ranked: Sequence[CodingAgentCandidate] | None = None,
    troubled_only: bool = False,
) -> str:
    """Compact live block telling the lead which coding providers are healthy vs. limited.

    Rides in the per-turn dynamic context (never the cached system prefix).
    Returns ``""`` when no coding CLIs are installed, or (when ``troubled_only``
    is set) when no installed provider has an active quota/rate/auth issue.
    """
    items = (
        list(ranked)
        if ranked is not None
        else rank_coding_agents(service=service, installed=installed, chat_only=True)
    )
    if not items:
        return ""
    healthy = [c for c in items if c.healthy and c.auth_state != AUTH_SIGNED_OUT]
    troubled = [c for c in items if not c.healthy or c.auth_state == AUTH_SIGNED_OUT]
    if troubled_only and not any(not c.healthy for c in items):
        return ""
    best = items[0]
    parts = [f"[Coding agents, live] Auto-pick default: {_format_candidate_brief(best)}."]
    if healthy:
        parts.append("Healthy: " + ", ".join(_format_candidate_brief(c) for c in healthy[:5]) + ".")
    if troubled:
        parts.append(
            "Limited/unavailable: "
            + "; ".join(_format_candidate_brief(c) for c in troubled[:5])
            + "."
        )
    parts.append(
        "Omit cli/model on delegate coding_agent to auto-select the best healthy provider."
    )
    return " ".join(parts)


__all__ = [
    "AUTH_API_KEY",
    "AUTH_SELF_MANAGED",
    "AUTH_SIGNED_OUT",
    "AUTH_SUBSCRIPTION",
    "HEALTH_BLOCKED",
    "HEALTH_DEGRADED",
    "HEALTH_HEALTHY",
    "HEALTH_QUOTA_EXHAUSTED",
    "HEALTH_RATE_LIMITED",
    "CodingAgentCandidate",
    "ProviderAuth",
    "ProviderHealth",
    "UsageStats",
    "coding_agents_health_note",
    "coding_providers_summary",
    "collect_memory_preferences",
    "collect_usage",
    "probe_auth",
    "probe_health",
    "rank_coding_agents",
    "select_default_coding_agent",
    "select_default_model",
    "selection_scope",
]
