# Dodaios Board — Architecture

> For contributors who want to understand how the board's parts interlock.

> **Phases C and D are gone.** The federation backend (`board-backend/`), its
> friend feed and the app's `/api/board/federation/*` routes were removed; the
> server left this repository in December 2026 (#2445). What is left of them is
> the client `dodaios/board/sync.py`. Nothing in the app starts it, and it imports
> `board_backend`, so it cannot run from this repository. This page describes what
> the app does today: the personal dashboard (A) and achievements with the bio (B).
> [`FEDERATION_PROTOCOL.md`](FEDERATION_PROTOCOL.md) stays as the record of the
> removed wire format. Whoever ran the old server may still have two entries in
> the system keyring under the service `jarvis-board`: `admin_token` and
> `sync_privkey_hex`. Nothing reads them any more.

---

## TL;DR

```
┌───────────────────────────────────────────────────────────────────┐
│  Local Dodaios (Desktop, personal machine)                        │
│                                                                   │
│   sessions.db + event JSONL ──► BoardAggregator ──► personal.db   │
│                                                          ▲        │
│   Live EventBus ──► AchievementEvaluator (subscriber) ───┤        │
│                              │ achievement unlocked      │        │
│                       BioScheduler ──► BioGenerator ─────┘        │
│                                                                   │
│   FastAPI (port 47821)                                            │
│     ├─ /api/board/personal/*       (read, plus refresh)           │
│     └─ /api/board/insights, achievements, bio                     │
└───────────────────────────────────────────────────────────────────┘
```

---

## The two parts

| Phase | Code | Persistence | Responsibility |
|---|---|---|---|
| **A — Personal Dashboard** | `dodaios/board/aggregator.py`, `store.py` | `personal.db` (SQLite, sync; `board_db_path()` in `dodaios/core/paths.py`) | The voice-session store (`sessions.db`) and the event JSONL → daily_stats / personal_records. Read-only API. |
| **B — Achievements + AI-Bio** | `dodaios/board/achievements.py`, `evaluator.py`, `profile.py`, `scheduler.py` | same `personal.db` (additive) | Live-EventBus subscriber unlocks achievements. Bio rewritten on achievement unlocks or on request, billed to a subscription once one is connected. `[board.bio].override_provider/override_model` is the user's deliberate pin and the only way the bio bills a per-token key while a subscription is connected. |

The `[board.federation]` section still loads from a config file and has no effect.

---

## Component model per phase

### Phase A — `dodaios/board/`

```
aggregator.py
  ├── BoardAggregator              # JSONL parsing, day grouping, upsert
  ├── DailyStats                   # dataclass mirror of daily_stats row
  └── PersonalRecord               # dataclass for personal_records row

store.py
  └── BoardStore                   # read-only query facade for FastAPI routes

schema.sql                         # additive CREATE TABLE IF NOT EXISTS
```

### Phase B — `dodaios/board/`

```
achievements.py
  ├── AchievementSpec(id, title, ..., evaluator: callable)
  └── ACHIEVEMENTS = [10 specs]    # first_mcp .. one_year_with_jarvis

evaluator.py
  ├── AchievementEvaluator         # subscribed_all on EventBus
  └── _LiveContext                 # in-memory LRU + persisted counters

profile.py
  ├── BrainLike (Protocol)         # minimal { async generate(text) -> str }
  ├── BioGenerator
  └── BioStore                     # append-only bio table

scheduler.py
  └── BioScheduler                 # hook-driven, no timer: any unlocked
                                   # achievement, debounced, >= 24 h apart

bio_brain.py                        # background billing rule: subscription or
                                    # local model once one is connected

prompts.py                          # bio prompt template (Plan §B)
```

---

## Key data flows

### A.1 — Aggregator run (Phase A)

```
BoardAggregator.run_forever(interval_s=21600)   # 6h ticks
  → asyncio.to_thread(self.run)                 # batch in background thread
  → _iter_event_records()                       # streams the JSONL in user_logs_dir();
                                                # voice turns come from sessions.db
  → _aggregate_events()                         # group by ISO date
  → _upsert_daily_stats(rows)                   # INSERT OR REPLACE
  → _refresh_personal_records()                 # MAX(...) per metric
```

### B.1 — Achievement unlock (Phase B)

```
EventBus.publish(ActionExecuted(success=True, tool_name="bash"))
  → AchievementEvaluator._on_event(event)
  → ctx.record_event(event)         # update LRU + counters in memory
  → for spec in ACHIEVEMENTS:
       if spec.evaluator(event, ctx) is not None:
         _write_unlock(spec, decision)         # INSERT OR IGNORE
         if rowcount > 0:
           bus.publish(AchievementUnlocked(...))
```

---

## DB schemas

### `personal.db` (Local, Phase A+B)

```sql
daily_stats(date PK, tasks_completed, tasks_failed, tools_used JSON,
            unique_tools_count, voice_commands_count,
            voice_first_try_rate, hours_saved_estimate, created_at)

personal_records(metric PK, value, achieved_on, context JSON)

achievements(id PK, unlocked_at, evidence JSON)

bio(generated_at PK, text, model_used, triggered_by)

bio_feedback(...)                     -- the person's feedback on a bio text

aggregator_meta(key PK, value)        -- Counters + last-run-tracking
```

The schema uses **additive migrations** (`CREATE TABLE IF NOT EXISTS`).
No Alembic, no version table: missing tables are added, existing ones are
not altered.

---

## Async conventions

- **`dodaios/board/`**: Aggregator + BioGenerator + Scheduler run in the
  Dodaios web server's asyncio loop. The Aggregator uses
  `asyncio.to_thread` for the SQLite batch writes — the event loop
  stays free for UI requests.

---

## Plug points for forkers

| What you want to swap | Where |
|---|---|
| A different brain provider for the BioGenerator | `BioGenerator(brain=...)` argument; a `BrainLike` protocol stub is enough |
| Different achievements | `achievements.py:ACHIEVEMENTS` — your own specs with `evaluator(event, ctx) -> UnlockDecision \| None` |

---

## What deliberately does NOT exist

(Plan §0 — if you fork this, keep the avoidance list.)

- Public like-counts (the Owner sees counts, others get `null` + bool).
- An online indicator per Friend.
- Read receipts for Activity items or Reactions.
- A notification-permission prompt in the browser.
- A pull-to-refresh slot-machine animation.
- A lifetime score across all achievements.
- Auto-submission of achievements to public aggregators.
- Algorithmic friend suggestions.

---

## Cross-references

- Removed federation wire format: `FEDERATION_PROTOCOL.md`
- State of the repository before phase A: `RECON.md`
