"""What the two-step limit card shows: which provider has allowance, on which account.

Pure rules first (ranking, honest readings, billing, ordering) so they are
tested without a network; the I/O wrappers at the bottom gather accounts and
usage and build the card's ``picker`` block and the preview of one provider.

Honesty rules (spec AC-06, AC-09): a reading older than the usage cache window
is shown as cached, never as live; a provider that publishes no usage says so
and is still choosable; a metered (API-key) provider shows its per-million rate
and no allowance bar.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Final

from dodaios.agent_usage import USAGE_TTL_S, AccountUsage, UsageWindow

log = logging.getLogger(__name__)

__all__ = [
    "AccountReading",
    "SideWindow",
    "best_account",
    "build_picker",
    "build_row",
    "current_account_id",
    "is_spent",
    "order_rows",
    "other_account",
    "preview_provider",
    "readings_for",
    "reading_state",
    "window_left",
]

#: A "short" window is the rolling session window or a daily one.
_SHORT_MAX_MINUTES: Final[int] = 24 * 60
_READING_ORDER: Final[dict[str, int]] = {"live": 0, "cached": 1}


@dataclass(frozen=True, slots=True)
class AccountReading:
    """One signed-in account of a provider and its latest usage (if any)."""

    account_id: str
    label: str
    usage: AccountUsage | None


@dataclass(frozen=True, slots=True)
class SideWindow:
    """What is left of one window, ready for the card."""

    left_pct: int
    resets_at: str | None
    severity: str

    def to_dict(self) -> dict[str, Any]:
        return {"left_pct": self.left_pct, "resets_at": self.resets_at, "severity": self.severity}


def _left(window: UsageWindow) -> int:
    return max(0, min(100, round(100.0 - float(window.percent))))


def _is_short(window: UsageWindow) -> bool:
    if window.kind == "session":
        return True
    return (
        window.kind == "other"
        and window.window_minutes is not None
        and window.window_minutes <= _SHORT_MAX_MINUTES
    )


def window_left(usage: AccountUsage | None, which: str) -> SideWindow | None:
    """The tightest ``short`` or ``weekly`` window of the account, or ``None``."""
    if usage is None or usage.status != "ok":
        return None
    if which == "short":
        pool = [w for w in usage.windows if _is_short(w)]
    else:
        pool = [w for w in usage.windows if w.kind == "weekly"]
    if not pool:
        return None
    tightest = min(pool, key=_left)
    return SideWindow(_left(tightest), tightest.resets_at, tightest.severity)


def is_spent(usage: AccountUsage | None) -> bool:
    """True when an account-wide window is fully used (a scoped one is not)."""
    if usage is None or usage.status != "ok":
        return False
    return any(w.kind != "weekly_scoped" and _left(w) <= 0 for w in usage.windows)


def reading_state(usage: AccountUsage | None, *, now: float | None = None) -> str:
    """``live`` · ``cached`` · ``not_reported`` · ``unavailable``."""
    if usage is None or usage.status in ("unavailable", "signed_out"):
        return "unavailable"
    if usage.status == "unsupported":
        return "not_reported"
    current = time.time() if now is None else now
    if usage.source == "cached":
        return "cached"
    if usage.as_of is not None and current - usage.as_of > USAGE_TTL_S:
        return "cached"
    return "live"


def _candidates(readings: list[AccountReading]) -> list[tuple[int, AccountReading]]:
    return [
        (index, r)
        for index, r in enumerate(readings)
        if r.usage is None or r.usage.status != "signed_out"
    ]


def _rank_key(index: int, reading: AccountReading) -> tuple[int, int, int, int, int]:
    short = window_left(reading.usage, "short")
    weekly = window_left(reading.usage, "weekly")
    return (
        1 if is_spent(reading.usage) else 0,
        0 if short is not None else 1,
        -(short.left_pct if short is not None else 0),
        -(weekly.left_pct if weekly is not None else -1),
        index,
    )


def best_account(readings: list[AccountReading]) -> tuple[AccountReading | None, int]:
    """The account a provider row shows and uses, and how many others exist.

    Order: an account that can still run, then a known short reading over an
    unknown one, then most short allowance left, then most weekly left, then
    the stable order the accounts were listed in.
    """
    pool = _candidates(readings)
    if not pool:
        return None, 0
    index, best = min(pool, key=lambda pair: _rank_key(*pair))
    del index
    return best, len(pool) - 1


def other_account(
    *, current_id: str, readings: list[AccountReading]
) -> AccountReading | None:
    """Another account of the spent provider that surely has allowance."""
    usable = [
        r
        for r in readings
        if r.account_id != current_id
        and r.usage is not None
        and r.usage.status == "ok"
        and not is_spent(r.usage)
    ]
    best, _ = best_account(usable)
    return best


def _rates(model: str) -> tuple[float, float] | None:
    from dodaios.brain.cost import resolve_rates

    try:
        return resolve_rates(model)
    except Exception:  # noqa: BLE001  # broad-except: an unknown price shows no rate, never a wrong one
        log.debug("limit picker: no rate for %s", model, exc_info=True)
        return None


def build_row(
    *,
    provider: str,
    label: str,
    runner: str,
    agent: str,
    keyless: bool,
    readings: list[AccountReading],
    now: float | None = None,
    default_model: str = "",
) -> dict[str, Any]:
    """One step-1 row: the best account's numbers, honest about their age."""
    current = time.time() if now is None else now
    if not agent and not keyless:
        rates = _rates(default_model) if default_model else None
        return {
            "provider": provider, "label": label, "runner": runner, "agent": agent,
            "billing": "metered",
            "rate": {"input": rates[0], "output": rates[1]} if rates else None,
            "account_id": "", "account_label": "", "extra_accounts": 0,
            "short": None, "weekly": None, "reading": "unavailable", "as_of": None,
            "spent": False, "pickable": True,
        }
    best, extra = best_account(readings)
    usage = best.usage if best is not None else None
    short = window_left(usage, "short")
    weekly = window_left(usage, "weekly")
    spent = is_spent(usage)
    return {
        "provider": provider, "label": label, "runner": runner, "agent": agent,
        "billing": "local" if keyless and not agent else "plan",
        "rate": None,
        "account_id": best.account_id if best is not None else "",
        "account_label": best.label if best is not None else "",
        "extra_accounts": extra,
        "short": short.to_dict() if short is not None else None,
        "weekly": weekly.to_dict() if weekly is not None else None,
        "reading": reading_state(usage, now=current),
        "as_of": usage.as_of if usage is not None else None,
        "spent": spent,
        "pickable": not spent,
    }


