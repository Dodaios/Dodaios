# Architecture decision records

One file per decision in `adr/`, written when it was made. A record is history: it is not
rewritten when the code moves on, so paths and names in it can be out of date.
A later record amends or supersedes it. For today's state read the
[architecture overview](architecture-overview.md).

Three numbers were given twice (0009, 0010, 0014), and there is no 0018 or 0019.
Code and documents refer to these numbers, so they stay. Name the file when a
number is ambiguous. The next free number is 0050.

The groups below follow the status written in each record. "Accepted" says the
decision was not withdrawn, not that every file it names still exists.

## Accepted

| ADR | Decision |
| --- | --- |
| [0001](adr/0001-ipc-named-pipe-hmac.md) | The app talks to the admin helper over a named pipe with HMAC |
| [0002](adr/0002-uia-tree-pruning.md) | How UI Automation trees are pruned |
| [0003](adr/0003-task-queue-storage.md) | The task queue lives in the existing memory database |
| [0004](adr/0004-kill-propagation.md) | The kill switch reaches everything in under 2 seconds |
| [0005](adr/0005-lightweight-scheduler.md) | A lightweight scheduler instead of APScheduler |
| [0006](adr/0006-cost-budget-hook.md) | The cost budget is a hook in the brain manager |
| [0007](adr/0007-flight-recorder-jsonl.md) | The flight recorder writes JSONL, one file a day |
| [0008](adr/0008-computer-use-harness-in-process.md) | Computer use runs in the app's process |
| [0009](adr/0009-self-healing-worker-critic.md) (worker and critic) | A self-healing loop of worker and critic |
| [0010](adr/0010-output-filter-pattern-based.md) (output filter) | The output filter works on patterns |
| [0011](adr/0011-router-pure-dispatcher.md) | The lead is a dispatcher; its amendments record every tool added since |
| [0014](adr/0014-flash-brain-suppress-if-fast.md) (flash brain) | The quick acknowledgment stays silent when the answer is fast |
| [0014](adr/0014-memory-trigger-contract.md) (memory triggers) | Which memory failures are silent and which are loud |
| [0016](adr/0016-visible-feedback-contract.md) | Every action gives visible feedback |
| [0017](adr/0017-capability-coupling.md) | One source of truth for what the app can execute |
| [0020](adr/0020-cross-platform-elevation.md) | Privileged actions go through one seam on every system |
| [0021](adr/0021-web-search.md) | The web search skill |
| [0023](adr/0023-hybrid-native-computer-use.md) | A native computer-use engine behind a flag |
| [0024](adr/0024-cpu-first-device-selection.md) | Models choose the CPU first |
| [0025](adr/0025-mission-scoped-worker-tool-broker.md) | A tool broker for the workers of one mission |
| [0026](adr/0026-native-windows-codex-worker-sandbox.md) | The worker sandbox on Windows |
| [0027](adr/0027-portable-mission-isolation-root.md) | Where missions are isolated on disk |
| [0028](adr/0028-cu-screen-indicator-sidecar.md) | The computer-use screen indicator is a small Qt sidecar |
| [0029](adr/0029-evidence-tiered-personal-curation.md) | The wiki curator weighs personal facts by strength of evidence (0044 later replaced the wiki) |
| [0030](adr/0030-worker-knowledge-surface-parity.md) | Workers see the same knowledge as the lead |
| [0031](adr/0031-mission-scoped-tool-preauthorization.md) | Tools can be approved ahead for one mission |
| [0032](adr/0032-final-multilingual-dictation.md) | Multilingual dictation; 0047 supersedes its decisions 3 and 4 |
| [0033](adr/0033-instant-acknowledgment.md) | The first sign of life comes from the plan |
| [0034](adr/0034-non-blocking-heavy-turns.md) | A heavy turn does not block the conversation |
| [0035](adr/0035-realtime-native-tools-except-computer-use.md) | The live model calls tools itself; 0039 supersedes its computer-use part |
| [0036](adr/0036-continuous-voice-and-agent-selection.md) | Continuous voice and one active agent selection |
| [0037](adr/0037-dodaios-owned-local-voice-engine.md) | Dodaios has its own local voice engine |
| [0038](adr/0038-macos-permissions-ask-when-needed.md) | macOS permissions are asked for when a feature needs them |
| [0039](adr/0039-live-reasoning-model-owns-computer-control.md) | The live reasoning model operates the computer itself |
| [0041](adr/0041-several-orders-at-once.md) | Several orders at once in a call and in the chat |
| [0042](adr/0042-team-threads-trusted-coordinator.md) | Trusted code coordinates team threads |
| [0043](adr/0043-self-built-skills-go-live-on-trial.md) | Skills the app built go live on trial |
| [0044](adr/0044-personal-memory-vault.md) | A personal memory vault replaces the wiki vault |
| [0045](adr/0045-lead-keeps-one-endless-conversation.md) | The lead keeps one endless conversation |
| [0046](adr/0046-side-threads-in-the-lead-conversation.md) | The lead answers a new message while it still works |
| [0047](adr/0047-dictation-is-one-take.md) | Dictation is one take: record, recognize once, deliver |
| [0048](adr/0048-electron-webcontentsview-in-app-browser.md) | The in-app browser runs in a thin Electron shell |
| [0049](adr/0049-responsive-serving-process.md) | The serving process stays responsive with twenty agents |

## Not decided

| ADR | Subject |
| --- | --- |
| [0022](adr/0022-web-search-phase-2.md) | Web search phase 2 (draft) |
| [0040](adr/0040-argument-and-origin-aware-risk-tiers.md) | Risk tiers that look at arguments and origin (proposed; the record-only part is implemented) |

## Superseded

| ADR | Subject | What happened |
| --- | --- | --- |
| [0009](adr/0009-awareness-architecture.md) (awareness) | The awareness layer | Removed on 2026-09-30 |
| [0010](adr/0010-window-focus-watcher-msgwait.md) (focus watcher) | The window-focus watcher | Left with the awareness layer |
| [0012](adr/0012-awareness-recall-router-tier.md) | The `awareness-recall` tool | Left with the awareness layer |
| [0013](adr/0013-knowledge-wiki-architecture.md) | The knowledge wiki | Superseded by 0044 |
| [0015](adr/0015-obsidian-setup-wizard.md) | The Obsidian setup wizard | Superseded by 0044 |
