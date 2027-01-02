# Validation plan

Status: Planned. None of the runtime tests below were executed for this documentation delivery.

| Test ID | AC coverage | Evidence required |
|---|---|---|
| TP-01 pairing/grant | AC-01, AC-02, AC-13 | Expired/used code, bound session set, unknown policy, legacy re-pair, no scope self-expansion |
| TP-02 boundary matrix | AC-02, AC-10, AC-14 | Missing/revoked/expired cookie, mixed mobile+admin identity, Origin/CSRF, hostile Host/forwarding, old bearer, denied method/path/socket |
| TP-03 authoritative pending | AC-03, AC-07, AC-11, AC-12 | Non-lead sessions, >160 events, pagination, expired waiter, deferred restart, deleted/unenrolled session and unsupported adapter |
| TP-04 whole-card question | AC-04, AC-05, AC-11 | Single/multi/text, no recommended auto-answer, missing/duplicate/unknown indexes, text prohibited, immutable accepted answer values in mixed cards, accepted-field overwrite rejection, and no partial writes |
| TP-05 approval semantics | AC-06, AC-07, AC-11, AC-14 | Exact argument binding, changed preview, large/redacted context, only permanent ACP options, credential/plan/standing-rule rejection |
| TP-06 receipt/races | AC-08, AC-09, AC-10 | Concurrent phone/desktop, repeated operation, changed payload, new operation for resolved decision, revoke between validation and commit, action edit/cancel/expiry racing lock acquisition or dispatch, read-only operation lookup after lost first response |
| TP-07 crash matrix | AC-08, AC-09, AC-13 | Kill/fault before reserve, after reserve (ready becomes expired/desktop-required), after dispatching, after runtime receipt and before ack persistence; no extra fake continuation |
| TP-08 private push | AC-03, AC-10, AC-12, AC-14 | Generic payload sentinel scan, filtering, throttle, revoked subscription, 404/410 removal, denied permission, SSRF endpoint rejection |
| TP-09 mobile UI | AC-04, AC-05, AC-06, AC-07, AC-09, AC-12 | All screen states, touch targets, keyboard, locale parity, no persisted decision content or offline approval queue |
| TP-10 composite E2E | AC-01 through AC-14 | Real middleware/store/UI with fake runtime: pair, notify, answer, allow, deny, duplicate, restart, revoke and forbidden direct send |
| TP-11 real deployment | AC-03, AC-06, AC-09, AC-10, AC-12 | Separate Dev app, owner-selected phone over external network/private HTTPS, notification/open/decision/revoke; harmless fake action, no paid turn |

## Test placement and progression

Extend `tests/unit/mobile`, `tests/unit/ui/web/test_mobile_routes.py`, `tests/integration/test_web_surface_security.py`, shared question/approval tests and `frontend/src/mobile/*.test.ts`. Use existing fakes; do not mock a boundary that a fake already covers. Add focused store/coordinator crash tests and a composite UI+API journey. Parameterize the registry of CLI planners and ACP capability combinations rather than one named provider.

Write meaningful failing security/state tests first, then implementation. Run repository affected-test selection and static gates from the isolated worktree. Run full frontend build only when UI code changes, inspect the served Dev bundle and validate the actual Dev app; never substitute a generated screenshot for runtime acceptance.

## Release gates

1. Reviewed upstream security baseline and exact fork diff recorded (T1).
2. Scoped authentication, legacy migration, semantic revisions and once-capabilities pass negative tests.
3. Shared desktop/mobile races and crash tests show zero extra resumptions; uncertain delivery stays blocked.
4. Composite fake-driven journey and platform/headless contracts pass; all five locales complete.
5. CI passes on the exact candidate; pre-existing failures are classified with evidence, not called green.
6. Real external-network phone journey recorded separately. Owner supplies device/network account choices before this step; no fabricated acceptance.

Documentation delivery checks: local links, OpenAPI references, tasks DAG/inverse links, story/AC/task coverage, no placeholders, English text, diff privacy and whitespace. These checks do not prove runtime behavior.
