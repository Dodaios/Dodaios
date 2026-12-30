---
title: "Start Your First Voice Conversation"
slug: start-your-first-voice-conversation
summary: "Start a voice conversation, follow each listening and reply state, and end the call safely on desktop or in the browser."
section: "Start here"
section_order: 1
order: 6
diataxis: tutorial
status: active
owner: maintainers
last_reviewed: 2026-12-28
phase: "-"
audience: end-user
tags: [voice, microphone, wake-word, keyboard-shortcut, realtime, dictation, tutorial]
related: [voice-conversations, audio-and-wake-word, dictation, languages-and-voices]
---

A voice conversation lets you speak naturally, hear the answer, and continue
with follow-up questions. You can begin with your wake phrase, the Call
shortcut, or the idle Dodaios Bar.

The wake word is **Dodaios**. Turn listening on under **Settings > Voice & wake
word** or keep using the Call shortcut without a continuous microphone listener.

This is different from [Dictation](dictation), which inserts spoken words as
text without asking the Brain or speaking a reply.

## Before You Start

- Open the desktop app and wait until **Voice starting…** beside **Dodaios** in
  the sidebar disappears and the dot on its face is green.
- Connect a microphone and speaker or headset, then check both under **Settings >
  Voice & wake word**.
- On macOS, allow **Microphone** access. The Call shortcut also requires
  Input Monitoring access, which macOS asks for when you save a shortcut. Review
  [Permissions](permissions) if the app reports that access is missing.
- Under **Settings > API Keys > Live calls**, set up one realtime voice
  provider, such as OpenAI GPT-Live, GPT-Live on your ChatGPT subscription,
  Gemini Live, or xAI Grok Live. Every call runs on it.

> [!warning] Never speak a password, API key, recovery code, or other secret.
> Enter credentials only in **API Keys & Providers**.

## Start Your First Conversation

### 1. Confirm that voice is ready

Look at the **Dodaios** row in the sidebar. A spinner and **Voice starting…** mean
that voice is still warming; a green dot means it is ready. If you use the wake
word, run **Check model and microphone** under **Settings > Voice & wake word**
once to check the local detector and the microphone.

### 2. Start listening

Choose one method:

- **Wake word:** Say **Dodaios**, wait for **Listening**, then speak.
  Wake detection opens the session; it does not interpret the request.
- **Call shortcut:** Press the configured keys once. Call also works when wake
  activation is off; it is not push-to-talk.
- **Dodaios Bar:** Select the body of the idle bar.
- **In the app:** Select the button with sound waves in the message box, or
  **Call** in the assistant's panel.

The Call shortcut is F3+F4 and the shortcut that ends a call is F1+F2 unless you
changed them. Change both under **Settings > Keyboard shortcuts**. On Wayland,
use wake or an in-app control if global shortcuts are unavailable.

Headless installs have no native audio controls. From a browser on localhost
or HTTPS, use **Start Realtime Voice** when offered and allow the microphone.

### 3. Ask a short question

Wait for **Listening**, then ask a short question at normal volume. A call you
start with the shortcut, the button or the bar rings softly while it
connects, unless sound effects are turned off. There is no spoken greeting.

Calls start in **Bypass**: when you ask for an action, the assistant does not ask
back, even before it pays, deletes for good, or writes to someone new. To be
asked first, set **App actions** to **Ask** under **Settings > Trust and privacy >
Without asking**. See [Safety and Approvals](safety-and-approvals).

### 4. Follow the conversation states

The default conversation flow is:

**Ready → Listening → Thinking → Speaking → Listening**

| Status | What it means | What to do |
|---|---|---|
| **Ready** | No call is open | Start when you want |
| **Listening** | The microphone is accepting this turn | Speak a request or follow-up |
| **Thinking** | The assistant is answering or acting | Wait for the result |
| **Speaking** | A reply or progress update is playing | Listen, interrupt, or hang up |
| **Error** | The voice path could not continue | End the call and follow the reported fix |

After an answer, the normal setting returns to **Listening** for a follow-up.

