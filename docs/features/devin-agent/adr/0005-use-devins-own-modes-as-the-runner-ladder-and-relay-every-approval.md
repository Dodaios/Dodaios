---
status: Accepted
owner: "GVRO"
reviewers: ["Tech Lead", "Security Lead"]
updated_at: "2026-11-28"
feature_size: "L"
ticket: "none"
---

# 0005 — Use Devin's own modes as the runner ladder and relay every approval

- **Status:** Accepted
- **Date:** 2026-11-28
- **Deciders:** GVRO (owner) with the agent, during the design walk on 2026-11-28

## Context

Each runner has its own permission ladder (`dodaios/agent_chat/permissions.py`). The owner vetoed the shared ask-first, accept-edits, allow-everything steps for Devin and chose Devin's own four modes. Devin decides inside a mode which actions need asking, and asks over ACP `session/request_permission`.

## Decision drivers

- Owner decision: Devin's own modes.
- Spec AC-12: nothing is approved for the person; AC-12b: the mode applies from Devin's next action and stays after a restart.
- Spec AC-12c: cloud requests wait for the person.

## Considered options

1. **A Devin ladder with reads-only (default), accept-edits, smart and dangerous**, applied per session (ACP mode or config option when Devin offers it, else the `DEVIN_PERMISSION_MODE` environment variable at spawn), and every permission request relayed to the thread card with no automatic answer.
2. **Devin's modes, with Dodaios answering repeated requests itself from per-thread “always allow” rules** — fewer cards on long tasks, but Dodaios would approve on the person's behalf, which AC-12 rules out for a request nobody answered.

## Decision outcome

**Chosen:** Devin's own ladder with every request relayed. It is the owner's choice and keeps Devin's own judgement (the smart mode) visible as a mode instead of hiding it behind a mapping.

## Consequences

**Positive**
- The picker shows the ladder like any runner's; one mode per thread serves both entries.
- No `auto_allow` or `auto_deny` is used for Devin: the card is always the answer.

**Negative**
- The smart mode lets Devin's own model approve some actions; the one-line explanation must say so.

**Neutral**
- Where Devin Cloud does not accept a mode, the entry says its approvals follow the account's cloud settings (AC-12b).

## Probe result (2026-11-28)

Over ACP the local agent offers five session modes, not the CLI's four permission modes: ask, plan, accept-edits (shown as Code), smart and bypass, set with `session/set_mode`. The ladder is those five, ask is the default, and the planner reads the modes each session offers, so a mode Devin drops falls back to ask with a notice. The model is a separate session config option.

## Links

- Spec: [spec.md](../spec.md)
- SAD: [sad.md](../sad.md) §4, §8