def order_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Live readings first, then cached, then unread; spent rows last."""

    def key(item: tuple[int, dict[str, Any]]) -> tuple[int, int, int]:
        index, row = item
        return (
            1 if row.get("spent") else 0,
            _READING_ORDER.get(str(row.get("reading") or ""), 2),
            index,
        )

    return [row for _, row in sorted(enumerate(rows), key=key)]


# ------------------------------------------------------------- the I/O half


def readings_for(platform: str, *, refresh: bool = False) -> list[AccountReading]:
    """Every account of ``platform`` with its latest usage reading.

    ``agent_accounts`` always offers the CLI's built-in login, so an empty
    list means the platform itself is unknown here. Usage failures stay
    inside :class:`AccountUsage` (``unavailable`` / ``signed_out`` /
    ``unsupported``); this wrapper never raises into the card.
    """
    try:
        from dodaios import agent_accounts, agent_usage

        accounts = agent_accounts.list_accounts(platform)
    except Exception:  # noqa: BLE001  # broad-except: no account store, no rows
        log.debug("limit picker: accounts of %s unreadable", platform, exc_info=True)
        return []
    if not accounts:
        return []
    try:
        usage = agent_usage.collect(accounts, refresh=refresh)
    except Exception:  # noqa: BLE001  # broad-except: a failed collect reads as unknown
        log.debug("limit picker: usage of %s unreadable", platform, exc_info=True)
        usage = {}
    return [
        AccountReading(account.id, account.label, usage.get(account.id))
        for account in accounts
    ]


def current_account_id(platform: str, session_account: str) -> str:
    """The account id the session's seat really is (``""`` = the active one)."""
    seat = (session_account or "").strip()
    if seat:
        return seat
    try:
        from dodaios import agent_accounts

        return agent_accounts.active_account(platform).id
    except Exception:  # noqa: BLE001  # broad-except: fall back to the stable built-in id
        return f"{platform}:default"


