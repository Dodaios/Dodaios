---
status: Approved
owner: "GVRO"
reviewers: ["Tech Lead", "Security Lead"]
updated_at: "2026-12-13"
feature_size: "M"
target_surfaces: [backend-service, web-frontend, desktop-app]
---

# Software Architecture Document — devin-queue-auto-retry

Extends the Approved [limit-auto-resume SAD](../limit-auto-resume/sad.md) and shares its card with
[limit-resume-provider-picker](../limit-resume-provider-picker/sad.md).

## 1. Introduction and goals

**Intent.** When a Devin conversation stops because Devin's quota is spent or Devin queued the work,
the app keeps resending the continuation every 30 s on its own until Devin accepts it, shows progress
on the card, and lets the person stop it. A message the person writes rides the same retry.

**Top-3 quality goals (full scenarios in §10):**

1. **No duplicate work** — at most one try in flight; a restart never sends the same continuation twice.
2. **Quiet** — a refused try adds nothing to the timeline; one progress record updates in place.
3. **The person always wins** — their message is sent within 1 s when no try is in flight and is never
   dropped or held back.

**Stakeholders.**

| Role | Interest | Sign-off owner? |
|---|---|---|
| Person (often away from the PC) | Work resumes without a tap | No |
| Remote viewer | Sees progress and can stop it | No |
| Tech Lead | SAD approval | Yes |

## 2. Constraints

**Technical.**
- Python 3.11+ asyncio; SQLite `agent_chat_pending_resumes` (one waiting record per conversation).
- Sends go through `AgentChatService.send(..., background_result=True)`; Devin runners are the existing
  local and cloud runtimes (`devin_acp.py`, `devin_watch.py`).
- No new config field; no work on the boot critical path; Windows, macOS, Linux, headless.

**Organisational.** One owner; no deadline.

**Conventions.** [AGENTS.md](../../../AGENTS.md): capability-gated (no hardcoded CLI in routes),
English artifacts, four backend phrase locales, no swallowed exceptions.

**Regulatory / external.** Tries spend the person's own Devin quota or on-demand credit; the card
warns when the account can bill on-demand (owner accepted no time cap).

## 3. Context and scope

Devin either refuses a turn with a quota message or holds the request in its own queue. Today the app
writes a waiting resume with a guessed 6 h reset. This feature makes "retry now, every 30 s" the
default decision for Devin conversations, using the same pending record and scheduler.

<!-- brownfield: limit_resume.py scheduler (30 s tick, _fire), pending_resume_store.py allow-list, devin_acp.py _ACCOUNT_LIMIT words, seat_health QUOTA_WEEKLY_S guess -->

| Actor or system | Type | Interaction |
|---|---|---|
| Person / remote viewer | Person | Sees progress, stops, or just writes a message |
| Devin (local CLI or Cloud) | System (external) | Accepts, queues or refuses each continuation |

```mermaid
C4Context
    title devin-queue-auto-retry - System Context

    Person(person, "Person", "Owns the Devin conversation")
    System(app, "Dodaios", "Retries the continuation every 30 s until Devin accepts it")
    System_Ext(devin, "Devin", "Local CLI or Cloud session; may queue or refuse")

    Rel(person, app, "Writes, or stops the retry")
    Rel(app, devin, "Resends the continuation", "ACP / cloud API")
```

## 4. Solution strategy

1. **Retry is a decision on the pending record** — `decision=retry` (default for Devin) with retry
   state on the record, driven by the existing scheduler tick; no second timer system (ADR-0001).
2. **A try is a real resend** with a classified outcome — accepted, queued, refused by quota, or other
   failure; only quota refusals keep the loop going (ADR-0002).
3. **Failed turns are absorbed while a retry is active** — no card, notice or error per refused try;
   the failed prompt is captured so a person's message is carried by the next try (ADR-0003).
4. **State survives restart** — try count, next try time and carried messages persist on the record;
   boot reconciles an unconfirmed send before sending again (ADR-0004).

## 5. Building block view

Extends `limit_resume.py` with a retry strategy next to the wait strategy; progress shown by updating
the existing card in place.

```
dodaios/agent_chat/
├── limit_resume.py            existing: scheduler; retry loop + absorb guard added
├── limit_resume_retry.py      NEW: outcome classification, retry state, stop rules (pure)
├── pending_resume_store.py    existing: retry state column + allow-list
└── store.py                   existing: migration adds the retry state column
frontend: LimitResumeCard progress state + "Stop retrying" (shared with the picker card)
```

