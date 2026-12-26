"""REST routes for the Spend & Tokens section.

Endpoints::

    GET /api/costs/summary   Totals + every breakdown for a time range
    GET /api/costs/daily     One row per calendar day — the section's ledger
    GET /api/costs/entries   The individual line items behind those totals
    GET /api/costs/pricing   The rate card each seen model was priced with

Wired in by the WebServer in ``_build_app()``::

    from .costs_routes import router as costs_router
    app.include_router(costs_router)

There is no store to inject: the section is a read model over the databases
the rest of the app already writes (see ``dodaios/costs/``). The only state
here is a small in-process cache keyed on the sources' mtime, so repeatedly
switching a filter in the UI does not re-read three SQLite files each time.

Loopback-only (the server binds to 127.0.0.1) — no auth token needed.
"""
from __future__ import annotations

import logging
import sqlite3
import threading
import time
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field

from dodaios.core.swr_cache import SwrCache
from dodaios.costs import CostEntry, CostSources, build_report, collect_entries, default_sources
from dodaios.costs.aggregate import bucket_ms_for, day_bounds_ms, filter_entries, group_by_day
from dodaios.costs.model import ROLES, SURFACES

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/costs", tags=["costs"])

# Default exchange rate when jarvis.toml carries no [cost] section. The UI
# labels EUR as a conversion, never as a billed amount — providers bill USD.
_FALLBACK_EUR_PER_USD = 0.92

_DAY_MS = 24 * 60 * 60 * 1000

#: Grain the open end of a range snaps to, so the panels of one page load share
#: an entry-cache key. Matches ``_EntryCache._TTL_S`` — a finer grain would
#: expire the key before the cache does and defeat the point.
_RANGE_GRAIN_MS = 15_000


# ---------------------------------------------------------------------------
# Response models
# ---------------------------------------------------------------------------


class Bucket(BaseModel):
    key: str
    cost_usd: float
    tokens_in: int
    tokens_out: int
    tokens_cached: int
    tokens_total: int
    entries: int
    gap_tokens: int
    subscription_usd: float = 0.0
    chars: int = 0
    """Characters synthesised — only speech rows carry these two."""
    audio_ms: int = 0
    price_sources: list[str] = Field(default_factory=list)
    """How the bucket's rows were priced (free / derived / unknown / …)."""
    last_ts_ms: int
    cost_share: float
    token_share: float
    members: list[str] = Field(default_factory=list)
    breakdown: dict[str, float] = Field(default_factory=dict)
    """Cost per member of the bucket's second dimension (day → role, …)."""


class RefBucket(Bucket):
    label: str = ""
    surface: str = ""


class AgentBucket(Bucket):
    """One Dodaios agent's spend; ``key`` is its roster id (``jarvis`` = the lead)."""

    name: str = ""
    """The roster name; empty when the agent is no longer in the roster."""
    lead: bool = False
    archived: bool = False
    reread_tokens: int = 0
    fresh_tokens: int = 0
    reread_share: float = 0.0
    """Share of the agent's measured input that was re-read context (0 when unmeasured)."""


class Totals(BaseModel):
    cost_usd: float
    tokens_in: int
    tokens_out: int
    tokens_cached: int
    tokens_total: int
    entries: int
    gap_tokens: int
    """Tokens spent at a rate no price table knows — the accounting hole."""
    gap_entries: int
    free_tokens: int
    #: Of ``cost_usd``, the share a monthly seat covered — priced as the API
    #: would have, but no invoice carries it.
    subscription_usd: float = 0.0
    """Tokens on local engines, subscription seats or ``:free`` models."""
    estimated_usd: float
    """Share of ``cost_usd`` this section re-derived rather than read back."""
    first_ts_ms: int
    last_ts_ms: int


class ModelRow(BaseModel):
    model: str
    provider: str
    price_sources: list[str]
    tokens_total: int


class Facets(BaseModel):
    """Filter options, always built from the UNfiltered range.

    A filter that removes its own options is a dead end — picking a provider
    must never make the other providers disappear from the picker.
    """

    providers: list[str]
    models: list[str]
    roles: list[str]
    surfaces: list[str]


class Currency(BaseModel):
    eur_per_usd: float
    source: str
    """``config`` when jarvis.toml set a rate, ``default`` otherwise."""


