---
status: Draft
owner: "GVRO"
reviewers: ["Tech Lead"]
updated_at: "2026-12-26"
feature_size: "S"
---

# Spec — grok-usage-limits

> **Backlog:** BL-001 in [ideas.md](../../backlog/ideas.md).
> **Reference module / docs / channels used:** `dodaios/agent_usage.py` (`_grok_build_usage`, `AccountUsage`, `UsageWindow`, `collect`) and `dodaios/grok_build_auth.py` (`uses_unified_login`, binary resolution), read at commit `9f700f0e56`; `grok usage --help` and one `grok usage --json` run on CLI 2.0.21 (unified login), 2026-12-26.

## 1. Context

The agents panel shows each seat's remaining plan budget: a bar per limit, a reset time and a plan name. For a Grok seat on the current CLI (2.x, unified login) the row says "Grok Build 2 does not share its plan usage with Dodaios yet." The owner cannot see how close Grok is to its limit, while every other agent shows it.

The old reader called a 1.x billing endpoint with the 1.x login token. With the unified login, that token belongs to another service. It must never go to that endpoint, so the reader stops at "unsupported".

CLI 2.0.21 now has a read-only command for this: `grok usage --json` prints the plan's usage limit without starting a model turn. On the owner's machine it returned:

```json
{"status":"ok","plan":"Free","period":null,"usedPercent":70.5,
 "resetsAt":"2027-01-13T02:50:57Z","payAsYouGo":{"mode":"disabled"},"partialFailure":null}
```

The command starts Grok's own background service when it is not running and exits on its own (exit 0, nothing on stderr). Dodaios reads no token and makes no network call for this; the CLI does both itself.

Committed approach: for a signed-in unified-login seat, the usage reader runs `grok usage --json` for that seat and maps the result onto the existing usage model. Nothing in the panel, the routes or the frontend changes shape.

Verified on 2026-12-26: `GROK_HOME` selects the login `grok usage` reads. With an empty Grok home the command exits 1 with "Not signed in" on stderr and prints no JSON.

Assumptions taken during specification, open to veto:

- When `period` is not null, its shape is not known yet (only `null` has been seen). An unrecognised period still shows the limit, as kind `other` with no window length.
- `payAsYouGo` is not shown: the panel has no place for it today, and showing it is a separate idea.

## 2. Goals

- A Grok seat on the unified login shows its plan limit like any other agent: percent used, severity, reset time and plan name.
- Reading it never blocks the app and never spends a model turn or a paid call.
- A failure to read says so, and does not look like zero usage.

## 3. Non-goals

- Changing the 1.x reader (the xAI login path stays as it is).
- Pay-as-you-go state, per-session token or cost usage (`grok usage <SESSION_ID>`).
- New panel layout, routes or settings.
- Resetting or buying Grok usage.

## 4. User stories

### US-01: See Grok's limit

**As a** person with a Grok seat
**I want** the agents panel to show how much of Grok's plan limit I have used and when it resets
**So that** I know before a turn fails on the limit

### US-02: Know when it cannot be read

**As a** person with a Grok seat
**I want** a clear message when Grok's usage could not be read
**So that** I do not take a missing reading for an unused plan

## 5. Acceptance criteria

### AC-01 (US-01) — happy path

**Given** a signed-in Grok seat on the unified login and `grok usage --json` returning `status: "ok"` with a numeric `usedPercent`
**When** the panel reads usage for that seat
**Then** the seat reports status `ok` with one window whose percent is `usedPercent` clamped to 0–100, whose severity follows the shared thresholds, whose reset time is `resetsAt` as ISO-8601 UTC, whose plan name is `plan`, with source `live`

### AC-02 (US-01) — happy path

**Given** the same seat and a response whose `period` names a weekly or monthly window
**When** usage is read
**Then** the window carries that kind and length, as the 1.x reader does; an unrecognised or null `period` gives kind `other` and no length, and the limit is still shown

