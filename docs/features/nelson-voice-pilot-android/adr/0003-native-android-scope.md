# ADR 0003 — Native companion with separate grant

Status: Accepted (design baseline only; pending owner/security review before implementation or release)
Date: 2026-12-30

## Context and drivers

See [spec](../spec.md) and [SAD](../sad.md). Minimize new privileges, dependencies, boot work and duplicated implementation.

## Considered options

- Chosen: Kotlin/Compose companion, separate native scope and per-device expiring credential; retain existing restricted PWA semantics. Reuse brain and optional local native fast paths.
- Rejected alternatives: Widen PWA grant; share desktop control key; import entire Tauri stack.

## Decision outcome

Kotlin/Compose companion, separate native scope and per-device expiring credential; retain existing restricted PWA semantics. Reuse brain and optional local native fast paths.

## Consequences

Native OS access and independent revocation; extra Android build/test burden. Native commands and accessibility are separate capabilities.

## Verification

Relevant acceptance criteria in spec and [test plan](../test-plan.md); review against actual fork symbols before code. No implementation implied by this ADR.
