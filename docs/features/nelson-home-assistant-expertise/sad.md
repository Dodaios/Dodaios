---
title: Nelson Home Assistant expertise architecture
status: draft-for-review
updated_at: 2026-12-12
feature_size: L
target_surfaces: [agent-skill]
spec: docs/features/nelson-home-assistant-expertise/spec.md
---

# Software architecture document

## 1. Introduction and goals

This design extends Nelson's bundled Home Assistant skill. It gives the agent a structured, source-grounded body of knowledge and a strict operating procedure for the existing native tool. It does not extend the tool's API. Primary quality goals are safe targeting, truthful capability claims, privacy, and low context cost. See `spec.md` AC-01 through AC-16.

## 2. Constraints

- The bundled skill must retain `name: plugin-home_assistant`, `plugin_id: home_assistant`, `requires_tools: [home_assistant]` and `risk_policy.default_tier: ask` so plugin coupling and discovery continue to work.
- The native tool accepts `list_entities`, `get_state` and `call_service`. It summarizes a selected attribute subset and caps entity lists at 60. It has no service catalog, history, registry, automation editor, backup or WebSocket action.
- Dodaios skill files and docs are in English; runtime replies follow the user's language.
- The Dodaios `main` checkout is shared and cannot be edited. The skill is authored in an isolated worktree.
- No credential or household entity inventory is distributed with the skill. Live home data is runtime context, never static skill knowledge.
- `smart-home` physical-e2e requires explicit authorization. Approval review does not validate hardware, governance migration does not approve production, and kit upgrades require the documented upgrade policy. This skill task invokes none of those activities.

## 3. Context and scope

The owner talks to Nelson through voice or chat. Nelson loads the bundled skill, invokes the native Home Assistant tool when connected, and may consult official documentation for a technical explanation. Home Assistant and the physical home are outside Nelson's trust boundary. The `smart-home` backend is a separate consumer of the same HA instance and is not a hidden execution path for this skill.

```mermaid
flowchart LR
    U[Household owner] --> N[Nelson agent]
    N --> K[Bundled HA skill]
    N --> T[Native home_assistant tool]
    T -->|GET states or POST service| H[Home Assistant]
    H --> D[Entities and integrations]
    D --> P[Physical devices]
    K -.-> O[Official HA docs]
    S[smart-home backend] --> H
```

The dotted documentation link represents knowledge lookup, not an automated API capability.

## 4. Solution strategy and decisions

1. **Extend the existing plugin skill.** Nelson already routes to it; a new parallel skill would create ambiguous selection and conflicting safety instructions. See ADR-0001.
2. **Separate knowledge from agency.** Explain the full HA domain while marking each operation as directly supported, possible only through another separately authorized path, or informational only.
3. **Discover before acting.** Resolve the entity and action semantics from current HA state/documentation. Tool limitations must be exposed, not worked around silently.
4. **Progressive disclosure.** Keep the entrypoint short enough to be injected; put deep conceptual and operating guidance in linked references grouped by task.

## 5. Building block view

| Block | Responsibility | Owner/source |
| --- | --- | --- |
| `SKILL.md` | Selection metadata, capability boundary, decision tree, safety invariants, reference routing | Bundled skill |
| `references/model-and-capabilities.md` | HA ontology, current connector matrix, integration categories, terminology | Bundled skill |
| `references/operations.md` | Read/act/verify playbooks, action parameters, failure handling | Bundled skill |
| `references/design-and-diagnostics.md` | Automations and configuration design, troubleshooting, security, official source index | Bundled skill |
| `HomeAssistantRestTool` | Three native actions and narrowed state summaries | Existing Dodaios code; unchanged |
| Plugin credential store | Connection address and token | Existing Dodaios code; never read by the skill text |
| Home Assistant | Authority for entity state and actual action semantics | External system |

```mermaid
flowchart TD
    M[User request] --> R{Request kind}
    R -->|State question| L[Read playbook]
    R -->|Physical action| A[Act and verify playbook]
    R -->|Explain or design| D[Domain and design reference]
    R -->|Failure| F[Diagnostics reference]
    L --> T[Native tool]
    A --> T
    D --> O[Official docs when version sensitive]
    F --> T
```

## 6. Runtime scenarios

### 6.1 State question

1. Interpret requested room, device, domain and freshness requirement.
2. If needed, call `list_entities` with one domain filter. Inspect `total` and `returned`; repeat by relevant domain only if the request requires breadth. No area/device registry is exposed.
3. If there is one credible entity match, call `get_state`; otherwise ask for disambiguation or say that the connector cannot resolve the room with confidence.
4. Answer using returned `state` and supported attributes. Do not infer an unreturned timestamp, online status or complete inventory.

### 6.2 Action request

