---
status: draft
feature_size: "M"
updated_at: "2026-12-13"
---

# UX flows — devin-queue-auto-retry

> User flows for every UI-touching §4 user story of [spec.md](./spec.md), produced by `ux-flows`
> (after `clarify`, before `design`) and read by `design` (evidence for the target-surface + UI
> architecture decisions), `sequences` (UI-driven flows align on SCR ids), `screens` (details every
> inventory row) and `plan-tests` (the e2e-through-UI paths). Flow altitude only: no components,
> layout or styling.

## Platform decisions

- **Posture:** responsive-both, desktop-first, the same as
  [limit-resume-provider-picker](../limit-resume-provider-picker/ux-flows.md). The primary surface is
  the Dodaios desktop app (WebView); the same web UI must work in a browser, in a narrow window and
  from a remote viewer. No `docs/design-system.md` exists yet; owner choice on 2026-12-13. No step
  may depend on hover.
- **Default:** the auto-retry is already running when the limit card appears on a Devin thread; no
  tap is needed (owner decision 2026-12-13). Every flow below starts from that state.
- **Writing during a retry:** the person's message joins the retry instead of stopping it (owner
  decision 2026-12-13).
- **Modality:** the retry lives inside the limit card in the conversation timeline, as the state of
  its auto-retry row. It is not a dialog, a banner or a separate page. The card's other step-1
  choices (wait, other providers, No) stay available while it retries.
- **Quiet timeline:** a refused try changes the counter in place; it never adds a card, a notice or
  an error bubble.
- **Older clients:** a client that does not know the progress state shows it as plain text with a
  working stop choice (SCR-05).

## Screen inventory

| ID | Screen | Purpose | Entry | Exit |
|---|---|---|---|---|
| SCR-01 | Conversation timeline | The Devin thread where the turn stopped, where the person writes and where Devin's answer lands | Opening the thread | Stays open |
| SCR-02 | Limit card · step 1 with the retry running | The provider-first card of limit-resume-provider-picker, its Devin auto-retry row recommended and already running | A Devin turn stops on a spent allowance or Devin's queue | SCR-03, SCR-04, the picker's step 2 |
| SCR-03 | Limit card · retry progress | The auto-retry row's live state: "Retrying · try N · next at HH:MM:SS", "Retrying your message" once the person wrote, or "Waiting in Devin's queue", with "Stop retrying" and, when it applies, the on-demand credit warning | The retry starts (by default) or resumes after a restart | SCR-04 |
| SCR-04 | Limit card · closed | Records how the retry ended: continued after N tries, stopped, or stopped with a reason and what to do | A try goes through, Stop, a non-quota failure, a changed context, or a pick of wait/No/another provider | SCR-01 |
| SCR-05 | Limit card · older client | Plain-text progress with a working stop choice | The card is shown by a client without the progress state | SCR-04 |

## Flows

### Flow: US-01 — Automatic retry by default

```mermaid
flowchart TD
    A["SCR-01 Turn stops"] --> Q{"Why did it stop?"}
    Q -->|"another coding agent hit its limit"| O["Ordinary limit card, no retry row"]
    Q -->|"Devin failed for another reason: crash, cancel, sign-in"| X["SCR-01 Ordinary error, no card, no retry"]
    Q -->|"Devin allowance spent or Devin queued the request"| B["SCR-02 Card appears, auto-retry recommended and already running"]
    B --> H{"Does Devin still hold the original request?"}
    H -->|"yes, queued"| W["SCR-03 Waiting in Devin's queue, no try sent"]
    W -->|"Devin runs it"| OK["SCR-04 Closed: continued"]
    W -->|"Devin refuses it"| T
    H -->|"no"| T["SCR-03 Next try in 30 s"]
    T -->|"30 s pass"| C{"Same Devin entry, account, model family and folder?"}
    C -->|"changed"| CH["SCR-04 Stopped with the reason, nothing sent"]
    C -->|"same"| S["One try sent, no bubble from the person"]
    S --> R{"Result of the try"}
    R -->|"went through, Devin answers"| OK2["SCR-04 Closed: continued after N tries"]
    R -->|"refused for allowance"| T
    R -->|"queued by Devin"| W
    R -->|"sign-in expired, folder not trusted, Devin not installed"| F["SCR-04 Stopped with the reason and what to do in the app"]
    B -->|"person picks wait, another provider or No"| P["Retry stops, the choice means what the limit card defines"]
```