class IndexStatus(BaseModel):
    """How far the coding-CLI index has read the transcripts on disk.

    The section renders from the index, and the index fills in over many
    background runs — on a first start, after an account is added, after a
    reader's rule changes. While ``complete`` is false the coding-CLI share
    of every number on the page is still rising, and the page has to say so:
    two screenshots taken a minute apart during such a catch-up showed
    $8 000 and $12 300 for the same month and read as money gone missing
    (2026-08-27).
    """

    files_known: int
    files_indexed: int
    files_pending: int
    bytes_pending: int
    turns: int
    complete: bool


class CostSummary(BaseModel):
    since_ms: int
    until_ms: int
    bucket: str
    """``day`` or ``hour`` — the granularity of ``series``."""
    totals: Totals
    by_provider: list[Bucket]
    by_model: list[Bucket]
    by_role: list[Bucket]
    by_surface: list[Bucket]
    by_agent: list[AgentBucket] = Field(default_factory=list)
    """Spend per Dodaios agent, the lead included; unowned work left out."""
    series: list[Bucket]
    top_refs: list[RefBucket]
    models: list[ModelRow]
    refs_total: int = 0
    facets: Facets
    currency: Currency
    sources_present: list[str]
    """Which stores actually existed — an empty section is explainable."""
    index: IndexStatus
    """Whether the coding-CLI numbers are final yet, and how far they are."""


class DayRow(BaseModel):
    """One calendar day of spend, already broken down.

    The section shows ONE of these per day rather than one row per session:
    a session row carries the timestamp of its FIRST call, so a long morning
    run sorts below a short one started later and the day's real work reads
    as if it never happened. A day has no such ambiguity.
    """

    date: str
    """Local ``YYYY-MM-DD`` — the day as the person's own clock drew it."""
    since_ms: int
    until_ms: int
    totals: Totals
    by_model: list[Bucket]
    by_provider: list[Bucket]
    by_role: list[Bucket]
    by_surface: list[Bucket]


class DailyLedger(BaseModel):
    days: list[DayRow]
    currency: Currency


class EntryRow(BaseModel):
    ts_ms: int
    surface: str
    role: str
    provider: str
    model: str
    tokens_in: int
    tokens_out: int
    tokens_cached: int
    tokens_total: int
    cost_usd: float
    price_source: str
    ref_id: str
    label: str
    agent: str = ""


class EntriesPage(BaseModel):
    items: list[EntryRow]
    total: int
    limit: int
    offset: int


class RateRow(BaseModel):
    model: str
    input_usd_per_mtok: float | None
    output_usd_per_mtok: float | None
    audio_input_usd_per_mtok: float | None = None
    audio_output_usd_per_mtok: float | None = None
    known: bool


class PricingResponse(BaseModel):
    rates: list[RateRow]
    currency: Currency


# ---------------------------------------------------------------------------
# Entry cache — three SQLite reads per request would be wasteful, not wrong
# ---------------------------------------------------------------------------


class _EntryCache:
    """SWR cache for collected entries keyed on (data dir, source mtime, range bucket).

    A live voice turn or DB write moves ``newest_mtime()``, so new data is
    read synchronously; once warm, switching panels or crossing TTL never
    stalls the UI (stale entries are served immediately and refreshed off-path).
    """

    _STALE_S = 35.0
    _EXPIRE_S = 600.0

    def __init__(self) -> None:
        self._swr: SwrCache[tuple[Any, ...], list[CostEntry]] = SwrCache(
            maxsize=16, name="costs-entries"
        )
        self._last_key: tuple[Any, ...] | None = None

    @property
    def _key(self) -> tuple[Any, ...] | None:
        return self._last_key

    @_key.setter
    def _key(self, value: tuple[Any, ...] | None) -> None:
        self._last_key = value
        if value is None:
            self._swr.invalidate()

    def get(
        self,
        sources: CostSources,
        since_ms: int,
        until_ms: int,
        *,
        range_key: tuple[Any, ...] | None = None,
    ) -> list[CostEntry]:
        key = (
            str(sources.sessions_db),
            round(sources.newest_mtime(), 3),
            range_key if range_key is not None else ("bounds", since_ms, until_ms),
            id(collect_entries),
        )

        def _compute() -> list[CostEntry]:
            # The coding-CLI source pre-aggregates, so it has to know the grain
            # the report will draw at before it reads a row.
            return collect_entries(
                sources,
                since_ms=since_ms,
                until_ms=until_ms,
                bucket_ms=bucket_ms_for(since_ms, until_ms),
            )

        entries = self._swr.get_or_compute(
            key,
            _compute,
            stale_after_s=self._STALE_S,
            hard_expire_s=self._EXPIRE_S,
        )
        self._last_key = key
        # Armed only after the read: the scanner walks the same gigabytes this
        # request just read, and starting it first makes the page wait behind
        # its own background job.
        _refresher.nudge(sources.cli_index_dir)
        return entries


