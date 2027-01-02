# Context & Glossary — limit-auto-resume

Domain vocabulary for continuing a conversation whose model ran out of its
usage allowance, and for the card that lets the person choose what happens next.

| Term | Meaning |
|---|---|
| **Usage limit (quota window)** | A spent plan allowance on a 5-hour, daily, weekly or monthly window (`seat_health.CLASS_QUOTA`, `model_fallback.LimitHit.kind == "usage"`). Distinct from a **rate limit** (`CLASS_RATE`), a burst that clears in seconds or minutes and is never resumed on a timer. |
| **Reset time (`resets_at` / `until`)** | The epoch second the provider says the allowance returns, parsed by `model_fallback.parse_reset` / `seat_health.parse_reset_time` from stream fields (`resetsAt`, `resets_at`) or the CLI's own words ("resets Nov 17 at 12am"). May be unknown. |
| **Pending resume** | A persisted record that a stopped conversation should continue at (or after) a given time, carrying the person's decision. Survives app restart. |
| **Deferred question card** | The end-of-turn `question_required` event with `deferred: true` (`turn_prompts.py`): event-sourced, replays on reopen, its answer returns as the next message. This feature reuses the card with a system `template` instead of an agent-authored `jarvis-ask` block. |
| **Fallback chain** | `model_fallback.DEFAULT_CHAINS` / `[agentic_ide] model_fallback_chains`: same-CLI ordered model lists tried in-turn today (surface `agent` only). |
| **Seat** | A provider login/account slot tracked by `dodaios/brain/seat_health.py` (provider + account + optional model), with failure class and `until`. |
| **Cross-brand alternative** | A model of a *different* runner/provider the conversation could move to (e.g. an Opus seat out → a GPT-family seat). Subject to the provider-switch continuity limits documented in `docs/features/cross-provider-continuity/phase0-audit.md`. |
| **Background-result turn** | `svc.send(..., background_result=True)`: a turn whose answer lands in the chat without a new user bubble (the `connect_resume.py` pattern). |
| **Routine session** | A scheduler-driven chat (`is_routine_session`) with no person watching. Owner decision 2026-12-10: routines auto-resume like any other session; the card still lands in their timeline as the record of the pause. |
