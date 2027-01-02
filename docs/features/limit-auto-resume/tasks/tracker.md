# Tasks — limit-auto-resume

| ID | Task | Status |
|---|---|---|
| T-01 | SDD documentation (`CONTEXT.md`, `spec.md`, `sad.md`, `data-model.md`, ADR-0001/0002) | Done |
| T-02 | `dodaios/agent_chat/limit_resume.py`: eligibility from `seat_health`/`model_fallback` (quota only, config flag `agentic_ide.limit_auto_resume`) | Done |
| T-03 | Migration + store for `agent_chat_pending_resumes` (CRUD, supersede, boot scan) — `_SCHEMA` `CREATE TABLE/INDEX IF NOT EXISTS`, no column migration needed | Done |
| T-04 | Deferred card emission — `question_required` + `deferred: true` + `template: "limit_resume"` + `limit_resume` payload | Done |
| T-05 | Answer routing in `service_parts/turn_prompts.py`: wait / never / switch → decision update + `question_resolved`; switch reseats and fires now | Done |
| T-06 | Similar-model candidates: same-provider `model_fallback` chain first, then other CLIs' first chain model gated on `catalog.offers` + seat-health verdict; billing labels Included/metered | Done |
| T-07 | `LimitResumeScheduler`: tick loop, seat `until` re-arm, seat-free wait, stale-turn guard (`_moved_on`), `background_result` send, `rehydrate()` boot re-arm, 24 h expiry | Done |
| T-08 | Frontend: **no change needed** — the card is localized server-side (`dodaios.i18n`) and conforms to `QuestionSpec`, so the existing `QuestionCard`/`reduce.ts` render it on web and mobile. `template`/`limit_resume` payload fields are additive and ignored by older clients | Done (verified, no code) |
| T-09 | i18n keys in the 4 backend locales (`de`, `en`, `es`, `pt`) + `tests/unit/i18n` parity green; `zh` is frontend-UI-only, so backend phrases fall back to English there like every other system phrase | Done |
| T-10 | Config flag `agentic_ide.limit_auto_resume` (default on) via `CodingThreadConfig` + `config_writer.set_agentic_ide_flag`. Cost-budget veto: **N/A by design** — agent-chat turns run on subscription CLI seats and never pass through the brain `CostMeter`; auto-resume only continues on the *same* seat (never auto-switches to metered billing — a switch requires an explicit tap and is labeled per-1M on the card) | Done |
| T-11 | Dependency: cross-provider continuity D1–D3 — cross-runner options are offered only for seats `catalog.offers("agent", …)` verifies and `seat_health` reports clean; the D1–D3 defects remain tracked in `cross-provider-continuity` | Done (scoped) |
| T-12 | Tests: `tests/unit/agent_chat/test_limit_resume.py` (12 tests: arming, card payload, rate-limit/cancel exclusion, supersede, wait/never/switch answers, same- and cross-provider reseat, scheduler fire, stale guard, `_moved_on`, prompt, no-loop safety) + regression run on `test_turn_prompts`, `test_connect_resume`, `test_ask_gate`, `test_turn_errors`, `test_claude_rate_limit_event`, `tests/unit/i18n` | Done |

## As-built deviations from the SDD

- **Card localization moved to the backend.** The SDD proposed a frontend
  `template` branch; instead `_consider` fills `questions[0].question` and the
  option labels with `dodaios.i18n.catalog.t()` in the person's language, so
  the payload is a plain valid question card. Every surface (web, desktop
  WebView, mobile timeline) renders it with zero frontend changes, and older
  clients ignore the additive `template`/`limit_resume` fields.
- **Routine and pair sessions are not excluded.** The owner asked for night
  routines to resume on their own (spec US-06 revised): `_observe` has no
  routine/pair guard, so unattended sessions arm and fire like any other.
- **"Silence = wait" is structural.** `decision='wait'` is stored at insert;
  the scheduler reads the row, not the card. `question_resolved` events are
  timeline bookkeeping only.
- **Cost gate (AC-09) resolves to "no auto-spend path".** See T-10.
