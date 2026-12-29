---
title: "Privacy and Local Data"
slug: privacy-and-local-data
summary: "Learn what Dodaios stores locally, what may be sent to a connected service, and how each optional feature changes that boundary."
section: "Privacy, safety, and support"
section_order: 6
order: 1
diataxis: explanation
status: active
owner: maintainers
last_reviewed: 2026-12-29
phase: "-"
audience: end-user
tags: [privacy, local-data, retention, deletion, providers, backups]
related: [credentials-and-secrets, permissions, wiki-and-memory, jarvis-board]
---

Dodaios (formerly Personal Jarvis) stores history on its host and contacts configured services for remote
AI, speech, tools, calls, or sharing. A local installation also contacts the
project's OAuth service for some plugin sign-ins, and GitHub for updates, the
Feedback page's issue lists, and the community marketplace.

This page explains those boundaries. It makes no promise about a provider's own
storage, training, or deletion rules.

> [!info] **Local** means the Dodaios host. If Dodaios runs on a remote server,
> its local databases and files are on that server, not automatically on the
> laptop or phone used to open the app.

## Follow One Request

A normal request can cross several boundaries:

1. **You provide input.** Chat text, microphone audio, a dropped file, a
   screenshot, or a scheduled task starts the work.
2. **Dodaios adds context locally.** Depending on the feature, this can include
   recent conversation history, standing instructions, a Profile summary, or
   matching memories.
3. **The selected capability processes it.** Local providers work on the host.
   Remote providers receive the input and context needed for their part.
4. **Tools use their own boundary.** A local command can stay on the host, but
   a plugin or Model Context Protocol (MCP) connection can contact a service.
   Safety approval does not make that request local.
5. **Dodaios stores the result.** Replies, transcripts, tasks, missions,
   memories, output files, and Board totals can use different local stores.

## Know What Is Stored

Local stores include the installation data folder, app user-data folder, memory
file, Dodaios-Agent output area, and saved exports. For an overview of what
your assistant knows and which provider receives what, open **Settings > Trust
and privacy > What it knows**.

| Area | What it can contain | Current retention or removal boundary |
|---|---|---|
| Chats | The assistant's conversation, coding chats, and their attachments | A coding chat can be deleted from its menu. The assistant's own conversation cannot be deleted. Text threads from earlier versions are pruned after 365 days at startup. |
| Voice sessions | Transcripts, replies, provider and model names, tool names, timings, token and cost totals, and selected event details | The default retention is 30 days. Sessions can be copied or saved, but the current app has no per-session delete action. |
| Dictation | The raw and cleaned text of recent dictations; audio only when a dictation failed or was cancelled | The newest 200 entries are kept for up to 30 days, and audio of a failed dictation for up to 7 days. |
| Routines, tasks, and missions | Instructions, schedules, steps, results, errors, mission prompts, review events, and status history | A finished task can be deleted. Mission database history has a separate life and is not removed with the task. |
| Profile and contacts | Profile fields and observations, an optional avatar, contact details, aliases, relationships, and notes | You can clear Profile fields and remove the avatar in the app, and delete contacts with `dodaios contacts delete`. Clearing a field does not automatically remove earlier observations that mention it. |
| Memory | One file, `data/memory/vault.db`, with short sentences about you, their earlier versions, and where each came from | A memory persists until it ends or you forget it. **Forget** erases it with every earlier version. An older Wiki folder is no longer read or written and stays on disk until you remove it. |
| Appshots and screen recordings | The pictures and videos you took yourself, with your voice while **Include microphone** is on | They stay in the Appshots history or recording folder until you delete them. |
| Typed screen looks | The filtered picture behind a typed request such as "summarize this" | Saved in that chat's folder. Copies older than seven days go when the next file is saved there. |
| Dodaios-Agents and Nodes | Mission work areas, logs, reviews, diffs, and approved deliverables | Mission output folders older than 14 days are removed during the normal startup cleanup. Files copied to Downloads or another destination are separate and remain there. |
| Dodaios Board | Daily totals, tool categories, streaks, achievements, and generated biography text | These derived summaries are local and have no current clear-all control. Older summaries can remain after their source voice sessions are pruned. |
| Activity log | Every tool action with who started it, how it was approved, and how it ended | Read-only in **Settings > Trust and privacy**; it can be exported, not cleared. |
| Diagnostics | A rotating desktop log, daily Flight Recorder events, captured screenshot blobs, and an optional latency log | The desktop log rotates at 10 MB and keeps three rotated files. The Flight Recorder is on by default. Its screenshot blobs are removed after 10 days by default, but its daily event files and the optional latency log have no age-based cleanup. |