_cache = _EntryCache()


# ---------------------------------------------------------------------------
# The coding-CLI index — kept current in the background, never in a request
# ---------------------------------------------------------------------------


class _IndexRefresher:
    """Nudges :mod:`dodaios.costs.cli_usage_index` forward on its own thread.

    Reading a vendor transcript is seconds of I/O on gigabytes, so it can
    never happen while a request waits. Instead every summary request asks
    this to run, and it does so one thread at a time, reporting whatever it
    managed. The section always renders from what the index already has; a
    first run on a busy machine simply fills in over the next few refreshes
    rather than blocking the page (AP-26: nothing here starts at import or
    at boot either — the first request arms it).

    Cadence: once a minute when the last run reached the end of every
    transcript, every few seconds while it did not. A catch-up — a first
    start, a new account, a re-read after a rule change — is nine gigabytes
    on the reference machine; at one twenty-second run per minute that is a
    third of the wall clock spent reading and hours of a page that says less
    than the truth. Running back to back while there is tail to read cuts
    that to the read time itself, and the summary names the state meanwhile.
    """

    _MIN_GAP_S = 60.0
    # A three-second gap after a twenty-second read is an 87 % duty cycle: on a
    # machine whose transcripts outgrow one catch-up pass the scanner never
    # leaves this mode, and it holds the disk the whole app reads from. Equal
    # gap and budget halve that while still reading far faster than transcripts
    # are written; the badge keeps saying how much is left.
    _CATCH_UP_GAP_S = 20.0
    _BUDGET_S = 20.0

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._running = False
        self._last = 0.0
        self._complete = False

    def nudge(self, data_dir: Path | None) -> None:
        now = time.monotonic()
        with self._lock:
            gap = self._MIN_GAP_S if self._complete else self._CATCH_UP_GAP_S
            if self._running or (self._last and now - self._last < gap):
                return
            self._running = True
        threading.Thread(
            target=self._run, args=(data_dir,), name="cli-usage-index", daemon=True
        ).start()

    def _run(self, data_dir: Path | None) -> None:
        complete = False
        try:
            from dodaios.costs.cli_usage_index import refresh

            result = refresh(data_dir=data_dir, deadline_s=self._BUDGET_S)
            complete = result.complete
            if result.turns_added:
                log.debug(
                    "cli usage index: +%d turns from %d files",
                    result.turns_added,
                    result.files_scanned,
                )
        except Exception as exc:  # noqa: BLE001 — a background index must never
            # take the section down with it; the report just stays as current
            # as the last successful run.
            log.warning("cli usage index: refresh failed (%s)", exc)
        finally:
            with self._lock:
                self._running = False
                self._last = time.monotonic()
                self._complete = complete


_refresher = _IndexRefresher()


class _IndexStatusCache:
    """``index_state`` walks the transcript folders (a few thousand ``stat``
    calls); the summary is polled every 30 s and re-requested on every filter
    click, so the walk is shared via stale-while-revalidate rather than
    blocking cold or expired requests."""

    _TTL_S = 45.0
    _COLD_WAIT_S = 0.05

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._key: str | None = None
        self._value: IndexStatus | None = None
        self._at = 0.0
        self._refreshing: set[str] = set()
        self._events: dict[str, threading.Event] = {}

    def _start_refresh(self, key: str, data_dir: Path | None) -> tuple[threading.Event, bool]:
        with self._lock:
            ev = self._events.get(key)
            if key in self._refreshing and ev is not None:
                return ev, False
            self._refreshing.add(key)
            ev = threading.Event()
            self._events[key] = ev

        def _worker() -> None:
            try:
                value = _index_status(data_dir)
                with self._lock:
                    self._key = key
                    self._value = value
                    self._at = time.monotonic()
            finally:
                with self._lock:
                    self._refreshing.discard(key)
                ev.set()

        threading.Thread(target=_worker, name="cli-index-status", daemon=True).start()
        return ev, True

    def get(self, data_dir: Path | None) -> IndexStatus:
        key = str(data_dir)
        now = time.monotonic()
        with self._lock:
            if self._value is not None and self._key == key:
                stale = (now - self._at) >= self._TTL_S
                cached = self._value
            else:
                stale = True
                cached = None
        if cached is not None:
            if stale:
                self._start_refresh(key, data_dir)
            return cached
        ev, started_now = self._start_refresh(key, data_dir)
        if started_now:
            ev.wait(timeout=self._COLD_WAIT_S)
            with self._lock:
                if self._value is not None and self._key == key:
                    return self._value
        return IndexStatus(
            files_known=0, files_indexed=0, files_pending=0, bytes_pending=0, turns=0,
            complete=True,
        )


