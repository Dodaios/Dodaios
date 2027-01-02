---
status: Approved
owner: "GVRO"
reviewers: ["Tech Lead"]
updated_at: "2026-12-10"
feature_size: "M"
target_surfaces: [backend-service, web-frontend, desktop-app]
---

# Software Architecture Document — limit-auto-resume

## 1. Introduction and goals

**Intent.** Turn a usage-limit stop into a scheduled continuation: detect the
quota failure at `turn_finished`, persist a pending resume, show one
system-authored deferred card, and fire a background-result turn at reset.

**Top-3 quality goals:**
1. **Never stall, never spam:** one card per limit event, silence = resume,
   restart-safe, idempotent against newer turns.
2. **Reuse over invention:** `seat_health` for classification/`until`,
   `model_fallback` for limit parsing and model labels, the deferred
   `question_required` plumbing for the card, `connect_resume` for the
   fire-once-seat-free pattern.
3. **Billing honesty:** every alternative says what it costs; auto-resume
   respects the cost-budget hook.

## 2. Constraints

- **Technical:** Python/FastAPI backend; React/TS frontend in browser and
  desktop WebView; all writes to chat history off the event loop
  (`asyncio.to_thread`, `dodaios/agent_chat/AGENTS.md`).
- **Architectural:** config only via `dodaios/core/config_writer.py`; no new
  work on the boot critical path — pending resumes re-arm lazily after boot,
  not during it.
- **Paid-call safety:** an auto-resume sends a real turn that may bill the
  person's keys (AGENTS.md "probe" trap). Default-on is an explicit owner
  decision; the cost-budget gate (ADR-0006) can veto.
- **Runner parity:** model alternatives come from the shared catalog /
  capability contract (`dodaios/agent_chat/runner_cli/plans.py`,
  `dodaios/agent_runtimes/acp.py`); no hardcoded CLI list in routes or views
  (AGENTS.md agentic-IDE rule).
- **i18n:** all user-visible card strings through the backend phrase
  catalogs (`dodaios/i18n`, locales `de`/`en`/`es`/`pt`).

## 3. Context and scope

```mermaid
C4Context
    title limit-auto-resume - System Context

    Person(person, "Person", "Chats with coding agents and Jarvis")
    System(dodaios, "Dodaios", "Agent chat service, seat health, question cards")
    System_Ext(cli, "Coding CLIs / providers", "Claude, Codex, Antigravity, Devin, ...")

    Rel(person, dodaios, "Sees limit card, picks wait / no / another model")
    Rel(dodaios, cli, "Turn fails on usage limit; resumes at reset or on chosen model")
```

## 4. Solution strategy

1. **Eligibility at `turn_finished`.** New module
   `dodaios/agent_chat/limit_resume.py`. On a failed turn, reuse the recorded
   `seat_health` verdict (`CLASS_QUOTA` only — `CLASS_RATE`, auth, model and
   crashes are excluded, AC-08). Routine sessions ARE eligible (owner
   decision 2026-12-10); pair/agent-to-agent sessions follow the same
   `connect_resume` exclusion. Skip when `model_fallback` already carried the
   thread to a working model (no failure surfaced).
2. **Pending-resume record (persisted).** One row per (session, failed
   turn): provider/runner, seat, model, `resets_at` (nullable), status
   (`waiting|fired|cancelled|stale|expired`), decision (`wait|switch:<model>|
   never`), timestamps. `decision` defaults to `wait` **at insert time** —
   silence is "Sim" structurally, not by timeout luck (AC-05).
3. **The card.** Emit `question_required` with `deferred: true` plus a
   `template: "limit_resume"` payload (`provider_label`, `model_label`,
   `resets_at`, `options[]` with per-option billing). As built, the question
   text and option labels are localized **server-side** via
   `dodaios.i18n.catalog.t()` in the person's language, so the payload is an
   ordinary valid question spec: the existing reducers, attention/notify
   hooks and mobile timeline render it with zero frontend changes, and
   older clients ignore the additive `template`/`limit_resume` fields. The
   answer path is intercepted in `service_parts/turn_prompts.py`: `wait` →
   keep `decision=wait` and resolve the card; a model option →
   `decision=switch:<provider>:<model>` + reseat (`switch_conversation` for
   cross-provider, `update_session` for same-provider) + `question_resolved`,
   resume fires on the next tick; "Não" → `decision=never`, card resolved,
   record cancelled.
4. **Scheduler.** `LimitResumeScheduler` inside `AgentChatService` (same
   lifecycle as `ConnectResume`): on boot, load `waiting` rows; `asyncio`
   sleep until `resets_at` (+jitter), then the `connect_resume` dance — wait
   for the seat free, verify `seat_health` verdict healthy and no newer turn
   (AC-07), then `svc.send(..., CONTINUE_PROMPT variant, background_result=
   True)`. Unknown `resets_at` → probe `seat_health` on a backoff (e.g. 15
   min) up to a stale TTL (~24h), then expire the record.
