# Workspace Studios Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deliver persistent video, creative and automation projects inside the existing Workspace.

**Architecture:** Extend current project/navigation contracts. Store versioned edit decisions and approved media references; reuse durable jobs, permission policy and shared runner contracts for actual execution. Use optional local media processing or supported editor adapters behind a capability interface.

**Tech Stack:** Existing Python backend, React/TypeScript frontend, durable jobs and pytest/Vitest. Media engine selection follows the capability audit; no mandatory boot dependency is approved here.

**Spec:** docs/design/workspace-video-studios.md

## Global constraints

- Preserve the existing app, profile, settings, integrations and voice system.
- Complete orchestration delivery and live verification before studio implementation.
- Never modify original media without authorization for the exact operation.
- Keep Windows, macOS, Linux and headless base installs functional.
- Use existing permission, secret storage and durable execution systems.
- No simulated execution, automatic spending or unauthorized software installation.
- Record unsupported capabilities and verification gaps explicitly.

## Review focus

- Missing, renamed, symlinked and unreadable media must not escape asset grants.
- Interrupted saves and schema migrations must retain the last recoverable project.
- Mixed frame rates, rotated video and audio-only assets need valid timing.
- Cancellation and restart must not publish partial exports as finished output.
- Switching projects during an approval must not change its immutable target.

## Task 0: Delivery prerequisite

- [ ] Resolve PR #2 failures without bypassing gates or protected voice policy.
- [ ] Merge using a merge commit; retain installed commit d2b135b17 as an ancestor.
- [ ] Back up installation references and preserve all local configuration and helper files.
- [ ] Repair the detached installation and origin/main fetch mapping after checks pass.
- [ ] Fast-forward the existing app, build its frontend and use its protected restart flow.
- [ ] Record live orchestration evidence and all remaining integration limitations.

## Task 1: Capability and integration audit

Inspect: dodaios/workspace/, dodaios/agentic_ide/, dodaios/orchestrator/,
dodaios/ui/web/ and frontend src/components/agentic/.

- [ ] Inventory current project persistence, route registration and artifact access.
- [ ] Read official documentation for chosen media engines and editor interfaces.
- [ ] Record operation coverage, versions, licensing and optional dependency handling.
- [ ] Decide the minimal local engine and supported adapters from observed capability.
- [ ] Update this plan with exact integration files before changing those interfaces.

## Task 2: Persistent creative project model

Create: dodaios/workspace/studio_models.py, studio_store.py.
Test: tests/unit/workspace/test_studio_models.py, test_studio_store.py.

- [ ] Write failing tests for project identity, versioning, asset grants and recovery.
- [ ] Define assets, sequences, tracks, clips, captions and immutable edit revisions.
- [ ] Implement atomic persistence with conflict detection and backup recovery.
- [ ] Test missing media, symlink escape, corrupt documents and migration rollback.
- [ ] Run the focused tests and commit the tested deliverable.

## Task 3: Project API and Workspace surface

Create: dodaios/ui/web/studio_routes.py and matching unit tests.
Create: frontend src/components/workspace/studio/ProjectBrowser.tsx,
MediaLibrary.tsx and corresponding Vitest files.
Modify: existing navigation and route registration identified by Task 1.

- [ ] Test authorization, stable identity and bounded project/asset responses first.
- [ ] Implement project creation, reopen, asset selection and unavailable-media state.
- [ ] Route file access through existing permission and output sandbox contracts.
- [ ] Test approval target stability while switching projects.
- [ ] Verify all supported locales and keyboard/accessibility states.

## Task 4: Editing and preview

Create: dodaios/workspace/studio_edits.py and test_studio_edits.py.
Create: frontend studio/SequenceEditor.tsx, Preview.tsx and matching tests.

- [ ] Write timing and undo/redo tests before implementing edit operations.
- [ ] Implement trim, split, ordering, audio gain, titles and caption decisions.
- [ ] Make preview consume the persisted sequence model without changing source files.
- [ ] Test mixed frame rates, rotation, absent audio and unavailable media.
- [ ] Verify refresh/reopen restores the same edit revision and selection safely.

## Task 5: Real execution, agent handoffs and export

Create: dodaios/workspace/studio_execution.py, studio_export.py and matching tests.
Modify: the existing job/permission integration points identified by Task 1.

- [ ] Test dependency evidence, approval denial and cancellation before implementation.
- [ ] Dispatch validated operations through existing durable jobs and runner contracts.
- [ ] Stream real progress and persist output provenance and execution evidence.
- [ ] Write exports to approved output locations with partial-file isolation.
- [ ] Verify a generated-fixture export for duration, streams and decoding errors.
- [ ] Demonstrate interrupted-job recovery and bounded resource use.

## Task 6: Creative and automation workflows

- [ ] Define concrete workflows that reuse the project/task/artifact contracts.
- [ ] Add failing tests for each workflow's real input-to-output behavior.
- [ ] Implement supported operations; show unavailable tools without claiming success.
- [ ] Verify cross-agent review receives actual artifacts and records its conclusion.

## Task 7: Acceptance and existing-app delivery

- [ ] Run selected Python tests, frontend tests, static gates and production build.
- [ ] Exercise create/import/edit/save/reopen/export on generated media fixtures.
- [ ] Exercise permission denial, source loss, cancellation, crash and reconnect.
- [ ] Record cross-platform coverage and gaps; do not equate unit tests with live proof.
- [ ] Land through the approved repository path with rollback evidence.
- [ ] Confirm the running desktop serves the new bundle and restores the current profile.
- [ ] Report each agreed workflow, evidence, unsupported capability and remaining error.

## Execution ledger

- 2026-12-12: User approved the reconstructed scope. No studio implementation is complete.
- 2026-12-12: PR #2 preserves installed history; CI reports a dictation typing error
  and a fixed-voice-message punctuation regression. Protected voice policy applies.
- Ruling: save the approved plan now; keep studio implementation behind Task 0.
  This preserves the user's required order and avoids overstating integration.
- 2026-12-13: User authorized the narrow typing annotation and three locale
  punctuation corrections. Two workers implemented them independently. Combined
  affected tests: 141 passed; pinned mypy 2.1.0 and Ruff checks passed.
- Completed CI logs also expose failures in recovery event assertions, spoken
  prompt rules, shared prompt expectations, route ordering, signature fixtures
  and Windows key authorization. These remain unresolved; Task 0 is not complete.
- 2026-12-13: User approved targeted repairs. Recovery and spoken-rule tests now
  check their intended behavior; signature fixtures use independent HMAC values.
  The shared briefing boundary handles current and legacy policy wording, and
  the route snapshot resolves lazy routers to actual endpoints. A Linux CRLF
  key-duplication bug was reproduced and fixed without rewriting existing keys.
  Combined affected and orchestration tests: 206 passed. The original Windows CI
  key failure was not reproduced locally; failure diagnostics were added. Remote
  CI and installed-app delivery are still required before Task 0 is complete.