def _index_status(data_dir: Path | None) -> IndexStatus:
    try:
        from dodaios.costs.cli_usage_index import index_state

        state = index_state(data_dir=data_dir)
    except Exception as exc:  # noqa: BLE001 — a status badge must never 500 the page
        log.warning("cli usage index: state unavailable (%s)", exc)
        return IndexStatus(
            files_known=0, files_indexed=0, files_pending=0, bytes_pending=0, turns=0,
            complete=True,
        )
    return IndexStatus(
        files_known=state.files_known,
        files_indexed=state.files_indexed,
        files_pending=state.files_pending,
        bytes_pending=state.bytes_pending,
        turns=state.turns,
        complete=state.complete,
    )


_index_status_cache = _IndexStatusCache()




# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _sources(request: Request) -> CostSources:
    """Point the read model at the data dir this instance actually uses."""
    cfg = getattr(request.app.state, "config", None)
    data_dir = getattr(getattr(cfg, "memory", None), "data_dir", None)
    return default_sources(Path(data_dir) if data_dir else None)


_CURRENCY_LOCK = threading.Lock()
_CURRENCY_CACHE: tuple[Path, tuple[int, int] | None, Currency] | None = None


def _currency() -> Currency:
    """Read ``[cost].eur_per_usd`` from the active config file (stat-cached)."""
    global _CURRENCY_CACHE
    try:
        import tomllib

        from dodaios.core.config import resolve_config_path

        path = resolve_config_path()
        try:
            st = path.stat()
            fid: tuple[int, int] | None = (st.st_mtime_ns, st.st_size)
        except OSError:  # absent config file uses default exchange rate
            fid = None
        with _CURRENCY_LOCK:
            if (
                _CURRENCY_CACHE is not None
                and _CURRENCY_CACHE[0] == path
                and _CURRENCY_CACHE[1] == fid
            ):
                return _CURRENCY_CACHE[2]
        result = Currency(eur_per_usd=_FALLBACK_EUR_PER_USD, source="default")
        if fid is not None:
            data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
            raw = data.get("cost", {}).get("eur_per_usd")
            if isinstance(raw, int | float) and raw > 0:
                result = Currency(eur_per_usd=float(raw), source="config")
        with _CURRENCY_LOCK:
            _CURRENCY_CACHE = (path, fid, result)
        return result
    except (OSError, ValueError) as exc:
        # A malformed config must not take the section down; the fallback
        # rate is clearly labelled as such in the response.
        log.debug("costs: exchange rate not readable from config (%s)", exc)
    return Currency(eur_per_usd=_FALLBACK_EUR_PER_USD, source="default")


def _range(days: int, since_ms: int | None, until_ms: int | None) -> tuple[int, int]:
    """Explicit bounds win; otherwise the last ``days`` days up to now.

    ``days=0`` means "everything ever recorded" — the section is also a
    lifetime ledger, not only a rolling window.

    The open end is snapped to the entry cache's own grain. At millisecond
    resolution every request carried a different "now" into the cache key, so
    the cache could never hit and the four panels of one page each re-read the
    stores. Only the end moves; the window keeps its exact width, so the chart
    draws at the same grain either way.
    """
    now = int(time.time() * 1000) // _RANGE_GRAIN_MS * _RANGE_GRAIN_MS
    end = until_ms if until_ms is not None else now
    if since_ms is not None:
        return since_ms, end
    if days <= 0:
        return 0, end
    return end - days * _DAY_MS, end


_FACETS_LOCK = threading.Lock()
_FACETS_CACHE: tuple[int, Facets] | None = None


