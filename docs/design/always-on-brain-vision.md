# Always-on brain: project vision

**Status:** Captured user intent; deployment design and hosting choice remain open.

## Goal and order

The user wants Dodaios to keep useful project context, review relevant AI ecosystem changes daily, and continue permitted research and planning while the laptop is off. The approved implementation order remains: finish and verify multi-agent orchestration, then integrate and verify Workspace OS and its local video, creative, and automation studios. The always-on service is a subsequent design workstream; it is not a completed capability.

## Proposed flow

1. A remote scheduler starts a bounded daily discovery job on an always-on runtime.
2. The job reads authoritative sources and records provenance, dates, compatibility, cost, license, and security information.
3. A relevance filter compares candidates with Dodaios's current capabilities and the user's projects and preferences.
4. Promising changes become reviewable proposals with expected benefit, tests, resource cost, and rollback steps.
5. Approved changes run in isolation, pass integration and platform checks, and enter the normal release pipeline.
6. The service stores results and checkpoints in durable memory; the local laptop reconnects and resumes local-only work when available.

An offline laptop cannot run its local agents, read local files, or render media. An always-on remote runtime can perform only the tasks and access explicitly configured for it. The existing local-first Workspace preference still governs studio features; the cloud service must not make those features dependent on paid rendering or a subscription.

## Boundaries

- Preserve the voice implementation and use the approved non-invasive voice-to-workspace bridge.
- Use supported integrations and permitted browser workflows; never extract credentials or automate a website beyond its permitted interface.
- Choose models by capability, availability, permission, and budget rather than a fixed ranking.
- Keep credentials in the existing secret store, minimize data sent to remote services, and require authorization for destructive, sensitive, costly, or externally consequential actions.
- Do not automatically install or deploy newly discovered software. Validate the source, license, security, compatibility, tests, and rollback path first.
- Persist task state, evidence, decisions, and artifact references so interrupted work can resume.

## Open implementation decisions

The remote host, account, data boundary, monthly spend limit, cadence, and approval policy must be chosen before deployment. No remote service, schedule, or paid provider is provisioned by this note.

Related plans: `docs/superpowers/plans/2026-12-10-multi-agent-orchestration.md` and `docs/superpowers/plans/2026-12-10-workspace-video-studios.md`. Memory model: `docs/adr/0044-personal-memory-vault.md`.
