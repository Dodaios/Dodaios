---
status: draft
feature_size: "M"
updated_at: "2026-12-13"
---

# UX flows — limit-resume-provider-picker

> User flows for every UI-touching §4 user story of [spec.md](./spec.md), produced by `ux-flows`
> (after `clarify`, before `design`) and read by `design` (evidence for the target-surface + UI
> architecture decisions), `sequences` (UI-driven flows align on SCR ids), `screens` (details every
> inventory row) and `plan-tests` (the e2e-through-UI paths). Flow altitude only: no components,
> layout or styling.

## Platform decisions

- **Posture:** responsive-both, desktop-first. The primary surface is the Dodaios desktop app
  (WebView); the same web UI must work in a browser, in a narrow window and from a remote viewer.
  No `docs/design-system.md` exists yet; owner choice on 2026-12-13. No step may depend on hover or
  on two fixed side-by-side panels.
- **Modality:** the limit card stays inline in the conversation timeline, in the existing question
  card series. It is not a dialog and not a separate page.
- **Wizard shape:** at most two steps inside the same card. Step 2 replaces step 1 in place and
  offers "Back". Wait, No and the Devin auto-retry finish at step 1; only a model pick in step 2
  commits a switch.
- **Answer surfaces:** the desktop app and a remote viewer answer the same card; the first completed
  answer wins and the other surfaces close.
- **Older clients:** a client that does not know the two-step form renders the one-step card
  (SCR-05). No flow requires updating the client first.

## Screen inventory

| ID | Screen | Purpose | Entry | Exit |
|---|---|---|---|---|
| SCR-01 | Conversation timeline | The thread where the turn stopped, where the card lives and where the conversation continues or shows an ordinary error | Opening the conversation | Stays open |
| SCR-02 | Limit card · step 1 (provider) | Pick wait, a provider, another account of the spent provider, or No | Turn stops on a spent allowance; "Back" from SCR-03; re-shown with a note after a failed check | SCR-03, SCR-04 |
| SCR-03 | Limit card · step 2 (model) | Pick a model of the chosen account | Picking a provider or the other account in SCR-02, after a fresh check | SCR-01 continuation, SCR-02 via "Back" |
| SCR-04 | Limit card · closed | Records the outcome: waiting until HH:MM, stopped, moved to provider and model, answered elsewhere, or closed because the person wrote | Any final answer or a conversation that moved on | SCR-01 |
| SCR-05 | Limit card · one-step (older client) | Legacy rendering: wait, No, up to two switches, and auto-retry on Devin | Card shown by a client without the two-step form | SCR-04 |

## Flows

### Flow: US-01 — Choose the provider first

```mermaid
flowchart TD
    A["SCR-01 Turn stops: allowance of provider A spent"] --> B{"Client knows the two-step card?"}
    B -->|"yes"| C["SCR-02 Step 1: A row spent with wait, Devin auto-retry recommended and already running if Devin, every runnable provider, No last"]
    B -->|"no, older client"| L["SCR-05 One-step card: wait, No, up to two switches"]
    L -->|"answer"| Z["SCR-04 Card closed with that answer"]
    C -->|"pick provider B"| S["Step 2 for B, see Flow US-03"]
    C -->|"pick continue on another account of A"| S2["Step 2 for the other account of A, see Flow US-03"]
    C -->|"pick wait or No"| W["See Flow US-04"]
    C -->|"another surface answered first"| E["SCR-04 Card closed: answered elsewhere"]
    N["Provider D signed out or not runnable here"] -.->|"never listed, no sign-in started"| C
```

When the turn stops on provider A's spent allowance, a client that knows the new card shows step 1:
A's single row first, marked spent with its return time and "wait" recommended; on a Devin thread
the auto-retry choice right under it, which there is the recommended one and already running with
no tap (owner decision 2026-12-13); then every runnable alternative provider with no cap; "No,
leave it stopped" last. On a Devin thread, picking wait, a provider or No stops the retry. No model is asked yet. Picking provider B, or "continue on another account"
on A's row, moves to step 2 (Flow US-03). Wait and No finish here (Flow US-04). If a remote viewer
or another device completes an answer first, this card closes saying it was answered elsewhere. A
signed-out or non-runnable provider never appears and the card never starts a sign-in. An older
client shows the one-step card instead, whose answers mean the same.

### Flow: US-02 — See each provider's allowance before choosing