5. **Similar-model options.** `limit_resume.candidates(session)`: models
   from the shared catalog with the same `use_case`/tier as the spent model,
   restricted to providers the person can actually run (installed CLI /
   configured key / active seat), excluding the spent seat and seats whose
   `seat_health` verdict is currently limited. Max 3 options (card cap is 4
   incl. wait/no). Same-runner alternatives reuse the proven
   `model_fallback` chain mechanics; **cross-runner** options depend on §7.
6. **Frontend.** No change: the server-localized card conforms to
   `QuestionSpec`, so `reduce.ts`/`QuestionCard` render it as-is on web,
   desktop and mobile. Option clicks route to the existing
   `answer_turn_question` endpoint with the option index — no new route.
   i18n keys live in the 4 backend phrase locales (`de`, `en`, `es`, `pt`);
   `zh` is a frontend-UI locale and falls back to English for backend
   phrases, as every system phrase does.

## 5. Building block view

```mermaid
C4Container
    title limit-auto-resume - Containers

    Person(person, "Person")
    Container_Boundary(app, "Dodaios") {
        Container(svc, "AgentChatService", "Python", "turn_finished hook, card emit, answer routing")
        Container(lr, "limit_resume", "Python", "eligibility, candidates, pending store, scheduler")
        Container(sh, "seat_health / model_fallback", "Python", "failure class, until, reset parsing, chains")
        Container(ui, "Chat timeline", "React/TS", "deferred card + limit_resume template")
    }
    Container_Ext(cli, "Coding CLIs", "subscription/API seats")

    Rel(person, ui, "Answers the card or stays silent")
    Rel(ui, svc, "question answer / session events")
    Rel(svc, lr, "record failure, arm resume, fire turn")
    Rel(lr, sh, "classify, reset time, model labels, seat verdict")
    Rel(lr, cli, "continuation turn at reset / on chosen model")
```

## 6. Wire contract

`question_required` payload gains optional fields (additive, older clients
ignore them):

```json
{
  "turn_id": "t-123",
  "question_id": "q-456",
  "asker": "",
  "deferred": true,
  "template": "limit_resume",
  "questions": [{
    "question": "", "kind": "single",
    "options": [
      {"label": "Yes — resume when tokens return", "description": "Back at 15:04", "recommended": true},
      {"label": "No", "description": "The conversation stays stopped"},
      {"label": "GPT-5.6 Sol (Codex)", "description": "Included · other brand"},
      {"label": "Gemini 4 Neon (Antigravity)", "description": "$2/$10 per 1M tokens"}
    ]
  }],
  "limit_resume": {
    "runner": "claude-cli", "model": "claude-opus-5-5",
    "provider_label": "Claude", "model_label": "Opus",
    "resets_at": "2026-12-10T15:04:00Z",
    "pending_id": "pr-789"
  }
}
```

`question_resolved` is unchanged; `source` is `person`, `timeout` or
`unattended`. New internal notice kind `limit_resume_fired` marks the
auto-continuation in the timeline (same pattern as `model_fallback`).

## 7. Risks and dependencies

- **Cross-provider continuity (D1–D3).** Switching conversation provider
  mid-thread has proven defects (empty transcript replay, no history on
  coding threads, mid-turn switch corruption —
  `docs/features/cross-provider-continuity/phase0-audit.md`). Cross-brand
  options are offered only where the target runner can resume the vendor
  session or the replay path is verified; otherwise the option is omitted,
  not broken. Task T-11 tracks the minimum fix; until it lands, v1 may ship
  with same-runner options only — the card and scheduler do not change.
- **Vendor reset semantics.** Some CLIs expose `resetsAt`, others only
  prose; unknown resets degrade to seat-health probing. A wrong `until`
  fires early → the turn fails again → the same card re-arms (bounded: once
  per reset window per session).
- **Duplicate resumes.** The stale-turn guard (AC-07) plus a unique
  (session, pending) constraint make double-firing impossible by
  construction; tests cover restart-during-fire.
- **Night-run spend.** Default-on auto-resume spends subscription quota the
  person may not want consumed unattended — that is the requested default;
  `decision=never` per session+window and the config flag are the brakes.
- **Seat health persistence.** `seat_health` already serializes `until`;
  the pending-resume table must use the same store/lock discipline as the
  chat DB (no raw writes).

## 8. Open questions

1. When the chosen alternative is on a *metered API* seat, the card requires
   an explicit pick — only "wait" is the silent default; switching always
   needs a tap or an explicit earlier preference. (Resolved in spec review;
   kept here as the rationale.)
2. Does "Não" persist beyond the reset window (a per-seat preference) or
   only for this window? Spec: this window only; a new window asks again.
