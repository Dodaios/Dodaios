---
status: Accepted
owner: "GVRO"
reviewers: ["Tech Lead", "Security Lead"]
updated_at: "2026-11-28"
feature_size: "L"
ticket: "none"
---

# 0008 — Gate a folder's Devin settings behind a trust keyed on their content

- **Status:** Accepted
- **Date:** 2026-11-28
- **Deciders:** GVRO (owner) with the agent, during the design walk on 2026-11-28

## Context

A project can carry its own Devin settings (`.devin/config.json`, `.devin/config.local.json`, `.devin/mcp_config.json`, `.devin/mcp_config.local.json`) that start tools or allow commands before any approval request. The CLI's own workspace trust cannot be shown headless. Dodaios' existing trust helper writes vendor config files, which is not wanted here.

## Decision drivers

- Spec AC-12d: nothing from a folder's Devin settings runs before the person trusts the folder; a change asks again; cancel holds for one turn.
- Spec §6.1 abuse case: a repository's settings start a tool at session open.

## Considered options

1. **A Dodaios-side trust table keyed on the folder and a digest of those files**, checked before every local Devin turn; Devin is started with its own trust check off only after the gate passed.
2. **Write Devin's own trust state** for the folder — ties the gate to an undocumented vendor format and cannot notice a change of the files.

## Decision outcome

**Chosen:** The Dodaios-side table keyed on the content digest. It meets the ask-again-on-change rule and never edits Devin's files.

## Consequences

**Positive**
- A pull or checkout that changes the settings asks again (AC-12d).

**Negative**
- A user-level Devin config outside the project is not covered; it is the person's own setting.

**Neutral**
- Devin Cloud is not gated: those settings act on Cognition's machine.

## Links

- Spec: [spec.md](../spec.md)
- SAD: [sad.md](../sad.md) §4, §5
