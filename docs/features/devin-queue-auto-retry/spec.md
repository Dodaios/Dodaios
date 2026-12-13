---
status: Draft
owner: "GVRO"
reviewers: ["Tech Lead", "Security Lead"]
updated_at: "2026-12-12"
feature_size: "M"
---

# Spec — devin-queue-auto-retry

> **Glossary:** [CONTEXT](./CONTEXT.md) (extends [devin-agent CONTEXT](../devin-agent/CONTEXT.md) and
> [limit-auto-resume CONTEXT](../limit-auto-resume/CONTEXT.md))
> **Reference module / docs / channels used:** `docs/features/limit-auto-resume/`,
> `docs/features/devin-agent/`, `dodaios/agent_chat/limit_resume.py`, the Devin refusal words in
> `dodaios/agent_chat/devin_acp.py`, the Devin plan usage reader in `dodaios/agent_usage.py`, and
> Devin turn records in the local chat store (read-only).

## 1. Context

Devin behaves differently from the other coding agents when its allowance runs out. The owner reports
that Devin puts the request in its own queue and runs it when capacity returns. Dodaios treats it
like any other spent allowance: it waits for a reset time it does not know (for Devin it falls back
to a 6-hour guess, so the card said "back around 18:47" when nothing in Devin said so), and
meanwhile nothing happens. The real Devin turn recorded on 2026-12-12 ended with "Your weekly usage
quota has been exhausted… purchase on-demand usage or turn on auto-reload."

Why now: the owner uses Devin as the cross-brand target when other seats are spent, so a Devin stall
is the last one in the chain and blocks the work entirely.

Committed approach: for a Devin thread stopped by a spent allowance or by Devin's own queue,
the limit card gets one more choice: **"Retry automatically every 30 s"**. When picked, Dodaios
really sends the continuation to Devin again every 30 seconds, one try at a time, until a try goes
through. While it retries, the card turns into a progress state that shows the number of tries, when
the next one happens, and a "Stop retrying" choice. It stops by itself when a try goes through or
when the person writes in the conversation. It is opt-in: silence keeps the existing "wait" default.

Owner decisions confirmed during specification (2026-12-12):
- The "queue" is Devin's own queue (server/CLI side), not Dodaios's waiting resume.
- Each try is a real resend of the continuation to Devin, not a quota check.
- Automatic stop when the person sends a message. No time cap: it keeps trying until it gets
  through or the person stops it.
- If Devin may charge on-demand credit (auto-reload), the card warns when the retry is turned on
  and then keeps retrying normally.
- With the retry on, the card becomes a progress state ("Retrying · try N · next at HH:MM:SS") with
  a "Stop retrying" choice.
- Re-classified from S/quick to M/standard after the critic pass (same scope, more acceptance
  criteria than an S).

## 2. Goals

- A Devin thread stopped by a spent allowance or Devin's queue continues as soon as Devin
  accepts it again, without the person resending by hand.
- The person always sees that a retry is running, how many tries were made and when the next one
  happens, and can stop it in one tap.
- Retrying never duplicates work: at most one try is in flight, and a try that went through ends
  the loop.

## 3. Non-goals

- Retrying other coding agents. They report a real reset time and keep the limit-auto-resume
  schedule. Whether they get this option is a later decision (§8).
- Buying credit, turning on auto-reload, or changing the Devin plan from Dodaios.
- Backoff that grows over time. The owner chose a fixed 30 s interval. A time cap is not planned and
  stays an open question (§8).
- Changing the limit card's provider→model steps. This spec only adds one choice to that card
  ([limit-resume-provider-picker](../limit-resume-provider-picker/spec.md)).

## 4. User stories

### US-01: Turn on automatic retry
**As a** person whose Devin thread stopped because Devin's allowance ran out or Devin put it in its queue
**I want** a choice to retry automatically every 30 seconds
**So that** the work continues the moment Devin accepts it, even when I'm not watching

### US-02: See the retry working
**As a** person who turned the retry on
**I want** to see how many tries were made and when the next one happens
**So that** I know it is alive and not silently stuck

### US-03: My own message takes priority
**As a** person who writes in the conversation while it retries
**I want** the retry to stop
**So that** my new message is what Devin works on, not a stale continuation

### US-04: Stop it whenever I want
**As a** person who changed my mind
**I want** to stop the retry from the card
**So that** nothing more is sent to Devin

