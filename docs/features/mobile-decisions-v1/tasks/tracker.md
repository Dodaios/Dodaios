# Task tracker

T1–T11 implemented on `codex/mobile-decisions-v1`; T12 not started (needs owner device).

| Task | Status | Step | Evidence |
|---|---|---|---|
| [T1](t1.md) | done | Security baseline ported | [upstream.md](../upstream.md) "T1 disposition"; 21 + 122 + 7 tests, ruff and `npm run build` clean |
| [T2](t2.md) | done | Versioned restricted grants | `PairedDevice` grant fields + `issue_code(session_ids)`/`redeem`/`authenticate` expiry in `devices.py`; `pair/code` enrollment + legacy-route denial in `mobile_routes.py`; 31 mobile/route tests + 1431 ui/web+ui_web tests, ruff clean |
| [T3](t3.md) | done | Authoritative pending projection | `dodaios/mobile/decisions.py` + `GET /api/mobile/app/decisions[/{id}]`; 12 projection tests + 2 route tests; TP-03 cases covered (enrolled non-lead, old tails, unsupported adapter, absent waiters) |
| [T4](t4.md) | done | Decision receipts + dispatch intents | `mobile_decisions`/`mobile_receipts`/`mobile_dispatch_intents` tables + `agent_chat/decision_ledger.py`; 8 ledger tests (idempotent reserve, races, recover, purge) + store regression subset green |
| [T5](t5.md) | done | Shared commit path | `mobile/coordinator.py` + 4 routes (answers/approval/operations/receipts); grant recheck, ledger reserve, dispatch via shared service path, uncertain never replayed; 8 coordinator + 2 route tests, 84-test subset green, ruff clean |
| [T6](t6.md) | done | Strict whole-card validation | Contract Answer shape (index + option_indices|text), field_errors 422 before reservation, accepted fields read-only, uuid operation_id; 14 coordinator tests incl. TP-04 live/deferred/multi/text/invalid, 90-test subset green, ruff clean |
| [T7](t7.md) | done | Once-only approval enforcement | credentials/plan tools/unsafe previews -> desktop_required in projection; bodies extra=forbid; allow_once/deny_once map to plain allow/deny only; TP-05 tests (credential, plan, revision binding, deny) + 93-test subset green |
| [T8](t8.md) | done | Scoped private notifications | attention pushes require V1 grant + enrolled session, generic payload (no summaries), per-device+revision dedupe; 3 TP-08 tests, 88-test subset green, ruff clean |
| [T9](t9.md) | done | Mobile decision UI | `src/mobile/app.ts` rewritten as SCR-02..05 decision surface (inbox, question review, exact-action approval, receipt states); composer/mic removed; `api.ts` gains decisions/answers/approval/operations/receipts methods; 33 new `mobile.app` strings across 5 locales; vitest 16 mobile + 68 parity green, `npm run build` clean |
| [T10](t10.md) | done | HTTPS enrollment + recovery UX | `GET /api/mobile/sessions` picker + `session_ids` in pair/code; status reports `origin` + `browser_login_required`; HTTPS QR uses served origin; PhoneView shows scope/capabilities/expiry/login-lock/legacy re-pair; truthful unpair failure; 23 route tests + 6 PhoneView tests + parity green |
| [T11](t11.md) | done | Composite E2E journey | `tests/integration/test_mobile_decisions_e2e.py` — real middleware/store/ledger, fake runtime+push: enrollment, scoped generic notification, whole-card answers, allow_once, idempotent/conflict/stale/raced submissions, revoke, restart->uncertain; 2 tests + 101-test subset green |
| [T12](t12.md) | todo | Not started | None |