def _signed_out(readings: list[AccountReading]) -> bool:
    """Every account that can be judged is signed out (unknown stays pickable)."""
    judged = [r for r in readings if r.usage is not None and r.usage.status != "unsupported"]
    return bool(judged) and all(r.usage is not None and r.usage.status == "signed_out" for r in judged)


def _account_dict(reading: AccountReading, usage_state: str) -> dict[str, Any]:
    short = window_left(reading.usage, "short")
    weekly = window_left(reading.usage, "weekly")
    return {
        "account_id": reading.account_id,
        "account_label": reading.label,
        "reading": usage_state,
        "as_of": reading.usage.as_of if reading.usage is not None else None,
        "short": short.to_dict() if short is not None else None,
        "weekly": weekly.to_dict() if weekly is not None else None,
        "spent": is_spent(reading.usage),
    }


def build_picker(
    session: Any,
    *,
    provider: str,
    model: str,
    runner: str,
    refresh: bool = False,
) -> dict[str, Any]:
    """The ``limit_resume.picker`` block: the spent row, then every runnable row.

    Rows are honest about freshness (``live`` / ``cached`` / ``not_reported`` /
    ``unavailable``), spent rows stay visible but unpickable, and a provider
    whose every account is signed out is left out entirely — the card never
    starts a sign-in.
    """
    from dodaios.agent_chat import catalog

    spent_row_catalog = catalog.provider_row(provider)
    rows: list[dict[str, Any]] = []
    spent_readings: list[AccountReading] = []
    other: dict[str, Any] | None = None
    if spent_row_catalog is not None:
        platform = str(spent_row_catalog.agent or "")
        seat = str(getattr(session, "account_id", "") or "")
        if platform:
            spent_readings = readings_for(platform, refresh=refresh)
            current = current_account_id(platform, seat)
            spent = build_row(
                provider=spent_row_catalog.id,
                label=spent_row_catalog.label,
                runner=str(spent_row_catalog.runner),
                agent=platform,
                keyless=spent_row_catalog.keyless,
                readings=spent_readings,
                default_model=model,
            )
            spent["current"] = True
            alt = other_account(current_id=current, readings=spent_readings)
            if alt is not None:
                other = _account_dict(alt, reading_state(alt.usage))
            if not _signed_out(spent_readings):
                rows.append(spent)
        else:
            # An API-key row has no subscription accounts to rank; it is still
            # the spent seat, so the card keeps it as the first, spent row.
            spent = build_row(
                provider=spent_row_catalog.id,
                label=spent_row_catalog.label,
                runner=str(spent_row_catalog.runner),
                agent="",
                keyless=spent_row_catalog.keyless,
                readings=[],
                default_model=model,
            )
            spent.update({"current": True, "spent": True, "pickable": False})
            rows.append(spent)

    try:
        candidates = catalog.cli_rows()
    except Exception:  # noqa: BLE001  # broad-except: no catalog, no alternatives
        candidates = ()
    alternatives: list[dict[str, Any]] = []
    for row in candidates:
        if row.id == provider or not row.agent:
            continue
        try:
            runnable = catalog.offers("agent", row.id)
        except Exception:  # noqa: BLE001  # broad-except: an unverifiable seat is not offered
            runnable = False
        if not runnable:
            continue
        readings = readings_for(str(row.agent), refresh=refresh)
        if _signed_out(readings):
            continue
        built = build_row(
            provider=row.id,
            label=row.label,
            runner=str(row.runner),
            agent=str(row.agent),
            keyless=row.keyless,
            readings=readings,
            default_model=str(row.default_model or ""),
        )
        alternatives.append(built)
    providers = rows + order_rows(alternatives)
    return {
        "version": 1,
        "spent_provider": provider,
        "runner": runner,
        "model": model,
        "other_account": other,
        "providers": providers,
    }


