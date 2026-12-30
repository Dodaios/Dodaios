---
title: "Start Your First Chat"
slug: start-your-first-chat
summary: "Send a first message, dictate a draft, add a file, and find earlier conversations again."
section: "Start here"
section_order: 1
order: 5
diataxis: tutorial
status: active
owner: maintainers
last_reviewed: 2026-12-29
phase: "-"
audience: end-user
tags: [chat, conversations, attachments, dictation, history, context]
related: [chats, dictation, outputs-and-files, sessions-and-run-inspector]
---

This tutorial sends a message to your assistant, turns speech into a draft, and
adds a harmless file. Everything happens in one conversation that the app saves
and always reopens.

## Before You Start

- Complete first-run setup and open the main app.
- Under **Settings > API Keys**, select your provider and **Test**. Continue when
  it says **Works**.
- For the microphone in the message box, choose a ready provider under **Voice >
  API Keys**.
- Use a harmless example, such as planning a quiet weekend.

> [!warning] Never put a password, provider credential, access token, recovery
> code, or private key in chat or an attached file. Use only the protected
> credential fields for the service concerned.

## Send the First Message

1. Select **Dodaios** at the top of the sidebar. If the chat says **Connect an AI
   to start chatting**, select **Connect an AI** and connect one first. While the app says **Dodaios is
   starting up**, voice is still warming; typed messages may already work.

2. Enter `Create a simple three-step plan for a quiet weekend.` Press **Enter**
   or select **Send**. Use **Shift+Enter** for a new line without sending.

3. Confirm your message appears. Your pet shows what the assistant is working on,
   and the reply appears below your message.

4. Send `Make the second step suitable for rainy weather.` The assistant uses the
   conversation, so this follow-up can refer to the earlier plan.

**New chat** in the sidebar is for coding: it starts a chat with a coding agent in
one of your projects. Your assistant keeps one conversation, so when you change
the topic, say so in your message.

## Use the Microphone in the Message Box

The microphone transcribes into the box. It neither begins a voice conversation
nor sends automatically.

1. Put the caret in the message box, then select **Dictate**.
2. Speak. The words are added to the text already there while you speak.
3. Select **Stop dictation**. Review and edit the final transcript.
4. Select **Send** only when the draft says what you intend.

The button with sound waves beside the microphone is different: it starts a voice
call. Do not confuse either with system-wide **Dictation**:

| Microphone in the message box | System-wide Dictation |
|---|---|
| Started from the message box | Started from **Voice > Dictation** or a configured shortcut |
| Produces a draft here | Inserts text at the focused field in this or another app |
| Waits for you to select **Send** | Types or copies text; it never asks the assistant to answer |

System-wide Dictation can also land in the message box. It remains a draft until
sent. See [Dictate Into Any App](dictation).

## Add a File

Select the plus sign in the message box and choose a file, paste a picture, or
drag files onto the box. The file appears above your draft. Then send an
instruction such as `Summarize the attached notes in five bullets.`

Text and PDF documents are read up to a size limit; see [Chats](chats) for the
numbers. The chosen provider or a fallback may receive the message, the
extracted text, and the image. A local file is not necessarily processed
locally. See [Privacy and Local Data](privacy-and-local-data).

## Find the Conversation Again

The conversation is saved on this computer. Close the app and open it again: your
messages and the replies are still there. Select **Dodaios** in the sidebar to
return to it from any page.

Chats from before the one conversation, and archived voice calls, are in the
assistant's panel beside the conversation, under **Library > Earlier chats**. The
button at the right end of the top bar shows or hides the panel.

## Providers and Files

The model picker in the message box shows which model answers. If it fails,
another compatible configured provider may be tried. If none answers, the
conversation shows why below your message. **Retry** sends the message again, and
**Open API Keys** appears when a key or a sign-in is missing. The notice
disappears with your next message. Without an internet connection a coding agent's answer
waits, says so in the conversation, and goes on once the connection is back.

A short answer stays in the conversation. Pages and files the assistant makes for
you are under **Nodes**.

## How It Fits Together

1. The message box turns typed or dictated text into one request only after
   **Send**.
2. The assistant receives the conversation so far plus the files you attached.
   Provider fallback can change who processes that request.
3. Tools may add progress or request approval.
4. A voice call continues the same conversation and leaves a card with its recap.

## Check That It Works

1. Send `Reply only with: chat is ready.`
2. Confirm both your message and **chat is ready** appear.
3. Restart the app and confirm that both are still there.
4. Select **Dictate**, say a harmless short sentence, stop, and confirm it is an
   editable draft that is not sent until you choose **Send**.

## Troubleshooting

| What you see | What it usually means | What to do |
|---|---|---|
| The assistant's row says **Starting…** or **Offline** | The live connection is warming or unavailable | Wait for startup; if it remains offline, restart the app and check again |
| Your message appears but no reply arrives | The provider or a tool failed or timed out | Test the provider under **Settings > API Keys**, then retry one short text-only request |
| The microphone records nothing | The microphone, permission, or speech provider is unavailable | Check **Audio devices** under **Settings > Voice & wake word**, permissions, and **Voice > API Keys** |
| Dictated words appear but no answer starts | Dictation creates text; it does not send a request | Edit the draft and select **Send** |

## Next Steps

- Read [Chats](chats) for earlier chats, files, and sending several requests.
- Read [Dictate Into Any App](dictation) for shortcuts, insertion recovery,
  transcript history, and privacy choices.
- Follow [Start Your First Voice Conversation](start-your-first-voice-conversation)
  when you want a spoken exchange rather than an editable text draft.
- Use [Nodes and Files](outputs-and-files) for pages and files made for you.
