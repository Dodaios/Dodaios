---
title: Nelson Home Assistant expertise delivery tasks
status: in-progress
updated_at: 2026-12-12
spec: docs/features/nelson-home-assistant-expertise/spec.md
---

# Tasks and traceability

| ID | Task | Dependencies | AC | Done when |
| --- | --- | --- | --- | --- |
| T01 | Capture the actual Dodaios tool schema, existing skill, HA configuration counts and chat #de6114 context without secrets | none | 06, 14, 16 | Inventory and source limits recorded in spec. |
| T02 | Write spec, architecture, ADR, risk model and capability matrix | T01 | 04-16 | SDD separates knowledge from executable actions. |
| T03 | Write AC-to-scenario test plan | T02 | 01-16 | Every criterion maps to a scenario. |
| T04 | Extend the existing skill entrypoint, preserving plugin metadata and routing | T03 | 01, 07-10, 13-14 | Skill parser accepts frontmatter; safety boundary stated. |
| T05 | Add focused references for HA model, operations, design and diagnostics | T04 | 01-12, 14-15 | References resolve and use primary docs. |
| T06 | Review examples against native tool schema and sensitive-action boundaries | T05 | 07-11, 14, 16 | No unsupported operation appears as available now. |
| T07 | Run targeted tests and relevant Dodaios gates; capture exit codes | T06 | 13, 16 | Results recorded without live home mutation. |
| T08 | Reconcile isolated worktree, commit and follow Dodaios landing procedure | T07 | 13 | Source and deployed state reported separately. |

## Capability backlog outside this task

These are **not** implicit authorization to expand the connector:

1. Read-only service/action catalog for validating domain, service and fields before actuation.
2. Read-only area, device and entity registries for reliable room resolution.
3. History and event subscriptions with privacy controls and freshness metadata.
4. Typed, policy-gated action adapters with exact targeting, idempotency and uncertain-outcome handling.
5. Separate design for automation, script, scene, helper and dashboard editing, including preview, diff, rollback and approval.
6. Separate high-risk policy decision for locks, alarms, garages and whole-home targets.

The above work needs a new specification and tests. The current task ends with knowledge and operating guidance for the three-action connector.
