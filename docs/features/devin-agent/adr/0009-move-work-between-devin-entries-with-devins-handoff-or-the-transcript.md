---
status: Accepted
owner: "GVRO"
reviewers: ["Tech Lead", "Security Lead"]
updated_at: "2026-11-28"
feature_size: "L"
ticket: "none"
---

# 0009 — Move work between Devin entries with Devin's handoff, or the transcript

- **Status:** Accepted
- **Date:** 2026-11-28
- **Deciders:** GVRO (owner) with the agent, during the design walk on 2026-11-28

## Context

The owner chose Devin's own handoff to move a thread between Devin and Devin Cloud: it carries the repository, the branch, the conversation and the uncommitted changes. The CLI advertises a pickup capability in `initialize`; how a host starts it is not yet observed.

## Decision drivers

- Spec AC-18b: handoff, a confirmation before uncommitted changes go to the cloud, and a fallback.
- Spec AC-11c: consent before local content leaves the computer.

## Considered options

1. **Devin's handoff when the capability is offered, else the transcript replay** used for every other coding agent; the cloud send dialog confirms before uncommitted changes leave.
2. **Push the branch for the person and start the cloud session from it** — the cloud sees committed work through the normal repository path, but Dodaios would write to the person's repository and uncommitted edits would still stay behind.

## Decision outcome

**Chosen:** Handoff with the transcript fallback. It follows the owner's choice and never blocks a switch.

## Consequences

**Positive**
- Work in progress moves without a push.

**Negative**
- Two code paths for one switch; the fallback is the well-tested one.

**Neutral**
- Confirmed by the protocol transcript task before implementation (§11).

## Links

- Spec: [spec.md](../spec.md)
- SAD: [sad.md](../sad.md) §4
