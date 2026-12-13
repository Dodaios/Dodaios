---
title: Nelson Home Assistant connector expansion tasks
status: in-progress
updated_at: 2026-12-12
spec: docs/features/nelson-home-assistant-connector/spec.md
---

# Tasks and traceability

| ID | Task | Depends on | AC | Done when |
| --- | --- | --- | --- | --- |
| T01 | Verify endpoints, commands and admin requirements against the installed HA source | none | all | Evidence in spec §1. |
| T02 | Spec, architecture, ADR, test plan | T01 | all | This folder. |
| T03 | `home_assistant_ws.py`: auth, commands, error mapping | T02 | 19 | Unit tests green. |
| T04 | `home_assistant_summaries.py`: caps, redaction, summaries | T02 | 01-17, 20 | Unit tests green. |
| T05 | Tool actions, schema, `risk_tier_for_args` | T03, T04 | 01-20 | Unit tests green, ruff clean. |
| T06 | Regenerate model-text snapshots | T05 | NFR-5 | Snapshot tests green. |
| T07 | Update bundled skill and references | T05 | 21 | Skill tests green. |
| T08 | Gates, selected tests, read-only live smoke | T06, T07 | all | `validation.md`. |
| T09 | Land through `scripts/agent_land.py` | T08 | — | PR merged or blocker recorded. |
