# Context & Glossary — chat-model-cost-hints

Domain vocabulary for model pricing and usage hints displayed inside Dodaios's chat model selectors.

| Term | Meaning |
|---|---|
| **Chat model selector** | The three chat-surface model pickers: front-page assistant composer (`AgentComposer` via `ComposerBrainPicker`), Agentic IDE thread picker (`ThreadPickers` via `ComposerBrainPicker`), and Society agent chat picker (`AgentModelPicker`). |
| **Metered API rate** | Per-million-token input and output USD price (`input_per_mtok`, `output_per_mtok`) resolved from `dodaios.brain.cost.resolve_rates()` or the live provider catalog (`ModelInfo.pricing`). |
| **Subscription seat** | A monthly-plan coding-CLI or gateway seat (`claude-cli`, `codex-cli`, `agy-cli`, `kimi-cli`) whose turns are covered by a subscription rather than billed per token. Never labelled "Free". |
| **Extra usage** | A subscription login routed outside the included plan allowance, billed separately per token. |
| **Local model** | A model served on the user's own hardware (`keyless` or `LOCAL_PROVIDERS`, e.g., Ollama, local OpenAI-compatible server) with zero API spend. |
| **Free tier** | A cloud model explicitly offered at `$0.00 / $0.00` (e.g., `:free`, `-free`, verified zero-rate entries). |
| **Usage hint (`use_case`)** | Presentation-only machine enum (`thinking`, `coding`, `everyday`, `fast`) advising which kind of task a model is best suited for. Translated on the frontend across all supported UI locales. |
| **Presentation-only metadata (`AP-21`)** | Advisory UI fields that never gate model selection, routing, fallback, permissions, or execution. |
