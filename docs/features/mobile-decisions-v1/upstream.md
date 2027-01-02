# Upstream and fork evidence

Checked 2026-12-05; re-query before integration.

| Reference | Observed state | Consequence |
|---|---|---|
| [Original companion #1318](https://github.com/Dodaios/Dodaios/pull/1318) | Merged 2026-11-10, `1fa8b8c6cca43c9f8440395d48f3f0a8eb2ee3cb` | Reuse pairing, mobile entry, push and approval surface |
| [Upstream main](https://github.com/Dodaios/Dodaios/tree/9fb1f18a3215e9ae62d79b9f413a94839495fd3e) | Latest inspected main, `9fb1f18a3215e9ae62d79b9f413a94839495fd3e` (PR #2296, CI ratchet baselines) | Mobile questions still lack answer controls |
| [Security #2282](https://github.com/Dodaios/Dodaios/pull/2282) | OPEN, head `74be49595badb9dbbaf0face396dd5d6fe0a8b81` (merge of `dd858c8e281cd599328a64975a17f687ffef09cc` + `9fb1f18`), auto-merge enabled | Proposed mobile cookie/Origin checks, push-key keyring migration and unrelated SSH trust work; not merged |
| #2282 checks | Run `47535577592` failed: `python contracts (fast)`, `tests-linux (1)` (`test_secret_slots_coverage::test_every_saved_credential_name_can_be_found_again`), `CI gate` | Not production-ready; failure cause not diagnosed upstream |
| [Fork update #4](https://github.com/GVRO2/Dodaios/pull/4) | OPEN; upstream reconciliation and media hardening | Independent work, untouched by this SDD |
| Fork main | `ed4b0cba5df67259c661f6220f3a6a5107d3f58c` | Implementation base, preserving fork-specific work |

## T1 disposition (2026-12-05)

#2282 stayed open with red CI, so per the integration policy below the fork
ports only the mobile-security subset at head `74be49595badb9dbbaf0face396dd5d6fe0a8b81`:

- `dodaios/mobile/webpush.py` — VAPID private key moves to the OS keyring
  (`mobile_vapid_private_key`) with a 0600 file fallback and legacy-file migration.
- `dodaios/ui/web/mobile_routes.py` — redeem returns `paired: true` and sets the
  device cookie; `/me` upgrades a legacy Bearer token once; unpair clears it.
- `dodaios/ui/web/surface_security.py` — `jarvis_mobile` HttpOnly
  `SameSite=Strict` cookie scoped to `/api/mobile/app`, `mobile_cookie` auth
  kind, Origin/fetch-metadata CSRF checks on unsafe methods, plus the upstream
  session rate-limit and security-header baseline the fork lacked.
- `dodaios/ui/web/frontend/src/mobile/{api.ts,api.test.ts,app.ts}` — no token in
  web storage; `credentials: "same-origin"`; silent pairing probe.
- `tests/unit/mobile/test_webpush.py`, `tests/unit/ui/web/test_mobile_routes.py`
  — keyring/migration and cookie/CSRF/legacy-upgrade coverage (TP-02).

The SSH TOFU parts of #2282 (`dodaios/computers/*`, `computers_routes.py`,
computer locales, `ComputerDetail.tsx`, `ConnectDialog.tsx`, `computersApi.ts`,
`test_ssh_end_to_end.py`) were inspected and deliberately not imported. The fork
had no local changes in the eight ported files, so checking out the PR head also
absorbed upstream main's own hardening of the same files (push-endpoint SSRF
guards, public-only push HTTP client, session rate limiting, security headers).

Local evidence: `pytest tests/unit/mobile/test_webpush.py
tests/unit/ui/web/test_mobile_routes.py` 21 passed;
`pytest tests/unit/ui_web/test_surface_security*.py
tests/integration/test_web_surface_security.py` 122 passed;
`vitest run src/mobile/api.test.ts` 7 passed; `npm run build` clean; `ruff`
clean on touched files.

## Evidence anchors

- `docs/mobile-companion.md`: current scope and transport prerequisites.
- `dodaios/mobile/devices.py:54`: no current permission/session-scope fields.
- `dodaios/ui/web/mobile_routes.py:347`: lead-only inbox; `:373` general text send; `:403` approvals; `:428` audio.
- `dodaios/mobile/timeline.py:60`: bounded event-tail projection truncates previews and question details; it is not authoritative pending state.
- `dodaios/mobile/notify.py:94`: agent attention may notify about a non-lead conversation that the current mobile view cannot act on.
- `dodaios/agent_chat/service_parts/questions.py:257`: live answer and whole-card validation; `turn_prompts.py:97`: deferred card reconstruction.
- `dodaios/agent_chat/service_parts/approvals.py:237`: pending/session checks; `:684`: historical approvals without a live waiter are stale.
- `dodaios/agent_runtimes/acp.py:697`: current allow/deny fallback can select permanent options; V1 must prohibit this fallback for restricted decisions.
- `dodaios/agent_chat/approval_defer.py:126`: settlement and continuation are separate operations, not a durable exactly-once transaction.

Line anchors refer to the fork base and must be rechecked after rebasing.

## Integration policy

T1 rechecks both repositories, exact security diff and CI. Prefer an accepted upstream merge. If #2282 remains open, produce a reviewed fork integration plan for the needed changes; do not import the entire branch or unrelated SSH work automatically. This SDD changes neither #2282 nor #4.

This feature owns restricted grants, conversation authorization, question response controls, once-only semantics, reconciliation and private notifications. #2282 owns the proposed cookie/keyring migration. That migration does not establish decision scopes, server expiry or external-network readiness.
