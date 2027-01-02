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

The owner chose Devin's own handoff where its transfer behaviour is verified. The CLI advertises a handoff command and pickup capability, but no signed-in transfer has yet shown which changes move in either direction.

## Decision drivers

- Spec AC-18b: verified handoff where supported, a confirmation before any local content goes to the cloud, and a transcript fallback that does not claim to move uncommitted changes.
- Spec AC-11c: consent before local content leaves the computer.

## Considered options

1. **Devin's handoff only after its transfer behaviour is verified for that direction and session, else transcript replay** used for other coding agents; the cloud send dialog names exactly what would leave.
2. **Push the branch for the person and start the cloud session from it** — the cloud sees committed work through the normal repository path, but Dodaios would write to the person's repository and uncommitted edits would still stay behind.

## Decision outcome

**Chosen:** Verified handoff with transcript fallback. An advertised capability alone is insufficient to promise that local changes moved.

## Consequences

**Positive**
- Once verified for a direction, handoff can move work in progress without a push.

**Negative**
- Two code paths for one switch; transcript fallback does not move uncommitted changes, which the person must see.

**Neutral**
- The first signed-in acceptance run must record the transfer result in each direction before enabling handoff.

## Probe result (2026-11-28)

The local agent offers a `handoff` command and the `cognition.ai/pickup` capability. Local to cloud may use `/handoff` as the turn's prompt; cloud to local may use pickup. Neither transfer of uncommitted changes nor its effect on the local branch has been observed in a signed-in session. Use transcript fallback until each direction is verified.

## Links

- Spec: [spec.md](../spec.md)
- SAD: [sad.md](../sad.md) §4