### US-05: Know about extra credit
**As a** person whose Devin account may charge on-demand credit
**I want** a warning when I turn the retry on
**So that** I am not surprised by a charge from a try that went through

### US-06: Survive a restart
**As a** person who closed the app while the retry was running
**I want** it to keep going after the next start
**So that** "until it goes through" does not depend on the app staying open

## 5. Acceptance criteria

### AC-01 (US-01) — happy: the choice exists for Devin
**Given** a Devin or Devin Cloud conversation whose turn ended because Devin's allowance is spent
or Devin reported the request as queued
**When** the limit card appears
**Then** it offers "Retry automatically every 30 s" right under "wait" (the position the
limit-resume-provider-picker card reserves for it); the recommended answer stays "wait", and an
unanswered card behaves exactly as before. When the turn ended because Devin queued the request,
no first try is sent while Devin still holds the original, including when the card is unanswered;
the reset-time wait does not resend a request Devin still holds.

### AC-02 (US-01) — happy: retry until it goes through
**Given** the person picked the retry
**When** 30 seconds pass after the person picked retry, after Devin refuses the originally queued
request, or after the last refused try ended
**Then** Dodaios sends the continuation to Devin in the same conversation, without a new message
bubble from the person. When a try is accepted and Devin answers, the auto-retry ends and the card closes
as "continued after N tries".

### AC-03 (US-02) — happy: visible progress
**Given** a retry is running
**When** the person or a remote viewer looks at the conversation
**Then** the card shows "Retrying · try N · next at HH:MM:SS" with "Stop retrying", and updates after
each try; failed tries add no error cards or bubbles to the timeline, only the counter changes. While
Devin still holds the original request or a queued try, it instead says "Waiting in Devin's queue"
with the try count and Stop, without claiming a next-send time. An older client shows the progress
as plain text and its stop choice still works.

### AC-04 (US-03) — domain invariant: the person's message wins
**Given** a retry is running
**When** the person sends a message of their own in that conversation (answers to this card do not
count)
**Then** the retry stops; a local Devin try still in flight is cancelled, and a Devin Cloud try that
is still working is left to finish and its answer is shown, never sent again; the person's message
is accepted into the thread immediately and delivered to that same Cloud session after its current
turn completes, without starting a second Cloud turn; no further continuation is sent after the
person's message is accepted; and the card closes as "stopped: you wrote".

### AC-05 (US-04) — happy: stop from the card
**Given** a retry is running
**When** the person picks "Stop retrying" on the card's progress state
**Then** no further try is sent (a try already in flight finishes, and its result is shown), the card
closes as stopped without asking the original question again, and nothing resumes later for that
stop. Stop does not withdraw an original request that Devin already holds in its own queue; any
later result from it is shown once.

### AC-06 — domain invariant: one try at a time, no duplicates
**Given** a retry is running
**When** a try is still in flight, or Devin reports the request is already waiting in its queue
**Then** no second try is sent until the first one has ended, and Devin never holds two copies of the
same continuation from Dodaios. A Devin Cloud turn that ends with no news while its cloud session
is still working counts as in flight, never as a failed try.

### AC-07 (US-05) — cross-context: on-demand credit warning
**Given** the person's Devin account may charge on-demand usage (auto-reload on, or Devin's message
offers on-demand usage)
**When** the person turns the retry on
**Then** the card says that a try that goes through may use on-demand credit, and the retry then
runs normally. Dodaios never turns auto-reload on or buys credit. This stays consistent with
limit-auto-resume's rule of continuing only on the same seat: tries go to the same Devin account,
and the warning is an extra safeguard on top of it.

### AC-08 (US-06) — cross-context: restart-proof
**Given** a retry was running when the app closed
**When** the app starts again
**Then** the retry resumes with its try count kept and its first try at most 30 s after start when
no earlier send remains unconfirmed; before that try it checks again that the conversation has not
moved on (the person wrote meanwhile, or Devin already answered). If a send was in flight when the
app closed, no new try is sent until Devin's state is reconciled, so uncertainty cannot duplicate
the continuation.

### AC-09 (US-01) — error: a try fails for another reason
**Given** a retry is running
**When** a try fails because the Devin sign-in expired, the folder is not trusted, or Devin is not
installed, rather than being refused for allowance or queued
**Then** the retry stops, the card says why in plain language and what to do in the app (sign in
again, trust the folder), and no further tries are sent.

