---
status: Approved
owner: "GVRO"
reviewers: ["Tech Lead", "Security Lead"]
updated_at: "2026-12-13"
feature_size: "L"
---

# Spec — telegram-communication-v2

> **Related specs:** [limit-resume-provider-picker](../limit-resume-provider-picker/spec.md),
> [mobile-decisions-v1](../mobile-decisions-v1/spec.md).

## 1. Context

Dodaios already connects to the owner's private Telegram chat (`dodaios/channels/telegram.py`),
bridges messages into the lead conversation (`dodaios/channels/chat_bridge.py`), and relays tool
approvals with inline Allow/Deny buttons (`dodaios/channels/telegram_approvals.py`).

An exhaustive audit of every outbound Telegram path exposed four operational gaps:

1. **Fragmented outbound behaviour:** `/start` and `/help` are hardcoded in English; `chat_bridge`
   duplicates approval cards already sent with inline buttons by `TelegramApprovalBridge`; Portuguese
   fallback copy mixes European Portuguese instead of Brazilian Portuguese.
2. **Dead-end on token exhaustion over Telegram:** when a Telegram-originated turn hits a provider
   usage limit, `answer_in_lead` exits on `turn_finished(status="error")` before `limit_resume` emits
   its deferred picker card. The owner receives a generic failure line and cannot pick another LLM
   from Telegram. Furthermore, once a limit-paused turn resumes as a background turn, its final
   answer never reaches Telegram.
3. **No per-company token recovery notifications:** the owner juggles multiple subscriptions
   (Anthropic/Claude, OpenAI/Codex, Google/Antigravity, Cognition/Devin, xAI/Grok) and has no
   proactive alert when an exhausted company's quota resets, nor an on-demand `/tokens` check.
4. **Desktop and coding-agent questions stall when away:** `question_required` cards (both mid-turn
   blocking questions and end-of-turn `jarvis-ask` cards) never escalate to Telegram if left
   unanswered for 30 seconds, and free-text replies only target the lead session rather than the
   specific coding thread that asked.

### Confirmed Owner Decisions (2026-12-13)

- Escalate unanswered questions to Telegram after **30 seconds** regardless of desktop window focus;
  reset the timer if the person interacts with the card (`touch_question`).
- Respect `quiet_hours` for token-recovery notifications; always deliver unanswered question
  escalations.
- Notify token recovery only on real **exhausted -> available** transitions per company/account, plus
  an on-demand `/tokens` command.
- Keep scope focused on the three core pillars plus existing-message hygiene (deduplicating
  approvals/questions, natural pt-BR copy, localized `/start` and `/help`).

## 2. Outbound Telegram Inventory (Baseline)

| ID | Trigger | Module | Current State |
|---|---|---|---|
| M1 | `/start`, `/help` | `dodaios/channels/telegram.py` | Hardcoded English |
| M2 | Lead reply (text/photo/voice) | `dodaios/channels/chat_bridge.py` | Shortened via `output_contract`; misses resumed limit turns |
| M3 | Turn / voice errors | `dodaios/channels/chat_bridge.py` | Treats usage limits as generic errors |
| M4 | Emergency `stop` / `resume` | `dodaios/channels/chat_bridge.py` | Always sent (preserved) |
| M5 | Mid-turn lead cards (`on_card`) | `dodaios/channels/chat_bridge.py` | Duplicates approval buttons; misses deferred `jarvis-ask` |
| M6 | Tool approvals (all attended chats) | `dodaios/channels/telegram_approvals.py` | HTML + inline buttons + bidirectional settle |
| M7 | Legacy bus `ResponseGenerated` | `dodaios/channels/telegram.py` | Legacy fallback via `InflightMap` |
| M8 | Workflow `TelegramSendStep` | `dodaios/workflows/runner.py` | Direct Bot API POST |
| M9 | Friends UI send | `dodaios/ui/web/friends_routes.py` | Owner-gated via `_send_text` |
| M10 | `send_status_card` | `dodaios/channels/telegram.py` | Dormant (zero production callers) |

## 3. Goals and Non-Goals