1. Identify intended physical effect, exact target, reversibility and risk.
2. Resolve one entity. Confirm the service belongs to the actual HA domain and that its parameters are documented or otherwise verified in the current instance. The present tool cannot enumerate services; if service semantics cannot be verified, do not call.
3. Show the exact target and effect to the owner through the existing safety flow. A broad or security-critical target needs a narrower authorized path; do not build a batch from a vague command.
4. Make one `call_service` request only after authorization.
5. Read back via `get_state` when meaningful; report call result, observed state and remaining uncertainty separately.

### 6.3 Configuration/design request

Explain the relevant HA objects and propose a design. Link to official documentation for version-sensitive details. Label YAML, templates or automation steps as *proposed*, and say the native tool cannot save them. Do not use `call_service` merely to test a proposed automation.

### 6.4 Failure request

Classify connection, authorization, entity, action or device state failure. Use a read-only check first. A proposed restart, token change, restore or configuration edit is a separately authorized action and must include its effects.

## 7. Deployment view

The built-in skill ships in Dodaios and loads on Windows, macOS, Linux and headless installations. Its references are package-relative. The owner-specific HA URL and token remain in the plugin credential store. The HA instance is reached from the app host; `localhost` and `.local` are not portable assumptions. The `smart-home` Docker container and scheduled Windows startup are deployment facts for one local environment, not prerequisites baked into the distributed skill.

## 8. Cross-cutting concepts

### Trust and privacy

The request may contain a room name; HA responses may contain occupancy, lock, climate or other sensitive state. Summarize only what is needed for the user's question. Never place tokens in chat, logs, examples, skill files or a URL. Don't encourage reading `.storage` auth files. The tool receives the token through existing credential storage.

### Capability classification

`AVAILABLE_NOW`: list and read entity state; invoke a service on an exact target with current service knowledge and approval. `REQUIRES_ADDITIONAL_AUTHORIZED_TOOL`: service catalog discovery, history, registry/area inspection, automation editing, backups, admin diagnostics, WebSocket subscriptions. `KNOWLEDGE_ONLY`: conceptual guidance for domains, integrations and configuration. A documented HA API alone never upgrades a capability to `AVAILABLE_NOW`.

### Error semantics

`unknown` is an HA state, `unavailable` indicates unavailable state, 404 is absent entity, 401 is credential rejection, 403 is insufficient permission, timeout/connect errors indicate reachability. These are different. A returned `changed: []` is not proof of failure or success of a physical effect.

### Idempotency and side effects

Service calls may trigger scripts, scenes or automations and may have effects beyond the direct entity. Never retry a mutating call automatically after a timeout or uncertain response; first inspect current state and ask for a new decision if the effect cannot be established.

## 9. Architecture decisions

| Decision | Record | Status |
| --- | --- | --- |
| Extend existing bundled skill with progressive references rather than add a competing skill | `adr/0001-extend-existing-bundled-skill.md` | Proposed for owner review |
| Keep the native connector unchanged in this task | `spec.md` §4 and this SAD §2 | Scope boundary |
| Require verification before a service call, with a stop when the service catalog is unavailable | This SAD §6.2 | Safety invariant |

## 10. Quality requirements

The skill must preserve metadata parsing, plugin coupling and multilingual routing. Every reference link must resolve relative to the bundled skill. Directly executable examples must map to the three-action schema. Negative scenarios include ambiguous names, unavailable entities, 60-item truncation, an unsupported service, empty `changed`, authorization failure, connection failure, sensitive action, and a retry after timeout. No live home mutation is part of automated validation.

## 11. Risks and technical debt

| Risk | Impact | Mitigation / owner |
| --- | --- | --- |
| Skill implies full HA API access | False promises and unsafe workarounds | Explicit capability matrix; skills maintainer reviews against tool code. |
| Existing tool permits arbitrary `domain`, `service` and `data` | Potentially broad physical action | Skill requires exact targeting and verified semantics; connector-level allowlist is a separate engineering task. |
| Tool returns narrowed state with no timestamp | Stale or incomplete answers | State uncertainty language; future connector read enhancements. |
| Entity list cap hides later matches | Wrong entity or incomplete inventory | Expose count and filter limitations; stop on ambiguity. |
| Old `smart-home` docs conflict with implementation | Misleading safety claim | Keep sources separate and verify code/current evidence. |
| HA releases and integrations evolve | Stale instructions | Official links and review date; validate at use time. |

## 12. Glossary and references

An **integration** connects HA to a system; a **device** can expose multiple **entities**; an **entity** has state and attributes; a **domain** is the entity/action namespace. **Areas, floors, labels and categories** organize assets differently. An **automation** has a trigger; a **script** is run on demand; a **scene** applies saved states; a **blueprint** is reusable configuration; a **helper** creates logical state. See the [HA automation comparison](https://www.home-assistant.io/docs/automation/which-tool-to-use/), [REST API](https://contributors.home-assistant.io/core/internals/rest-api/), [WebSocket API](https://contributors.home-assistant.io/core/internals/websocket-api/) and [organization guide](https://www.home-assistant.io/docs/organizing/). Reviewed 2026-12-12.
