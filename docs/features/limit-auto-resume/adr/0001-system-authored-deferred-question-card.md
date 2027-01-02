# ADR-0001: Reuse the deferred question card for system prompts

Status: Proposed · Feature: limit-auto-resume

## Context

The limit card must render in every surface (chat, threads, mobile), replay
on reopen, survive restart, and route its answer back — all already solved
by `question_required` + `deferred: true` (`turn_prompts.py`,
`service_parts/turn_prompts.py`). Building a parallel card type would
duplicate reducers, attention hooks, notify and mobile timeline handling.

## Decision

Emit the same event with an additive `template` + `limit_resume` payload
instead of agent-authored `questions[].question` text. Answers route through
`answer_turn_question` / `skip_turn_question`; the service intercepts by
`template` and performs the resume action (arm timer / switch+resume /
cancel) instead of `send()`-ing the answer as a chat message.

## Consequences

- Frontend, mobile timeline, attention and notify pick the card up free.
- `questions.py` validation is bypassed for this template (options are
  system-built); each option still conforms to `QuestionSpec.to_payload()`.
- A second system template later (e.g. budget warnings) reuses the same seam.
- The frontend must localize the template; the raw `question` string stays
  empty so agent-authored wording never leaks into a system card.
