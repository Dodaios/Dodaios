---
status: Accepted
owner: "GVRO"
reviewers: ["Tech Lead", "Security Lead"]
updated_at: "2026-11-28"
feature_size: "L"
ticket: "none"
---

# 0006 — Keep the cloud relay watching after a quiet turn, as parked work

- **Status:** Accepted
- **Date:** 2026-11-28
- **Deciders:** GVRO (owner) with the agent, during the design walk on 2026-11-28

## Context

A cloud session can stay quiet for a long time. The spec frees the thread after 10 minutes with no news, and the owner chose to keep the relay open afterwards to fill the thread as the cloud works. `dodaios/agent_chat/parked_work.py` already lets a turn close while its wait goes on outside it, saved in the chat database. Its boot rehydration restarts saved waits, which Devin must not do (AC-04): a saved Devin row is read only to show “may still be working”.

## Decision drivers

- Spec AC-11b: one cloud session per thread, never a failure for a session still working.
- Spec AC-16b: after a close or crash, the thread warns and the next message goes to the same session.
- Owner decisions: keep watching until Devin finishes, asks, the session sleeps, the person stops, Dodaios closes, or 6 hours pass; a message sent meanwhile goes in at once.

## Considered options

1. **Hand the relay to a cloud watcher built on the parked-work board** — the turn ends as still working, the same process keeps reading, later updates are appended to the thread, a new message is sent into the open session (Devin accepts prompts mid-turn) under a new thread turn, a permission request while watched opens the approval card and the session waits, and on boot the saved row only makes the thread say the session may still be working.
2. **Close the relay and resume by id with the next message** — nothing runs on the computer, but the thread learns nothing until the person writes (the owner's rejected option).

## Decision outcome

**Chosen:** The watcher on the parked-work board, capped at 6 hours. It follows the owner's choice and reuses a pattern that already survives restarts.

## Consequences

**Positive**
- At most one Devin process per thread, owned by one component, which makes the one-session invariant testable.

**Negative**
- A relay process can live for up to 6 hours after its turn; it is contained like any turn's process and ends with Dodaios.

**Neutral**
- The 6-hour cap is a code constant, not a setting (no config field nothing reads).

## Links

- Spec: [spec.md](../spec.md)
- SAD: [sad.md](../sad.md) §4, §6
