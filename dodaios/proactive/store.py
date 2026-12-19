"""Durable SQLite WAL store for proactive ledger, feedback posteriors, and queues."""

from __future__ import annotations

import json
import logging
import math
import os
import sqlite3
import threading
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, Final

from dodaios.proactive.models import FEEDBACK_OUTCOMES, InsightCandidate, ProactiveInsight

log = logging.getLogger(__name__)

PRIOR_ALPHA: Final[float] = 2.0
PRIOR_BETA: Final[float] = 2.0
DISCOUNT_GAMMA: Final[float] = 0.94
PARAM_FLOOR: Final[float] = 0.5
SHRINKAGE_LAMBDA: Final[float] = 2.0
LCB_Z: Final[float] = 0.15
BACKOFF_BASE_MS: Final[int] = 24 * 3600 * 1000
BACKOFF_MAX_EXP: Final[int] = 5
SNOOZE_EWMA_KEEP: Final[float] = 0.85
SNOOZE_EWMA_WEIGHT: Final[float] = 0.15
SNOOZE_EWMA_TARGET: Final[float] = 0.25
IGNORE_STREAK_FOR_BACKOFF: Final[int] = 3
DISMISSED_COOLDOWN_MS: Final[int] = 12 * 3600 * 1000
NOT_USEFUL_COOLDOWN_MS: Final[int] = 7 * 24 * 3600 * 1000
ACTIVE_CHANGE_COOLDOWN_MS: Final[int] = 30 * 60 * 1000

_DELTA_BETA: Final[dict[str, float]] = {
    "dismissed": 1.0,
    "not_useful": 1.5,
    "less_like_this": 2.0,
    "ignored_expired": 0.50,
}

_SCHEMA: Final[str] = """
CREATE TABLE IF NOT EXISTS insight_ledger (
    insight_id TEXT PRIMARY KEY,
    detector_id TEXT NOT NULL,
    category TEXT NOT NULL,
    topic TEXT NOT NULL,
    urgency TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    material_state_hash TEXT NOT NULL,
    resurface_seq INTEGER NOT NULL DEFAULT 0,
    sources_json TEXT NOT NULL DEFAULT '[]',
    source_sig TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'emitted',
    emitted_ms INTEGER NOT NULL,
    local_day TEXT NOT NULL,
    expires_ms INTEGER NOT NULL DEFAULT 0,
    snooze_until_ms INTEGER NOT NULL DEFAULT 0,
    resolved_ms INTEGER NOT NULL DEFAULT 0,
    outcome TEXT NOT NULL DEFAULT '',
    option_id TEXT NOT NULL DEFAULT '',
    option_label TEXT NOT NULL DEFAULT '',
    undo_snapshot_json TEXT NOT NULL DEFAULT '',
    UNIQUE(fingerprint, material_state_hash, resurface_seq)
);
CREATE INDEX IF NOT EXISTS idx_ledger_fp_time ON insight_ledger (fingerprint, emitted_ms DESC);
CREATE INDEX IF NOT EXISTS idx_ledger_cat_time ON insight_ledger (category, emitted_ms DESC);
CREATE INDEX IF NOT EXISTS idx_ledger_day ON insight_ledger (local_day);
CREATE INDEX IF NOT EXISTS idx_ledger_state_exp ON insight_ledger (state, expires_ms);

CREATE TABLE IF NOT EXISTS category_stats (
    category TEXT NOT NULL,
    source_sig TEXT NOT NULL,
    alpha REAL NOT NULL DEFAULT 2.0,
    beta REAL NOT NULL DEFAULT 2.0,
    obs_count INTEGER NOT NULL DEFAULT 0,
    reject_streak INTEGER NOT NULL DEFAULT 0,
    ignore_streak INTEGER NOT NULL DEFAULT 0,
    backoff_until_ms INTEGER NOT NULL DEFAULT 0,
    muted INTEGER NOT NULL DEFAULT 0,
    updated_ms INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (category, source_sig)
);

CREATE TABLE IF NOT EXISTS hourly_timing (
    hour INTEGER PRIMARY KEY,
    snooze_cost REAL NOT NULL DEFAULT 0.0,
    snooze_count INTEGER NOT NULL DEFAULT 0,
    act_count INTEGER NOT NULL DEFAULT 0,
    updated_ms INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS digest_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fingerprint TEXT NOT NULL UNIQUE,
    detector_id TEXT NOT NULL,
    category TEXT NOT NULL,
    topic TEXT NOT NULL,
    summary_text TEXT NOT NULL,
    candidate_json TEXT NOT NULL DEFAULT '{}',
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS deferred_queue (
    fingerprint TEXT PRIMARY KEY,
    detector_id TEXT NOT NULL,
    category TEXT NOT NULL,
    material_state_hash TEXT NOT NULL,
    defer_until_ms INTEGER NOT NULL,
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_deferred_until ON deferred_queue (defer_until_ms);

CREATE TABLE IF NOT EXISTS scan_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_ms INTEGER NOT NULL DEFAULT 0
);
"""


