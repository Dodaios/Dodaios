---
title: "Tour the Desktop App"
slug: desktop-app-tour
summary: "Learn where the conversation, coding chats, tools, results, settings, and help live in the desktop app."
section: "Start here"
section_order: 1
order: 4
diataxis: explanation
status: active
owner: maintainers
last_reviewed: 2026-12-29
phase: "-"
audience: end-user
tags: [desktop-app, navigation, chats, agents, tools, settings, help]
related: [start-your-first-chat, chats, find-help-in-the-app]
---

The desktop app puts your assistant's conversation, coding chats, tools, results,
and settings in one window. The sidebar changes the main area while shared status
stays visible.

Start with the row **Dodaios**. Pages that have no row of their own open from the
quick switcher.

## Read the Shared App Frame

The sidebar has four parts, from top to bottom:

1. **Dodaios** opens the conversation with your assistant. A dot on its face shows
   its voice state, and the row says so while voice starts, fails, or is in use.
   Text can work while voice warms. The tree button beside it opens Canopy, the
   3D campus.
2. **New chat**, **Search**, **Voice**, **Nodes**, **Code Review**, and
   **Plugins**. **New chat** starts a chat with a coding agent; **Search** finds
   coding chats by title and message.
3. Your coding chats: **Pinned** while you have pinned one, and **Projects** with
   their chats and chat groups. A spinner or ring marks a chat that is working, and a dot marks one
   with something new.
4. Your name, which opens **Settings**, and the update icon beside it.

Only the main area changes when you select a row. Sessions, terminals, and calls
keep running, and text you have not sent stays in its chat.

The top bar has the sidebar button, **Go back**, **Go forward**, and the switch
between **Chat** and **Grid**: coding chats, or their terminals side by side. At
its right end are the panel buttons of what is on screen. Beside your assistant's
conversation, the panel button shows or hides the assistant's panel with the tabs
**Activity** and **Library**.

Drag the sidebar divider to resize the list. Dragged shut, or hidden with the
button at the left of the top bar, the sidebar is gone; press the same button to
bring it back.

Some pages take the whole window, so the sidebar is not there: Docs, Memory,
Factory, and Settings. On those pages the button at the left of the top bar is
**Home** and brings you back to your chats with the list showing.

## Open Any Page with the Quick Switcher

Press **Ctrl+Space** (**Option+Space** on a Mac), type a name, and press **Enter**.
It finds pages, chats, terminals, workspaces, and settings. **Ctrl+K** (**Cmd+K**)
opens a command palette that also runs actions. Change both under **Settings >
Keyboard shortcuts**.

## Understand Health and Attention Cues

| Cue | Meaning | Where it leads |
|---|---|---|
| Small spinner on the assistant's face | App or voice is warming | Use text, or wait until the spinner is gone before speaking |
| Spinner at the end of the assistant's row | The assistant is working on a reply | Wait, or open the conversation to follow it |
| Dot at the end of the assistant's row | Something arrived in the conversation while you were on another page | Select the row to read it |
| Red dot on your name | A configured provider is failing | Open **Settings > API Keys**, then test or replace it |
| Amber dot on your name | A plugin needs reconnection, or local models need attention | Open **Plugins** and its notice, or **Settings > API Keys** |
| Red dot in the provider list | That provider is configured but not working | Read the error on its page and run its test |
| **Coding mode ON** in the top bar | Your assistant answers inside an open workspace | Select it to go to that workspace |

Permission, input-isolation, and voice-warming notices describe host or device
conditions. Follow the action shown in the notice.

## Choose an Area by Goal

