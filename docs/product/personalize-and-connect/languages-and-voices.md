---
title: "Languages and Voices"
slug: languages-and-voices
summary: Choose reply language, speech language, and speaking voice while keeping every layer of a conversation consistent.
section: "Personalize and connect"
section_order: 3
order: 3
diataxis: howto
status: active
owner: maintainers
last_reviewed: 2026-12-28
phase: "-"
audience: end-user
tags: [languages, voice, speech, settings]
related: [voice-conversations, providers-and-api-keys, audio-and-wake-word]
---

The interface, replies, speech recognition, dictation, and speaking voice are
separate choices.

## Before You Start

Voice conversations need a microphone and a ready realtime voice provider.
Enter credentials only in **API Keys & Providers**, never in chat or speech.

## Understand the Language Settings

| Choice | Where it lives | What it changes |
|---|---|---|
| **Interface Language** | **Settings > Language & app** | Labels, buttons, and other app text |
| **Voice Recognition Language** | **Settings > Language & app** | How normal spoken assistant turns are transcribed |
| **Reply Language** | **Settings > Language & app** | Answers, acknowledgements, status messages, action readbacks, and spoken output |
| **Spoken language** | **Voice > Language** | Speech inserted into another app or the assistant's text box |
| **Target language** | **Voice > Language** | The fixed language in which translated dictation is delivered |
| Call voice | **Settings > API Keys > Live calls**, below the selected provider, or the **Voice settings** gear in the call window | The sound of a call, not its words |
| Read-aloud voice | No page; ask your assistant, for example "switch the voice to ElevenLabs" | The voice that reads answers aloud and speaks notices outside calls |

Interface Language supports English, German, Spanish, Simplified Chinese, and
European Portuguese. The first-run setup window offers the same five choices in
its top corner. Reply Language supports English, German, Spanish, and European
Portuguese equally, and French for answers and speech. Fixed notices, such as
errors and confirmations, are not translated into French and stay in English.
Recognition and Dictation offer Automatic plus a much wider language list. A
provider may support fewer languages than the app lists.

The bundled wake model listens for Dodaios in every language.
See [Audio Devices and Wake Word](audio-and-wake-word).

## Choose Interface and Reply Language

1. Open **Settings > Language & app**.
2. Choose an **Interface Language**. The open app changes immediately.
3. Under **Reply Language**, choose **Automatic** or pin English, German,
   Spanish, European Portuguese, or French.

A reply pin wins for every new turn and keeps acknowledgements, errors, action
readbacks, and speech aligned with the answer.

In **Automatic**, a one- or two-word interjection keeps the established
conversation language. A complete turn can switch to another supported reply
language. Ambiguous speech can use the recognition tag; with no usable signal
or history, the fallback is English.

Names, commands, and code terms may keep their original form.

## Choose Recognition and Dictation Language

For normal voice conversations, start **Voice Recognition Language** on
**Automatic**. Pin one language only after repeated wrong detection.

Dictation is independent. Open **Voice > Language** and choose the **Spoken
language**:

- Keep **Detect automatically** when you use multiple languages.
- Pin one language only when detection repeatedly fails; other languages can
  become less accurate.
- **Clean up wording** lets a small text model repair punctuation and wording. It
  is on by default. **Automatic** under **Provider** uses an available family; a
  pin uses only that family.
- Turn on **Always write in one language** to deliver every dictation in one
  **Target language**. It is off by default and shares the wording model call.

Wording and translation may send text to their provider. If no provider
answers, it times out, or the result changes too much, the raw transcript is
delivered and remains visible in history. With local recognition, Automatic
wording avoids silently choosing cloud processing; selecting a cloud family
opts in. A local provider such as Ollama can keep the pass on-device.

If source and target are pinned to the same language, nothing is translated.
Read [Dictate Into Any App](dictation) for history and recovery.

## Choose the Call Voice and the Read-Aloud Voice

There are two kinds of voice:

| Voice | Where you pick it | Where you hear it |
|---|---|---|
| Call voice | **Settings > API Keys > Live calls**, on the realtime provider you use for calls, such as GPT-Live, Gemini Live, or xAI Grok Live | Every voice conversation |
| Read-aloud voice | Ask your assistant to switch it | Answers read aloud and spoken notices outside a call |

For a call, choose a model and voice below the selected provider. During a call,
the gear in the call window lists the voices as well. Catalogs are
provider-specific. **xAI Grok Live**, for example, offers the models
`grok-voice-latest` (default) and `grok-voice-3.0` and voices such as Eve
(default), Ara, Leo, Rex, and Sal. **Provider default** clears an explicit
voice pin and cannot be previewed. If the call moves to another realtime
provider, the exact sound can change.

The app currently has no page for the read-aloud voice. Asking your assistant
switches the text-to-speech provider without a restart; the provider needs a
saved key. Where **Preview voice** is offered, listening does not save the voice.

### Use Local Piper Voices

**Piper (on this machine)** is a keyless read-aloud voice. Installing it
downloads about 340 MB: one voice each for English, German, Spanish, European
Portuguese, and French. Piper selects the voice matching each reply; text and speech stay
on-device.

Piper runs on CPU, may sound less natural than cloud speech, and is not a call
voice. A missing language voice can cause the wrong accent. See
[Use Local AI Providers](local-ai-providers).

## Know When Changes Apply

| Change | When it applies |
|---|---|
| Interface language | Immediately in every open client |
| Reply language | On new turns; an active call reconnects |
| Recognition language | End and start the current call |
| Dictation language, wording, or translation | The next dictation; no app restart |
| Read-aloud provider, model, or voice | The next spoken output when live switching succeeds; otherwise after an app restart |
| Realtime provider, model, or voice | The active call reconnects; otherwise the next call |

A running turn may finish with its old setting. Restart only when live switching
did not apply; a restart interrupts live terminal panes before they reattach.

## How It Fits Together

1. Recognition creates a transcript; Dictation has its own setting.
2. The reply resolver applies a pin or follows the conversation language.
3. The realtime provider speaks the call in that language; the read-aloud
   voice uses it outside calls.
4. Voice selection changes sound, never reply policy.

## Check That It Works

1. Set the interface to English and pin replies to Spanish.
2. Ask in English. Labels should stay English while answer and speech are
   Spanish.
3. Return replies to **Automatic**, dictate a test, and inspect its history.

## Troubleshooting

| What you see | What to do |
|---|---|
| The interface changed but replies did not | Change **Reply Language**, not Interface Language |
| Speech is transcribed in the wrong language | Pin **Voice Recognition Language**, then start a new call |
| Dictation is wrong while voice chat is correct | Change **Voice > Language**; it is independent of normal recognition |
| Translation returns the spoken language | Check that translation is on, the target differs from a pinned source, and the wording provider test succeeds; failures return raw text |
| A short turn does not change reply language | Use a complete sentence or temporarily pin Reply Language |
| A voice is missing | Check the selected provider; catalogs do not transfer between providers |
| Piper is silent or has the wrong accent | The voice for that language is not installed, or another read-aloud voice is selected |
| A call reconnects | A language, provider, model, or voice setting changed at session level; test the next turn |

## Next Steps

- Read [Voice Conversations](voice-conversations) for realtime providers and calls.
- Read [Dictate Into Any App](dictation) for shortcuts, delivery, and history.
- Read [Use Local AI Providers](local-ai-providers) for offline speech options.
- Read [Providers and API Keys](providers-and-api-keys) for setup and fallback.