def _preview_models(row: Any, current: str, offered: list[str], seat: str) -> list[dict[str, Any]]:
    """Step 2's model rows: peer-tier order, first free one suggested."""
    from dodaios.agent_chat import model_fallback as mf

    models: list[dict[str, Any]] = []
    suggested_done = False
    for model_id in mf.by_peer_tier(list(offered), current):
        until = mf.limited_until(str(row.runner), seat, model_id)
        limited = until is not None
        suggested = not limited and not suggested_done
        suggested_done = suggested_done or suggested
        models.append(
            {
                "id": model_id,
                "label": mf.model_label(model_id),
                "suggested": suggested,
                "limited": limited,
                "limited_until": mf.iso_utc(until) if until else "",
                "billing": "metered" if not row.keyless and not str(row.runner).endswith("-cli") else "included",
            }
        )
    return models


def _preview_window(usage: Any, which: str) -> dict[str, Any] | None:
    window = window_left(usage, which)
    if window is None:
        return None
    return (window or SideWindow(0, None, "normal")).to_dict()


def preview_provider(
    session: Any,
    picker: dict[str, Any],
    *,
    provider: str,
    account_id: str = "",
) -> dict[str, Any]:
    """Re-read one provider and return the account + models step 2 may offer.

    Read-only: it never moves the session. ``reason`` is ``ok`` or a typed
    failure the card can word (``unknown_provider``, ``signed_out``, ``spent``,
    ``unavailable``, ``no_models``).
    """
    from dodaios.agent_chat import catalog, limit_resume

    row = catalog.provider_row(provider)
    if row is None or not row.agent:
        return {"ok": False, "reason": "unknown_provider"}
    platform = str(row.agent)
    readings = readings_for(platform, refresh=True)
    if account_id:
        chosen = next((r for r in readings if r.account_id == account_id), None)
        if chosen is None:
            return {"ok": False, "reason": "unknown_account"}
    else:
        chosen, _extra = best_account(readings)
    if chosen is None:
        return {"ok": False, "reason": "signed_out"}
    if chosen.usage is not None and chosen.usage.status == "signed_out":
        return {"ok": False, "reason": "signed_out"}
    if is_spent(chosen.usage):
        return {"ok": False, "reason": "spent", "account_id": chosen.account_id}
    state = reading_state(chosen.usage)
    if state == "unavailable":
        return {"ok": False, "reason": "unavailable", "account_id": chosen.account_id}

    offered = limit_resume.offered_model_ids(session, row, account_id=chosen.account_id)
    if offered is None:
        return {"ok": False, "reason": "models_unavailable", "account_id": chosen.account_id}
    if not offered:
        return {"ok": False, "reason": "no_models", "account_id": chosen.account_id}

    current = str(getattr(session, "model", "") or picker.get("model") or "")
    return {
        "ok": True,
        "provider": provider,
        "provider_label": row.label,
        "account_id": chosen.account_id,
        "account_label": chosen.label,
        "reading": state,
        "as_of": chosen.usage.as_of if chosen.usage is not None else None,
        "short": _preview_window(chosen.usage, "short"),
        "weekly": _preview_window(chosen.usage, "weekly"),
        "models": _preview_models(row, current, list(offered), chosen.account_id),
    }
