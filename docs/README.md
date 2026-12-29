# Documentation

Where to find what. The [README](../README.md) introduces Dodaios and installs it.

- **You use Dodaios:** start with [Using Dodaios](#using-dodaios).
- **You change Dodaios:** read [Contributing](../.github/CONTRIBUTING.md), then the
  [architecture overview](architecture-overview.md). Coding agents follow
  [AGENTS.md](../AGENTS.md).

A new page belongs in this index, next to the pages on the same subject.

## Using Dodaios

The pages in `product/` are the user documentation. The app and the website show
them too, so they follow the [style guide](authoring/PUBLIC-DOCS-STYLE.md) and are
listed in the [manifest](authoring/public-docs-manifest.yaml). They link to each other
by page name, which GitHub does not resolve: open them from here.

| Section | Pages |
| --- | --- |
| Start here | [Welcome](product/start-here/welcome-to-dodaios.md) · [Install](product/start-here/install-dodaios.md) · [First-run setup](product/start-here/first-run-setup.md) · [First chat](product/start-here/start-your-first-chat.md) · [First voice conversation](product/start-here/start-your-first-voice-conversation.md) · [Desktop app tour](product/start-here/desktop-app-tour.md) |
| Everyday use | [Chats](product/everyday-use/chats.md) · [Voice](product/everyday-use/voice-conversations.md) · [Dictation](product/everyday-use/dictation.md) · [Speech dictionary](product/everyday-use/speech-dictionary.md) · [Tasks and reminders](product/everyday-use/tasks-and-reminders.md) · [Nodes and files](product/everyday-use/outputs-and-files.md) · [Transcription](product/everyday-use/sessions-and-run-inspector.md) · [Costs](product/everyday-use/costs.md) · [Profile and contacts](product/everyday-use/profile-and-contacts.md) |
| Personalize and connect | [Providers and API keys](product/personalize-and-connect/providers-and-api-keys.md) · [Local AI providers](product/personalize-and-connect/local-ai-providers.md) · [Settings and appearance](product/personalize-and-connect/settings-and-appearance.md) · [Audio and wake word](product/personalize-and-connect/audio-and-wake-word.md) · [Languages and voices](product/personalize-and-connect/languages-and-voices.md) · [Instructions and persona](product/personalize-and-connect/instructions-and-persona.md) · [Phone calls](product/personalize-and-connect/phone-calls.md) |
| Extend and automate | [Agentic IDE](product/extend-and-automate/agentic-ide.md) · [Dodaios-Agents](product/extend-and-automate/dodaios-agents.md) · [Skills](product/extend-and-automate/skills.md) · [Plugins](product/extend-and-automate/plugins.md) · [MCP connections](product/extend-and-automate/mcp-connections.md) · [CLI connections](product/extend-and-automate/cli-connections.md) · [Workflows and commands](product/extend-and-automate/workflows-and-commands.md) · [Computer use](product/extend-and-automate/computer-use.md) · [Screen context](product/extend-and-automate/screen-context.md) · [Home Assistant](product/extend-and-automate/connect-home-assistant.md) |
| Knowledge and sharing | [Memory](product/knowledge-and-sharing/wiki-and-memory.md) · [Dodaios Board](product/knowledge-and-sharing/dodaios-board.md) · [Socials and feedback](product/knowledge-and-sharing/socials-and-feedback.md) · [Help in the app](product/knowledge-and-sharing/find-help-in-the-app.md) |
| Privacy, safety and support | [Safety and approvals](product/privacy-safety-and-support/safety-and-approvals.md) · [Permissions](product/privacy-safety-and-support/permissions.md) · [Privacy and local data](product/privacy-safety-and-support/privacy-and-local-data.md) · [Credentials and secrets](product/privacy-safety-and-support/credentials-and-secrets.md) · [Control key](product/privacy-safety-and-support/control-key.md) · [Troubleshooting](product/privacy-safety-and-support/troubleshooting.md) |
| Reference | [Platform support](product/reference/platform-support.md) · [Configuration](product/reference/configuration-reference.md) · [CLI](product/reference/cli-reference.md) · [App commands](product/reference/app-command-reference.md) · [Control API](product/reference/control-api-reference.md) · [How Dodaios fits together](product/reference/architecture.md) |

Also useful: the [feature tour](feature-tour.md), [running Dodaios on a server](headless-vps-deployment.md),
example files for [`dodaios.toml`](examples/dodaios.toml.example) and
[`mcp.json`](examples/mcp.json.example), and the README in
[other languages](i18n/).

## How it is built

Technical pages, one subsystem each. They describe the code as it is; the reasons
behind it are in the [decision records](decision-records.md).

### Foundations

- [Architecture overview](architecture-overview.md): every subsystem with its status and path
- [Decision records](decision-records.md)
- [Performance](performance.md) and [desktop start and responsiveness](desktop-performance.md),
  with the [boot notes](diagnostics/BOOT-TTU-NOTES.md) of July 2026
- [Platform parity](os-parity.md) and [macOS permissions](macos-permissions.md)
- [Languages of the app](i18n.md) and [enums that live in several layers](anti-drift-three-layer.md)
- [Risky actions](risky-actions.md): what asks, in which mode

### The assistant

- What it knows: [recall](lead-recall.md), [repository index](lead-repo-index.md),
  [learning loop](dodaios-learning.md)
- How it acts: [routing evals](lead-routing-evals.md), [one lead on every seat](lead-seat-parity.md),
  [event triggers](lead-event-triggers.md), [slow tools as background jobs](async-tools.md),
  [mission capacity](mission-capacity.md)
- In the chat: [tool picker](chat-tool-picker.md), [Connect card](chat-connect-card.md),
  [charts](chat-charts.md), [image activity](image-activity.md), [activity panel](agent-activity.md)
- Work it takes over: [standing tasks](standing-tasks.md), [routines](routines.md) and their
  [trigger sources](trigger-sources.md), [rituals](rituals.md), [life admin](life-admin.md),
  [proactive intelligence](proactive-intelligence.md)

### Coding agents and the Agentic IDE

- [Threads](agentic-ide-threads.md), [team threads](agentic-ide-team-threads.md),
  [workspaces](igentic-workspaces.md), [resource view](agentic-ide-resources.md),
  [visuals](thread-visuals.md), [visual references in orders](agentic-ide-visual-handoffs.md)
- [Code editor](code-editor.md), [Code Review](code-review.md), [debug sessions](debug-sessions.md),
  [selective undo](coding-time-machine.md)
- [Agent briefs](agent-briefs.md) and [engineering briefs](engineering-briefs.md):
  [intake](engineering-intake.md), [discovery](engineering-discovery.md),
  [references](engineering-references.md), [delivery](engineering-delivery.md)
- [Independent coding tasks](coding-plans.md) and [verification of a run](coding-run-verification.md)
- [Session handoff](session-handoff.md), [server pairing](server-pairing.md),
  [independent agent server](agent-server.md), [background service](background-service.md)
- [Factory](factory.md), a playable 3D view of the work, and
  [worker cost, measured](agent-worker-benchmark.md)

### Agent Society: named agents and the 3D world

Named agents left the product on 11 November 2026: only the assistant is active,
and the 3D island is no longer in the tree. The code in `dodaios/society/` still
carries the assistant's chat, routines, memory and approvals. Read these pages as the
design record.

- [Master plan](agent-society/MASTERPLAN.md), [what an agent is](agent-society/agent-definition.md),
  [team leads](agent-society/team-leads.md), [learning](agent-society/self-learning.md),
  [memory house](agent-society/memory-house.md), [agent runtimes](agent-runtimes.md),
  [code sandbox](agent-sandbox.md)
- [World plan](agent-society/world-masterplan-v2.md), [art direction](agent-society/world-art-direction.md),
  [behaviour](agent-society/world-behaviour-manual.md)
- Still binding for 3D work: [characters](agent-society/character-pipeline.md) and
  [art production](agent-society/game-art-pipeline.md)

### Voice, screen and browser

- [Continuous voice](gpt-live.md), [local live voice](local-live-voice-rebuild.md),
  [wake word](local-wakeword/RESEARCH-AND-DESIGN.md), [telephony](telephony.md),
  [live captions, measured](voice-caption-replay.md)
- [Computer use](computer-use.md), [screen context](screen-context.md), [appshots](appshots.md)
- [Agent browser](browser-use.md) and [browser profiles](browser-profiles.md)
- [Phone companion](mobile-companion.md) and [Slack](slack-channel.md)

### Nodes: documents, decks, sheets, boards and clips

- [Nodes](nodes.md), [live build](node-live-build.md), [the quality yardstick](node-yardstick.md),
  [video clips](clips-editor.md), [output API latency, measured](output-api-benchmark.md)

### Self-improvement

- [The learning book](learning-book.md): all four loops on one page
- [Self-improvement](self-improvement.md), [safe changes](self-change.md),
  [policy selector](rsi-policy-selector.md), [agent score](agent-score.md)
- [Self-building](self-build.md), also [in coding projects](self-build-code.md)
- [Ideas & Implementation (Folio)](folio.md) and [its simulated world](folio-verification.md)
- [Settings the assistant may change itself](self_mod.md)

### Look and feel

- [Design system](design/DESIGN.md), [brand](BRAND.md), [designs](designs.md), [looks](looks.md),
  [pets](pets.md), [Dodaios Bar](dodaios-bar.md)
- [Dodaios Board](dodaios-board/ARCHITECTURE.md), with the records of its
  [start](dodaios-board/RECON.md) and of the removed [sharing protocol](dodaios-board/FEDERATION_PROTOCOL.md)

### APIs and command line

- [Control API](dodaios-control-api.md) and [API v1](dodaios-api-v1.md)
- [The CLI](dodaios-cli.md), [CLI commands](dodaios-cli-reference.md) and
  [app commands](commands-reference.md) (both generated)
- [Agent MCP server](agent-mcp.md) and the [plugin SDK](../sdk/README.md)

### Marketplace

- How it works: [community registry](marketplace/community-registry.md),
  [publishing](marketplace/publishing-plan.md), [install standard](marketplace/install-standard.md)
- What you upload: [package layout](marketplace/package-layout.md),
  [agent plugins standard](marketplace/agent-plugins-standard.md),
  [portable skills](marketplace/portable-skills.md), [agent templates](marketplace/agent-templates.md),
  [validator parity](marketplace/validator-parity.md)
- Sign-in: [browser-auth standard](marketplace/browser-auth-standard.md),
  [plugin audit](marketplace/plugin-auth-audit.md),
  [publisher checklist](marketplace/publisher-oauth-checklist.md), app setup for
  [Google](marketplace/google-oauth-setup.md), [Microsoft](marketplace/microsoft-oauth-setup.md),
  [Spotify](marketplace/spotify-oauth-setup.md) and [YouTube Music](marketplace/youtube-music-setup.md)

## Working on the repository

- [CI, merge queue and releases](ci-pipeline.md), [done gate](agent-done-gate.md),
  [nightly cleanup agent](cleanup-agent.md)
- [Try a pull request](dev-preview.md), [a second app from one checkout](dev-instance.md),
  [an isolated copy](sandbox-testing.md), [debugging on another device](device-parity-debugging.md)
- [Desktop installers](desktop-installers.md), [installer scripts](../install/README.md),
  [packaging](../packaging/README.md), [code signing](code-signing-policy.md)
- Supply chain: [trust root](../install/TRUST_ROOT.md), [threat model](supply-chain/threat-model.md),
  and the dated records of the hardening in [`supply-chain/`](supply-chain/)
- Public texts: [positioning](positioning.md), [claims](positioning-claims.md),
  [README figures](readme-figures.md), [README recordings](../assets/demo/readme/README.md)
- The rename from Personal Jarvis: [migration plan](rename/migration-plan.md)
- Legal: [licensing](licensing.md), [terms](legal/TERMS.md), [trademarks](legal/TRADEMARK.md),
  [sponsors](legal/SPONSORS.md)

## Other projects in this repository

The app does not need any of them to run.

| Folder | What it is |
| --- | --- |
| [`canopy/`](../canopy/GUIDE.md) | Canopy, the optional 3D campus: a separate Unreal station that the app can open in its own window |
| [`Harbor/`](../Harbor/Harbor.md) | Aurora Harbor, a standalone Unreal viewer of recent sessions |
| [`unreal/FjordWorks/`](../unreal/FjordWorks/Tools/Run-FjordWorks.md) | Fjord Works, an Unreal scene that streams to the browser |