```mermaid
flowchart TD
    A["SCR-02 Step 1 is shown"] --> B{"Alternative provider row: how is it billed?"}
    B -->|"billed per use, API key"| P["Row says billed per use with its per-million rate, no allowance bar, used only on tap"]
    B -->|"plan allowance"| C{"Signed-in accounts that can run?"}
    C -->|"one"| D["Row shows short and weekly left with return times, in the panel's warning tone"]
    C -->|"several"| E["Row shows the account with most short-window left, ties by weekly, plus N accounts note"]
    C -->|"all spent, or every model limited"| F["Row shown spent with its return time, not pickable"]
    G{"Spent provider A has another usable account?"}
    A --> G
    G -->|"yes"| H["A row adds continue on another account, naming that account with its short and weekly left"]
    G -->|"no"| I["A row offers only wait"]
```

In step 1 each alternative row is resolved on its own. A provider billed per use (an API key) says
"billed per use" with its per-million rate, shows no allowance bar and is only used when tapped. A
plan provider with one account shows what is left of its short and weekly windows and when each
returns, in the same tone as the subscriptions panel. With several accounts, the row shows the
account with the most short-window allowance left (a known reading beats an unknown one, ties go to
weekly, then a stable order) plus a "+N accounts" note. When every account is spent, or every model
is limited, the row shows spent with its return time and cannot be picked. Separately, the spent
provider's row gains "continue on another account" when another of its accounts has usable
allowance, naming that account and its numbers; otherwise it offers only wait.

### Flow: US-03 — Then pick a model of that provider

```mermaid
flowchart TD
    A["SCR-02 Person picked provider B or the other account of A, fresh check passed"] --> B{"Model list readable and not empty?"}
    B -->|"no"| C["SCR-02 Step 1 with note: models unavailable right now, wait on A stays live"]
    B -->|"yes"| D["SCR-03 Step 2: that account's models, comparable one suggested, family-limited models unselectable, billed per use labelled"]
    D -->|"Back"| A2["SCR-02 Step 1"]
    D -->|"pick a model"| E["SCR-01 Timeline notes the move and chosen account, conversation continues at once under switch continuity rules"]
    E --> F{"First answer from the chosen account?"}
    F -->|"answers"| G["SCR-04 Card closed: moved to provider and model"]
    F -->|"also limited"| H["SCR-02 New limit card for that provider, same two steps"]
    F -->|"other error, for example signed out"| I["SCR-01 Ordinary error, no limit card"]
```

After the person picks provider B or the spent provider's other account and the fresh check passes
(Flow US-06), the card reads that account's model list. If the list is empty or unreadable, the card
stays on step 1 with "models unavailable right now" and the wait on the original account stays live.
Otherwise step 2 lists the models that account offers now, with the comparable one marked as
suggested, models limited by a family-only weekly window unselectable, and per-use models labelled
with their rate. "Back" returns to step 1. Picking a model moves the conversation at once, on exactly
the account whose numbers were shown, with the same continuity rules a manual switch uses; the
timeline notes the move. If that account answers, the card closes as moved. If it is also limited, a
new two-step limit card appears for its provider. Any other failure shows the ordinary error and no
limit card. Either way the original wait was replaced, so nothing fires twice.

### Flow: US-04 — Wait or stop from the same list

```mermaid
flowchart TD
    A["SCR-02 Step 1 is shown"] -->|"pick wait"| B["SCR-04 Card closed: waiting, back at HH:MM"]
    B --> C["Reset time arrives"]
    C --> D["SCR-01 Conversation resumes on the same account"]
    A -->|"pick No, leave it stopped"| E["SCR-04 Card closed: stopped, no re-ask in this window"]
```

Wait and No are rows of step 1 and never open step 2. Picking wait closes the card as waiting with
the return time; at the reset the conversation resumes by itself on the same account. Picking "No,
leave it stopped" closes the card as stopped, and the same limit window never asks again. Both mean
exactly what limit-auto-resume defines.

### Flow: US-05 — Unattended behaviour unchanged

```mermaid
flowchart TD
    A["SCR-02 Card shown, nobody answers"] --> DV{"Devin thread?"}
    DV -->|"yes"| R["Auto-retry already running, a try every 30 s until one goes through, see devin-queue-auto-retry flows"]
    DV -->|"no"| B{"What happens before the reset?"}
    B -->|"nothing"| C["Reset time arrives"]
    B -->|"provider picked in step 1"| S3["SCR-03 Step 2 open, never answered"]
    S3 --> C
    B -->|"another surface completes an answer"| D["SCR-04 Card closed on every surface: answered elsewhere"]
    C --> E["SCR-01 Conversation resumes on the account that hit the limit, as wait"]
```

