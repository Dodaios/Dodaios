# Workspace video, creative and automation studios

Status: scope approved by the user on 2026-12-12; implementation pending the
orchestration delivery and verification prerequisite.

## Approved implementation brief

Extend the existing Dodaios Workspace into a persistent environment for video,
creative and automation projects. Inspect the current implementation and supported
interfaces before building. Reuse existing navigation, project identities,
permissions, jobs, runner contracts and artifact handling. Deliver through the
existing application, preserving the current profile, accounts and settings.

Persist each project's assets, instructions, tasks, dependencies, editing
decisions, artifacts, outputs and recovery checkpoints. Reopening a project must
restore its state without marking interrupted work complete.

The approved initial video scope is a media library, preview, sequence/timeline,
trim, split, clip ordering, audio levels, titles, captions and export. Establish
which operations use local processing and which need a supported editor adapter.
Show unsupported capabilities honestly. Do not replace missing execution with a
simulation or a successful delivery receipt.

Editing is non-destructive: reference original media and store decisions
separately. Do not modify, transcode, proxy, relink, replace, delete or create
derivatives of source media without authorization for the exact operation.
Keep recoverable project history. Tests use generated fixtures, never personal
media or an unrelated editor project.

Agents operate on explicitly scoped tasks through shared runner contracts.
Persist inputs, dependencies, permissions, artifact references and execution
evidence. Expose real progress, failure, cancellation, recovery and approvals.
Creative and automation workflows share this project foundation.

Prefer free, open-source and locally executable tools. Load optional engines
lazily; bound CPU, memory and parallel jobs. Missing dependencies need actionable
in-app handling. Do not automatically download software, spend money or publish
outputs. Require authorization for sensitive or consequential operations.

Do not modify voice capture, recognition, routing or synthesis. Consume the
existing voice-to-workspace interface. Preserve working integrations and UI.
Support Windows, macOS, Linux and headless base installs; optional media engines
must not be required to boot.

Verify persistence, permissions, media operations, agent handoffs, recovery,
exports and the existing desktop UI. Record unsupported features and unresolved
failures; do not promise universal zero errors.

## Architecture

Keep the coding Workspace intact and add creative project surfaces through its
existing project/navigation contracts. Use a versioned project document for edit
decisions and the existing durable job system for execution. Media references
identify approved assets; a path in an agent answer never grants file access.

Preview, export and editor adapters consume the same validated project model.
Probe capabilities lazily and record actual tool versions with produced outputs.
Never create a second scheduler, permission engine or credential store.

## Order and exclusions

1. Finish orchestration delivery, repair the preserved installation and verify it.
2. Audit and implement the shared project foundation.
3. Implement the initial video workflow and verify a real export.
4. Implement creative and automation workflows on that foundation.
5. Verify and deliver into the existing application.

The cloud brain remains a subsequent workstream with separate hosting, budget,
data access and deployment decisions. This document does not approve those.
Consumer website runtimes remain subject to supported, permitted interfaces.

The earlier detailed plan was not found in the checked repositories. This is the
reconstructed scope explicitly approved by the user, not a recovered transcript.

Implementation plan: ../superpowers/plans/2026-12-12-workspace-video-studios.md
