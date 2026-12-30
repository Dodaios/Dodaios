---
title: "Chats"
slug: chats
summary: "Talk to your assistant in one lasting conversation, add files, dictate, and find earlier chats again."
section: "Everyday use"
section_order: 2
order: 1
diataxis: howto
status: active
owner: maintainers
last_reviewed: 2026-12-29
phase: "-"
audience: end-user
tags: [chat, conversations, history, context, files, voice]
related: [sessions-and-run-inspector, outputs-and-files, instructions-and-persona, dictation]
---

Your assistant keeps **one endless conversation**. The first row of the sidebar,
**Dodaios**, always opens it. Typed messages, voice calls, and agent reports all
land there. Long conversations are summarized in the background, so nothing has
to start over.

**New chat** below it is something else: it starts a chat with a coding agent in
one of your projects. See [Agentic IDE](agentic-ide).

- "What did we say about X?" searches the whole conversation.
- What the assistant learned is under **Settings > Memory**, where you can forget
  it again. A routine's finished result arrives in the conversation; a run that
  failed or was skipped is in that routine's execution history.
- Your own private Telegram and Slack chats and Discord direct messages with the
  assistant are part of the same conversation; friends, groups, and server
  channels are not. If you allow several people in Telegram or Discord, only the
  first ID in the `allowed_user_ids` list counts as you. Everybody else on the
  list gets a conversation of their own and cannot answer your approvals. The
  assistant still answers them with what it knows about you, from your Profile,
  contacts, and memory, so allow only people and groups you trust with that.
- In your private Telegram chat you can also send a **voice message**: the
  assistant reads it with the same speech recognition as dictation and
  answers it like typed words. A **photo** goes into the conversation too and
  shows above your message in the app. A photo sent without words waits a
  few seconds for the question you type or speak next and travels with it.

## Open the Assistant's Panel

The panel button at the right end of the top bar shows or hides a panel beside
the conversation. The app remembers your choice. At its top you see what the assistant is doing
right now and the buttons **Call**, **Slack**, and **Telegram**. It has two tabs:

- **Activity** lists its routines, the computers it can work on, the coding chats
  it sent a task to, and the files it made. A chat or a file opens with a click.
- **Library** holds its voice settings, rituals, files, skills, and recent chats.

## Before You Start

- Connect a provider under **Settings > API Keys**, or use a free local model from
  the model picker in the message box.
- Wait until the message box accepts text; voice may still be warming.
- For the microphone in the box, also prepare a **Speech to text** provider under
  **Voice > API Keys** and a microphone.

> [!warning] Never send credentials, recovery codes, or private keys in chat or
> a dropped file. Use only the protected connection fields for that service.

## Send a Message

1. Select **Dodaios** at the top of the sidebar.
2. Type a clear request. Press **Enter** or select **Send**. Use **Shift+Enter**
   for a line break.
3. Watch your pet below the message: it shows what the assistant is working on.
   The reply appears in the conversation.
4. Ask a follow-up. The assistant uses the conversation so far.

The model picker in the box chooses which model answers, and beside it how much
it thinks first where the model offers that. Type `@` to pick a connected plugin
or a kind of page to make.

## Find Earlier Chats

Chats from before the one conversation, and archived voice calls, are in the
panel under **Library > Earlier chats**. **All chats** opens: search it, or show
only **Chats** or **Voice**, grouped by day.

| Action | Result |
|---|---|
| Select a chat | Opens it on the front page, where you can continue it |
| Select a voice call | Shows what was said. **Continue by voice** starts a call from there |
| **Delete** beside a chat | Permanently removes that chat. Voice calls have no delete button |

Select **Dodaios** in the sidebar to return to the one conversation. Voice calls
follow the retention described under [Transcription](sessions-and-run-inspector).

## Type with the Microphone

The microphone in the message box transcribes; it does not start a voice call:

1. Place the caret in the box and select **Dictate**.
2. Speak. The words appear at the end of the current draft while you speak; the
   newest ones can still change.
3. Select **Stop dictation**. The final transcript replaces the words shown so
   far. Review the text, then select **Send**. **Send** right after stopping
   waits for the final transcript. The cross discards the recording.

Until **Send**, the assistant has not received the draft. The button with sound
waves beside the microphone starts a call instead.