On a Devin thread, nobody answering means the auto-retry that is already running keeps sending a try
every 30 seconds until one goes through (devin-queue-auto-retry). On any other thread, if nobody
answers, or someone picks a provider in step 1 and never picks a model, the reset still arrives and
the conversation resumes on the account that hit the limit, exactly as if wait had been picked. A half-done choice never moves or stalls the conversation. If any surface completes an
answer (wait, No, auto-retry or a step-2 model), that answer wins and every other open card closes
as answered elsewhere; a step-1 pick alone is not an answer.

### Flow: US-06 — Honest numbers

```mermaid
flowchart TD
    A["SCR-02 Step 1 rows"] --> B{"Reading for this row?"}
    B -->|"live, within the 60 s cache"| C["Shows what is left and return times"]
    B -->|"older than 60 s"| D["Shows last known value with as of time"]
    B -->|"provider publishes none"| E["Shows usage not reported, still pickable"]
    B -->|"fetch failed"| F["Shows usage unavailable right now, still pickable"]
    B -->|"last known says spent"| G["Shown spent, unselectable until a fresh reading"]
    O["Order: spent provider with wait first, live rows, cached rows, rows without reading, No last"]
    C --> O
    D --> O
    E --> O
    F --> O
    G --> O
    O -->|"person picks B or the other account of A, maybe hours later"| R{"Fresh read, bypassing the cache"}
    R -->|"usable"| S["SCR-03 Step 2, see Flow US-03"]
    R -->|"spent or read failed"| T["SCR-02 Step 1 again with a short note, nothing moved"]
    R -->|"person wrote meanwhile"| U["SCR-04 Card closed, nothing sent"]
```

Every row says how fresh its number is: a live reading shows what is left and when it returns; a
reading older than the 60 s cache shows its last value with "as of HH:MM"; a provider that publishes
nothing says "usage not reported"; a failed fetch says "usage unavailable right now". The last two
stay pickable and no percentage is ever invented. A cached reading that says spent keeps the row
unselectable until a fresh reading. Alternative rows are ordered live, then cached, then without a
reading, between the spent provider's row at the top and No at the bottom. When the person picks a
provider or the other account, possibly hours after the card appeared, that account is read again
bypassing the cache: usable opens step 2; spent or a failed read returns to step 1 with a short note
and moves nothing; if the person wrote in the conversation meanwhile, the card closes and nothing is
sent.

## Out of scope

No §4 user story of this spec is backend-only; all six are drawn above.

## AC coverage

| AC | Shown by | Notes |
|---|---|---|
| AC-01 | Flow US-01 → C | Order: spent row with wait, Devin auto-retry slot (recommended and running on Devin), all runnable providers, No last |
| AC-02 | Flow US-02 → D, E | Short and weekly left with return times; best account plus "+N accounts" |
| AC-02b | Flow US-02 → H; Flow US-01 → S2; Flow US-03 → A | Extra action on the spent row; only a model pick commits the switch |
| AC-03 | Flow US-03 → D, E | Model list, suggested model, "Back", immediate continuation on the shown account |
| AC-03b | Flow US-03 → C | Stays on step 1, original wait stays live |
| AC-04 | Flow US-04 → B, E | No step 2 for wait or No |
| AC-05 | Flow US-05 → DV, R, C, S3, E | Silence and half-done choices resume as wait on the same account; on a Devin thread silence is the running auto-retry |
| AC-06 | Flow US-06 → B branches, O | Not reported, unavailable, "as of"; ordering rule; cached spent stays unselectable |
| AC-07 | Flow US-01 → N | Signed-out or non-runnable provider never listed, no sign-in from the card |
| AC-08 | Flow US-02 → F; Flow US-03 → D; Flow US-06 → G | Spent account never a destination; family-limited models unselectable in step 2 |
| AC-09 | Flow US-02 → P; Flow US-03 → D | Billed per use with rate, never chosen by silence |
| AC-10 | Flow US-03 → E | Continuity rules of a manual switch; timeline notes the move and account |
| AC-11 | Flow US-01 → L, E; Flow US-05 → D | First completed answer wins; older client gets the one-step card |
| AC-12 | Flow US-03 → F branches | Limited again: new two-step card; other error: ordinary error; one pending resume |
| AC-13 | Flow US-06 → R branches | Fresh read at pick; failure returns to step 1; person wrote closes the card |
| AC-14 | N/A: locale parity of strings | No user movement; covered by `screens` string list and the i18n parity suites |
