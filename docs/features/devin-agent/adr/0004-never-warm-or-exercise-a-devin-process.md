---
status: Accepted
owner: "GVRO"
reviewers: ["Tech Lead", "Security Lead"]
updated_at: "2026-11-28"
feature_size: "L"
ticket: "none"
---

# 0004 — Never warm or exercise a Devin process

- **Status:** Accepted
- **Date:** 2026-11-28
- **Deciders:** GVRO (owner) with the agent, during the design walk on 2026-11-28

## Context

The warm pool (`dodaios/agent_runtimes/warm.py`) starts an agent's process when its chat opens, opens or loads its conversation ahead, and can send a throwaway prompt to check the runtime. On Devin Cloud, loading or creating a session may wake or start a billed cloud session; on Devin, a prompt uses the plan's quota.

## Decision drivers

- Spec AC-04 and the NFR: 0 sessions started or woken, 0 prompts sent, outside a person's message.
- Spec §6.1 abuse case: spend runs away.

## Considered options

1. **No warm-up and no exercise for either entry** — a Devin process starts only to run a person's message; probes use only `devin auth status`, `devin models list`, `--version` and the status of a cloud session the thread already knows, read without loading or prompting it.
2. **Keep a thread's local Devin process alive between its turns once the person has sent a first message** — later turns skip Devin's start-up and nothing starts before a message, but a live process between turns holds the folder, outlives a Stop's intent and needs its own idle rules.

## Decision outcome

**Chosen:** No warm-up and no exercise. Spend safety and a real Stop come first, and the second option saves only Devin's start-up, which the NFR excludes from Dodaios' budget.

## Consequences

**Positive**
- AC-04 holds by construction; a test asserts the warm entry point refuses Devin.

**Negative**
- Every turn pays Devin's start-up time.

**Neutral**
- The decision can be revisited for the local entry if Cognition documents a side-effect-free start.

## Links

- Spec: [spec.md](../spec.md)
- SAD: [sad.md](../sad.md) §4, §8