## Choose a Realtime Provider

Every call runs on one realtime provider: one live model listens and answers
in the same audio stream. Pick it in the **Realtime model** list under **Settings >
API Keys > Live calls**; during a call, the status at the top of that tab shows
what the call uses.

| Provider | What it needs |
|---|---|
| **OpenAI GPT-Live** | An OpenAI API key |
| **OpenAI GPT-Live** with **Access** set to **Subscription** | A ChatGPT sign-in (experimental) |
| **Gemini Live** or **Vertex AI Live** | A Gemini API key or personal Google AI subscription (Gemini Live), or a Vertex AI credential |
| **xAI Grok Live** | Your xAI API key, the same one the xAI Grok Brain uses; billed per minute on your xAI account |

Wake detection stays local and separate. Some tools remain unavailable in a
live call; [Voice Conversations](voice-conversations) explains how actions are
handed to the regular planner.

If the selected provider has no usable key, another ready realtime provider takes
the call. If a provider refuses the call, the call ends and says why. Once an action has
started, the call may end instead of replaying it twice.

## Voice Conversation or Dictation?

| Use | Result | Control |
|---|---|---|
| **Voice conversation** | The assistant can answer or act aloud | Wake, Call, or the Dodaios Bar; finish by hanging up |
| **Dictation** | Speech is inserted as text without a reply | Separate Dictation controls |

## End or Cancel the Conversation

Use any one of these controls:

- Say **hang up** or **end the call**.
- Press the shortcut for **End the call**.
- Hover over the active Dodaios Bar and select its visible **X** precisely.

Hanging up closes the microphone, stops spoken output, and cancels the active turn
or Computer Use action. A longer background agent mission may continue; check
the conversation if you started one.

## How It Fits Together

1. [Audio and Wake Word](audio-and-wake-word) supplies devices and optional
   local activation; Call or the Bar can open the same session.
2. The selected realtime provider handles one live stream.
3. One language choice controls the answer and voice. A pinned reply language
   wins; **Auto** keeps short interjections in context and can switch after a
   substantive turn. See [Languages and Voices](languages-and-voices).
4. Dictation shares the microphone and uses its own Voice Input provider, but
   stops before the assistant and spoken reply. If voice is unavailable, you can
   still type.

## Check That It Works

Start one call with your wake phrase, Call shortcut, or the idle Dodaios Bar.
Ask a short question and watch the status move from **Listening** to
**Thinking** or **Speaking**. You should hear the answer and then see
**Listening** again. Hang up and confirm that the call window closes.

## Troubleshooting

| What you see | What it usually means | What to do |
|---|---|---|
| **Voice starting…** never becomes **Ready**, or **Error** appears | Voice is warming, or audio/provider setup is unavailable | Wait briefly; review **Audio devices** under **Settings > Voice & wake word**, [Permissions](permissions), and **Settings > API Keys > Live calls** |
| Saying Dodaios has no effect | Listening is off or input is quiet | Run **Check model and microphone** and use Call or the Bar meanwhile |
| The Call shortcut does nothing | The binding is cleared or global shortcuts are blocked | Review **Settings > Keyboard shortcuts**; check macOS permissions or use an in-app control on Wayland |
| **Listening** captures nothing, or **Speaking** is silent | The selected device is wrong, muted, or quiet | Check both selectors and operating-system levels |
| The call ends at once and says no realtime voice provider is ready | No realtime provider has a usable key or sign-in | Set up or test a provider under **Settings > API Keys > Live calls** |
| Browser voice is unavailable | The page is not localhost/HTTPS, or microphone access is blocked | Use a secure address, grant access, and retry |

## Next Steps

- Read [Voice Conversations](voice-conversations) for follow-up turns,
  interruptions, tools, and fallback behavior.
- Read [Audio and Wake Word](audio-and-wake-word) to tune devices and local
  activation.
- Read [Dictation](dictation) when you want speech inserted as text without an
  assistant reply.
- Read [Languages and Voices](languages-and-voices) to choose recognition and
  reply languages or the voice you hear.
