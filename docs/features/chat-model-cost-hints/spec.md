---
status: Approved
owner: "GVRO"
reviewers: ["Tech Lead"]
updated_at: "2026-12-01"
feature_size: "M"
---

# Spec — chat-model-cost-hints

> **Glossary:** [CONTEXT](./CONTEXT.md)
> **Architecture:** [SAD](./sad.md)

## 1. Context

In Dodaios's chat model selectors, each row shows the model label, its provider, and occasional short notes (such as context window or alias). Choosing between frontier reasoning models, coding workhorses, fast low-cost models, local models, and subscription-included models requires memorizing external pricing pages and model strengths.

Dodaios already maintains authoritative per-1M-token rate tables and cached provider pricing feeds in `dodaios/brain/cost.py`, billing honesty rules in `dodaios/costs/model.py`, and model family tiers in `dodaios/brain/model_catalog.py`. However, neither `/api/agent-chat/catalog` nor `/api/providers/{provider_id}/models` exposes pricing or usage-hint metadata to the chat pickers.

Owner decisions confirmed during specification (2026-12-01):
- Metered API models display compact input/output USD rates per 1M tokens inline (e.g., `$4 / $20`) with a detailed hover tooltip.
- Subscription seats display `"Included · $4/$20"` inline when an API reference rate is known (falling back to `"Included"` when unknown), preserving billing honesty while showing relative quota weight.
- Usage hints render as a short localized badge on the first line (e.g., `Thinking`, `Coding`, `Everyday`, `Fast`) plus a concise localized explanation on the quiet second line.
- Scope covers all three chat model selectors: front-page assistant composer (`AgentComposer`), Agentic IDE thread picker (`ThreadPickers`), and Society agent chat picker (`AgentModelPicker`).

## 2. Goals

- Help a person compare model cost and intended workload at a glance without leaving the chat model selector.
- Uphold billing honesty across every access mode: metered API, monthly subscription, extra usage, local hardware, verified free tier, and unknown pricing.
- Keep one single source of truth for pricing and usage classification in the backend, with equal translation across all 5 UI locales (`en`, `pt`, `es`, `de`, `zh`).
- Allow searching models by usage hint or cost terms (e.g., `"thinking"`, `"pensar"`, `"coding"`, `"free"`, `"local"`).

## 3. Non-goals

- Changing how costs are metered, logged, or aggregated on the Costs page.
- Making routing, fallback, permission, or eligibility decisions based on pricing or usage hints (`AP-21`).
- Performing outbound network requests while opening the model picker.
- Changing the Settings / API Keys model selector (`BrainModelSelector`) in this change.

## 4. User stories

### US-01: Compare API model costs inline
**As a** person using API-key providers in chat
**I want** to see compact input/output rates per 1M tokens beside each model
**So that** I can immediately tell cheap models from expensive ones before sending a message

### US-02: See plan inclusion and quota weight on subscription models
**As a** person using a monthly subscription seat
**I want** each model to show `"Included · $in/$out"` (or `"Included"` when no reference rate exists)
**So that** I know it is covered by my plan and can still compare how heavy each model is

### US-03: Recognize local and free models honestly
**As a** person running local models or explicit free tiers
**I want** them labelled `"Local"` or `"Free"`, while unknown-rate models show no fake `$0`
**So that** the picker never misleads me about spend

### US-04: Pick the right model for the job
**As a** person deciding which model to use for planning, coding, daily chat, or quick edits
**I want** a short usage badge and quiet one-line tip on each model in my UI language
**So that** I know when to pick a thinking model versus an implementation or fast model

### US-05: Filter models by usage or cost in the picker search
**As a** person looking through many models
**I want** typing a localized usage hint or cost word in the picker search to match relevant models
**So that** I can quickly find a thinking, coding, fast, local, or free model

## 5. Acceptance criteria

### AC-01 (US-01) — Metered API rate display
**Given** an API-key provider with a model whose rates are known (e.g., `$4.00` in / `$20.00` out per 1M tokens)
**When** the person opens any of the 3 chat model selectors
**Then** the row displays `$4 / $20` aligned on the right in tabular numerals and a hover tooltip stating `$4 in · $20 out per 1M tokens` (localized).

### AC-02 (US-02) — Subscription seat display
**Given** a subscription seat with a model whose API reference rate is known (`$2.00` / `$10.00`)
**When** the person opens the chat model selector on that seat
**Then** the row displays `Included · $2/$10` (localized), never `Free`, and switches to `$2 / $10` when toggled to API-key access.

### AC-03 (US-02) — Subscription seat without reference rate
**Given** a subscription seat with a model whose API reference rate is unknown
**When** the person opens the chat model selector
**Then** the row displays `Included` (localized) without fabricating `$0`.

### AC-04 (US-03) — Local and verified-free honesty
**Given** a local keyless provider (e.g., Ollama) or an explicit `:free` / `-free` / `$0` model
**When** the person opens the chat model selector
**Then** local models display `Local` and verified-free models display `Free` (localized).

### AC-05 (US-03) — Unknown price honesty
**Given** a metered API model with no known pricing in the static table or cached feed
**When** the person opens the chat model selector
**Then** no cost label is shown and `$0` or `Free` is never displayed.

### AC-06 (US-04) — Usage badge and second-line tip
**Given** a recognized model family (e.g., Opus/Fable/Neon → `thinking`, Sonnet/Sol/Terra/Grok Build → `coding`, Hydrogen/GPT-4o → `everyday`, Haiku/Flash-Lite/Luna/Mini → `fast`)
**When** the person opens any of the 3 chat model selectors
**Then** the row shows the localized short badge beside the model name and the localized short usage tip on the quiet second line.

### AC-07 (US-04) — Unrecognized custom model hint honesty
**Given** a custom or unrecognized model id with no reliable family signal
**When** the backend computes its presentation metadata
**Then** `use_case` is omitted (`null`), and the UI renders no guessed badge or tip.

### AC-08 (US-05) — Search by usage hint or billing label
**Given** the chat model selector is open
**When** the person types a localized usage term (e.g., `"pensar"`, `"thinking"`, `"código"`, `"coding"`, `"rápido"`, `"fast"`, `"local"`, `"free"`)
**Then** matching models remain visible in the filtered list.

### AC-09 — Cache and store integrity
**Given** live models loaded via `/api/providers/{id}/models` or restored from the Society `localStorage` snapshot cache
**When** the picker renders
**Then** `pricing` and `use_case` are preserved end-to-end, and older cached v1 snapshots lacking those fields still parse without error.

### AC-10 — Locale parity
**Given** all 5 UI locales (`en`, `pt`, `es`, `de`, `zh`)
**When** the i18n parity test suites run
**Then** every new key and interpolation placeholder matches identically across all 5 locale files.