System-wide **Dictation** starts from **Voice > Dictation** or a shortcut, writes
into the focused field in any app, and never asks the assistant to answer. See
[Dictate Into Any App](dictation).

## Send the Next Message While Agents Work

You can send another message while an earlier one is still being worked on:

- A message sent while the assistant is still writing or using a tool is answered
  right away beside the first one. Every answer appears in the order it was
  written.
- When the assistant has handed a request to an agent and only waits for it,
  **Waiting for agents** shows how many are still at work. The result arrives
  later as its own reply.

The conversation has no **Stop** button. To end a spoken reply, hang up the call.

A restart interrupts an answer that is still being written; send the message
again. The agents' own work is not lost: check the coding chat.

## Add Files

Select the plus sign in the message box, paste a picture, or drag files onto the
box. The files appear above your draft and are sent with your message. You can
send files without any text.

- Text and PDF documents are read, up to about 6,000 characters per file and
  20,000 per message.
- For models that cannot see pictures, up to 4 pictures per message are described
  in words.

You can also drag a file, selected text, or a link onto the target that appears at
the lower right. Release it at **Drop to brief** and wait for **Added to
conversation**. This only adds context for your next request; it never starts a
reply.

- One drop there is limited to 25 MB in total.
- UTF-8 text is shortened to about 8,000 characters per item and 12,000 total.
- A dropped link is text, not a request to fetch the page.
- The context is temporary. A restart clears it.

## Understand Providers and Status

The dot on the assistant's face in the sidebar shows its voice state. The model
picker in the box shows the model that answers; **Test** for each provider is
under **Settings > API Keys**.

The chosen provider receives the message and its context. A compatible fallback
may receive the same content. If none answers, the conversation shows the error.
Fix or switch providers before retrying.

## Keep Chats, Nodes, Transcription, and Memory Separate

- The conversation holds what you and the assistant said.
- **Transcription** holds the full text of voice calls.
- **Nodes** holds pages and files made for you.
- **Memory** holds selected durable facts; a message is not automatically a
  memory. See [Memory](wiki-and-memory).
- **Instructions and Persona** holds standing behavior guidance.

## Privacy and Deletion Boundaries

Local history does not make processing local. Providers may receive messages,
extracted text, image bytes, or mic audio according to the selected paths.

Deleting an earlier chat does not retract provider requests or remove original
files, nodes, memories, voice transcripts, or backups. See [Privacy and Local
Data](privacy-and-local-data).

## How It Fits Together

1. Typed or dictated text becomes a request only after **Send**.
2. The assistant combines that request with the conversation, its memory, and the
   files you added.
3. A compatible fallback may take over; tools can add progress or request
   approval before a result.
4. Replies return to the conversation. Pages and files go to **Nodes**.

## Check That It Works

1. Select **Dodaios** in the sidebar and send `Reply only with: chat is ready.`
2. Confirm your message and **chat is ready** appear.
3. Restart the app and confirm that both are still there.
4. Select **Dictate**, say a harmless sentence, stop, and confirm it remains an
   editable unsent draft.

## Troubleshooting

| What you see | What it usually means | What to do |
|---|---|---|
| The assistant's row says **Starting…** or **Offline** | The live connection is warming or unavailable | Wait; if it persists, restart the app and check again |
| Message appears but no reply follows | The provider or a requested tool failed or timed out | Test the provider under **Settings > API Keys**, then retry one short text-only request |
| **Nothing was heard** after dictating | The microphone is muted, or the wrong one is selected | Check **Audio devices** under **Settings > Voice & wake word** and the microphone permission |
| A drop at the lower right produces no reply | It adds context silently | Wait for **Added to conversation**, then send an instruction |
| **Continue by voice** fails | A call is still running, or voice is warming or unavailable on this host | End the call and try again, or continue by typing |

## Next Steps

- Follow [Start Your First Chat](start-your-first-chat) for a short guided test.
- Read [Dictate Into Any App](dictation) for insertion, recovery, and retention.
- Use [Nodes and Files](outputs-and-files) for generated files and
  [Transcription](sessions-and-run-inspector) for voice calls.
- Read [Instructions and Persona](instructions-and-persona) for lasting guidance
  that does not depend on chat history.
