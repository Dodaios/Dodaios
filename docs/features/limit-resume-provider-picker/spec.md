---
status: Draft
owner: "GVRO"
reviewers: ["Tech Lead", "Security Lead"]
updated_at: "2026-12-12"
feature_size: "M"
---

# Spec — limit-resume-provider-picker

> **Glossary:** [CONTEXT](./CONTEXT.md) (extends [limit-auto-resume CONTEXT](../limit-auto-resume/CONTEXT.md))
> **Reference module / docs / channels used:** `docs/features/limit-auto-resume/` (spec, SAD, ADRs), the
> current limit card builder in `dodaios/agent_chat/limit_resume.py`, the per-seat plan usage reader
> `dodaios/agent_usage.py`, the question card series in the chat frontend, and the pending-resume
> records in the local chat store (read-only).

## 1. Context

When a conversation stops because its model's usage allowance is spent, the person today gets one
card: wait for the reset, leave it stopped, or one of at most two "similar" models from other
providers, picked by the app. The person cannot see how much allowance the other providers have
left, cannot pick a provider the app did not shortlist, and cannot choose which model of that
provider to use. In practice (local records, 2026-12-12) the person keeps answering by switching
provider, so the choice that matters most is the one the card shows least.

Why now: the owner switches between several subscriptions (two coding CLI subscriptions, a third
provider's seat, Devin)
daily and limits hit several times a day; the plan usage numbers already exist in the subscriptions
panel but are not where the decision is made.

Committed approach: the limit card becomes a two-step choice. **Step 1 — provider:** one list with
the spent provider and its recommended wait action in one row ("spent · back at HH:MM — wait for
it"), then every other provider the person can run, each showing what is left of its short window
(5-hour or daily) and its weekly window and when each comes back, and "No, leave it stopped" last.
**Step 2 — model:** picking another provider or another account of the spent provider opens that
account's available models. Picking one continues there at once. Silence still means "wait".

Owner decisions confirmed during specification (2026-12-12):
- Provider first, then model ("pergunte primeiro o LLM e depois qual o modelo disponível").
- Picking a provider shows its daily and weekly limit and when it comes back.
- "Wait" and "No" live in the same step-1 list as the providers, not as separate buttons.
- One row per provider, with every runnable provider shown. When a provider has several signed-in
  accounts, its row shows and uses the account with the most short-window allowance left and notes
  how many other accounts there are.
- If the spent provider has another signed-in account with usable allowance, its single row also
  offers an explicit switch to that account. Silence and "wait" keep the original account.

## 2. Goals

- The person picks where the conversation continues from every provider they can actually run,
  not from an app-made shortlist.
- Each provider choice shows its remaining short-window and weekly allowance and when each returns,
  with the same numbers and freshness the subscriptions panel shows.
- The default does not change: nobody answering still means the conversation waits and resumes
  by itself (limit-auto-resume AC-05).

## 3. Non-goals

- Changing when a limit card is created, the reset scheduler, or boot re-arming. Those stay as
  limit-auto-resume specifies them.
- Browsing arbitrary accounts from the card. The spent provider offers its best usable other
  account directly; full account management stays in the subscriptions panel.
- Estimating allowance for a provider that publishes none. Such a provider shows "usage not
  reported" instead of a guessed number.
- The Devin queue retry. It lives in its own spec ([devin-queue-auto-retry](../devin-queue-auto-retry/spec.md)).
  This card only reserves the place where that option appears.

## 4. User stories

### US-01: Choose the provider first
**As a** person whose conversation stopped on a spent allowance
**I want** to first pick which provider continues the work
**So that** I decide by company/subscription, which is how I think about my subscriptions

### US-02: See each provider's allowance before choosing
**As a** person comparing where to continue
**I want** each provider row to show how much of its short and weekly windows is left and when
each returns
**So that** I don't move the work to a seat that is about to run out too

### US-03: Then pick a model of that provider
**As a** person who chose another provider or another account of the spent provider
**I want** to pick one of the models that provider currently offers me
**So that** the conversation continues on the model I want, not one the app guessed

### US-04: Wait or stop from the same list
**As a** person who prefers not to switch
**I want** "wait for it to come back" and "leave it stopped" in the same list
**So that** every decision is one place and one tap away

### US-05: Unattended behaviour unchanged
**As a** person away from the computer (or a routine session with nobody watching)
**I want** an unanswered card to still mean "wait and resume by itself"
**So that** overnight work does not stall on a two-step question nobody answers

### US-06: Honest numbers
**As a** person deciding on usage numbers
**I want** to see when a number is old or missing
**So that** I don't trust a four-day-old weekly reading as if it were live

## 5. Acceptance criteria

### AC-01 (US-01, US-04) — happy: step 1 lists wait, providers and no
**Given** a conversation stopped on a spent allowance of provider A, and the person is signed in
to providers B and C
**When** the limit card appears
**Then** step 1 shows, in this order: one row for provider A and its model marked as spent with the
return time and the "wait for it to come back" action marked as recommended; for a Devin thread only, the
auto-retry choice right under it, which is the recommended one there and already running (defined
by the devin-queue-auto-retry spec);
every runnable alternative provider, including B and C, without a cap; and "No, leave it stopped"
last. No model is asked yet.

### AC-02 (US-02) — happy: allowance and return time per provider
**Given** provider B reports a short window 40% used that comes back at 15:00 and a weekly window
70% used that comes back on Friday
**When** step 1 is shown
**Then** B's row shows what is left of each window ("60% left · back 15:00", "30% left · back
Fri 09:00") in the person's language and clock, with the same warning/critical tone the
subscriptions panel uses. A provider with only one window shows only that one. When B has several
signed-in accounts, the row shows the account with the most short-window allowance left and a "+N
accounts" note. Among accounts that can run, a known short-window reading outranks an unknown
reading; ties use the most weekly allowance left, then a stable account order. This ranking never changes the account of a
pending wait.

### AC-02b (US-01, US-02) — happy: another account of the spent provider
**Given** provider A's current account hit its limit, and another signed-in account of A has
usable short and weekly allowance for at least one model
**When** step 1 is shown
**Then** A still has one row, with "wait" recommended on the current account and a separate
"continue on another account" action naming the best usable other account by AC-02's ranking.
Choosing that action opens step 2 for A's other account; only choosing a model commits the switch.
The row shows that account's short and weekly allowance with their return times. If no other
account is known to have usable allowance, the extra action is absent.

### AC-03 (US-03) — happy: step 2 lists that provider's models and continues
**Given** the person picked provider B, or the other account of provider A, in step 1
**When** step 2 opens
**Then** it lists the models the chosen provider's own model list currently offers that account,
the comparable one to the spent model marked as suggested, with "Back" to step 1. Picking a model
moves the conversation to that provider on that model and continues at once, without a new message from the person, on
exactly the account whose allowance the chosen action showed.

### AC-03b (US-03) — error: the model list is unavailable
**Given** the person picked provider B or A's other account but its model list is empty or cannot be read
**When** step 2 would open
**Then** the card stays on step 1, explains that the chosen account's models are unavailable right now, and offers
the other choices; the pending wait on the original account remains live.

### AC-04 (US-04) — happy: wait and no keep their meaning
**Given** step 1 is shown
**When** the person picks "wait" or "No, leave it stopped"
**Then** the result is exactly what limit-auto-resume defines for those answers (resume at reset;
cancel with no later re-ask in the same window), with no step 2.

### AC-05 (US-05) — domain invariant: silence is "wait"
**Given** the card is unanswered, or step 1 was answered with a provider but step 2 was never
answered
**When** the reset time arrives
**Then** the conversation resumes on the same account that hit the limit, as if "wait" had been
picked. A half-done choice never moves the conversation and never stalls it. On a Devin thread,
silence instead means the auto-retry that is already running (devin-queue-auto-retry AC-01).

### AC-06 (US-02, US-06) — error: usage unknown or old
**Given** provider C publishes no usage this build can read, or its reading could not be fetched,
or the reading is older than the 60 s usage cache window
**When** step 1 is shown
**Then** C's row still appears and can be picked, but says "usage not reported" when C publishes
none, "usage unavailable right now" when no reading can be fetched, or shows its last known
percentage with "as of <time>" when the reading is older than the 60 s usage cache window. It
never invents a percentage. Among alternative providers, rows are ordered live readings first,
then cached readings (with their "as of"), then rows with no reading. The spent provider and its
recommended wait stay first, and "No" stays last. A last known reading that says C is spent keeps
C unselectable until a fresh reading shows usable allowance (AC-08).

### AC-07 (US-01) — authorization: only runnable providers
**Given** the person is signed out of provider D, or D cannot run on this computer
**When** step 1 is shown
**Then** D does not appear. A provider the person has never connected is never offered and no
sign-in is started from this card.

### AC-08 (US-02) — domain invariant: a spent account is not offered as a switch
**Given** every signed-in account of provider B has its overall short or weekly window fully used,
or every model of B is itself limited
**When** step 1 is shown
**Then** B's row is shown as spent with its return time and cannot be picked as a destination;
picking a spent account is not possible except the conversation's current account through "wait".
If B has a usable account, B stays pickable and shows that account under AC-02. Another account of
the spent provider can be offered under AC-02b. A
weekly window restricted to one model family marks those models as spent and unselectable in step
2; the rest of B stays pickable.

### AC-09 (US-03) — domain invariant: billing honesty
**Given** a provider row or model whose use is billed per use (an API key) instead of included in
a plan
**When** it is shown in either step
**Then** it says "billed per use" with its per-million rate, never an allowance bar, and it is
only used after the person taps it (limit-auto-resume AC-09 still holds).

### AC-10 (US-03) — cross-context: continuity on switch
**Given** the person picked provider B or A's other account and a model in step 2
**When** the conversation continues there
**Then** the chosen account receives the conversation so far under the same continuity rules a
manual provider or account switch uses, and the timeline notes the move and chosen account.
The selected permission mode is mapped to the target runner's ladder and persisted before the
continuation. Where the target offers equivalent modes, Bypass stays Bypass, while Plan and Ask
do not become Code.

### AC-11 (US-01, US-05) — cross-context: another device or an older client
**Given** the card is open for the person and for a remote viewer, or shown by a client that does
not know the two-step form
**When** one of them answers first, or the older client renders it
**Then** the first completed answer (wait, no, the auto-retry, or a step-2 model) wins and the other
card closes saying it was answered elsewhere; a provider picked in step 1 alone is not an answer. An
older client still shows a one-step card with wait, no and up to two switches; an eligible other
account of the spent provider counts as one of those switches. A Devin card also includes
auto-retry. Its answers mean the same.

### AC-12 (US-01) — error: the chosen provider fails right away
**Given** the person picked provider B or A's other account and a model, and that account fails before answering
**When** the continuation fails
**Then** if that account is also limited, a new limit card for its provider appears with the same
two steps (AC-01); if it
failed for another reason (for example it was signed out meanwhile), the person sees that ordinary
error and no limit card. Either way, picking the model already replaced the wait on A, so at most one
pending resume exists for the conversation and nothing fires twice.

### AC-13 (US-06) — domain invariant: numbers are checked again at the moment of choice
**Given** the card was shown a while ago (for example it waited overnight) and the person now picks
provider B or A's other account in step 1
**When** the pick is made
**Then** the chosen account gets a fresh allowance read before step 2 opens, bypassing a cached
reading. If that read fails or shows the account is now spent, step 1 is shown again with a short
note and nothing is moved. If the conversation moved on meanwhile (the person wrote), nothing is sent
and the card closes.

### AC-14 — locale parity
**Given** the supported phrase locales
**When** the i18n parity suites run
**Then** every new card string (row labels, "left", "back", "as of", "usage not reported", "usage
unavailable right now", "models unavailable right now", "billed per use", "+N accounts",
"continue on another account", "Back")
exists in each locale with identical keys and placeholders.

## 6. Non-functional requirements

| Aspect | Target | Measurement |
|---|---|---|
| Card appears after the limit hits | ≤ 2 s p95 from the failed turn, even with a cold usage read | timeline event timestamps (turn finished → card) |
| Usage reads on card creation | one read per signed-in account, reusing the 60 s usage cache; no extra read per render | backend log count per card |
| Step 2 opens | ≤ 3 s p95 after provider choice, including the fresh usage read and model list | frontend timing in the card |
| Stale reading shown as live | 0 occurrences | every row with a cached reading carries its "as of" time (tests) |
| Unanswered card | 100% resume at reset as "wait" | existing limit-auto-resume scheduler tests extended to half-answered cards |
| Platforms | Windows, macOS, Linux, headless server (card answerable from a remote viewer) | os-parity checklist |

## 6.1 Security / privacy

- **Data classification:** internal: plan usage percentages and reset times of the person's own
  seats.
- **Personal data touched:** the account label already shown in the subscriptions panel can identify
  the alternate account; no e-mail or token appears on the card.
- **AuthZ/AuthN impact:** no new capability. The card only offers providers the person already
  signed in to; usage is read with each seat's own existing login, which never leaves the reader.
- **Abuse cases:**
  - Remote viewer answering: same rule as any question card on that surface; the answer is recorded
    with its source.
  - Cost surprise: an option billed per use is labelled with its rate and never chosen by silence.
  - Card spam: one card per limit per conversation (limit-auto-resume supersede rule unchanged).
- **Security review:** N/A. No new authorization boundary, no new personal data, no new outward
  call beyond the usage reads the subscriptions panel already makes.

## 7. Metrics / KPIs

- **Share of limit cards answered with a provider switch that continue successfully on the first
  try:** baseline TBD (measured from pending-resume records over 14 days before ship), target
  ≥ 90% within 30 days of ship.
- **Switches to a provider that hits its own limit within 1 hour:** baseline TBD (same records),
  target halved within 30 days of ship.
- **Cards where a row showed a reading older than 1 hour without saying so:** baseline n/a,
  target 0.

## 8. Open questions

- [ ] What is "comparable" when marking the suggested model in step 2, now that the person sees the
  whole list? Default now: the model the existing similarity rule would have offered for that
  provider, else the provider's own default. — owner: Tech Lead, due: before sdd:design
- [ ] The Approved limit-auto-resume AC-03 says "up to 3" alternatives; the shipped card offers 2.
  Amend the upstream text to 2? Default now: 2 for older clients (AC-11). — owner: Tech Lead, due:
  before sdd:design
