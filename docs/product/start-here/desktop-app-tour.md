---
title: "Tour the Desktop App"
slug: desktop-app-tour
summary: "Learn where conversations, agents, tools, history, settings, and help live in the desktop app."
section: "Start here"
section_order: 1
order: 4
diataxis: explanation
status: active
owner: maintainers
last_reviewed: 2026-12-01
phase: "-"
audience: end-user
tags: [desktop-app, navigation, chats, agents, tools, settings, help]
related: [start-your-first-chat, chats, find-help-in-the-app]
---

The desktop app puts conversations, jobs, tools, knowledge, results, and
settings in one window. Sidebar rows change the main area while shared status
stays visible.

Start in **Chats**. Several other rows are hubs, with related features behind
tabs instead of separate sidebar entries.

## Read the Shared App Frame

The sidebar is the same on every page. At its top are **New chat** and your
assistant, with the name you gave it. A dot on its face shows its voice state,
and the row says so while voice starts, fails, or is in use. Text can work
while voice warms. The magnifier at the top right searches your coding chats.
Select the title beside it for **New team thread**, **Dodaios Live**, and
**Connect project**. The house on the icon rail brings you back to your chats
from any page, and shows the chat list again if you had hidden it.

Above the conversation with your assistant, its pet and name stand at the top
centre. Select them, or the panel button at the right end of the top bar, to
open the assistant's panel on the right, with the tabs **Activity** and
**Library**. The panel starts closed.

Below the assistant the sidebar lists your coding chats: **Pinned** while you
have pinned one, **Projects** with their chats, and the **Terminals** group. Select the assistant to
open its conversation, or a chat to open that coding session. Only the main
area changes. A spinner marks a session that is working, and a blue dot marks
one with something new. Sessions, terminals, and calls keep running when you
select another row, and text you have not sent stays in its chat.

The Agents area, personal instructions file, and Voice hub adapt to your chosen
name. This guide calls them **Agents**, **Instructions**, and **Voice**.

The bottom card shows the realtime voice provider and model. Select it to open
**API Keys**; during a call it follows the provider actually serving the
session.

Drag the sidebar divider to resize the list. Dragged shut, or hidden with the
button at the left of the top bar, only the icon rail remains: hover for
labels, and press the same button to bring the list back.

Some pages take the whole window, so the sidebar is not there: Agents, Docs,
Memory, Factory, the Plugins, MCPs and Skills pages, and Settings. On those
pages the button at the left of the top bar is **Home** and brings you back to
your chats with the list showing. The arrows beside it are **Go back** and
**Go forward**. One **Go back** leaves Settings, whichever Settings pages you
opened.

The top bar provides **Restart** and, when available, an update action. Restart
needs confirmation and warns about active missions. Unlike navigation, it can
interrupt voice or terminal panes while they reconnect or resume.

## Understand Health and Attention Cues

| Cue | Meaning | Where it leads |
|---|---|---|
| Small spinner on the assistant's face | App or voice is warming | Use text, or wait until the spinner is gone before speaking |
| Spinner at the end of the assistant's row | The assistant is working on a reply | Wait, or open the conversation to follow it |
| Dot at the end of the assistant's row | Something arrived in the conversation while you were on another page | Select the row to read it |
| Red dot on **API Keys** | A configured provider is failing | Open its tab, then test or replace it |
| Amber dot on **Skills, Plugins & MCPs** | A plugin needs reconnection | Open its **Plugins** tab and notice |
| Amber dot inside an API Keys tab | The selected capability still needs setup | Connect one suitable provider for that category |
| Red dot inside an API Keys tab | The capability is configured but not working | Read the card error and run its test |
| **Coding mode ON/OFF** | A workspace may or may not shape all replies | Select it to return to **Agentic IDE** |

Permission, input-isolation, and voice-warming notices describe host or device
conditions. Follow the action shown in the notice.

## Choose an Area by Goal

| Area | Use it for |
|---|---|
| **Chats** | Start, speak into, or reopen a conversation and attach context. |
| **Agents** | Follow delegated goals, questions, tool activity, and results. |
| **Skills, Plugins & MCPs** | Manage instructions, service connections, and Model Context Protocol servers. |
| **CLIs & CLI Test Hub** | Manage command-line tools and run capability checks. |
| **Tasks** | Create and review scheduled or persistent work and its status. |
| **Transcription** | Read recent voice sessions turn by turn. |
| **Run Inspector** | Inspect a recorded run's timing, decisions, tools, and errors. |
| **Board** | See a local activity, task, and tool-use summary. |
| **Wiki** | Browse your knowledge vault. |
| **Contacts**, **Profile**, and **Instructions** | Store people, facts, memory, and standing preferences. |
| **Docs** | Search guides, related pages, and the current contents list. |
| **API Keys** | Choose providers, the realtime voice provider for calls (**Live calls**), the Control Key, and advanced connections. |
| **Settings** | Change language, audio, wake behavior, appearance, permissions, and app behavior. |
| **Voice** | Open Dictation, Dictionary, Language, and speech-input keys. The dictation shortcuts are under **Settings > Keyboard shortcuts**. |
| **Outputs** | Find reports and files produced by chats, tools, or Agents. |
| **Feedback** | Send a problem report or suggestion. |
| **Agentic IDE** | Open coding workspaces with live agent terminals. |

