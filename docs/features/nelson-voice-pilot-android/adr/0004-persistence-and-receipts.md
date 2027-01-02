# ADR 0004 — Local encrypted profiles and explicit uncertain receipts

Status: Accepted (design baseline only; pending owner/security review before implementation or release)
Date: 2026-12-30

## Context and drivers

See [spec](../spec.md) and [SAD](../sad.md). Minimize new privileges, dependencies, boot work and duplicated implementation.

## Considered options

- Chosen: Use existing SQLite-compatible local store patterns with app-layer authenticated encryption via secure key provider, tombstones and durable operation receipts. No blind replay after dispatch.
- Rejected alternatives: Plain numpy files; automatic retries; new remote DB.

## Decision outcome

Use existing SQLite-compatible local store patterns with app-layer authenticated encryption via secure key provider, tombstones and durable operation receipts. No blind replay after dispatch.

## Consequences

Supports idempotence and recovery. OS actions are not transactional; uncertain is unavoidable and must be exposed. Backup restore must honor revocations.

## Verification

Relevant acceptance criteria in spec and [test plan](../test-plan.md); review against actual fork symbols before code. No implementation implied by this ADR.
