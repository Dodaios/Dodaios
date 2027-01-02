# ADR-0001: Extend the existing bundled Home Assistant skill

- Status: Proposed
- Date: 2026-12-12
- Scope: Dodaios skill packaging and routing

## Context

Dodaios already loads `plugin-home_assistant` and pairs it with the `home_assistant` native plugin. A second skill would compete for the same user intents. The owner wants Nelson to know Home Assistant deeply, while the native connector currently exposes only three actions.

## Decision

Extend the existing `plugin-home_assistant/SKILL.md` and add package-relative topic references. Preserve its name, plugin ID, tool requirement, intent metadata, voice trigger and `ask` risk tier. Treat the native connector's API as a separate implementation boundary.

## Alternatives considered

- New standalone skill in `smart-home`: would not automatically reach Nelson and would duplicate authority.
- New parallel Dodaios skill: could produce conflicting selection and confirmation behavior.
- Expand the native connector at the same time: materially increases physical-action scope and needs a separate design and validation program.

## Consequences

Nelson gains more accurate knowledge and operating guidance without acquiring new execution powers. Reference files must be packaged with the skill and included in validation. The owner must still authorize each physical action through existing safety behavior. Future connector expansion can use the capability gaps in the SDD as its input.