@dataclass(frozen=True, slots=True)
class _StatsRow:
    category: str
    source_sig: str
    alpha: float = PRIOR_ALPHA
    beta: float = PRIOR_BETA
    obs_count: int = 0
    reject_streak: int = 0
    ignore_streak: int = 0
    backoff_until_ms: int = 0
    muted: int = 0
    updated_ms: int = 0
    existed: bool = False


def _default_db_path() -> Path:
    env_dir = os.environ.get("JARVIS_DATA_DIR", "").strip()
    if env_dir:
        return Path(env_dir) / "proactive.db"
    from dodaios.core.paths import user_data_dir

    return user_data_dir() / "proactive.db"


def _source_sig(sources: tuple[str, ...] | list[str]) -> str:
    return "+".join(sorted({str(s).strip() for s in sources if str(s).strip()}))


def _backoff_ms(now_ms: int, reject_streak: int) -> int:
    exp = min(max(reject_streak - 1, 0), BACKOFF_MAX_EXP)
    return now_ms + BACKOFF_BASE_MS * (2**exp)


def _compute_lcb(alpha: float, beta: float) -> float:
    total = alpha + beta
    if total <= 0.0:
        return 0.5
    mean = alpha / total
    variance = (alpha * beta) / ((total * total) * (total + 1.0))
    return max(0.05, min(0.95, mean - LCB_Z * math.sqrt(max(0.0, variance))))


def _apply_stats_outcome(row: _StatsRow, outcome: str, now_ms: int) -> _StatsRow:
    if outcome == "snoozed":
        return replace(row, ignore_streak=0, updated_ms=now_ms, existed=True)
    if outcome == "acted":
        return replace(
            row,
            alpha=max(PARAM_FLOOR, DISCOUNT_GAMMA * row.alpha + 1.0),
            beta=max(PARAM_FLOOR, DISCOUNT_GAMMA * row.beta),
            obs_count=row.obs_count + 1,
            reject_streak=0,
            ignore_streak=0,
            backoff_until_ms=0,
            muted=0,
            updated_ms=now_ms,
            existed=True,
        )
    alpha = max(PARAM_FLOOR, DISCOUNT_GAMMA * row.alpha)
    beta = max(PARAM_FLOOR, DISCOUNT_GAMMA * row.beta + _DELTA_BETA[outcome])
    reject_streak, ignore_streak = row.reject_streak, row.ignore_streak
    backoff_until_ms, muted = row.backoff_until_ms, row.muted
    if outcome == "ignored_expired":
        ignore_streak += 1
        if ignore_streak >= IGNORE_STREAK_FOR_BACKOFF:
            reject_streak += 1
            ignore_streak = 0
            backoff_until_ms = max(backoff_until_ms, _backoff_ms(now_ms, reject_streak))
    else:
        reject_streak += 1
        ignore_streak = 0
        backoff_until_ms = max(backoff_until_ms, _backoff_ms(now_ms, reject_streak))
        if outcome == "less_like_this":
            muted = 1
    return replace(
        row,
        alpha=alpha,
        beta=beta,
        obs_count=row.obs_count + 1,
        reject_streak=reject_streak,
        ignore_streak=ignore_streak,
        backoff_until_ms=backoff_until_ms,
        muted=muted,
        updated_ms=now_ms,
        existed=True,
    )