### Goals
- **G-01:** Interactive two-step LLM/model picker in Telegram on token exhaustion, with final resumed
  answer delivered back to Telegram.
- **G-02:** Event-driven, zero-cost per-company token recovery notifications on `exhausted ->
  available` transitions, plus `/tokens` on-demand status.
- **G-03:** 30-second escalation of unanswered questions across all attended sessions (lead and
  coding agents, mid-turn and `jarvis-ask`) with full mobile reply support (single choice,
  multi-select, multi-question wizard, and reply-to free text or voice).
- **G-04:** Eliminate duplicate approval/question messages and localize all Telegram phrases across
  `en`, `de`, `es`, `pt` (pt-BR).

### Non-Goals
- Public HTTPS webhooks (long-polling remains local-first).
- Paid inference probes to test whether an API key has recovered.
- Multi-user or group Telegram access (strict `is_owner_private` invariant stays enforced).
- Wiring reminders/morning brief or approval grace delays (deferred to a follow-up phase).

## 4. Acceptance Criteria

- **AC-01:** A Telegram-originated turn hitting a usage limit suppresses the generic error line and
  immediately sends Step 1 of the LLM picker to Telegram.
- **AC-02:** Step 1 lists Wait, alternate account of the spent provider (when usable), every runnable
  provider with honest short/weekly remaining percentages, reset times, freshness state, and explicit
  metered billing labels, plus Stop.
- **AC-03:** Tapping a provider in Step 1 calls `limit_resume.preview_decision(..., refresh=True)` and
  edits the same Telegram message in-place with available models (suggested peer-tier model marked)
  and a Back button.
- **AC-04:** Tapping a model calls `limit_resume.answer_decision(...)`, settles the Telegram message
  and desktop card, resumes on the chosen seat, and delivers the resumed turn's reply back to
  Telegram when the original turn came from Telegram.
- **AC-05:** Every Telegram `callback_data` payload is strictly `<= 64` UTF-8 bytes via compact short
  tokens.
- **AC-06:** Answering on desktop settles the Telegram message (1 line, buttons removed); silence
  preserves the `wait` default.
- **AC-07:** When a supported subscription account (`claude`, `codex`, `antigravity`, `grok-build`,
  `devin`) transitions from exhausted (`left_pct <= 0` or `CLASS_QUOTA`) to live `left_pct > 0`
  after reset, one notification per company is sent to Telegram with live remaining percentages.
- **AC-08:** Providers without a live usage API report an honestly labelled expected reset when their
  `SeatHealth` quota verdict expires, without making paid calls or fabricating percentages.
- **AC-09:** Watches persist in `DATA_DIR/state/quota_recovery.json` across restarts; healthy seats
  never produce false-positive alerts on boot.
- **AC-10:** Coalesce same-company recoveries within 60 s; apply bounded backoff (`+2m/+5m/+15m`,
  max 6 retries) if a provider delays reset; defer delivery during `quiet_hours`.
- **AC-11:** Sending `/tokens` (or `/cotas`) in the owner's private Telegram chat returns a live
  per-company allowance summary.
- **AC-12:** Any attended `question_required` (mid-turn or deferred `jarvis-ask`) opened outside
  Telegram escalates to Telegram after `telegram_question_delay_s` (default 30 s), cancels if settled
  earlier, and resets on `touch_question`. Telegram-originated turns send immediately (0 s).
- **AC-13:** Telegram supports single-choice buttons, multi-select toggle + Confirm, in-place
  multi-question wizards, skip, and free-text/voice replies correlated via `reply_to_message_id`
  against any session (including coding agents).
- **AC-14:** Answering a question on Telegram, desktop, or Mobile Companion (`/m/`) settles all
  surfaces via the same authoritative `AgentChatService` methods.
- **AC-15:** No duplicate plain-text approval or question cards are emitted by `ChannelChatBridge`
  when dedicated interactive bridges are active; `/start`, `/help`, and all new strings exist in
  `en`, `de`, `es`, `pt` (pt-BR).
- **AC-16:** Every callback and command enforces `is_owner_private`, redacts secrets via
  `readable_text()`, and stores zero credentials on disk.
