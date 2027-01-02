---
status: Draft
updated_at: "2026-11-28"
---

# API derivation and sync report

The OpenAPI file is a **proposed delta**, not a claim that its three Devin routes exist. It follows the existing `/api/agent-chat` router, SQLite model, spec ACs and SAD §6. No route in this proposal starts a Devin process. The send gate runs again on the existing `POST /sessions/{session_id}/messages`, so a consent answer cannot bypass a changed folder or thread.

## Reused routes

| User stories | Existing transport | Feature addition |
|---|---|---|
| US-01, US-07 | `/api/clis/{name}/install`, `/api/agent-accounts/{account_id}/login` and login-flow code routes | Devin registration, install and browser/token sign-in; no new path. |
| US-02, US-03, US-06 | `POST /api/agent-chat/sessions/{session_id}/messages`; `GET /sessions/{session_id}`; `/sessions/{session_id}/ws` | The planner applies folder/cloud gates and streams the normal events. A refused send keeps the composer text. |
| US-04 | `PATCH /api/agent-chat/sessions/{session_id}` with `permission_mode`; `POST /sessions/{session_id}/approvals/{approval_id}` | Devin mode ladder and ACP permission mapping. |
| US-05 | `POST /api/agent-chat/sessions/{session_id}/cancel` | Local containment; cloud reply cancel and persisted warning/link. |

## New operations and field origins

| Operation / fields | Origin | Confidence |
|---|---|---|
| `GET devin`: `mode`, `cloud.session_id`, `cloud.url`, `cloud.end_confirmed`, `cloud.history_choice`, `cloud.history_decided_through_seq` | `data-model.md` → `devin_thread_state` | Direct |
| `GET devin`: `cloud.may_still_be_working` | `cloud_session_id` and `cloud_end_confirmed_ms`; spec AC-15/16b | Derived |
| `GET devin`: `cloud.history_choice_required` | `history_decided_through_seq` versus latest local event sequence; AC-11c | Derived |
| `GET devin`: `folder_trust.required`, `folder_trust.settings_digest` | `devin_folder_trust` and current settings hash; AC-12d | Derived |
| `GET devin`: `cloud.repository_warnings` | SAD §6 read-only git check; AC-09 | Derived |
| `GET devin`: `cloud.repository_check_digest` | Current normalized git facts; `devin_thread_state.cloud_git_consent_digest` stores an accepted digest | Derived |
| `PUT folder-trust`: `settings_digest` | `devin_folder_trust.settings_digest`; server recomputes and compares | Direct |
| `PUT cloud-consent`: `history_choice`, `history_decided_through_seq` | `devin_thread_state`; AC-11c | Direct |
| `PUT cloud-consent`: `repository_warnings` | SAD §6 read-only git check; AC-09; server recomputes and compares | Derived |
| `PUT cloud-consent`: `repository_check_digest` | `devin_thread_state.cloud_git_consent_digest`; server recomputes and compares | Direct |

`session_id` is `agent_chat_sessions.session_id`. `mode` values come from Devin's offered modes and the thread permission ladder, so the contract intentionally does not freeze an enum. `settings_digest` is a SHA-256 string. The repository warnings are finite presentation codes derived from read-only git status, not stored columns. A missing project folder is a warning for Cloud and a block for local Devin.

## Bidirectional drift check

| Check | Result |
|---|---|
| Endpoint ↔ model | Pass for the three proposed routes: stored fields map to the two new tables; computed fields name their source. Existing transports cover the other four stories. |
| Error ↔ repository | Pass with existing FastAPI `{detail}` and `HTTPException` status convention; the generic skill template's `{code,message}` would create a second, incompatible envelope. Stale state uses `409`; no automatic retry. |
| Validation ↔ constraint | Pass: digest pattern, `history_choice` and nonnegative event sequence match the model. The server validates current state independently of client input. |
| Contract ↔ sequence and AC | Pass for US-01 to US-07 and AC-01 to AC-20 including suffixed ACs. The new route 409 branches correspond to changed settings/history in §6; install, approval, limit, Stop and resume errors stay on the reused routes. |

## Implementation checks

- Use the existing `SurfaceSecurity` boundary: `jarvis_session` cookie with trusted Origin, the control-key Bearer where accepted, or the existing local-open policy. Do not add an independent Devin credential.
- `PUT folder-trust` and `PUT cloud-consent` are idempotent updates of existing rows. The latter never sends a prompt. The message endpoint rechecks the exact current digest, event sequence and git-check digest before starting Cloud; the git consent is consumed by that new session. No separate `Idempotency-Key` mechanism is needed for these PUTs.
- Resolve `cloud.url` and event links through the Devin-origin allowlist before rendering. Do not persist a signed or token-bearing URL.
- Generate the implementation's FastAPI OpenAPI and compare its three routes and response shapes with this file. Existing reused route shapes stay governed by the code's generated OpenAPI.
