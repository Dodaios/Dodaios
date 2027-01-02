# TP-11 — Real external-network acceptance report

Task: T12. Status: **blocked — awaiting owner-run acceptance** (no false
remote-readiness declaration; fill every field with observed evidence or
leave the row explicitly failed/blocked).

## Candidate

| Field | Value |
|---|---|
| Candidate SHA | `d1398f0c2` (code candidate; record exact `git rev-parse HEAD` when owner-run TP-11 executes) |
| Branch / PR | `codex/mobile-decisions-v1` / PR #5 |
| App under test | Dodaios Dev app (never the `main` install) |
| Date / time | |

## Owner-selected device and network (OQ-01)

| Field | Value |
|---|---|
| Phone model | |
| OS version | |
| Browser | |
| Private-network provider / account | (e.g. Tailscale, Cloudflare Tunnel, paired VPS) |
| Public origin used | `https://…` |
| Browser login lock (`ui.require_browser_login`) | on / off |

## Steps and observed results

| # | Step | AC | Expected | Observed | Result |
|---|---|---|---|---|---|
| 1 | Pair phone with selected conversations only | AC-01 | Inbox shows only enrolled decisions; no scope expansion | | ☐ pass ☐ fail ☐ blocked |
| 2 | Pending decision triggers generic push | AC-03 | Notification has no content/summary; opening loads authorized state only | | ☐ pass ☐ fail ☐ blocked |
| 3 | Review + Allow once / Deny once on exact action | AC-06 | Decision applies once, visible on phone and desktop | | ☐ pass ☐ fail ☐ blocked |
| 4 | Incomplete/invalid question submission | AC-05 | Field errors, question stays open, nothing resumes | | ☐ pass ☐ fail ☐ blocked |
| 5 | Lost connectivity / restart during delivery, then reconnect | AC-09 | Reconciles authoritative state; accepted vs unconfirmed distinguished; nothing auto-replayed | | ☐ pass ☐ fail ☐ blocked |
| 6 | Push denied / computer unavailable | AC-12 | Explicit status; manual refresh works; stale snapshots never shown as current | | ☐ pass ☐ fail ☐ blocked |
| 7 | Revoke phone on desktop; legacy credential check | AC-10, AC-13 | Next call denied (401); sensitive views cleared; legacy gains nothing | | ☐ pass ☐ fail ☐ blocked |

## Evidence

- Screenshots / screen recordings: (attach or describe)
- Server logs excerpt (redacted):

## Rollback plan

Revoking mobile credentials (`Settings → Phone → Remove`) and/or disabling
the HTTPS ingress restores the pre-feature posture before any older binary
is run; recorded here:

- [ ] Rollback steps verified or documented:

## Disposition

- [ ] TP-11 evidence complete — T12 can close.
- [x] Partially blocked — rows 1–7 blocked (owner deferred external-network TP-11 acceptance; no remote-readiness declaration); T12 stays open.
