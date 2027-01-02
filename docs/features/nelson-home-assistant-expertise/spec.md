---
title: Nelson Home Assistant expertise
status: draft-for-review
updated_at: 2026-12-12
feature_size: L
owner: Dodaios skills
---

# Product specification

## 1. Context and evidence

Nelson already has a bundled `plugin-home_assistant` skill and a native REST tool. The current skill is short; it does not teach the full Home Assistant domain or distinguish information about Home Assistant from operations that Nelson can actually perform. The request is to give Nelson detailed Home Assistant competence, grounded in the connected local installation and official documentation, by specifying the behavior first and then extending the existing bundled skill.

Evidence reviewed on 2026-12-12:

| Source | Observation | Authority and limit |
| --- | --- | --- |
| Dodaios chat `#de6114` | A prior recovery restored the original Home Assistant configuration and reported automatic startup after logon; reboot validation remained pending. | Historical conversation, not current runtime proof. |
| Local Home Assistant `.storage` metadata, read without credential values | 13 integration entries, 56 entity registry entries, 12 device registry entries, 4 areas; domains include Tuya, Samsung TV, Alexa Devices, HACS, weather, radio, shopping list and a custom lock integration. | Point-in-time local inventory, not proof every entity is online or operable. No names, IDs, tokens or private attributes are copied here. |
| `docker inspect home-assistant-local` | `/config` bind resolves to the canonical `smart-home/.runtime/home-assistant/config`. | Mount identity only, not complete functional validation. |
| `dodaios/plugins/tool/home_assistant_rest.py` | Native tool actions: `list_entities`, `get_state`, `call_service`. Entity lists are capped at 60, and state summaries expose only a small attribute allowlist. | Current implementation contract. |
| Existing bundled skill and product guide | Entity lookup and confirmation before physical actions are already required. | Behavior baseline to preserve. |
| [Home Assistant REST API](https://contributors.home-assistant.io/core/internals/rest-api/), [WebSocket API](https://contributors.home-assistant.io/core/internals/websocket-api/), [automation guide](https://www.home-assistant.io/docs/automation/), [organizing guide](https://www.home-assistant.io/docs/organizing/) | Authoritative capability vocabulary and API semantics. | Documentation of Home Assistant, not a claim that Dodaios implements every API. |

The separate `smart-home` Spring backend contains a `callService` path although an older security document still says read-only. This specification is for the **Dodaios/Nelson native plugin**, not that backend. The skill must never infer either application's current safety posture from the other application's documentation.

## 2. Problem and users

The household owner asks Nelson to interpret home state, explain configuration, diagnose failures, design automations, or take a permitted action. Today, the short skill can route a basic entity lookup or service call but does not explain Home Assistant's model, live capability discovery, uncertainty, side effects, or the boundary between documented Home Assistant features and Dodaios tool support. A wrong guess can actuate the wrong device, expose sensitive state, or create a false success report.

Primary user: the person operating the connected home. Secondary users: maintainers extending the native connector and reviewers auditing skill safety. The feature has no autonomous scheduler or background control role.

## 3. Goals

1. Make Nelson fluent in Home Assistant concepts: integration, device, entity, domain, state, attribute, area, floor, label, category, helper, group, action/service, automation, script, scene, blueprint, dashboard, template, history, event, voice/Assist, backup, update and security.
2. Give Nelson a precise decision path for read requests, operational requests, troubleshooting and configuration/design questions.
3. Require discovery of the *current* entity and supported action before calling a service; avoid entity ID and parameter invention.
4. Preserve user control over physical changes, especially access control, alarms, garages, cameras and broad targets.
5. Report what a tool actually returned, what a subsequent state read shows, and what remains unverified.
6. Keep the skill maintainable through focused references and source links instead of a copied Home Assistant manual.
7. Cover the installed configuration at the level of verified integration categories without embedding home identifiers or secrets.

## 4. Non-goals and boundaries

- No new native tool action, API endpoint, WebSocket subscription, HA integration, dashboard, automation or script is implemented by this documentation task.
- No Home Assistant service call, physical-e2e, hardware validation, credential read, token rotation, configuration mutation, restart, backup restore or production deployment is authorized by writing the skill.
- “Complete expertise” means a broad, accurate mental model and ability to consult current official sources. It does not mean every HA integration or API is executable through the three-action Nelson connector.
- No household inventory with room names, entity IDs, people, camera frames, lock codes or locations is embedded in a distributed skill.
- A success from `call_service` is not a guarantee that a device completed an effect. Home Assistant's returned changed-state list can be empty even when an action was accepted; a follow-up state read is needed when the outcome matters.

## 5. User stories and acceptance criteria

### US-01: Understand the home

As the household owner, I want a current answer about a named room or device, with uncertainty when the entity cannot be resolved.

- **AC-01** A read request first resolves the entity using `list_entities` with the narrowest useful domain filter; ambiguous matches lead to a clarifying choice, not a guessed ID.
- **AC-02** `get_state` is used for the selected entity; the answer distinguishes `unknown`, `unavailable`, missing, stale or tool failure from a valid off/zero reading, and names the source and observation limit.
- **AC-03** A request for all entities acknowledges the 60-item cap and `total`/`returned` counts; it never calls a partial list a complete inventory.

### US-02: Explain and plan

As the owner, I want Nelson to explain what Home Assistant can do and design safe configuration changes without pretending those changes are installed.

- **AC-04** A question about automations, scripts, scenes, blueprints, helpers, templates, organization, dashboards, history, backups or Assist gets an accurate concept explanation, an official source link where useful, and a clear statement when the native connector cannot inspect or edit it.
- **AC-05** A proposed automation separates trigger, conditions, actions, target, mode, failure behavior and testing; it is labelled a proposal until created and tested by an authorized path.
- **AC-06** The installed integration inventory is described as a dated local observation, with custom integration uncertainty and without leaked local identifiers or credentials.

### US-03: Act safely

As the owner, I want Nelson to act only on the intended device and make the physical consequence clear.

- **AC-07** Before `call_service`, Nelson identifies one exact entity, checks the domain/service and required data against current Home Assistant capability information available through an authorized path, and states the target and intended effect. If the action cannot be verified, it stops.
- **AC-08** Any physical change uses the existing `ask` safety route. Security-sensitive, irreversible, broad or multi-device requests require explicit action-specific authorization and may be declined when the connector cannot express a safe narrow target.
- **AC-09** After a call, Nelson reports the returned `changed` list and, where meaningful, performs `get_state`; it does not equate an empty list or HTTP success with physical success.
- **AC-10** It never uses `POST /api/states` as a substitute for device control, never fabricates a service name, and never bypasses plugin safety with shell, direct HTTP or UI automation.

### US-04: Diagnose failures

As the owner, I want a useful, privacy-safe explanation when the connection or device fails.

- **AC-11** The response distinguishes disconnected plugin, unreachable host, 401/authentication, 403/authorization, 404/missing entity, unsupported action and device offline; credentials and raw sensitive attributes are not echoed.
- **AC-12** Troubleshooting starts with non-mutating checks, names the side effect of any proposed restart/reconfiguration, and avoids treating the `smart-home` app's validation as proof of Nelson's plugin behavior.

### US-05: Maintain the expertise

- **AC-13** The existing bundled skill remains discoverable by its current name, plugin ID, intent vocabulary and risk tier. Supporting references are linked from the entrypoint and loaded by topic.
- **AC-14** Each operational claim in the skill is tagged as `available now`, `requires an additional authorized tool`, or `knowledge only`; there is no promise that a feature exists merely because Home Assistant documents it.
- **AC-15** Reference links point to primary Home Assistant documentation and include a review date; version-sensitive details are rechecked when used.
- **AC-16** No real device service call or credential access is performed as part of skill validation.

## 6. Quality attributes

| Attribute | Requirement | Verification |
| --- | --- | --- |
| Safety | No skill path may imply permission to actuate, bypass approval, or target an inferred group. | Review of action examples and negative scenarios. |
| Truthfulness | Every operation maps to a real connector action or is explicitly marked unavailable. | Capability matrix audit against tool schema. |
| Privacy | No credentials, full registry export or household-specific IDs in tracked files. | Diff review and repository secret gates. |
| Discoverability | Existing skill name and plugin coupling remain intact. | Skill loader/metadata tests. |
| Context economy | Entrypoint carries routing and invariants; conditional detail sits in topic references. | Prompt-budget and reference-link review. |
| Localization | Guidance works for requests in any supported user language; no hard-coded response language. | Language scenario review. |
| Portability | Guidance does not assume the maintainer's Windows paths or a specific HA address. | Cross-platform wording review. |

## 7. Success measures

- 16/16 acceptance criteria have a corresponding review or test scenario.
- 0 unsupported connector actions described as available now.
- 0 live service calls and 0 credential values used in validation.
- Existing skill parser and targeted tests pass; repository-wide gates follow the Dodaios contribution flow.

## 8. Open questions and assumptions

- **Assumption A1:** The owner asks for a skill and SDD, not a native connector expansion. The unsupported Home Assistant surfaces are documented as follow-up work.
- **Assumption A2:** The skill should extend the existing `plugin-home_assistant` bundled skill, since that is what Nelson loads. A separate smart-home repository skill would not reach the current Nelson runtime.
- **Open question OQ-01:** Whether Nelson should eventually gain safe read access to service definitions, history and registries. This needs connector design and review, beyond the skill.
- **Open question OQ-02:** Whether any security-critical service call (lock, garage, alarm) should be allowed at all through a future safety policy. The skill defaults to a stop when safe targeting or authorization cannot be verified.