def _range_key(
    days: int, since_ms: int | None, until_ms: int | None, start: int, end: int
) -> tuple[Any, ...]:
    if since_ms is None and until_ms is None:
        return ("days", days)
    return ("bounds", start, end)


def _facets(entries: list[CostEntry]) -> Facets:
    global _FACETS_CACHE
    eid = id(entries)
    with _FACETS_LOCK:
        if _FACETS_CACHE is not None and _FACETS_CACHE[0] == eid:
            return _FACETS_CACHE[1]
    providers = sorted({e.provider for e in entries if e.provider})
    models = sorted({e.model for e in entries if e.model})
    roles = [r for r in ROLES if any(e.role == r for e in entries)]
    surfaces = [s for s in SURFACES if any(e.surface == s for e in entries)]
    res = Facets(providers=providers, models=models, roles=roles, surfaces=surfaces)
    with _FACETS_LOCK:
        _FACETS_CACHE = (eid, res)
    return res


_ROSTER_LOCK = threading.Lock()
_ROSTER_CACHE: dict[Path, tuple[tuple[int, int, int, int], dict[str, tuple[str, str]]]] = {}


def _stat_pair(path: Path) -> tuple[int, int]:
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:  # missing db or wal file has zero signature
        return (0, 0)


def _agent_roster(data_dir: Path | None) -> dict[str, tuple[str, str]]:
    """``agent_id -> (name, state)`` from the society roster, read-only (stat-cached)."""
    if data_dir is None:
        return {}
    path = Path(data_dir) / "society.db"
    db_stat = _stat_pair(path)
    if db_stat == (0, 0):
        return {}
    wal_stat = _stat_pair(Path(f"{path}-wal"))
    sig = (db_stat[0], db_stat[1], wal_stat[0], wal_stat[1])
    with _ROSTER_LOCK:
        cached = _ROSTER_CACHE.get(path)
        if cached is not None and cached[0] == sig:
            return cached[1]
    try:
        conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=1.0)
    except sqlite3.Error as exc:
        log.debug("costs: agent roster not openable, agents stay unnamed (%s)", exc)
        return {}
    try:
        rows = conn.execute("SELECT agent_id, name, state FROM society_agents").fetchall()
    except sqlite3.Error as exc:
        log.debug("costs: agent roster not readable (%s)", exc)
        return {}
    finally:
        conn.close()
    roster = {str(r[0]): (str(r[1] or ""), str(r[2] or "")) for r in rows}
    with _ROSTER_LOCK:
        if len(_ROSTER_CACHE) >= 8:
            _ROSTER_CACHE.clear()
        _ROSTER_CACHE[path] = (sig, roster)
    return roster


def _with_agent_names(rows: list[dict[str, Any]], data_dir: Path | None) -> list[dict[str, Any]]:
    from dodaios.costs.model import LEAD_AGENT

    roster = _agent_roster(data_dir) if rows else {}
    out: list[dict[str, Any]] = []
    for row in rows:
        name, state = roster.get(row["key"], ("", ""))
        out.append(
            {
                **row,
                "name": name,
                "lead": row["key"] == LEAD_AGENT,
                "archived": state == "archived",
            }
        )
    return out


def _split(values: list[str] | None) -> set[str]:
    """Accept both repeated params and one comma-separated value."""
    out: set[str] = set()
    for raw in values or []:
        out.update(part.strip() for part in raw.split(",") if part.strip())
    return out


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


def _load_filtered_entries(
    request: Request,
    days: int,
    since_ms: int | None,
    until_ms: int | None,
    provider: list[str] | None,
    model: list[str] | None,
    role: list[str] | None,
    surface: list[str] | None,
    ref: list[str] | None,
    agent: list[str] | None,
    billing: str,
    search: str,
) -> tuple[CostSources, int, int, list[CostEntry], list[CostEntry]]:
    sources = _sources(request)
    start, end = _range(days, since_ms, until_ms)
    entries = _cache.get(
        sources, start, end, range_key=_range_key(days, since_ms, until_ms, start, end)
    )
    selected = filter_entries(
        entries,
        providers=_split(provider),
        models=_split(model),
        roles=_split(role),
        surfaces=_split(surface),
        refs=_split(ref),
        agents=_split(agent),
        search=search,
        billing=billing,
    )
    return sources, start, end, entries, selected


