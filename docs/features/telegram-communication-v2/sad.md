---
status: Approved
owner: "GVRO"
reviewers: ["Tech Lead", "Security Lead"]
updated_at: "2026-12-13"
feature_size: "L"
target_surfaces: [backend-service, telegram-channel, notify-subsystem]
---

# Software Architecture Document — telegram-communication-v2

Builds on `dodaios/channels/telegram.py`, `dodaios/channels/telegram_approvals.py`,
`dodaios/agent_chat/limit_resume.py`, `dodaios/agent_chat/limit_resume_picker.py`,
`dodaios/agent_usage.py`, and `dodaios/brain/seat_health.py`.

## 1. Architecture Overview

```mermaid
flowchart TB
    ACS["AgentChatService"] --> TLB["TelegramLimitBridge\n(telegram_limit.py)"]
    ACS --> TQB["TelegramQuestionBridge\n(telegram_questions.py)"]
    ACS --> TAB["TelegramApprovalBridge\n(telegram_approvals.py)"]
    LR["limit_resume +\nlimit_resume_picker"] <--> TLB
    SH["SeatHealth"] --> QRM["QuotaRecoveryMonitor\n(notify/quota_recovery.py)"]
    AU["agent_usage"] --> QRM
    CB["ChannelChatBridge"] <--> TQB
    CB <--> TLB
    TLB --> CR["TelegramCallbackRouter\n(telegram_callbacks.py)"]
    TQB --> CR
    TAB --> CR
    CR <--> TG["TelegramChannel\n(telegram.py)"]
    QRM --> TG
    CB <--> TG
```

## 2. Building Blocks

| Module | Role |
|---|---|
| `dodaios/channels/telegram_callbacks.py` | Compact short-token store (`<= 18` bytes per `callback_data`) and prefix dispatcher (`apr:`, `lim:`, `q:`). |
| `dodaios/channels/telegram.py` | Adds `send_interactive`, `edit_interactive`, `reply_to_message_id` metadata capture, `/tokens` command dispatch, localized `/start` & `/help`, and unified callback routing. |
| `dodaios/channels/telegram_questions.py` | 30 s escalation bridge for mid-turn and deferred questions, supporting single-choice, multi-select toggle + confirm, multi-question wizard, skip, reply-to free text/voice, `touch_question` delay reset, and bidirectional settle. |
| `dodaios/channels/telegram_limit.py` | Two-step provider -> model Telegram picker backed by `limit_resume_picker`, `preview_decision`, and `answer_decision`, plus continuation reply delivery back to Telegram. |
| `dodaios/notify/quota_recovery.py` | Event-driven, persisted (`DATA_DIR/state/quota_recovery.json`) per-company quota recovery watcher with 60 s coalescing, quiet-hours deferral, bounded backoff, and `/tokens` formatter. |
| `dodaios/notify/settings.py` & `notify_routes.py` | Adds `telegram_questions`, `telegram_question_delay_s`, `telegram_limit_picker`, and `telegram_quota_recovery`. |
| `dodaios/channels/chat_bridge.py` & `agent_chat/lead.py` | Suppresses duplicate plain-text cards when interactive bridges handle them, suppresses generic errors on usage limits, routes reply-to answers to `TelegramQuestionBridge`, and updates pt-BR strings. |

## 3. Architectural Decisions (ADRs)

- **ADR-001 — Separate domain bridges + thin callback router:** Keeps cyclomatic complexity well
  below 20 per function and avoids bloating `telegram.py` or `chat_bridge.py`.
- **ADR-002 — Short callback tokens (`<prefix>:<8hex>:<action>`):** Guarantees every button payload
  stays `<= 18` bytes (Telegram hard limit: 64 UTF-8 bytes) regardless of UUID or model-ID length.
- **ADR-003 — Reply-to message correlation (`reply_to_message_id`):** Routes free-text and transcribed
  voice answers to the exact `(session_id, question_id, step)` of any coding thread without hijacking
  normal lead messages.
- **ADR-004 — Event-driven recovery watches instead of continuous polling:** `SeatHealth` and
  `agent_usage` arm persisted watches only when a seat is exhausted; one read-only verification runs
  at `resets_at + 15s` with bounded backoff, eliminating rate-limit loops and paid probes.
- **ADR-005 — Single authoritative state in `AgentChatService`:** Desktop, Telegram, and Mobile
  Companion (`/m/`) invoke the exact same service methods (`resolve_question`, `answer_turn_question`,
  `limit_resume.answer_decision`), enforcing first-writer-wins consistency.
- **ADR-006 — Continuation reply delivery for Telegram-originated limit hits:** `TelegramLimitBridge`
  tracks Telegram-originated turns; when `limit_resume_fired` launches the continuation turn, it
  captures `assistant_text` until `turn_finished` and delivers the `output_contract`-enforced reply
  to the originating Telegram chat.

## 4. Callback Wire Contract

- `apr:<a|d>:<approval_id>` — Existing approval buttons (unchanged).
- `lim:<tok8>:w` | `n` | `r` | `oa` | `b` | `p:<idx>` | `m:<idx>` — Limit picker actions.
- `q:<tok8>:o:<idx>` | `c` | `sk` — Question option/toggle, multi-select confirm, and skip.

## 5. Verification Strategy

- Unit tests using in-memory `AgentChatStore`, fake channels, and fake clocks (zero live network or
  paid provider calls):
  - `tests/unit/channels/test_telegram_callbacks.py`
  - `tests/unit/channels/test_telegram_questions.py`
  - `tests/unit/channels/test_telegram_limit.py`
  - `tests/unit/notify/test_quota_recovery.py`
- Static & contract gates via `python scripts/ci/run_gates.py` and parallel pytest via
  `python scripts/ci/run_tests_parallel.py`.