The embedded app also keeps small interface preferences, such as panel sizes,
theme and language choices, sound choices, recent-document entries, and an
optional Board share handle, in browser-style local storage. Clearing it does not
remove the databases and files listed above.

Dodaios does not automatically sync these local stores between separate
installations. Devices connected to one server see that server's data, but
browser preferences stay in each browser. Another installation has separate data
unless you copy or sync it yourself.

### Understand What Is Not Saved Together

One request can leave records in more than one place. Deleting a chat does not
delete a task it started, a memory learned from it, a Dodaios-Agent mission,
an output file, a Board total, an exported transcript, or an activity-log
entry.

## Know What Can Leave the Dodaios Host

| Feature | What another service may receive | When it happens |
|---|---|---|
| Chat and the Brain | Your request, recent context, standing instructions, relevant Profile details and memories, dropped text, images, and tool results | When the selected Brain is remote rather than local |
| Voice | Microphone audio for remote speech recognition or Realtime voice, transcripts for the Brain, and reply text for remote speech output | While you use the corresponding remote voice capability |
| Vision and Computer Use | Screenshots, visible window context, the requested action, and action results | When a remote vision or action model is needed; approvals still apply to consequential actions |
| Plugins, MCP, and CLI connections | The arguments and context passed to the tool, plus any result it returns | When you or Dodaios runs that connection; a local CLI can itself contact services outside Dodaios |
| Project OAuth token service | Authorization codes, PKCE verifiers, client and redirect information, refresh tokens, and provider token responses | When connecting or refreshing a grant issued to a shipped Google, Slack, or Figma client; Slack's browser callback also uses this service |
| Dodaios-Agents | The mission request, selected files or repository context, scoped tool calls, worker output, and review material | When a remote worker or model handles the mission |
| Learning | What you said in a conversation and the stored memories it is compared with | After a conversation, when a remote model does the background learning pass. **Pause learning** in Memory stops it. |
| Board and sharing | A share card when you send it | Sharing is user-triggered. The biography limitation below is separate. |
| Feedback and community links | Your report with the operating system and Python version, or whatever you post | The Feedback page opens a prefilled GitHub issue; Dodaios does not attach the active chat automatically |

Phone calls and connected messaging channels necessarily pass audio or messages
through their configured services. Once data reaches a provider, channel,
community, or recipient, its retention and deletion rules apply separately.
Removing the local Dodaios record does not send a deletion request to them.

### Understand the Project OAuth Service

Shipped Google, Slack and Figma clients use the project-run `token.dodaios.ai`
service on Cloudflare (legacy: `token.personaljarvis.ai`) for token exchange and refresh. Slack's browser callback
also passes through it. You sign in and approve access at the provider.

These requests exclude chat histories and local files; plugins separately send
tool arguments and content. This page makes no server-side logging, storage, or
retention guarantee. Local deletion does not prove remote erasure. Explicit
alternative OAuth clients may contact provider endpoints directly; other
integrations follow their configured authentication paths.

An optional feedback API relay can send a report title, description, screenshot,
app and runtime versions, operating-system description, and submission time to
Discord. Only an installation whose operator configured it shows **Send without
a GitHub account**.

> [!warning] Never put a password, API key, recovery code, or other credential
> into chat, voice, a memory, a task, feedback, or an output file. Use the
> protected fields in **Settings > API Keys** or the vault under **Settings >
> Trust and privacy**. Pattern-based guards reduce some accidental exposure,
> but they do not recognize every secret or personal fact.

### Current Board Biography Limitation

Viewing the Board does not publish its statistics, and the app has no shared
Board to upload them to.

A separate background biography feature is less obvious: when you unlock an
achievement, Dodaios can ask a connected provider to summarize Board facts, at
most once every 24 hours. That request can include tool and task totals,
activity timing, selected recent activity summaries, mission statistics or
titles, and an older biography. The Board does not show this biography or
provide an on/off control.

### Current Audit and Redaction Limitation

The Flight Recorder stores the event stream for diagnostics, not only anonymous
counts. Its daily files can contain message text, transcripts, action details,
provider metadata, and other event fields. The desktop log can also contain
requests, actions, file paths, and error details. The current app has no in-app
switch or clear button for these stores, and only the Flight Recorder's
screenshot blobs have the default 10-day cleanup.

Dodaios masks common credential shapes in selected session previews and refuses
memories that match several credential patterns. The flight recorder does
not pass every event through that same masking step. These guards reduce risk;
they are not a complete personal-data or secret filter.

Dodaios does not automatically upload the Flight Recorder or desktop log to a
general telemetry service. They can still leave the host if you copy, attach,
or share them, or if a connected feature sends relevant diagnostic context.