When a Devin or Devin Cloud turn stops because Devin's allowance is spent or Devin queued the
request, the limit card appears with its auto-retry row recommended and already running; nobody has
to tap anything. If Devin still holds the original request in its queue, the row says "Waiting in
Devin's queue" and no try is sent; when Devin runs it the card closes as continued, and when Devin
refuses it the 30-second countdown starts. Otherwise the first try goes 30 seconds after the card
appeared. Before each try the app checks that the thread still uses the same Devin entry, account,
model family and folder; if any of them changed, the retry stops with the reason and sends nothing.
Each try is a real resend of the continuation, with no bubble from the person. A try that goes
through closes the card as "continued after N tries". A try refused for allowance only bumps the
counter and the next one follows 30 seconds later, with no new card or notice and without the
reset-time wait also firing. A try Devin queues waits in the queue state. A try that fails for any
other reason (sign-in expired, folder not trusted, Devin not installed) stops the retry and the card
says why and what to do in the app. Picking wait, another provider or No on the card stops the retry
and then means what the limit card defines. A limit on any other coding agent shows the ordinary
card with no retry row, and a Devin failure that is not about allowance or queue shows the ordinary
error with no card.

### Flow: US-02 — See the retry working

```mermaid
flowchart TD
    A["Retry running"] --> B{"Who is looking, on which client?"}
    B -->|"person or remote viewer, current client"| C{"What is the retry doing?"}
    C -->|"waiting 30 s before a send"| D["SCR-03 Retrying, try N, next at HH:MM:SS, Stop retrying"]
    C -->|"Devin holds the request"| E["SCR-03 Waiting in Devin's queue, try N, Stop retrying, no next-send time"]
    D -->|"a try is refused"| D2["SCR-03 Counter updated in place, no card or bubble added"]
    B -->|"older client"| F["SCR-05 Same progress as plain text, its stop choice works"]
```

While the retry runs, the person on this computer and any remote viewer see the same live state on
the card: "Retrying · try N · next at HH:MM:SS" with "Stop retrying" while it counts down to the
next send, or "Waiting in Devin's queue" with the try count and Stop, and no next-send time, while
Devin holds the request. After a refused try only the counter changes in place; the timeline gets no
new card, notice or bubble. A client that does not know the progress state shows the same
information as plain text, and its stop choice still works.

### Flow: US-03 — My message rides the retry

```mermaid
flowchart TD
    A["SCR-03 Retry running"] -->|"person answers the card"| N["Not a message, handled as a card answer"]
    A -->|"person sends a message of their own"| B["SCR-01 Message accepted into the thread at once, never refused"]
    B --> C{"Is a try in flight?"}
    C -->|"no"| S["Message sent to Devin right away"]
    C -->|"yes, local or Cloud"| K["That try is not cancelled"]
    K --> K2{"Result of that try"}
    K2 -->|"went through"| D["Message delivered right after Devin's answer, same cloud session"]
    K2 -->|"refused for allowance"| S
    S --> R{"Result"}
    R -->|"went through"| Z["SCR-04 Closed: continued after N tries"]
    R -->|"refused for allowance"| T["SCR-03 Retrying your message, try N, next at HH:MM:SS"]
    T -->|"30 s pass, more messages join in order"| S
    D --> Z
```

If the person writes their own message in the thread while it retries, the retry does not stop;
answers to the card itself do not count as a message. The message is accepted into the thread at
once and never refused or held back. With no try in flight it is sent to Devin right away. A try
already in flight, local or Cloud, is not cancelled: if it goes through, the person's message is
delivered right after Devin's answer, in the same cloud session, without a second cloud turn; if it
is refused, the person's message is sent instead. While Devin keeps refusing, the card says
"Retrying your message · try N · next at HH:MM:SS" and every following try sends the person's
message in place of the continuation; messages written meanwhile join it in the order written. When
it goes through, the card closes as continued.

### Flow: US-04 — Stop it whenever I want

```mermaid
flowchart TD
    A["SCR-03 Retry running"] -->|"Stop retrying"| B["No further try is sent"]
    B --> C{"Anything still out with Devin?"}
    C -->|"a try in flight"| D["It finishes and its result is shown"]
    C -->|"the original request in Devin's queue"| E["Not withdrawn, a later result is shown once"]
    C -->|"nothing"| F["SCR-04 Closed: stopped"]
    D --> F
    E --> F
    F --> G["Nothing resumes later for this stop, the question is not asked again"]
    A -->|"picks wait, another provider or No"| H["Retry stops, then wait, switch or stop as the limit card defines"]
```

