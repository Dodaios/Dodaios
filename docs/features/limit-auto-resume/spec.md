---
status: Approved
owner: "GVRO"
reviewers: ["Tech Lead"]
updated_at: "2026-12-10"
feature_size: "M"
---

# Spec — limit-auto-resume

> **Glossary:** [CONTEXT](./CONTEXT.md)
> **Architecture:** [SAD](./sad.md)

## 1. Context

When a chat turn dies because the model's usage allowance is spent, the
conversation just stops. Today the person sees a "usage limit until …" error
card (`turnError.ts`) and must remember to come back and resend. For 5-hour,
daily, weekly or monthly windows — overnight routine runs especially — the
work silently stalls until someone notices.

Part of the machinery already exists: `model_fallback.py` detects usage vs.
rate limits and reset times; `seat_health.py` classifies seat failures with an
`until`; deferred question cards (`question_required` + `deferred: true`)
survive restarts; `connect_resume.py` shows the resume-once-free pattern.
What is missing: (a) the decision card at the moment the limit hits, (b) a
persisted "resume at reset" intent, (c) the scheduler that fires it, and
(d) similar-model options on other brands.

Owner decisions confirmed during specification (2026-12-10):
- When tokens run out mid-conversation, show a question card naming the
  provider and model ("the tokens of <company><model> ran out") asking
  whether to wait for the automatic return.
- "Sim" (wait for the reset and resume automatically) is the default. "Não"
  is an explicit option, alongside similar models of other brands (e.g. Opus
  spent → a GPT-family seat).
- Nobody answering — overnight runs — behaves as "Sim": the conversation
  resumes by itself when the limit resets, whatever the window
  (5h/daily/weekly/monthly).
- Routine sessions resume too: unattended night runs must not stall on a
  spent allowance.

## 2. Goals

- A conversation stopped by a usage limit resumes automatically at its reset
  time, with no person present, on every supported platform.
- The person can see why it stopped, when it comes back, and override the
  default with one tap — wait, stop, or move to a similar model on another
  brand.
- The pending resume survives app restarts and re-arms on boot.
- Billing honesty: an option that would bill metered API spend says so on
  the card; subscription seats say "Included".

## 3. Non-goals

- Changing in-turn same-chain fallback (`model_fallback` on surface `agent`);
  it stays as is. This feature covers what happens when the turn still fails.
- Rate limits (`CLASS_RATE`): seconds-to-minutes bursts keep today's retry
  behaviour; no card, no timer.
- Voice/realtime sessions.
- Fixing the provider-switch continuity defects D1–D3 — tracked as a
  dependency (SAD §7), not silently worked around.

## 4. User stories

### US-01: Automatic resume after the window resets
**As a** person whose conversation stopped on a usage limit
**I want** it to continue by itself when the allowance returns
**So that** 5-hour, daily, weekly and monthly pauses — including overnight
routine runs — do not need me to remember to resend

### US-02: A card at the moment the limit hits
**As a** person watching the chat
**I want** a card saying which provider+model ran out, when it resets, and
what happens by default
**So that** I understand the stop and can override it before it fires

### US-03: Choose another brand's similar model
**As a** person whose Claude seat is spent
**I want** options for comparable models on other providers I can run
**So that** the work continues now instead of waiting, on a seat with quota

### US-04: "Não" stops the auto-resume
**As a** person who does not want the conversation to spend more later
**I want** one tap to cancel the pending resume
**So that** nothing fires while I am away

### US-05: Restart-proof
**As a** person who closed the app before the reset
**I want** the pending resume to survive and fire after the next boot
**So that** "automatic" does not depend on the app staying open

### US-06: Routine sessions resume unattended
**As a** person running night-time routines
**I want** a routine whose model hit its limit to continue when the window
resets
**So that** scheduled work does not silently die at 3 AM

## 5. Acceptance criteria

### AC-01 (US-01, US-06) — Resume fires at reset
**Given** a turn ended with `CLASS_QUOTA` and a known `resets_at` 3 hours
out, and auto-resume is enabled — for a person-facing session or a routine
session alike
**When** `resets_at` passes and the seat reports healthy
**Then** the service sends a continuation turn (`background_result=True`) in
the same session, and the chat shows the answer without a new user bubble.

### AC-02 (US-02) — The card names provider, model and reset
**Given** the same failure
**When** the limit is classified
**Then** a deferred question card is emitted whose question text and option
labels are already localized server-side (`dodaios.i18n`) in the person's
language, naming the provider label, model label, reset time (person's
clock) and the default answer "wait for automatic resume". The payload also
carries `template: "limit_resume"` and a `limit_resume` block (pending id,
runner, provider, model, ISO `resets_at`) for clients that want it; older
clients ignore both.

### AC-03 (US-03) — Cross-brand options are real and honest
**Given** the person has at least one other runnable seat whose model is a
catalog "similar" (same `use_case`/tier) and is not itself limited
**When** the card renders
**Then** up to 3 alternative options appear, each labelled with provider,
model and billing mode ("Included" or per-1M rate); seats that are limited,
signed out, or unrunnable are excluded, and a metered-API option always
shows its cost.

### AC-04 (US-04) — Explicit "no" cancels
**Given** an open pending resume
**When** the person picks "Não" (or closes the card choosing no resume)
**Then** the pending record is marked `cancelled`, no turn is scheduled, and
a later identical limit in the same reset window does not re-ask.

### AC-05 (US-01, US-04) — Silence means "Sim"
**Given** the card is unanswered when `resets_at` arrives
**When** the scheduler fires
**Then** the resume proceeds as if "Sim" was picked, and the card resolves
with source `timeout`/`unattended` — never a stall, never a second card for
the same pending resume.

### AC-06 (US-05) — Boot re-arm
**Given** a persisted pending resume whose `resets_at` is in the future (or
past, within the stale TTL)
**When** the app starts
**Then** the scheduler reloads it and fires at the right time (immediately +
coalesced delay if already past), without duplicating a resume the person
already answered.

### AC-07 — Stale-answer safety
**Given** the person sent a normal message after the limit, before the
scheduled resume
**When** the timer fires
**Then** the pending resume is dropped if the conversation already moved on
(a newer turn exists after the failed one), or merged into it — never a
surprise duplicate turn.

### AC-08 — Only real usage limits qualify
**Given** a turn that failed for any other reason (rate limit, auth, model
unavailable, crash, cancellation)
**When** the turn finishes
**Then** no pending resume and no card are created.

### AC-09 — No unattended metered spend
**Given** the auto-resume path
**When** the resume fires
**Then** it only ever continues on the *same* seat the conversation already
used — it never switches to a metered API by itself. A metered alternative
appears on the card only as an explicit option, labeled with its per-1M
rate, and fires solely on a tap. (The brain `CostMeter` budget does not
apply: agent-chat turns run on subscription CLI seats and are not metered
by it.)

### AC-10 — Locale parity
**Given** the backend phrase locales (`de`, `en`, `es`, `pt`)
**When** the i18n parity suites run
**Then** every new card string matches keys and placeholders identically.
(`zh` is a frontend-UI locale only; backend-authored phrases — this card
included — fall back to English there, the same as every other system
phrase.)