### AC-03 (US-01) — cross-context

**Given** two Grok seats with different logins
**When** usage is read for both
**Then** each reading comes from its own seat's Grok home, never from the other seat's or the default home

### AC-04 (US-02) — error

**Given** `grok usage --json` exits non-zero, times out, prints no JSON, or returns a `status` other than `ok` or no numeric `usedPercent`
**When** usage is read
**Then** the seat reports status `unavailable` with no window and the message "Grok Build usage could not be read. Reconnect if the login expired." (the 1.x reader's wording, already translated); the CLI's stderr is logged, never shown

### AC-05 (US-02) — error

**Given** the `grok` binary cannot be found
**When** usage is read for a seat that the stored login marks as unified
**Then** the seat reports `unavailable` naming that the Grok CLI was not found, never `ok` with zero

### AC-06 (US-01) — domain invariant

**Given** the rule that the unified login token is never sent to the 1.x billing host
**When** usage is read for a unified-login seat
**Then** no HTTP request is made by Dodaios; only the CLI process runs

### AC-07 (US-01) — domain invariant

**Given** a seat that is signed out or not on a subscription
**When** usage is read
**Then** it reports `signed_out` as today, and the CLI is not run

## 6. Non-functional requirements

| Aspect | Target | Measurement |
|---|---|---|
| Event loop | 0 blocking calls on the serving loop | the read runs inside `collect`'s worker pool, as every reader does; unit test asserts the subprocess path is only reached from the reader |
| CLI run time bound | ≤ 20 s hard timeout per read, then `unavailable` | unit test with a fake process that hangs |
| Read frequency | at most once per seat per `USAGE_TTL_S` (60 s) | existing TTL cache; no new polling |
| Platforms | Windows, macOS, Linux, headless | subprocess uses `NO_WINDOW_CREATIONFLAGS` and UTF-8 stdout; no screen or audio needed |
| Cost | 0 model turns, 0 paid API calls | the command reads plan state only |

## 6.1 Security / privacy

- **Data classification:** internal. Percent used, reset time and plan name of the person's own seat.
- **Personal data touched:** none new. No token is read or stored by this path.
- **AuthZ/AuthN impact:** none; the CLI uses the seat's existing login.
- **Abuse cases:** a hostile `PATH` entry named `grok` is the same risk every Grok turn already accepts; the binary is resolved by the existing resolver. CLI output is parsed as JSON only, never executed or shown raw.
- **Security review:** Not required beyond normal review: no new input surface, no new credential handling.

## 7. Metrics / KPIs

No telemetry. Checked by hand and by tests.

- **Grok seats on the unified login that show a plan limit** — baseline: 0 (always "unsupported"); target: every signed-in seat whose CLI answers, at release.
- **Readings shown as `ok` with made-up numbers when the CLI failed** — target: 0 (AC-04, AC-05).

## 8. Open questions

- **Deferred** (owner: GVRO, due: the first paid-plan reading): the shape of a non-null `period` is unverified. AC-02 keeps the limit visible either way, so implementation does not wait on it.

## Test plan

Unit tests in `tests/unit/` next to the existing usage-reader tests, with the CLI process faked (no real `grok` run in CI):

| Test | Covers |
|---|---|
| ok payload → one window with percent, severity, resets_at, plan | AC-01 |
| weekly / monthly / null / unknown `period` → kind and length | AC-02 |
| seat config dir passed as `GROK_HOME` to the process env | AC-03 |
| non-zero exit, timeout, invalid JSON, `status != ok`, missing `usedPercent` → `unavailable` | AC-04 |
| binary missing → `unavailable` with CLI-not-found message | AC-05 |
| unified-login path makes no `_http_get_json` call | AC-06 |
| signed-out seat → `signed_out`, process never started | AC-07 |
| subprocess called with `NO_WINDOW_CREATIONFLAGS`, UTF-8, timeout | NFR |

Manual: one panel check on the owner's machine with the real CLI, after merge.
