# ADR 0001 — Local speaker hints are not authentication

Status: Accepted (design baseline only; pending owner/security review before implementation or release)
Date: 2026-12-30

## Context and drivers

See [spec](../spec.md) and [SAD](../sad.md). Minimize new privileges, dependencies, boot work and duplicated implementation.

## Considered options

- Chosen: Use reference ONNX speaker embedding algorithm with separate versioned encrypted local profile store; unknown or unavailable is non-privileged; independent authorization always.
- Rejected alternatives: Use reference fail-open owner.npy; cloud biometrics; custom model training.

## Decision outcome

Use reference ONNX speaker embedding algorithm with separate versioned encrypted local profile store; unknown or unavailable is non-privileged; independent authorization always.

## Consequences

Reuse portable CPU inference and avoid cloud data. Enrollment consent, calibration, deletion and secure-key support add work. No default rollout until measured.

## Verification

Relevant acceptance criteria in spec and [test plan](../test-plan.md); review against actual fork symbols before code. No implementation implied by this ADR.
