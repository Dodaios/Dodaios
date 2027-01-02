# ADR-0001: Compute model pricing and usage hints once in the backend

- **Status:** Accepted
- **Date:** 2026-12-01

## Context

Three chat model selectors consume models from two endpoints (`/api/agent-chat/catalog` and `/api/providers/{provider_id}/models`). Pricing rates already live in Python (`dodaios/brain/cost.py` plus the local provider catalog feed cache), and billing classification rules live in `dodaios/costs/model.py`. Meanwhile, UI strings must be translated equally across 5 frontend locales (`en`, `pt`, `es`, `de`, `zh`).

## Decision

Add one pure presentation-only backend module (`dodaios/brain/model_presentation.py`) that attaches structured numeric `pricing` and a stable machine enum `use_case` (`thinking | coding | everyday | fast`) to both endpoints. All human-readable wording is rendered on the frontend via `src/lib/modelPresentation.ts` and the 5 frontend locale catalogs.

## Consequences

- **Positive:** Pricing updates in `dodaios/brain/cost.py` or the cached provider feed automatically appear in every chat model picker without duplicating price tables in TypeScript.
- **Positive:** All 5 UI locales stay equal and pass automated key/placeholder parity checks; no English prose leaks from backend payloads.
- **Positive:** Backwards-compatible optional fields mean older snapshots or external clients continue working unchanged.
- **Trade-off:** Live model loaders (`store/agentChat.ts`) and snapshot validators (`modelMenuSnapshot.ts`) must explicitly pass through the new optional fields.
