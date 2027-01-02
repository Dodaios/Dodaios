---
status: Approved
owner: "GVRO"
reviewers: ["Tech Lead"]
updated_at: "2026-12-01"
feature_size: "M"
target_surfaces: [backend-service, web-frontend, desktop-app]
---

# Software Architecture Document — chat-model-cost-hints

## 1. Introduction and goals

**Intent.** Surface honest per-model cost information and actionable usage hints alongside every model across all three Dodaios chat model selectors, computed once in the backend and formatted in the person's active UI language.

**Top-3 quality goals:**
1. **Billing honesty:** Never label a paid subscription as free; never display `$0` for an unknown rate.
2. **Single source of truth:** Reuse `dodaios/brain/cost.py` and `dodaios/costs/model.py` rather than duplicating pricing tables in TypeScript.
3. **Zero latency impact:** Pure in-memory/local-cache enrichment with zero boot-path work and zero outbound network calls on picker open.

## 2. Constraints

- **Technical:** Python/FastAPI backend; React 18 / TypeScript / Zustand / Tailwind CSS frontend rendered in browser and desktop WebView.
- **Architectural (`AP-21`):** All model pricing and usage-hint fields are strictly presentation metadata and must never influence execution, routing, or fallback.
- **Package boundaries:** Cross-package imports must honor declared package interfaces (`scripts/ci/check_package_interfaces.py`).
- **i18n:** All 5 UI locales (`en`, `de`, `es`, `pt`, `zh`) must maintain exact key and placeholder parity.

## 3. Context and scope

```mermaid
C4Context
    title chat-model-cost-hints - System Context

    Person(person, "Person", "Picks a chat model for a turn")
    System(dodaios, "Dodaios", "Chat model pickers, catalog APIs, and pricing tables")
    System_Ext(feed, "Local catalog cache", "Cached provider pricing feed on disk")

    Rel(person, dodaios, "Opens model picker, filters by usage/cost, selects model")
    Rel(dodaios, feed, "Reads cached per-1M rates (offline, no network wait)")
```

## 4. Solution strategy

1. **One pure backend presentation module (`dodaios/brain/model_presentation.py`):**
   - Resolves `(input_per_mtok, output_per_mtok)` from live `ModelInfo.pricing` first, then `dodaios.brain.cost.resolve_rates()`.
   - Resolves `billing` (`api | subscription | free | local`) using provider keyless state, `LOCAL_PROVIDERS`, `SUBSCRIPTION_RUNNERS`, and explicit free-model markers (`:free`, `-free`, `opencode/big-pickle`, `(0.0, 0.0)`).
   - Computes deterministic `cost_tier` (`free | low | medium | high | premium`) and `use_case` (`thinking | coding | everyday | fast | None`).
2. **Enrich both existing model endpoints (additive optional fields):**
   - `GET /api/agent-chat/catalog` (`dodaios/ui/web/agent_chat_routes/catalog.py`)
   - `GET /api/providers/{provider_id}/models` (`dodaios/ui/web/provider_routes.py`)
3. **Fix metadata preservation across frontend store & snapshot cache:**
   - Preserve `pricing` and `use_case` in `useAgentChatStore.loadModels()` (`src/store/agentChat.ts`).
   - Add optional `pricing` and `use_case` fields to the Zod schema in `modelMenuSnapshot.ts` (backwards-compatible with existing cached snapshots).
4. **One shared frontend formatter (`src/lib/modelPresentation.ts`):**
   - Formats API rates (`$4 / $20`), inline subscription rates (`Included · $4/$20`), extra usage, local, and free labels.
   - Maps `use_case` enums to localized short badges, second-line tips, and search keywords using `agent_chat.*` i18n keys.
5. **Apply uniformly across all 3 chat model selectors:**
   - `AgentComposer.tsx` (front-page Jarvis composer)
   - `ThreadPickers.tsx` (Agentic IDE thread picker)
   - `AgentModelPicker.tsx` (Society agent chat picker)

## 5. Building block view

```mermaid
C4Container
    title chat-model-cost-hints - Containers

    Person(person, "Person")

    Container_Boundary(app, "Dodaios") {
        Container(ui, "Chat Model Pickers", "React / TS", "AgentComposer, ThreadPickers, AgentModelPicker + modelPresentation.ts")
        Container(routes, "Catalog & Provider Routes", "FastAPI", "/api/agent-chat/catalog and /api/providers/{id}/models")
        Container(pres, "Model Presentation", "Python", "dodaios/brain/model_presentation.py")
        Container(cost, "Cost & Billing Tables", "Python", "dodaios/brain/cost.py and dodaios/costs/model.py")
    }

    Rel(person, ui, "Views costs and usage hints")
    Rel(ui, routes, "Fetches catalog and live models")
    Rel(routes, pres, "Enriches each model row")
    Rel(pres, cost, "Reads rates and billing constants")
```

## 6. Wire contract

Optional additive fields on each model object in `curated_models[]` and `models[]`:

```json
{
  "id": "claude-opus-5-5",
  "label": "Claude Opus 5.5",
  "pricing": {
    "billing": "api",
    "input_per_mtok": 4.0,
    "output_per_mtok": 20.0,
    "cost_tier": "high"
  },
  "use_case": "thinking"
}
```

- `pricing` is omitted (`null`/absent) when `billing == "api"` and no rate is known.
- `input_per_mtok` and `output_per_mtok` are omitted when `billing == "local"` or when a subscription model has no known API reference rate.
- `use_case` is omitted when a model has no reliable family/tier signal.