## Remove or Back Up Data

### Remove data with the right expectation

| What you want to remove | Available action | What can remain |
|---|---|---|
| A coding chat | Delete it from the chat's menu | The coding agent's own history on disk, voice sessions, tasks, memories, outputs, Board totals, exports, audit events, and provider-side records |
| A memory | Open it in Memory and choose **Forget** | Chats that mention it, exports, backups, and context already sent to a provider |
| A Profile detail or avatar | Clear the field or remove the photo in Profile | Earlier Profile observations, memories, backups, and context already sent to a provider |
| A contact | Run `dodaios contacts delete` | Memories that mention the person, vCard exports, and backups |
| A task | Cancel it if active, then delete it after it reaches a final state | Mission history, generated outputs, audit events, and actions already completed |
| A voice session, Board history, Flight Recorder event file, or latency log | No item-level removal control is available in the current app | The applicable automatic retention may remove some data later, but not every related or derived record. Desktop log rotation limits old log files, but it is not a privacy erase action. |
| A saved export or output copy | Delete the file with the operating system or destination app | The original Dodaios record and any copies, backups, recipients, or provider records |

Memory has its own **Export memory (.zip)**. Dodaios does not currently provide
one **Export all my data** or **Delete all my data** workflow. If complete
removal matters, treat each local store, every export, every backup, and every
connected service as a separate copy.

Do not treat uninstalling the app as complete erasure. Data outside the
installation folder can remain, including the app user-data folder, an old Wiki
folder, Dodaios-Agent outputs, saved exports, browser preferences, backups, and
copies held by connected services.

### Back up the full set

Close Dodaios first and include all of these locations in your operating-system
backup:

- the installation data folder, including conversations, sessions, tasks,
  missions, Profile files, the memory file, diagnostic logs, and the optional
  latency log;
- the app user-data folder, including contacts, Board data, user skills, the
  Profile avatar, and other app-owned files;
- the Dodaios-Agent output area and any exported copies in Downloads or another
  folder you chose.

A cloud-drive folder, system backup, or server snapshot creates another copy
governed by that system. Check its retention before using
it for sensitive material.

## How It Fits Together

1. **Chats and Voice** collect requests for local or remote providers.
2. **Routines and tasks** schedule future work; deletion does not undo completed
   actions.
3. **Profile, contacts, and memory** supply durable context.
4. **Dodaios-Agents** retain a separate mission trail and exported copies.
5. **Board** derives summaries and optional share cards.
6. **Feedback** opens an external handoff for you to review before posting.

Unavailable remote steps can fail or use another compatible configured
provider. Switching changes who receives the next request; it does not move or
erase older provider-side data.

## Check That It Works

1. Start a new coding chat and send a harmless request that contains no personal
   information.
2. Confirm that the reply appears, then delete that chat from its menu.
3. Confirm that the chat disappears from the list.
4. Open **Transcription**, **Nodes**, and **Board**. Confirm that deleting the
   chat did not claim to clear those separate areas.

This check confirms the current store-specific delete behavior. It does not
prove that audit logs or a remote provider deleted their records.

## Troubleshooting

| What you see | What it usually means | What to do |
|---|---|---|
| A deleted item still appears in another view | The other view uses a separate source, archive, or derived summary | Identify the feature that owns that copy and use its removal option where available; do not repeat the delete blindly. |
| An old voice session disappears | The session crossed its retention window | Check any transcript export you intentionally saved. The app does not restore a pruned session from Board totals. |
| An output is missing but a downloaded file remains | Startup cleanup removed the mission folder, while the exported copy has its own life | Keep or delete the downloaded copy with the operating system. |
| Your assistant still knows something you deleted | A memory or an earlier conversation still holds it | Open **Memory**, search for it, and choose **Forget**; an ended memory stays in its timeline until you do. |
| You expected a request to stay local | A remote Brain, speech service, plugin, MCP server, channel, or worker handled part of it | Review the selected provider and connected features before the next request. Choose a local capability where one is available. |
| You need a complete data export or erasure | The app has no global workflow for it yet | Back up what you need, then handle each Dodaios store, export, backup, and provider account separately. |

## Next Steps

- Read [Credentials and Secrets](credentials-and-secrets) to understand where
  connection credentials belong and how to replace or remove them safely.
- Review [App Permissions](permissions) to grant only the microphone, screen,
  notification, and file access required by the features you use.
- Use [Memory](wiki-and-memory) to understand what is remembered, how it is
  corrected, and how to forget or export it.
- Read [Dodaios Board](jarvis-board) before sharing statistics.
