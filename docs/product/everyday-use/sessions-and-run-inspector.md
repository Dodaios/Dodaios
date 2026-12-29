---
title: "Transcription"
slug: sessions-and-run-inspector
summary: "Find what was said in a voice conversation, search it, and copy or export the transcript."
section: "Everyday use"
section_order: 2
order: 4
diataxis: howto
status: active
owner: maintainers
last_reviewed: 2026-12-28
phase: "-"
audience: end-user
tags: [sessions, voice, transcripts, export]
related: [chats, voice-conversations, troubleshooting, privacy-and-local-data]
---

Use **Transcription** to read what was said in a voice conversation. It is
read-only: opening a conversation does not ask the assistant again, repeat a
tool, or continue the call. It stores text, not microphone audio.

Earlier versions also had a **Run Inspector**. It is no longer part of the app.

## Know the Terms

| Term | Meaning |
|---|---|
| **Conversation** or session | One voice call from activation to hangup, possibly with several exchanges. |
| **Exchange** | One request and its answer or action inside a call. |

Typed messages are not here. They stay in the assistant's conversation, together
with one card for each call; see [Chats](chats).

## Before You Start

Complete one short voice exchange and hang up. The local recorder is enabled by
default; if unavailable, voice can work but the call cannot be read later.

> [!warning] Transcripts can contain your words, names, and private details. Never
> speak a secret, and review anything before sharing it.

## Review a Voice Conversation

1. Press **Ctrl+Space** (**Option+Space** on a Mac), type `Transcription`, and
   press **Enter**.
2. Find the conversation. The list shows the latest 100, grouped by day, with
   the start time, length, and number of exchanges. **Search conversation
   previews** matches their first words.
3. Select one to read it. **Find in this transcript** searches the whole text.
4. The assistant's lines show what was spoken; status messages and readbacks
   appear under **Spoken output**. A pending safety question says **Awaiting
   confirmation**. **Original wording** shows your words before they were tidied
   up.
5. Copy or download a single exchange with the buttons beside it.

To read one call right away, select its card in the conversation. The transcript
opens in a window of its own.

## Export a Transcript

Open **Export** in the transcript and choose a **File format**:

| Format | Best for |
|---|---|
| **Plain text** | Clean dialogue |
| **Markdown** | Structured notes |
| **JSON** | Technical review of the saved data |

**Copy transcript**, **Download**, and **Open file** use the chosen format.

Conversation text can be sensitive. For support, share only the timestamp and
the smallest relevant part.

> [!note] At startup, conversations older than the retention period are removed;
> the default is 30 days. There is no delete action for one conversation, and
> exports remain until you delete them.

## How It Fits Together

1. Starting a call opens a session; each request adds an exchange.
2. The recorder stores the text, not microphone audio.
3. Transcription shows it; the assistant's conversation shows a card with a short
   recap of the same call.
4. Work the assistant started during the call remains in its own place, such as
   the conversation or [Nodes](outputs-and-files).

## Check That It Works

1. Ask one harmless voice question, hear the reply, and hang up.
2. Open **Transcription** and confirm the request and the reply are there.

## Troubleshooting

| What you see | What it means | What to do |
|---|---|---|
| **In progress** | The call is still open | Hang up, then select **Refresh** |
| A call is missing | No text finished, or recording was unavailable | Try another short call; missed calls cannot be restored |
| **Transcription is unavailable** | The recorder is turned off on this installation | Ask its owner to enable recording |
| **No speech recorded** | The call has no saved words | Check the microphone, then try again |
| An old conversation disappeared | Startup retention removed it | Check saved exports; removal cannot be undone |

## Next Steps

- Read [Chats](chats) for the conversation with your assistant and earlier chats.
- Read [Voice Conversations](voice-conversations) for the path from speech to
  an answer or action.
- Read [Troubleshooting](troubleshooting) to collect wider app diagnostics.
- Read [Privacy and Local Data](privacy-and-local-data) for storage, retention,
  deletion limits, and export safety.
