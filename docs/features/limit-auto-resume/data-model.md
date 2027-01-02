# Data model — limit-auto-resume

Additive table in the existing agent-chat SQLite store (same migration
discipline as `docs/features/devin-agent/migrations/`).

## `agent_chat_pending_resumes`

| column | type | notes |
|---|---|---|
| `id` | TEXT PK | uuid hex |
| `session_id` | TEXT NOT NULL | chat session that stopped (person-facing or routine) |
| `turn_id` | TEXT NOT NULL | the failed turn (stale-guard key, AC-07) |
| `runner` | TEXT NOT NULL | e.g. `claude-cli` |
| `seat` | TEXT | provider + account slot (`provider:account`) |
| `model` | TEXT | model that was spent |
| `resets_at` | REAL NULL | epoch seconds; NULL = probe seat health |
| `decision` | TEXT NOT NULL DEFAULT 'wait' | `wait` \| `switch:<model>` \| `never` |
| `status` | TEXT NOT NULL DEFAULT 'waiting' | `waiting` \| `fired` \| `cancelled` \| `stale` \| `expired` |
| `question_id` | TEXT | deferred card id, for resolution events |
| `created_at` / `updated_at` | REAL NOT NULL | epoch seconds |

Indexes: `(session_id, status)`, `(status, resets_at)` for the boot scan.
Unique partial index on `(session_id)` WHERE `status='waiting'` — one pending
resume per conversation; a newer limit supersedes the older row.

`decision='wait'` is written at insert time: silence is "Sim" structurally,
not by timeout luck (spec AC-05, ADR-0002).
