---
status: Approved
owner: "GVRO"
reviewers: ["Tech Lead", "Security Lead"]
updated_at: "2026-12-13"
feature_size: "M"
target_surfaces: [backend-service, web-frontend, desktop-app]
---

# Software Architecture Document — limit-resume-provider-picker

Builds on the Approved [limit-auto-resume SAD](../limit-auto-resume/sad.md). Where that SAD says the
card needs "zero frontend changes", this feature deliberately breaks that rule for one template.

## 1. Introduction and goals

**Intent.** When a coding conversation stops on a usage limit, the person gets one card that asks the
provider first (with allowance left and return time per provider) and the model second, instead of
two pre-picked cross-brand models. Silence still means "wait on the same account".

**Top-3 quality goals (full scenarios in §10):**

1. **Honest numbers** — no stale or invented allowance is ever shown as live (spec §6: 0 occurrences).
2. **Never worse than today** — a half-answered, abandoned or old-client card still resumes at reset.
3. **Fast** — card ≤ 2 s p95 after the failed turn; step 2 ≤ 3 s p95 after the provider tap.

**Stakeholders.**

| Role | Interest | Sign-off owner? |
|---|---|---|
| Person (owner of the conversation) | Chooses where the work continues | No |
| Remote viewer (phone / other window) | Answers the same card | No |
| Tech Lead | SAD approval | Yes |

## 2. Constraints

**Technical.**
- Python 3.11+ backend (FastAPI routes, asyncio), React + TypeScript frontend served in a WebView.
- Existing persistence: SQLite `agent_chat.db` with `agent_chat_pending_resumes`; config only through
  `dodaios/core/config_writer.py`; no new config field.
- Usage reads only through `dodaios/agent_usage.py` (60 s cache, `refresh=True` bypass).
- Windows, macOS, Linux and headless; no boot-critical-path work (AGENTS.md).

**Organisational.** One owner; ships in one pull request series; no deadline.

**Conventions.**
- [AGENTS.md](../../../AGENTS.md): gate on runner capabilities, never hardcode one CLI; English
  artifacts; backend phrases in the four locale catalogs (de, en, es, pt), frontend UI in its own
  catalogs.
- Fakes in `tests/fakes/`; no mocks where a fake exists.

**Regulatory / external.** None. No new personal data; no outward call beyond usage reads the
subscriptions panel already makes.

## 3. Context and scope

The chat service already detects a usage limit, stores a pending resume and shows a deferred question
card. This feature changes what the card offers and how it is answered; the resume scheduler, the
usage readers and the seat-health verdicts are reused unchanged.

<!-- brownfield: dodaios/agent_chat/limit_resume.py (849 lines), service_parts/turn_prompts.py answer path, dodaios/agent_usage.py, catalog.py, QuestionCard.tsx; no template handling exists on the frontend -->

**External systems (in / out):**

| Actor or system | Type | Interaction |
|---|---|---|
| Person | Person | Reads the card, picks provider then model, or waits |
| Remote viewer | Person | Same card on another device |
| Provider usage endpoints (claude, codex, grok, devin, antigravity) | System (external) | Read-only usage via each seat's own login, through `agent_usage` |
| Coding CLIs | System (external) | Receive the continuation turn on the chosen seat |

```mermaid
C4Context
    title limit-resume-provider-picker - System Context

    Person(person, "Person", "Owns the stopped conversation")
    System(app, "Dodaios", "Detects the limit, shows the two-step card, resumes the conversation")
    System_Ext(usage, "Provider usage endpoints", "Plan allowance per seat")
    System_Ext(cli, "Coding CLIs", "Run the continuation turn")

    Rel(person, app, "Picks provider then model, or waits")
    Rel(app, usage, "Reads allowance per account", "HTTPS via the seat's login")
    Rel(app, cli, "Sends the continuation on the chosen seat")
```

## 4. Solution strategy