```mermaid
C4Container
    title devin-queue-auto-retry - Containers

    Person(person, "Person")

    Container_Boundary(app, "Dodaios") {
        Container(web, "Chat timeline", "React/TS in WebView", "Progress card, Stop retrying")
        Container(svc, "Chat service", "Python", "send, turn_finished hook, answer routing")
        Container(retry, "limit_resume_retry + scheduler", "Python/asyncio", "30 s loop, outcome classes, stop rules")
        ContainerDb(db, "agent_chat.db", "SQLite", "Pending record with retry state")
    }

    System_Ext(devin, "Devin", "Local or Cloud")

    Rel(person, web, "Stops, or writes a message")
    Rel(web, svc, "answer / send", "HTTP/JSON")
    Rel(svc, retry, "turn finished, answer")
    Rel(retry, devin, "resend continuation", "ACP / cloud")
    Rel(retry, db, "count, next try, carried messages")
```

## 6. Runtime view

**Critical flow 1: retry until it goes through**

```mermaid
sequenceDiagram
    actor Person
    participant Svc as Chat service
    participant Retry as Retry loop
    participant Store as Pending record
    participant Devin
    Devin-->>Svc: turn ends on quota
    Svc->>Retry: classify, arm retry (default for Devin)
    Retry->>Store: decision retry, count 0
    Svc-->>Person: card shows Retrying, next try time
    loop every 30 s
        Retry->>Devin: resend continuation
        alt accepted
            Devin-->>Retry: turn runs
            Retry->>Store: settled
            Svc-->>Person: card closes, continued after N tries
        else refused by quota
            Devin-->>Svc: failed turn (absorbed)
            Retry->>Store: count + 1, next try time
        end
    end
```

**Critical flow 2: the person writes during the retry** — the message is sent right away; if Devin
refuses it, the failed prompt is absorbed into the record and later tries send it instead of the
continuation.

## 7. Deployment view

<!-- N/A: reuses the desktop app's existing backend and scheduler; no infra change -->

## 8. Crosscutting concepts

| Concept | Convention | Where defined |
|---|---|---|
| Logging | One log line per try with count and outcome class; failures never swallowed | here |
| Concurrency | One try in flight per conversation; the record's unique waiting row is the lock | limit-auto-resume ADR-0002 |
| Error handling | Outcome classes (accepted, queued, quota, other); `other` stops with a reason | ADR-0002 |
| Internationalisation | Progress strings in the frontend catalogs, structured count and time from the server | here |
| Events | Progress updates reuse the card's event; no new timeline event per try | ADR-0003 |

## 9. Architecture decisions

| # | Title | Status | Section |
|---|---|---|---|
| 0001 | Run the retry as a decision on the pending record | Accepted | §4 |
| 0002 | Resend for real and classify each outcome | Accepted | §4 |
| 0003 | Absorb failed turns while a retry is active and carry the person's message | Accepted | §4 |
| 0004 | Persist retry state on the record and reconcile before resending | Accepted | §4 |

ADR files live under `docs/features/devin-queue-auto-retry/adr/NNNN-<title>.md`.

## 10. Quality requirements

**QG-1. No duplicate work**
- **When:** a try is in flight, or the app restarts mid-try.
- **Then:** tries in flight per conversation ≤ 1 at all times; restart resume first try ≤ 30 s after
  boot with no duplicate (spec §6).
- **How verify:** scheduler tests with a fake Devin that holds a send open; boot re-arm test with an
  unconfirmed send.

**QG-2. Quiet**
- **When:** a try is refused by quota.
- **Then:** 0 new error events per failed try; one progress record updated in place (spec §6).
- **How verify:** event-count test across N refused tries.

**QG-3. The person always wins**
- **When:** the person writes while a retry runs.
- **Then:** message sent within 1 s when no try is in flight; 0 continuations sent after it is accepted
  (spec §6).
- **How verify:** ordering test with the fake Devin; interval test: 30 s ± 2 s between tries.

## 11. Risks and technical debt

| Risk / debt | Severity | Mitigation | Owner |
|---|---|---|---|
| Unbounded spend over a weekly window (no time cap, owner decision) | High | Credit warning from the first try; Stop retrying; stop on non-quota failure; cap stays an open question | GVRO |
| Real Devin "queued" message never captured | High | Classify unknown text as quota-refusal only when a known quota word matches; otherwise `other` stops with a reason; capture once and add a fixture | Backend |
| Open architectural decision: does a queued answer count as in flight | Open question | Default yes (no resend while queued); resolve before release; owner GVRO, due 2026-12-20 | GVRO |
| Open architectural decision: time cap for the retry | Open question | None in v1 per owner; revisit after first week of use; owner GVRO, due 2026-12-27 | GVRO |

**Accepted debt:** only Devin turns qualify; other runners get the same loop later behind a
capability flag.

## 12. Glossary

| Term | Meaning |
|---|---|
| Retry | Resending the continuation every 30 s until the agent accepts it |
| Try | One real resend; it has an outcome class |
| Carried message | The person's message the retry sends instead of the continuation |
| Absorbed turn | A failed turn that produces no card or notice because a retry is active |
