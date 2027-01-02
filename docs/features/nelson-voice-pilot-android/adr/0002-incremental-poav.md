# ADR 0002 — Incremental execution inside existing POAV

Status: Accepted (design baseline only; pending owner/security review before implementation or release)
Date: 2026-12-30

## Context and drivers

See [spec](../spec.md) and [SAD](../sad.md). Minimize new privileges, dependencies, boot work and duplicated implementation.

## Considered options

- Chosen: Use bounded complete-line parser and one-action observe/act/verify adapter under existing POAV lease and risk policy. Stream overlap is allowed only until next safe verified dispatch.
- Rejected alternatives: Replace POAV with external Pilot; execute raw stream; retain full batch only.

## Decision outcome

Use bounded complete-line parser and one-action observe/act/verify adapter under existing POAV lease and risk policy. Stream overlap is allowed only until next safe verified dispatch.

## Consequences

Preserves coordinate/verification contracts; may reduce first-action latency but needs benchmark. Stop and stale frame guards remain mandatory.

## Verification

Relevant acceptance criteria in spec and [test plan](../test-plan.md); review against actual fork symbols before code. No implementation implied by this ADR.