### AC-10 (US-01) — authorization: never on another account or provider
**Given** a retry is running
**When** each try is sent
**Then** it goes only to the same Devin account and the same Devin entry (local or Cloud) the
conversation already used; the retry never switches provider, model family or account by itself.

### AC-10b (US-01) — domain invariant: the retry keeps its original context
**Given** a retry is running and the selected Devin entry, account, model family or project folder
changes without a new message in the thread
**When** another try would be sent
**Then** the retry stops with a reason on the card and sends nothing under the changed context.

### AC-11 — domain invariant: only Devin turns qualify
**Given** a conversation on another coding agent stopped on its allowance
**When** its limit card appears
**Then** it has no retry choice. A Devin turn that failed for a reason other than allowance or queue
(crash, cancel, sign-in) gets no card and no retry.

### AC-12 — domain invariant: one waiting mechanism per conversation
**Given** a retry is running
**When** a try is refused for allowance again
**Then** no new limit card, notice or error appears, and the reset-time wait of limit-auto-resume does
not also fire into the same conversation; the auto-retry is the only thing that sends.

### AC-13 — locale parity
**Given** the supported phrase locales
**When** the i18n parity suites run
**Then** every new string (choice label, progress line, "Waiting in Devin's queue", stop and
context-change reasons, credit warning) exists in each locale with identical keys and placeholders.

## 6. Non-functional requirements

| Aspect | Target | Measurement |
|---|---|---|
| Interval between tries | 30 s ± 2 s after the previous try ended | scheduler timestamps per try |
| Tries in flight per conversation | ≤ 1 at all times | backend assertion + tests |
| Stop after the person writes | 0 tries sent after the person's message is accepted | ordering test |
| Timeline growth from failed tries | 0 new error events per failed try (one progress record updated in place) | event count per retry |
| Restart resume | first try ≤ 30 s after boot, no duplicate | boot re-arm test |
| Platforms | Windows, macOS, Linux, headless server | os-parity checklist |

## 6.1 Security / privacy

- **Data classification:** internal: the conversation's own continuation text and a try counter.
- **Personal data touched:** none new.
- **AuthZ/AuthN impact:** none new. Tries use the Devin sign-in the conversation already has; no
  token or key is read, stored or shown by this feature.
- **Abuse cases:**
  - Unbounded spend: tries go only to the same Devin account; on-demand credit is warned about when
    the retry is turned on (owner accepted no cap).
  - Duplicate work in Devin's queue: one try in flight; a queued answer is not resent.
  - Remote viewer: can see progress and stop it, under the same rule as any question card on that
    surface.
- **Security review:** N/A. No new authorization boundary or personal data; the outward calls are
  the same Devin turns the person already sends.

## 7. Metrics / KPIs

- **Devin threads stopped on allowance/queue that continue without a manual resend:** baseline
  0 (no retry exists), target ≥ 80% of the ones where the retry was turned on, within 30 days.
- **Median time from Devin accepting work again to the conversation continuing:** baseline: the 6 h
  guessed wait, target ≤ 45 s.
- **Duplicate continuations found in Devin for one retry:** baseline n/a, target 0.

## 8. Open questions

- [ ] What exactly does Devin say when it puts a request in its queue (local and Cloud)? Dodaios has
  no captured sample yet; only the "weekly usage quota has been exhausted" refusal is on record.
  Default now: treat that refusal and any Devin message naming a queue as qualifying. — owner: GVRO
  (capture one sample from the app), due: before sdd:design
- [ ] When Devin answers "queued" to a try, does that try count as "went through" (Devin will run it
  later) or as a failure to retry? Default now: queued = in flight, so no new try is sent until Devin
  reports it ran or refused it (AC-06). — owner: Tech Lead, due: before sdd:design
- [ ] How can the app reconcile an in-flight send after a restart when Devin does not confirm whether
  it was accepted? Default now: do not resend while acceptance is uncertain (AC-08); the 30 s boot
  target applies after that uncertainty clears. — owner: Tech Lead, due: before sdd:design
- [ ] Is "no time cap" still right once its cost is visible? A weekly Devin window can last days,
  which is thousands of real sends from an unattended computer. Default now: no cap (owner decision
  2026-12-12); tries stop on any failure other than allowance/queue (AC-09). — owner: GVRO, due:
  before sdd:design
- [ ] Should other coding agents get the same retry choice later? Default now: Devin only. — owner:
  GVRO, due: after 30 days of use
