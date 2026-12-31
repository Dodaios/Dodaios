# ADR 0005 — Explicit foreground Android Pilot

Status: Accepted (design baseline only; pending owner/security review before implementation or release)
Date: 2026-12-30

## Context and drivers

See [spec](../spec.md) and [SAD](../sad.md). Minimize new privileges, dependencies, boot work and duplicated implementation.

## Considered options

- Chosen: Accessibility service acts only in active foreground user-started session; local policy denies protected surfaces and stops at lifecycle boundaries; exact on-device approval for protected allowed actions.
- Rejected alternatives: Always-on service; server-only trust; automatic permission granting.

## Decision outcome

Accessibility service acts only in active foreground user-started session; local policy denies protected surfaces and stops at lifecycle boundaries; exact on-device approval for protected allowed actions.

## Consequences

Limits accessibility attack surface; some apps cannot be automated, which is intentional. No banking, lockscreen, permission or security dialog automation.

## Verification

Relevant acceptance criteria in spec and [test plan](../test-plan.md); review against actual fork symbols before code. No implementation implied by this ADR.
