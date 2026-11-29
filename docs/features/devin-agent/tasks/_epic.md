# Epic — devin-agent

> **Spec:** [spec.md](../spec.md) · **Design:** [sad.md](../sad.md) · **Data model:** [data-model.md](../data-model.md) · **API:** [openapi.yaml](../contracts/openapi.yaml) · **Screens:** [screens.md](../screens.md)

## Goal

Ship local and Cloud Devin as coding agents in threads with explicit spend, folder and history gates. Keep Stop truthful about remote work and preserve the thread across switching and restart.

## Scope

- **In:** CLI discovery, account flow, chat persistence, ACP runner, gates, watcher, API additions, thread UI and tests.
- **Out:** remote-machine shell, port forwarding, or automatic git push.

## Task map

```mermaid
flowchart LR
    T01 --> T02
    T03 --> T04
    T01 --> T05
    T04 --> T05
    T05 --> T06
    T03 --> T06
    T03 --> T07
    T05 --> T08
    T07 --> T08
    T08 --> T09
    T03 --> T09
    T05 --> T10
    T08 --> T10
    T09 --> T10
    T08 --> T11
    T06 --> T11
    T04 --> T12
    T07 --> T12
    T08 --> T12
    T01 --> T13
    T02 --> T13
    T06 --> T14
    T04 --> T14
    T12 --> T15
    T09 --> T16
    T10 --> T16
    T11 --> T16
    T13 --> T17
    T14 --> T17
    T15 --> T17
    T16 --> T17
    T19 --> T17
    T06 --> T19
    T09 --> T19
    T17 --> T18
```

## Tasks

See [tracker.md](./tracker.md) for status. Machine contract: [tasks.json](../tasks.json).

| # | Task | Layer | Blocked by | DoD (short) |
|---|---|---|---|---|
| T01 | Register and install the Devin CLI | wiring | — | Resolve the CLI from PATH and official install locations, register one agent and two picker rows, and use the background install job without starting ACP. |
| T02 | Connect the shared Devin account | app | T01 | Use the existing login-flow service for browser sign-in and headless token input; enforce settings authority and never echo or persist the token in Dodaios. |
| T03 | Persist Devin thread and folder state | migration | — | Promote the staged SQL into the chat store's inline schema, add typed accessors and session deletion, and open an old database safely. |
| T04 | Gate local Devin on folder trust | domain | T03 | Hash the current project Devin settings, compare folder trust before process spawn, and return a stale-settings refusal if the digest changes while a dialog is open. |
| T05 | Drive a local Devin turn over ACP | app | T01, T04 | Plan devin acp in the thread CLI runner, preserve containment and structured events, and prove readiness checks never create a session or prompt. |
| T06 | Apply Devin models, modes and approval requests | app | T05, T03 | Use models and modes offered by the account and ACP session; bridge every actionable permission to the existing approval card without auto-approval. |
| T07 | Check git state and local-history consent | domain | T03 | Read repository facts without side effects, hash the exact check, and enforce a separate send-or-omit decision for local thread history. |
| T08 | Start or resume one Cloud session per thread | app | T05, T07 | Plan devin acp --cloud only after the person's message and gates, reuse a possibly live session, and show account-limit refusals without retry. |
| T09 | Watch a quiet Cloud relay | app | T08, T03 | After ten quiet minutes free the turn while watching the relay, persist the link, and show may-still-work on reopen without waking Devin. |
| T10 | Stop local work and cancel a Cloud reply | app | T05, T08, T09 | End the local process tree; on Cloud cancel the reply, keep the same-session link and warning, and mark an end only on Devin confirmation. |
| T11 | Resume conversations and guard handoff | app | T08, T06 | Keep native ids per provider, replay allowed transcript on a lost session, and use pickup only after transfer semantics are verified for that direction. |
| T12 | Expose Devin state and gate answers | ports | T04, T07, T08 | Add read-only state and idempotent folder-trust and cloud-consent routes; recompute digests and reject stale answers with 409. |
| T13 | Show install and account connection in the UI | ui | T01, T02 | Wire both picker rows, background install progress, shared account name, browser sign-in and masked headless token input. |
| T14 | Show local mode, model and folder controls | ui | T06, T04 | Reuse thread pickers and folder chooser; preserve the draft on a missing folder or sign-in and show model/mode fallback notices. |
| T15 | Build folder trust and Cloud send dialogs | ui | T12 | Block a send until the current settings and git check are accepted; show exact handoff contents only when verified. |
| T16 | Render Cloud turn and Stop notices | ui | T09, T10, T11 | Show streamed work, account limits, quiet turns, Stop warning and confirmed ends without claiming remote termination. |
| T17 | Verify platform, locale and paid-call safety | tests | T13, T14, T15, T16, T19 | Run fake-driven Windows, macOS and Linux paths, headless sign-in, locale parity, and the timed no-warmup check without a paid-provider loop. |
| T19 | Render Devin approval cards | ui | T06, T09 | Show exact edit or command requests, leave them unanswered until the person acts, and show a Cloud waiting state without auto-approval. |
| T18 | Run bounded owner-account acceptance | tests | T17 | With the owner's authenticated plan, run one local and one Cloud turn at most, record offered modes and approval/handoff behavior, and leave unverified handoff on transcript fallback. |

## Risks / Hard rules

No warm-up or prompt before a person's send; no token in Dodaios storage or logs; Cloud Stop does not claim remote termination; handoff transfers no unverified local work; tests use fakes before one bounded owner-account acceptance.