## Use the Consolidated Hubs

Large hubs use a top tab bar:

- **Skills, Plugins & MCPs** has matching **Skills**, **Plugins**, and **MCPs**
  tabs. Read [Plugins](plugins), or [Connect Home
  Assistant](connect-home-assistant) for a self-hosted example.
- **CLIs & CLI Test Hub** manages connections under **CLIs** and checks them
  under **CLI Test Hub**.
- **Voice** has **Dictation**, **Dictionary**, **Language**, and
  speech-input **API Keys**. Full provider setup remains in the main **API
  Keys** area. See [Dictation](dictation).
- **API Keys** has two tabs, **Agents** and **Live calls**, and also holds
  Tool Model, the Control Key, and **Advanced**. See [Use Local AI
  Providers](local-ai-providers).
- **Settings** now includes language choices and on-screen overlay controls
  that previously had separate sidebar entries.

**Wiki** has one mode switch. Normal shows the vault tree, pages, graph, and
backlinks. Ultra replaces it with **Overview**, **Explore**, **People**, **Ask**,
**Sources**, **Contents**, and **Settings**. Switching does not delete either
store. Read [Wiki and Memory](wiki-and-memory).

## Keep an Agentic IDE Workspace Alive

The Agentic IDE asks for a folder and terminal layout. After its first visit it
is **sticky**: navigating elsewhere hides rather than closes it. Returning
restores its panes without another setup flow. Navigation is not a stop control;
stop or close work inside the IDE.

**Coding mode ON** makes replies from Chats, voice, and other areas use the
active workspace. **OFF** can coexist with running terminals. The badge only
navigates; change the mode inside the IDE. Read [Agentic IDE](agentic-ide).

## How It Fits Together

1. Start a request in Chats, by voice, or from a feature control.
2. The active provider supplies reasoning, while relevant skills, plugins,
   MCPs, CLIs, or app commands supply capabilities.
3. Short work returns to the conversation. Longer delegated work appears in
   Agents; scheduled work appears in Tasks.
4. Voice turns appear in Transcription, diagnostic runs in Run Inspector, and
   created files in Outputs.
5. Wiki, Contacts, Profile, and Instructions provide reusable context. API Keys
   and Settings shape the same request path without becoming part of a chat.

## Check That It Works

1. Select **Skills, Plugins & MCPs** and switch through its three tabs.
2. Select **Voice** and confirm that Dictation, Dictionary, Language,
   and API Keys appear in one hub.
3. Open **Wiki** and confirm that its current Normal or Ultra mode is named.
4. Select **Docs**, then return to **Chats**. The assistant name and status
   should remain visible throughout.
5. If an IDE workspace is already open, switch away and back once. Its panes
   should return without another setup flow.

These checks do not send a provider request or change a setting.

## Troubleshooting

| What you see | What it means | What to do |
|---|---|---|
| The chat list disappeared | The sidebar's list was dragged shut and only the icon rail remains | Press the sidebar button at the left of the top bar, or drag the divider right. |
| **Voice starting** remains for a long time | The local service is connected, but voice did not finish warming | Keep using text; open Settings for device status, then restart if it never becomes ready. |
| **Offline** | The window lost its local backend connection | Wait briefly, then use the confirmed **Restart** action or reopen the app. |
| A feature is missing from the sidebar | It may now be a tab in Voice, Extensions, CLI, API Keys, or Settings | Open the matching consolidated hub and inspect its top tabs. |
| Wiki says it is checking the mode | The backend has not yet confirmed Normal or Ultra | Wait for the retry; use the shown retry action if the check stalls. |
| Replies unexpectedly focus on code | Focused coding mode is still on | Select the coding-mode badge, review the workspace, and turn the mode off there. |
| An IDE terminal is still running after leaving the page | Sticky navigation hid the workspace instead of closing it | Return to Agentic IDE and stop or close the pane deliberately. |
| Docs or another area stays empty | Its view did not finish loading or the backend is unavailable | Switch once, wait briefly, then use Restart if multiple areas remain empty. |

## Next Steps

- Follow [Start Your First Chat](start-your-first-chat).
- Read [Chats](chats) for conversation history and attachments.
- Use [Find Help in the App](find-help-in-the-app) to search the documentation.
- Open [Agentic IDE](agentic-ide) before creating a coding workspace.