@router.get("/summary", response_model=CostSummary, summary="Spend and token totals")
def get_summary(
    request: Request,
    days: Annotated[int, Query(ge=0, le=3650)] = 30,
    since_ms: Annotated[int | None, Query(ge=0)] = None,
    until_ms: Annotated[int | None, Query(ge=0)] = None,
    provider: Annotated[list[str] | None, Query()] = None,
    model: Annotated[list[str] | None, Query()] = None,
    role: Annotated[list[str] | None, Query()] = None,
    surface: Annotated[list[str] | None, Query()] = None,
    ref: Annotated[list[str] | None, Query()] = None,
    agent: Annotated[list[str] | None, Query()] = None,
    billing: Annotated[str, Query(pattern="^(all|billed|subscription)$")] = "all",
    search: str = "",
    top: Annotated[int, Query(ge=1, le=100)] = 12,
) -> CostSummary:
    """Every breakdown of what the app spent: by provider, model, role, day.

    ``days=0`` reports everything ever recorded. Filters narrow the numbers
    but never the filter options themselves.
    """
    sources, start, end, entries, selected = _load_filtered_entries(
        request, days, since_ms, until_ms, provider, model, role, surface, ref, agent, billing, search
    )
    report = build_report(selected, since_ms=start, until_ms=end, top_n=top)
    payload = report.to_dict()
    payload["by_agent"] = _with_agent_names(payload["by_agent"], sources.cli_index_dir)
    payload["facets"] = _facets(entries).model_dump()
    payload["currency"] = _currency().model_dump()
    payload["sources_present"] = [p.name for p in sources.existing()]
    payload["index"] = _index_status_cache.get(sources.cli_index_dir).model_dump()
    return CostSummary.model_validate(payload)


# How many rows a day keeps of each dimension. A day is read at a glance —
# the models are what people scan (which one did the work), so it keeps more
# of them; providers and areas are a handful anyway.
_DAY_TOP_MODELS = 12
_DAY_TOP_PROVIDERS = 8


@router.get("/daily", response_model=DailyLedger, summary="One row per calendar day")
def get_daily(
    request: Request,
    days: Annotated[int, Query(ge=0, le=3650)] = 30,
    since_ms: Annotated[int | None, Query(ge=0)] = None,
    until_ms: Annotated[int | None, Query(ge=0)] = None,
    provider: Annotated[list[str] | None, Query()] = None,
    model: Annotated[list[str] | None, Query()] = None,
    role: Annotated[list[str] | None, Query()] = None,
    surface: Annotated[list[str] | None, Query()] = None,
    ref: Annotated[list[str] | None, Query()] = None,
    agent: Annotated[list[str] | None, Query()] = None,
    billing: Annotated[str, Query(pattern="^(all|billed|subscription)$")] = "all",
    search: str = "",
) -> DailyLedger:
    """The daily ledger: one entry per day, newest first.

    Every source feeds it — an API-billed voice turn, a mission worker and a
    coding CLI on a monthly seat all land in the same day. Nothing here is
    vendor-specific: the day names whichever models it actually saw.

    The per-day breakdowns come from :func:`build_report` over that day's own
    rows, so a day's numbers are computed exactly the way the section's
    headline numbers are and cannot drift from them.
    """
    _, _, _, _, entries = _load_filtered_entries(
        request, days, since_ms, until_ms, provider, model, role, surface, ref, agent, billing, search
    )
    rows: list[DayRow] = []
    for key, day_entries in group_by_day(entries):
        day_start, day_end = day_bounds_ms(key)
        # ``build_report`` reads first/last from the ends of the list, and the
        # collector concatenates one source after another rather than merging
        # them, so a day has to be put in order before it can say when it
        # started and when it stopped.
        day_entries.sort(key=lambda e: e.ts_ms)
        report = build_report(
            day_entries,
            since_ms=day_start,
            until_ms=day_end,
            top_n=_DAY_TOP_MODELS,
        )
        rows.append(
            DayRow(
                date=key,
                since_ms=day_start,
                until_ms=day_end,
                totals=Totals.model_validate(report.totals),
                by_model=[Bucket.model_validate(b) for b in report.by_model],
                by_provider=[
                    Bucket.model_validate(b) for b in report.by_provider[:_DAY_TOP_PROVIDERS]
                ],
                by_role=[Bucket.model_validate(b) for b in report.by_role],
                by_surface=[Bucket.model_validate(b) for b in report.by_surface],
            )
        )
    return DailyLedger(days=rows, currency=_currency())


