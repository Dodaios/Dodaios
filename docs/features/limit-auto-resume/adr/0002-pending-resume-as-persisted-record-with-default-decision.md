# ADR-0002: Persist the resume intent with "wait" as the stored default

Status: Proposed · Feature: limit-auto-resume

## Context

"Silence means Sim" cannot rely on a UI timeout: deferred cards wait
indefinitely by design (`turn_prompts.py` — the answer is the next message),
the app may be closed at reset, and a timer-only design loses the intent on
restart. The owner's night-run requirement makes the default structural,
not cosmetic.

## Decision

Insert the `agent_chat_pending_resumes` row with `decision='wait'` at
detection time. The card is an override surface, not the source of truth.
The scheduler reads the row, not the card. `question_resolved` events are
emitted for timeline consistency but never gate the fire.

## Consequences

- Restart re-arm is a table scan at boot, off the critical path.
- "Não" and model picks are just `decision` updates — auditable, idempotent.
- A person answering after the fire gets a resolved card and a notice, not
  an error.
- A metered-API switch option can never become the silent default: only
  `wait` is written at insert time (spec open question 1).