1. **Structured block, legacy spec kept** — the card event gains a versioned `limit_resume.picker`
   block with per-provider rows; the old one-step `questions[0]` (wait / no / up to two switches)
   stays in the same event so older clients keep working (ADR-0001).
2. **Decide on the server, render on the client** — the server computes rows (best account, allowance,
   return times, billing, spent flags); the frontend renders step 1 and step 2 locally and submits one
   final decision (ADR-0002).
3. **Verify at the moment of choice** — choosing a provider triggers a read-only preview that
   re-reads usage with `refresh=True` and lists models; the final answer is re-validated server-side
   (ADR-0003).
4. **One pure ranking rule** — best account per provider is a pure function with a stable order
   (ADR-0004).

Target surfaces: `backend-service` (card payload, preview, answer), `web-frontend` (new card
component), `desktop-app` (the same WebView; no native code).

## 5. Building block view

Layered inside the existing chat service: pure helpers (rows, ranking) → service functions (preview,
apply) → thin routes → a self-contained React component. No new process.

```
dodaios/agent_chat/
├── limit_resume.py            existing: detect, record, scheduler; emits the card (extended)
├── limit_resume_picker.py     NEW: provider rows, best-account rule, billing label, preview
├── service_parts/turn_prompts.py   existing: answer routing (decision field added)
dodaios/ui/web/agent_chat_routes/prompts.py   existing routes + NEW preview route
dodaios/ui/web/frontend/src/components/agentchat/questions/
└── LimitResumeCard.tsx (+ model/hook files)   NEW: two-step card, legacy fallback
```

```mermaid
C4Container
    title limit-resume-provider-picker - Containers

    Person(person, "Person")

    Container_Boundary(app, "Dodaios") {
        Container(web, "Chat timeline", "React/TS in WebView", "LimitResumeCard: step 1 providers, step 2 models")
        Container(api, "Chat routes + service", "Python/FastAPI", "Card event, preview, answer routing")
        Container(picker, "limit_resume_picker", "Python", "Rows, best account, billing, fresh preview")
        Container(sched, "LimitResumeScheduler", "Python/asyncio", "Resumes at reset or on the chosen seat")
        ContainerDb(db, "agent_chat.db", "SQLite", "Pending resume record")
    }

    System_Ext(usage, "Provider usage endpoints", "Allowance per account")

    Rel(person, web, "Taps a provider, then a model")
    Rel(web, api, "preview, then answer", "HTTP/JSON")
    Rel(api, picker, "build rows, fresh preview")
    Rel(picker, usage, "usage per account", "agent_usage")
    Rel(api, db, "stores decision")
    Rel(sched, db, "reads decision at reset")
```

## 6. Runtime view

**Critical flow 1: two-step choice**

```mermaid
sequenceDiagram
    actor Person
    participant Card as LimitResumeCard
    participant Service as Chat service
    participant Picker as limit_resume_picker
    participant Usage as agent_usage
    Service->>Picker: build rows for the stopped turn
    Picker->>Usage: read all signed-in accounts (cached)
    Usage-->>Picker: windows per account
    Picker-->>Service: rows + legacy options
    Service-->>Card: card event (picker block + legacy spec)
    Person->>Card: taps provider B
    Card->>Service: preview provider B
    Service->>Usage: fresh read of B's best account
    Usage-->>Service: allowance
    Service-->>Card: models of that account, or "back to step 1" with a note
    Person->>Card: taps a model
    Card->>Service: answer with the decision
    Service->>Service: re-check, re-seat, resume on next tick
```

**Critical flow 2: silence or half-answer** — the pending record keeps `decision=wait`; the scheduler
resumes at reset on the same account. Nothing in step 1/2 writes the record until the final answer.

## 7. Deployment view

<!-- N/A: reuses the desktop app's existing backend and WebView; no infra change -->

## 8. Crosscutting concepts