class ProactiveStore:
    """Thread-safe SQLite WAL persistence for proactive insights and learning."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        resolved = _default_db_path() if db_path is None else Path(str(db_path))
        self._path = ":memory:" if str(db_path) == ":memory:" else str(resolved)
        if self._path != ":memory:":
            Path(self._path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self._path, timeout=5.0, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA busy_timeout=5000")
            if self._path != ":memory:":
                self._conn.execute("PRAGMA journal_mode=WAL")
                self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ------------------------------------------------------------------ meta

    def get_meta(self, key: str, default: str = "") -> str:
        with self._lock:
            row = self._conn.execute("SELECT value FROM scan_meta WHERE key = ?", (key,)).fetchone()
            return str(row["value"]) if row is not None else default

    def set_meta(self, key: str, value: str, *, now_ms: int = 0) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO scan_meta (key, value, updated_ms) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, "
                "updated_ms=excluded.updated_ms",
                (key, value, now_ms),
            )
            self._conn.commit()

    # ------------------------------------------------------------ dedup / FSM

    def can_reenter(
        self,
        fingerprint: str,
        material_state_hash: str,
        now_ms: int,
        *,
        escalated: bool = False,
    ) -> tuple[bool, str]:
        """Evaluate whether a candidate may enter emission under the dedup FSM."""
        with self._lock:
            exact = self._conn.execute(
                "SELECT state, snooze_until_ms, expires_ms FROM insight_ledger "
                "WHERE fingerprint = ? AND material_state_hash = ? "
                "ORDER BY resurface_seq DESC LIMIT 1",
                (fingerprint, material_state_hash),
            ).fetchone()
            if exact is not None:
                return _evaluate_exact_match(exact, now_ms)
            latest = self._conn.execute(
                "SELECT state, snooze_until_ms, expires_ms, emitted_ms, resolved_ms "
                "FROM insight_ledger WHERE fingerprint = ? ORDER BY emitted_ms DESC LIMIT 1",
                (fingerprint,),
            ).fetchone()
            if latest is None:
                return True, "new"
            return _evaluate_changed_state(latest, now_ms, escalated=escalated)

    def record_emission(self, insight: ProactiveInsight, now_ms: int, local_day: str) -> bool:
        """Atomically persist one emitted insight; returns ``False`` on duplicate."""
        sources_json = json.dumps(list(insight.sources), ensure_ascii=False)
        sig = _source_sig(insight.sources)
        with self._lock:
            existing = self._conn.execute(
                "SELECT insight_id, state, snooze_until_ms, resurface_seq FROM insight_ledger "
                "WHERE fingerprint = ? AND material_state_hash = ? "
                "ORDER BY resurface_seq DESC LIMIT 1",
                (insight.fingerprint, insight.material_state_hash),
            ).fetchone()
            resurface_seq = 0
            if existing is not None:
                expired_snooze = (
                    str(existing["state"]) == "snoozed"
                    and int(existing["snooze_until_ms"]) <= now_ms
                )
                if not expired_snooze:
                    return False
                self._conn.execute(
                    "UPDATE insight_ledger SET state = 'resolved', resolved_ms = ? "
                    "WHERE insight_id = ?",
                    (now_ms, str(existing["insight_id"])),
                )
                resurface_seq = int(existing["resurface_seq"]) + 1
            cursor = self._conn.execute(
                "INSERT OR IGNORE INTO insight_ledger ("
                "insight_id, detector_id, category, topic, urgency, fingerprint, "
                "material_state_hash, resurface_seq, sources_json, source_sig, "
                "title, text, state, emitted_ms, local_day, expires_ms"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'emitted', ?, ?, ?)",
                (
                    insight.insight_id, insight.detector_id, insight.category, insight.topic,
                    insight.urgency, insight.fingerprint, insight.material_state_hash,
                    resurface_seq, sources_json, sig, insight.title, insight.text,
                    now_ms, local_day, insight.expires_ms,
                ),
            )
            self._conn.commit()
            return cursor.rowcount > 0

    # -------------------------------------------------------- digest & defer

    def record_digest(
        self, candidate: InsightCandidate, summary_text: str, now_ms: int
    ) -> None:
        payload = json.dumps(
            {
                "detector_id": candidate.detector_id, "category": candidate.category,
                "topic": candidate.topic, "urgency": candidate.urgency,
                "title_key": candidate.title_key, "body_key": candidate.body_key,
                "default_title": candidate.default_title, "default_text": candidate.default_text,
                "sources": list(candidate.corroborating_sources),
            },
            ensure_ascii=False,
        )
        with self._lock:
            self._conn.execute(
                "INSERT INTO digest_queue ("
                "fingerprint, detector_id, category, topic, summary_text, "
                "candidate_json, created_ms, updated_ms"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(fingerprint) DO UPDATE SET summary_text=excluded.summary_text, "
                "candidate_json=excluded.candidate_json, updated_ms=excluded.updated_ms",
                (
                    candidate.fingerprint, candidate.detector_id, candidate.category,
                    candidate.topic, summary_text, payload, now_ms, now_ms,
                ),
            )
            self._conn.commit()

    def peek_digest_notes(self, limit: int = 10) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, fingerprint, detector_id, category, topic, summary_text, "
                "candidate_json, created_ms, updated_ms "
                "FROM digest_queue ORDER BY created_ms ASC LIMIT ?",
                (max(1, limit),),
            ).fetchall()
            return [_digest_row_to_dict(r) for r in rows]

    def take_digest_notes(self, limit: int = 10) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, fingerprint, detector_id, category, topic, summary_text, "
                "candidate_json, created_ms, updated_ms "
                "FROM digest_queue ORDER BY created_ms ASC LIMIT ?",
                (max(1, limit),),
            ).fetchall()
            if not rows:
                return []
            ids = [int(r["id"]) for r in rows]
            marks = ",".join("?" for _ in ids)
            self._conn.execute(f"DELETE FROM digest_queue WHERE id IN ({marks})", ids)  # noqa: S608
            self._conn.commit()
            return [_digest_row_to_dict(r) for r in rows]

    def save_deferred(
        self, candidate: InsightCandidate, defer_until_ms: int, now_ms: int
    ) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO deferred_queue ("
                "fingerprint, detector_id, category, material_state_hash, "
                "defer_until_ms, created_ms, updated_ms"
                ") VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(fingerprint) DO UPDATE SET "
                "material_state_hash=excluded.material_state_hash, "
                "defer_until_ms=excluded.defer_until_ms, updated_ms=excluded.updated_ms",
                (
                    candidate.fingerprint, candidate.detector_id, candidate.category,
                    candidate.material_state_hash, defer_until_ms, now_ms, now_ms,
                ),
            )
            self._conn.commit()

    def has_ready_deferred(self, now_ms: int) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM deferred_queue WHERE defer_until_ms <= ? LIMIT 1", (now_ms,)
            ).fetchone()
            return row is not None

    def pop_ready_deferred(self, now_ms: int) -> list[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT fingerprint FROM deferred_queue "
                "WHERE defer_until_ms <= ? ORDER BY defer_until_ms ASC",
                (now_ms,),
            ).fetchall()
            fps = [str(r["fingerprint"]) for r in rows]
            if fps:
                marks = ",".join("?" for _ in fps)
                self._conn.execute(
                    f"DELETE FROM deferred_queue WHERE fingerprint IN ({marks})",  # noqa: S608
                    fps,
                )
                self._conn.commit()
            return fps

    # ------------------------------------------------------ feedback & undo

    def record_feedback(
        self,
        insight_id: str,
        outcome: str,
        *,
        now_ms: int,
        option_id: str = "",
        option_label: str = "",
        snooze_minutes: int = 60,
        category: str = "",
        topic: str = "",
        local_hour: int | None = None,
    ) -> dict[str, Any] | None:
        """Record user or expiry feedback, updating posteriors and storing undo state."""
        if outcome not in FEEDBACK_OUTCOMES:
            raise ValueError(f"Unknown feedback outcome: {outcome!r}")
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM insight_ledger WHERE insight_id = ?", (insight_id,)
            ).fetchone()
            if row is None and not category:
                return None

            resolved_cat = str(row["category"]) if row is not None else category
            resolved_sig = str(row["source_sig"]) if row is not None else ""
            resolved_topic = str(row["topic"]) if row is not None else topic
            snapshot = self._capture_undo_snapshot(row, resolved_cat, resolved_sig, local_hour)
            self._update_category_stats_locked(resolved_cat, resolved_sig, outcome, now_ms)
            if local_hour is not None and outcome in {"snoozed", "acted"}:
                self._update_hourly_locked(local_hour % 24, outcome, now_ms)

            snooze_until = now_ms + max(1, snooze_minutes) * 60_000 if outcome == "snoozed" else 0
            if row is not None:
                self._conn.execute(
                    "UPDATE insight_ledger SET state = ?, outcome = ?, resolved_ms = ?, "
                    "snooze_until_ms = ?, option_id = ?, option_label = ?, "
                    "undo_snapshot_json = ? WHERE insight_id = ?",
                    (
                        outcome, outcome, now_ms, snooze_until, option_id, option_label,
                        json.dumps(snapshot, ensure_ascii=False), insight_id,
                    ),
                )
            self._conn.commit()
            return {
                "insight_id": insight_id, "outcome": outcome, "category": resolved_cat,
                "topic": resolved_topic, "snooze_until_ms": snooze_until,
                "muted": outcome == "less_like_this", "undoable": row is not None,
            }

    def undo_feedback(self, insight_id: str, *, now_ms: int) -> dict[str, Any] | None:
        """Revert the most recent feedback recorded on ``insight_id``."""
        with self._lock:
            row = self._conn.execute(
                "SELECT category, outcome, undo_snapshot_json "
                "FROM insight_ledger WHERE insight_id = ?",
                (insight_id,),
            ).fetchone()
            if row is None or not str(row["undo_snapshot_json"] or ""):
                return None
            try:
                snap = json.loads(str(row["undo_snapshot_json"]))
            except ValueError:
                log.warning("proactive store: corrupt undo snapshot for %s", insight_id)
                return None

            ledger = snap["ledger"]
            self._conn.execute(
                "UPDATE insight_ledger SET state = ?, outcome = ?, resolved_ms = ?, "
                "snooze_until_ms = ?, option_id = ?, option_label = ?, "
                "undo_snapshot_json = '' WHERE insight_id = ?",
                (
                    ledger["state"], ledger["outcome"], int(ledger["resolved_ms"]),
                    int(ledger["snooze_until_ms"]), ledger["option_id"],
                    ledger["option_label"], insight_id,
                ),
            )
            for item in snap.get("stats", ()):
                self._restore_stats_row_locked(item)
            if snap.get("hourly") is not None:
                self._restore_hourly_row_locked(snap["hourly"])
            self._conn.commit()
            return {
                "insight_id": insight_id, "category": str(row["category"]),
                "undone_outcome": str(row["outcome"]), "restored_state": str(ledger["state"]),
                "undone_at_ms": now_ms,
            }

    def expire_stale_insights(self, now_ms: int) -> int:
        """Mark expired active insights as ``ignored_expired`` with soft penalties."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT insight_id FROM insight_ledger "
                "WHERE state = 'emitted' AND expires_ms > 0 AND expires_ms <= ?",
                (now_ms,),
            ).fetchall()
            return sum(
                1
                for row in rows
                if self.record_feedback(str(row["insight_id"]), "ignored_expired", now_ms=now_ms)
                is not None
            )

    # ------------------------------------------------ posteriors & queries

    def get_category_posterior(
        self, category: str, source_sig: str
    ) -> tuple[float, float, float, int, int, bool]:
        """Return ``(alpha, beta, p_lcb, reject_streak, backoff_until_ms, muted)``."""
        with self._lock:
            cat_row = self._fetch_stats_row_locked(category, "")
            src_row = self._fetch_stats_row_locked(category, source_sig) if source_sig else None
        if src_row is not None and src_row.obs_count > 0:
            w = src_row.obs_count / (src_row.obs_count + SHRINKAGE_LAMBDA)
            alpha = w * src_row.alpha + (1.0 - w) * cat_row.alpha
            beta = w * src_row.beta + (1.0 - w) * cat_row.beta
        else:
            alpha, beta = cat_row.alpha, cat_row.beta

        reject_streak = max(cat_row.reject_streak, src_row.reject_streak if src_row else 0)
        backoff_until = max(cat_row.backoff_until_ms, src_row.backoff_until_ms if src_row else 0)
        muted = bool(cat_row.muted or (src_row.muted if src_row else 0))
        return alpha, beta, _compute_lcb(alpha, beta), reject_streak, backoff_until, muted

    def last_emitted_ms_for_category(self, category: str) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(MAX(emitted_ms), 0) AS ts FROM insight_ledger WHERE category = ?",
                (category,),
            ).fetchone()
            return int(row["ts"]) if row is not None else 0

    def last_emitted_ms_global(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(MAX(emitted_ms), 0) AS ts FROM insight_ledger"
            ).fetchone()
            return int(row["ts"]) if row is not None else 0

    def daily_counts(self, local_day: str) -> tuple[int, int]:
        """Return ``(total_emitted, critical_emitted)`` for ``local_day``."""
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS total, "
                "COALESCE(SUM(CASE WHEN urgency = 'critical' THEN 1 ELSE 0 END), 0) AS crit "
                "FROM insight_ledger WHERE local_day = ?",
                (local_day,),
            ).fetchone()
            return (int(row["total"]), int(row["crit"])) if row is not None else (0, 0)

    def hourly_snooze_cost(self, hour: int) -> float:
        with self._lock:
            row = self._conn.execute(
                "SELECT snooze_cost FROM hourly_timing WHERE hour = ?", (hour % 24,)
            ).fetchone()
            return float(row["snooze_cost"]) if row is not None else 0.0

    def muted_categories(self) -> list[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT DISTINCT category FROM category_stats WHERE muted = 1 ORDER BY category ASC"
            ).fetchall()
            return [str(r["category"]) for r in rows]

    def unmute_category(self, category: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE category_stats SET muted = 0, reject_streak = 0, backoff_until_ms = 0 "
                "WHERE category = ? AND muted = 1",
                (category,),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def list_recent(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT insight_id, detector_id, category, topic, urgency, fingerprint, "
                "material_state_hash, sources_json, title, text, state, emitted_ms, "
                "local_day, expires_ms, snooze_until_ms, resolved_ms, outcome, "
                "option_id, option_label FROM insight_ledger ORDER BY emitted_ms DESC LIMIT ?",
                (max(1, limit),),
            ).fetchall()
            return [_ledger_row_to_dict(r) for r in rows]

    def stats_summary(self, local_day: str) -> dict[str, Any]:
        total_today, critical_today = self.daily_counts(local_day)
        with self._lock:
            digest_n = int(self._conn.execute("SELECT COUNT(*) FROM digest_queue").fetchone()[0])
            defer_n = int(self._conn.execute("SELECT COUNT(*) FROM deferred_queue").fetchone()[0])
            outcome_rows = self._conn.execute(
                "SELECT outcome, COUNT(*) AS c FROM insight_ledger "
                "WHERE outcome != '' GROUP BY outcome"
            ).fetchall()
            cat_rows = self._conn.execute(
                "SELECT category, alpha, beta, reject_streak, backoff_until_ms, muted "
                "FROM category_stats WHERE source_sig = '' ORDER BY category ASC"
            ).fetchall()
        categories = {
            str(r["category"]): {
                "alpha": round(float(r["alpha"]), 4),
                "beta": round(float(r["beta"]), 4),
                "p_lcb": round(_compute_lcb(float(r["alpha"]), float(r["beta"])), 4),
                "reject_streak": int(r["reject_streak"]),
                "backoff_until_ms": int(r["backoff_until_ms"]),
                "muted": bool(r["muted"]),
            }
            for r in cat_rows
        }
        return {
            "local_day": local_day, "emitted_today": total_today, "critical_today": critical_today,
            "muted_categories": self.muted_categories(), "digest_queued": digest_n,
            "deferred_queued": defer_n,
            "outcomes": {str(r["outcome"]): int(r["c"]) for r in outcome_rows},
            "categories": categories,
        }

    # ------------------------------------------------------ internal helpers

    def _fetch_stats_row_locked(self, category: str, source_sig: str) -> _StatsRow:
        row = self._conn.execute(
            "SELECT category, source_sig, alpha, beta, obs_count, reject_streak, "
            "ignore_streak, backoff_until_ms, muted, updated_ms "
            "FROM category_stats WHERE category = ? AND source_sig = ?",
            (category, source_sig),
        ).fetchone()
        if row is None:
            return _StatsRow(category=category, source_sig=source_sig)
        return _StatsRow(
            category=str(row["category"]), source_sig=str(row["source_sig"]),
            alpha=float(row["alpha"]), beta=float(row["beta"]),
            obs_count=int(row["obs_count"]), reject_streak=int(row["reject_streak"]),
            ignore_streak=int(row["ignore_streak"]),
            backoff_until_ms=int(row["backoff_until_ms"]),
            muted=int(row["muted"]), updated_ms=int(row["updated_ms"]), existed=True,
        )

    def _upsert_stats_row_locked(self, row: _StatsRow) -> None:
        self._conn.execute(
            "INSERT INTO category_stats ("
            "category, source_sig, alpha, beta, obs_count, reject_streak, "
            "ignore_streak, backoff_until_ms, muted, updated_ms"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(category, source_sig) DO UPDATE SET "
            "alpha=excluded.alpha, beta=excluded.beta, obs_count=excluded.obs_count, "
            "reject_streak=excluded.reject_streak, ignore_streak=excluded.ignore_streak, "
            "backoff_until_ms=excluded.backoff_until_ms, muted=excluded.muted, "
            "updated_ms=excluded.updated_ms",
            (
                row.category, row.source_sig, row.alpha, row.beta, row.obs_count,
                row.reject_streak, row.ignore_streak, row.backoff_until_ms,
                row.muted, row.updated_ms,
            ),
        )

    def _update_category_stats_locked(
        self, category: str, source_sig: str, outcome: str, now_ms: int
    ) -> None:
        for sig in (("",) if not source_sig else ("", source_sig)):
            current = self._fetch_stats_row_locked(category, sig)
            self._upsert_stats_row_locked(_apply_stats_outcome(current, outcome, now_ms))

    def _update_hourly_locked(self, hour: int, outcome: str, now_ms: int) -> None:
        row = self._conn.execute(
            "SELECT snooze_cost, snooze_count, act_count FROM hourly_timing WHERE hour = ?", (hour,)
        ).fetchone()
        cost = float(row["snooze_cost"]) if row is not None else 0.0
        snoozes = int(row["snooze_count"]) if row is not None else 0
        acts = int(row["act_count"]) if row is not None else 0
        if outcome == "snoozed":
            cost = SNOOZE_EWMA_KEEP * cost + SNOOZE_EWMA_WEIGHT * SNOOZE_EWMA_TARGET
            snoozes += 1
        elif outcome == "acted":
            cost = SNOOZE_EWMA_KEEP * cost
            acts += 1
        self._conn.execute(
            "INSERT INTO hourly_timing (hour, snooze_cost, snooze_count, act_count, updated_ms) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(hour) DO UPDATE SET "
            "snooze_cost=excluded.snooze_cost, snooze_count=excluded.snooze_count, "
            "act_count=excluded.act_count, updated_ms=excluded.updated_ms",
            (hour, cost, snoozes, acts, now_ms),
        )

    def _capture_undo_snapshot(
        self,
        ledger_row: sqlite3.Row | None,
        category: str,
        source_sig: str,
        local_hour: int | None,
    ) -> dict[str, Any]:
        targets = ("",) if not source_sig else ("", source_sig)
        stats_snap = [asdict(self._fetch_stats_row_locked(category, sig)) for sig in targets]
        hourly_snap: dict[str, Any] | None = None
        if local_hour is not None:
            hour = local_hour % 24
            hrow = self._conn.execute(
                "SELECT hour, snooze_cost, snooze_count, act_count, updated_ms "
                "FROM hourly_timing WHERE hour = ?",
                (hour,),
            ).fetchone()
            hourly_snap = (
                {"hour": hour, "existed": False}
                if hrow is None
                else {**dict(hrow), "existed": True}
            )
        ledger_snap = (
            {
                "state": str(ledger_row["state"]), "outcome": str(ledger_row["outcome"]),
                "resolved_ms": int(ledger_row["resolved_ms"]),
                "snooze_until_ms": int(ledger_row["snooze_until_ms"]),
                "option_id": str(ledger_row["option_id"]),
                "option_label": str(ledger_row["option_label"]),
            }
            if ledger_row is not None
            else {}
        )
        return {"ledger": ledger_snap, "stats": stats_snap, "hourly": hourly_snap}

    def _restore_stats_row_locked(self, snap: dict[str, Any]) -> None:
        if not snap.get("existed"):
            self._conn.execute(
                "DELETE FROM category_stats WHERE category = ? AND source_sig = ?",
                (str(snap["category"]), str(snap["source_sig"])),
            )
            return
        self._upsert_stats_row_locked(
            _StatsRow(
                category=str(snap["category"]), source_sig=str(snap["source_sig"]),
                alpha=float(snap["alpha"]), beta=float(snap["beta"]),
                obs_count=int(snap["obs_count"]), reject_streak=int(snap["reject_streak"]),
                ignore_streak=int(snap["ignore_streak"]),
                backoff_until_ms=int(snap["backoff_until_ms"]),
                muted=int(snap["muted"]), updated_ms=int(snap["updated_ms"]), existed=True,
            )
        )

    def _restore_hourly_row_locked(self, snap: dict[str, Any]) -> None:
        hour = int(snap["hour"])
        if not snap.get("existed"):
            self._conn.execute("DELETE FROM hourly_timing WHERE hour = ?", (hour,))
            return
        self._conn.execute(
            "INSERT INTO hourly_timing (hour, snooze_cost, snooze_count, act_count, updated_ms) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(hour) DO UPDATE SET "
            "snooze_cost=excluded.snooze_cost, snooze_count=excluded.snooze_count, "
            "act_count=excluded.act_count, updated_ms=excluded.updated_ms",
            (
                hour, float(snap["snooze_cost"]), int(snap["snooze_count"]),
                int(snap["act_count"]), int(snap["updated_ms"]),
            ),
        )


def _evaluate_exact_match(row: sqlite3.Row, now_ms: int) -> tuple[bool, str]:
    state = str(row["state"])
    if state == "snoozed":
        if now_ms >= int(row["snooze_until_ms"]):
            return True, "snooze_expired"
        return False, "snoozed_active"
    if state == "emitted" and now_ms < int(row["expires_ms"]):
        return False, "already_active"
    if state == "acted":
        return False, "already_acted"
    if state == "ignored_expired":
        return False, "unchanged_after_expiry"
    if state in {"dismissed", "not_useful", "less_like_this"}:
        return False, f"already_{state}"
    return False, "duplicate_state"


def _evaluate_changed_state(
    row: sqlite3.Row, now_ms: int, *, escalated: bool
) -> tuple[bool, str]:
    state = str(row["state"])
    if state == "less_like_this":
        return False, "muted_fingerprint"
    if state == "snoozed" and now_ms < int(row["snooze_until_ms"]) and not escalated:
        return False, "snoozed_active"
    if state == "not_useful" and not escalated:
        if now_ms - int(row["resolved_ms"]) < NOT_USEFUL_COOLDOWN_MS:
            return False, "dismissed_not_useful"
    if state == "dismissed" and not escalated:
        if now_ms - int(row["resolved_ms"]) < DISMISSED_COOLDOWN_MS:
            return False, "dismissed_cooldown"
    if state == "emitted" and now_ms < int(row["expires_ms"]) and not escalated:
        if now_ms - int(row["emitted_ms"]) < ACTIVE_CHANGE_COOLDOWN_MS:
            return False, "active_cooldown"
    return True, "escalated" if escalated else "material_change"


def _digest_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    try:
        candidate = json.loads(str(row["candidate_json"]))
    except ValueError:  # corrupt candidate metadata should not hide digest note text
        candidate = {}
    return {
        "id": int(row["id"]), "fingerprint": str(row["fingerprint"]),
        "detector_id": str(row["detector_id"]), "category": str(row["category"]),
        "topic": str(row["topic"]), "summary_text": str(row["summary_text"]),
        "candidate": candidate, "created_ms": int(row["created_ms"]),
        "updated_ms": int(row["updated_ms"]),
    }


def _ledger_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    try:
        sources = json.loads(str(row["sources_json"]))
    except ValueError:  # corrupt sources JSON falls back to empty list
        sources = []
    return {
        "insight_id": str(row["insight_id"]), "detector_id": str(row["detector_id"]),
        "category": str(row["category"]), "topic": str(row["topic"]),
        "urgency": str(row["urgency"]), "fingerprint": str(row["fingerprint"]),
        "material_state_hash": str(row["material_state_hash"]),
        "sources": sources if isinstance(sources, list) else [],
        "title": str(row["title"]), "text": str(row["text"]),
        "state": str(row["state"]), "emitted_ms": int(row["emitted_ms"]),
        "local_day": str(row["local_day"]), "expires_ms": int(row["expires_ms"]),
        "snooze_until_ms": int(row["snooze_until_ms"]),
        "resolved_ms": int(row["resolved_ms"]), "outcome": str(row["outcome"]),
        "option_id": str(row["option_id"]), "option_label": str(row["option_label"]),
    }


__all__ = [
    "BACKOFF_BASE_MS", "BACKOFF_MAX_EXP", "DISCOUNT_GAMMA", "LCB_Z",
    "PARAM_FLOOR", "PRIOR_ALPHA", "PRIOR_BETA", "SHRINKAGE_LAMBDA",
    "ProactiveStore",
]
