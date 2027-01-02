---
status: Living
updated_at: "2026-12-12"
---

# Context & Glossary — limit-resume-provider-picker

Extends [limit-auto-resume CONTEXT](../limit-auto-resume/CONTEXT.md) (usage limit, reset time,
pending resume, deferred question card, seat, cross-brand alternative, routine session). Those terms
keep their meaning here; per-feature terms below win on conflict.

## Glossary

| Term | Meaning |
|---|---|
| **Person** | Someone using Dodaios on the computer where it runs, as in the rest of the product. |
| **Remote viewer** | Someone using Dodaios from another device, including a server with no screen. Can answer the card like the person. |
| **Provider** | The company/subscription a coding agent runs on (e.g. a coding CLI subscription, Devin). The unit of step 1. NOT a single account: a provider may hold several signed-in accounts. |
| **Runnable provider** | A provider the person is signed in to and whose agent can run on this computer. Only runnable providers appear on the card. |
| **Short window** | The shorter plan allowance a provider reports: a rolling 5-hour window, or a daily one. |
| **Weekly window** | The 7-day plan allowance a provider reports, overall or restricted to one model family. |
| **Allowance left** | 100% minus the used percentage the provider reports for a window, shown with its return time. Never estimated. |
| **Shown account** | The runnable account with the most known short-window allowance left; a known reading outranks an unknown one, then weekly allowance and stable account order break ties. This selection never changes the account held by a pending wait. |
| **Return time** | When a window's allowance comes back, from the provider's own reading, shown on the person's clock. |
| **Reading freshness** | Whether a usage reading is live (read within the usage cache window) or cached (any older reading, shown with the time it was true, "as of"). |
| **Spent provider** | A provider with no signed-in account that has usable overall short and weekly allowance and at least one available model; shown with its return time, never offered as a destination. A window restricted to one model family only marks those models as spent. |
| **Step 1 (provider step)** | The first part of the limit card: one row for the current provider with wait on its spent account and an explicit alternate-account action when eligible, every other runnable provider with its shown account and allowance, and "No, leave it stopped". |
| **Step 2 (model step)** | The second part, opened by picking another provider or another account of the current provider: the models that provider's own model list offers the chosen account, with Back. |
| **Suggested model** | The model in step 2 marked as comparable to the spent one. A hint, never chosen by silence. |
| **Billed per use** | A provider or model charged per use (an API key) rather than included in a plan; shown with its per-million rate instead of an allowance bar. |