| Concept | Convention | Where defined |
|---|---|---|
| Logging | Existing logger of `limit_resume`; failed reads logged, never swallowed | AGENTS.md traps |
| Error handling | Preview failures return a typed reason; the card falls back to step 1 | here (ADR-0003) |
| Authorization | Only providers the person can run (`catalog.cli_rows`, seat verdict); answer path unchanged | limit-auto-resume SAD §8 |
| Internationalisation | Legacy text server-side in de/en/es/pt; picker strings in the frontend catalogs; structured numbers, never pre-formatted | here (ADR-0002) |
| Events | `question_required` additive fields only; `question_resolved` unchanged | limit-auto-resume SAD §6 |
| Cost honesty | Billed-per-use rows show the rate and are never the silent default | spec AC-09 |

## 9. Architecture decisions

| # | Title | Status | Section |
|---|---|---|---|
| 0001 | Carry the picker as a versioned block beside the legacy question spec | Accepted | §4 |
| 0002 | Render the two steps on the client and submit one final decision | Accepted | §4 |
| 0003 | Preview with a fresh usage read and re-validate on answer | Accepted | §6 |
| 0004 | Pick the account with the most short-window allowance left | Accepted | §4 |

ADR files live under `docs/features/limit-resume-provider-picker/adr/NNNN-<title>.md`.

## 10. Quality requirements

**QG-1. Honest numbers**
- **When:** a row is built from a cached or failed usage reading.
- **Then:** stale readings carry their "as of" time; unreported or failed readings say so; no
  percentage is invented (spec §6: stale reading shown as live — 0 occurrences).
- **How verify:** unit tests over `build_rows` for live, cached, unsupported, failed readings.

**QG-2. Never worse than today**
- **When:** nobody answers, a provider is chosen without a model, or the client is older.
- **Then:** the record still resumes at reset as "wait" on the same account (spec §6: unanswered card —
  100% resume at reset as "wait").
- **How verify:** scheduler tests extended to half-answered cards; legacy-spec contract test.

**QG-3. Fast**
- **When:** the limit hits with a cold usage read, and when a provider is tapped.
- **Then:** card ≤ 2 s p95 from the failed turn; step 2 ≤ 3 s p95 after the provider choice, including
  the fresh read and model list (spec §6).
- **How verify:** timeline timestamps; frontend timing on the preview call; usage reads reuse the 60 s
  cache (one read per signed-in account per card).

## 11. Risks and technical debt

| Risk / debt | Severity | Mitigation | Owner |
|---|---|---|---|
| A provider has no usage reader, so its row has no numbers | Medium | Row says "usage not reported" and stays choosable (AC-06) | Backend |
| Preview adds a network read in the choice path | Medium | 3 s budget; failure returns to step 1 with a note | Backend |
| Frontend has no limit-resume handling today, so the card is new UI | Medium | Legacy fallback when the block is absent; one component, tested | Frontend |
| Open architectural decision: which model is "suggested" in step 2 | Open question | Resolve before design handoff to implementation; default = current similar-model rule in `limit_resume._alternatives`, one task owns it; owner GVRO, due 2026-12-20 | GVRO |
| Upstream AC-03 says "up to 3" switches; the code caps at 2 for the legacy spec | Open question | The picker has no cap (AC-01); legacy spec stays at 2; owner GVRO, due 2026-12-20 | GVRO |

**Accepted debt:** the legacy one-step spec is generated for old clients and can be deleted once no
supported client is older than this change.

## 12. Glossary

| Term | Meaning |
|---|---|
| Picker block | The `limit_resume.picker` data in the card event: provider rows and the account behind each |
| Spent provider | The provider whose limit stopped the turn |
| Best account | The account of a provider with the most short-window allowance left |
| Preview | Read-only call that re-reads one provider's allowance and lists its models |
| Legacy spec | The one-step question (wait, no, up to two switches) kept for older clients |