| Area | How to open it | Use it for |
|---|---|---|
| **Dodaios** | Sidebar | Talk to your assistant by typing or by voice, and add files. |
| Coding chats | **New chat**, or a chat in the sidebar | Work with coding agents on your projects. |
| **Voice** | Sidebar | **Dictation**, **Dictionary**, **Language**, and the **API Keys** for speech recognition. |
| **Nodes** | Sidebar | Pages, documents, and files made for you. |
| **Code Review** | Sidebar | Review pull requests. |
| **Plugins** | Sidebar | Connected services, with **MCPs** and **Skills** in the same window. |
| **Settings** | Your name at the bottom | Profile, languages, appearance, voice, shortcuts, API keys, computers, your assistant's character, memory, and permissions. |
| **Docs** | Quick switcher | Search guides, related pages, and the current contents list. |
| **Memory** | Quick switcher, or **Settings > Memory** | Read, correct, and forget what the assistant remembers. |
| **Transcription** | Quick switcher | Read recent voice calls. |
| **CLIs** and **CLI Test Hub** | Quick switcher | Manage command-line tools and run capability checks. |
| **Marketplace** | Quick switcher | Install community plugins and skills. |
| **Board** | Quick switcher | See a local summary of activity and tool use. |
| **Ideas & Implementation** | Quick switcher | Decide on work your assistant proposes in your projects; see [Ideas & Implementation](ideas-and-implementation). |
| **Learning book**, **Built for you**, **Self-improvement** | Quick switcher | Read what your assistant learned or changed by itself, and undo it; see [Self-Improvement](self-improvement). |
| **Designs** | Quick switcher | Change the colours and the background of the app; see [Designs](designs). |
| **Factory** | Quick switcher | See coding chats as a 3D scene, an early preview; see [Factory](factory). |
| **Feedback** | Quick switcher | Send a problem report or suggestion. |

Scheduled work is not a page of its own. Your assistant's routines are in its
panel under **Activity**; see [Tasks and Reminders](tasks-and-reminders).

## Coding Agents Keep Working

Opening another page does not stop coding chats or terminals, and neither does
closing the app window. They run in the background and show what they did when you come
back. Stop an agent in its own chat or pane.

**Coding mode ON** makes replies from the conversation, voice, and other areas use the
active workspace. Ask your assistant to turn it on or off. Read
[Agentic IDE](agentic-ide) and [Terminal Grid](terminal-grid).

## How It Fits Together

1. Start a request in the conversation, by voice, or from a feature control.
2. The active provider supplies reasoning, while relevant skills, plugins,
   MCPs, CLIs, or app commands supply capabilities.
3. Results return to the conversation, also from longer delegated work.
   Scheduled work appears as routines in the assistant's panel.
4. Voice calls appear in Transcription, and created pages and files in Nodes.
5. Memory, contacts, Profile, and your instructions provide reusable context. API
   Keys and Settings shape the same request path without becoming part of a chat.

## Check That It Works

1. Select **Voice** and confirm that Dictation, Dictionary, Language, and API
   Keys appear as tabs.
2. Press **Ctrl+Space** (**Option+Space** on a Mac), type `Docs`, and press
   **Enter**.
3. Select **Home** at the left of the top bar. The sidebar should be back.
4. Select your name at the bottom of the sidebar, then close **Settings**.
5. If an IDE workspace is already open, switch away and back once. Its panes
   should return without another setup flow.

These checks do not send a provider request or change a setting.

## Troubleshooting

| What you see | What it means | What to do |
|---|---|---|
| The sidebar disappeared | It was dragged shut or hidden | Press the sidebar button at the left of the top bar. |
| **Voice starting** remains for a long time | The local service is connected, but voice did not finish warming | Keep using text; open Settings for device status, then restart if it never becomes ready. |
| **Offline** | The window lost its local backend connection | Wait briefly, then quit and reopen the app. |
| A feature is missing from the sidebar | Most pages open from the quick switcher or **Settings** | Press **Ctrl+Space** (**Option+Space** on a Mac) and type its name. |
| Replies unexpectedly focus on code | Focused coding mode is still on | Ask your assistant to turn coding mode off. |
| A terminal is still running after you left the page | Leaving a page does not stop an agent | Return to the grid and close the pane. |
| Docs or another area stays empty | Its view did not finish loading or the backend is unavailable | Switch once, wait briefly, then quit and reopen the app if multiple areas remain empty. |

## Next Steps

- Follow [Start Your First Chat](start-your-first-chat).
- Read [Chats](chats) for files, earlier chats, and the assistant's panel.
- Use [Find Help in the App](find-help-in-the-app) to search the documentation.
- Open [Agentic IDE](agentic-ide) before creating a coding workspace.