@router.get("/entries", response_model=EntriesPage, summary="Individual spend line items")
def get_entries(
    request: Request,
    days: Annotated[int, Query(ge=0, le=3650)] = 30,
    since_ms: Annotated[int | None, Query(ge=0)] = None,
    until_ms: Annotated[int | None, Query(ge=0)] = None,
    provider: Annotated[list[str] | None, Query()] = None,
    model: Annotated[list[str] | None, Query()] = None,
    role: Annotated[list[str] | None, Query()] = None,
    surface: Annotated[list[str] | None, Query()] = None,
    ref: Annotated[list[str] | None, Query()] = None,
    agent: Annotated[list[str] | None, Query()] = None,
    billing: Annotated[str, Query(pattern="^(all|billed|subscription)$")] = "all",
    search: str = "",
    sort: Annotated[str, Query(pattern="^(recent|cost|tokens)$")] = "recent",
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> EntriesPage:
    """The rows behind the totals — one per model call, newest first."""
    _, _, _, _, entries = _load_filtered_entries(
        request, days, since_ms, until_ms, provider, model, role, surface, ref, agent, billing, search
    )
    if sort == "cost":
        entries = sorted(entries, key=lambda e: -e.cost_usd)
    elif sort == "tokens":
        entries = sorted(entries, key=lambda e: -e.tokens_total)
    else:
        entries = sorted(entries, key=lambda e: -e.ts_ms)
    page = entries[offset : offset + limit]
    return EntriesPage(
        items=[EntryRow.model_validate(e.to_dict()) for e in page],
        total=len(entries),
        limit=limit,
        offset=offset,
    )


@router.get("/pricing", response_model=PricingResponse, summary="Rate card per model")
def get_pricing(
    request: Request,
    days: Annotated[int, Query(ge=0, le=3650)] = 30,
) -> PricingResponse:
    """What each model seen in the range is priced at, per million tokens.

    A model with ``known=false`` is why a ``gap_tokens`` number is not zero:
    it was used, and neither the built-in table nor the provider feed has a
    rate for it.
    """
    from dodaios.brain.cost import REALTIME_AUDIO_PRICING_USD_PER_MTOK, resolve_rates

    sources = _sources(request)
    start, end = _range(days, None, None)
    # A row without a model id is exactly what makes gap_tokens non-zero,
    # so it is listed by its provider rather than silently dropped.
    seen = {
        e.model or f"({e.provider} — no model recorded)"
        for e in _cache.get(sources, start, end, range_key=("days", days))
    }
    rows: list[RateRow] = []
    for name in sorted(seen):
        rates = resolve_rates(name)
        audio = REALTIME_AUDIO_PRICING_USD_PER_MTOK.get(name)
        rows.append(
            RateRow(
                model=name,
                input_usd_per_mtok=rates[0] if rates else None,
                output_usd_per_mtok=rates[1] if rates else None,
                audio_input_usd_per_mtok=audio[0] if audio else None,
                audio_output_usd_per_mtok=audio[1] if audio else None,
                known=rates is not None or audio is not None,
            )
        )
    return PricingResponse(rates=rows, currency=_currency())


@router.get("/agent-score", summary="User-weighted lifetime score of the lead")
async def get_agent_score(
    request: Request,
    weeks: Annotated[int, Query(ge=1, le=520)] = 26,
) -> dict[str, Any]:
    """The compact report behind the score card (``dodaios.evals.agent_score``).

    Read-only over the chat store and ``eval-results/``; calls no model.
    ``windows`` is trimmed to the latest ``weeks`` weeks.
    """
    import asyncio

    from dodaios.core.paths import repo_root, user_data_dir
    from dodaios.evals.agent_score import build_report, load_config
    from dodaios.trust.audit import audit_log

    sources = _sources(request)
    if sources.agent_chat_db is None:
        return {"turns": 0, "windows": [], "lifetime": None, "latest_window": None}
    cfg = load_config(user_data_dir() / "agent_score.json")
    since = int((time.time() - weeks * 7 * 86400) * 1000)
    report = await asyncio.to_thread(
        build_report,
        sources.agent_chat_db,
        repo_root() / "eval-results",
        cfg,
        since_ms=since,
        audit=audit_log(),
    )
    return report
