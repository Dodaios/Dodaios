# Restricted mobile decisions glossary

## Glossary

| Term | Meaning |
|---|---|
| owner | The person controlling this single installation and enrolling phones from its trusted desktop; the only human role here. |
| restricted phone | Device with an explicit decision-only grant and enrolled conversation identifiers. |
| enrolled conversation | Existing lead or agent conversation explicitly selected at desktop pairing. |
| pending decision | Authoritative unresolved question or individual action approval. |
| question | Structured request with identity, choices and/or permitted text answers, not a message composer. |
| approval | Allow-once or deny-once for the exact reviewed action, never a standing rule. |
| decision revision | Opaque server-issued version bound to semantic content and pending state. |
| receipt | Durable record of an accepted submission and known dispatch state; acceptance is not execution completion. |
| continuation | Existing work resumed by a validated decision; internal continuation messages are allowed, arbitrary phone prompts are not. |
| trusted desktop | Existing authenticated/local-owner desktop surface, never inferred only from a proxy's loopback peer. |

## Authority

Owner-confirmed: notifications, answers, individual approvals, no new prompts, execution on the owner's PC, work in the owner's fork. Defaults and deployment choices are identified in [spec.md](spec.md). No note constitutes deployment or merge approval.