"Stop retrying" on the card ends the retry: no further try is sent. A try already in flight finishes
and its result is shown. An original request that Devin already holds in its own queue is not
withdrawn, and if it produces a result later, that result is shown once. The card closes as stopped,
nothing resumes later for this stop, and the original question is not asked again. Picking wait,
another provider or No on the card also stops the retry and then means what the limit card defines
for that choice; wait resumes at the reset time.

### Flow: US-05 — Know about extra credit

```mermaid
flowchart TD
    A["Retry starts by default"] --> B{"Can this Devin account charge on-demand credit?"}
    B -->|"yes, auto-reload on or Devin offered on-demand usage"| C["SCR-03 Card says a try that goes through may use on-demand credit"]
    B -->|"no or unknown"| D["SCR-03 Progress without the warning"]
    C --> E["Retry runs normally on the same Devin account"]
    D --> E
```

As soon as the retry starts, the card checks whether this Devin account can charge on-demand credit
(auto-reload is on, or Devin's own message offered on-demand usage). If so, the card says from that
moment that a try that goes through may use on-demand credit; otherwise it shows the progress
without the warning. Either way the retry runs normally, only on the same Devin account, and the app
never turns auto-reload on or buys credit.

### Flow: US-06 — Survive a restart

```mermaid
flowchart TD
    A["App closes while the retry runs"] --> B["App starts again"]
    B --> C{"Was a send unconfirmed when it closed?"}
    C -->|"yes"| D["SCR-03 No new try until Devin's state is known"]
    D -->|"Devin answered it"| K["SCR-04 Closed: continued"]
    D -->|"Devin refused it"| E
    C -->|"no"| E{"Did the thread move on meanwhile?"}
    E -->|"Devin already answered"| F["SCR-04 Closed, nothing sent"]
    E -->|"the person wrote"| G2["SCR-03 Retrying your message, first try within 30 s of start"]
    E -->|"no"| G["SCR-03 Retrying, try count kept, first try within 30 s of start"]
```

If the app closes while the retry runs, it picks up again on the next start. When a send was still
unconfirmed at close, no new try goes out until Devin's state is known: an answer closes the card as
continued, a refusal resumes the countdown. Before the first try after start the app checks that the
thread did not move on: if Devin already answered, the card closes and nothing is sent; if the person
wrote meanwhile, that message is what the first try sends. Otherwise the retry resumes with its try count kept and its first try within 30
seconds of the start, so a restart never sends the same continuation twice.

## Out of scope

No §4 user story of this spec is backend-only; all six are drawn above.

## AC coverage

| AC | Shown by | Notes |
|---|---|---|
| AC-01 | Flow US-01 → B, H, W, T | Running by default with no tap; queued original holds the first try |
| AC-02 | Flow US-01 → T, S, R, OK2 | One real resend every 30 s, no bubble; closes as "continued after N tries" |
| AC-03 | Flow US-02 → D, E, D2, F | Try count, next time, queue state, remote viewer, older client |
| AC-04 | Flow US-03 → B, S, K, K2, D, T | Own message joins the retry; card answers do not count; in-flight try kept; messages in order |
| AC-05 | Flow US-04 → B, D, E, F, H | Stop, in-flight result, queued original not withdrawn; wait/No/provider also stop it |
| AC-06 | Flow US-01 → W, R; Flow US-06 → D | One try at a time; queued and unconfirmed sends are never resent |
| AC-07 | Flow US-05 → C, E | Warning from the moment the retry starts; same account only |
| AC-08 | Flow US-06 → C, D, E, G, G2 | Restart keeps the count; unconfirmed send reconciled first; moved-on check; a waiting message is sent first |
| AC-09 | Flow US-01 → F | Non-quota failure stops with reason and what to do |
| AC-10 | Flow US-01 → C, S | Tries only on the same Devin entry and account |
| AC-10b | Flow US-01 → CH | Changed entry, account, model family or folder stops it, nothing sent |
| AC-11 | Flow US-01 → O, X | Other agents get no retry row; other Devin failures get no card |
| AC-12 | Flow US-01 → R refused branch | Refused try adds no card or notice, reset-time wait does not fire too |
| AC-13 | N/A: locale parity of strings | No user movement; covered by `screens` string list and the i18n parity suites |
