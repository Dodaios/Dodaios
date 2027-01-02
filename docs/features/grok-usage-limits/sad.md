---
status: Draft
owner: "GVRO"
reviewers: ["Tech Lead"]
updated_at: "2026-12-26"
feature_size: "S"
target_surfaces: [backend-service]
---

# Software Architecture Document — grok-usage-limits

## 1. Introduction and goals

**Intent.** A Grok seat on the unified login reports its plan limit through the existing usage model, read from `grok usage --json`, so the agents panel draws it like every other agent's.

**Top-3 quality goals:**

1. Honesty: a failed read is `unavailable`, never a zero.
2. Responsiveness: the read stays off the serving loop and inside the existing TTL.
3. Credential safety: Dodaios never handles the unified login token.

Decisions in this document were taken by the agent at the "easy" depth, open to veto.

## 2. Constraints

- Every `subprocess` passes `NO_WINDOW_CREATIONFLAGS` and reads stdout as UTF-8 (root `AGENTS.md`).
- No new work on the boot critical path; no polling. Reads go through `agent_usage.collect` and its TTL.
- Windows, macOS, Linux and headless servers.

## 3. Context and scope

The agents panel asks `agent_usage.collect` for every seat. `collect` runs one reader per platform in a worker pool and caches each result for `USAGE_TTL_S`. The Grok reader is `_grok_build_usage`. External system: the `grok` CLI, which talks to xAI and its own background service itself.

## 4. Solution strategy

Replace the unified-login "unsupported" branch of `_grok_build_usage` with a call to a small helper that runs `grok usage --json` with the seat's `GROK_HOME`, parses the JSON and maps it to one `UsageWindow`. The 1.x branch is untouched.

## 5. Building block view

| Block | Change |
|---|---|
| `dodaios/agent_usage.py` `_grok_build_usage` | unified branch calls `_grok_cli_usage(account)` |
| `dodaios/agent_usage.py` `_grok_cli_usage` (new function, same module) | resolve binary, run CLI with timeout, parse, map |
| `dodaios/grok_build_auth.py` | reused: binary resolution, `uses_unified_login` |

No new module, route, config field or frontend change.

## 6. Runtime view

```mermaid
sequenceDiagram
  participant P as Panel (collect worker)
  participant R as _grok_build_usage
  participant C as grok CLI
  P->>R: read(account)
  R->>R: stored login signed in + subscription?
  alt signed out
    R-->>P: signed_out (CLI not run)
  else unified login
    R->>C: grok usage --json (GROK_HOME=seat dir, timeout 20 s)
    alt exit 0, status ok, numeric usedPercent
      C-->>R: JSON
      R-->>P: ok, one window, plan
    else missing binary / non-zero / timeout / bad JSON
      R-->>P: unavailable + message
    end
  end
```

## 7. Deployment view

<!-- N/A: reuses the existing deployment unit, no infra change -->

## 8. Crosscutting concepts

- Errors: every failure path logs the reason (stderr trimmed, never the token) and returns `unavailable`.
- Observability: existing usage observers see the new `ok` readings without change.

## 9. Architecture decisions

No ADR: the change is local to one reader, reversible and has no competing design that crosses modules. Reading the CLI instead of calling a 2.x HTTP endpoint keeps the token out of Dodaios (AC-06).

## 10. Quality requirements

See spec §6. The 20 s timeout bounds the worker; the TTL bounds the frequency.

## 11. Risks and technical debt

- The CLI's JSON is not a published contract. A changed shape lands in AC-04 (`unavailable`), not in wrong numbers.
- First read may start Grok's background service; this is the CLI's own behaviour and already happens on any Grok turn.

## 12. Glossary

- **Unified login**: the sign-in Grok CLI 2.x uses; its token belongs to another service.
- **Seat**: one signed-in agent account with its own config directory.
