---
title: "Complete First-Run Setup"
slug: first-run-setup
summary: "Connect an AI in the setup window, choose how you start a call, and let your pet show you around the app."
section: "Start here"
section_order: 1
order: 3
diataxis: tutorial
status: active
owner: maintainers
last_reviewed: 2026-12-28
phase: "-"
audience: end-user
tags: [setup, onboarding, tour, language, permissions, microphone, wake-word, providers]
related: [providers-and-api-keys, audio-and-wake-word, permissions, start-your-first-chat]
---

First-run setup opens as a window over the dimmed app. It has three steps:
**Name**, **Connect**, and **Voice**. A short tour follows, in which your pet
walks through the real app and explains each part in a speech bubble.

## Before You Start

- Open the installed desktop app. The first launch may take several seconds.
- Have a subscription sign-in or one API key ready (an OpenAI or Google Gemini
  key is the shortest path), or let setup install a free local model.
- On macOS, launch the installed app from its application bundle; permissions
  belong to that exact app identity. Setup does not ask for any of them.

> [!warning] Paste a provider credential only into the masked key field in the
> setup window or on the **API Keys** page. Never paste one into chat, speak it,
> add it to configuration, or include it in a screenshot.

## Complete the Setup

The numbered steps at the top of the window show where you are. Select a
finished step or **Back** to return to it. The language buttons at the top
right switch the interface at once: English, German, Spanish, Simplified
Chinese, or European Portuguese. If the window reloads, setup reopens on the
step you were on.

### 1. Name

The assistant is called **Dodaios**, and that is also the word that starts a
conversation. There is nothing to agree to. Select **Continue**.

### 2. Connect your AI

Every row is one provider: Claude, OpenAI, Google Gemini, xAI Grok, and Devin.
Providers that only take a key are under **More providers**.

- **Use subscription** signs in with a plan you already pay for. A sign-in
  page opens; the row changes to **Ready** when it is done. If the provider's
  command-line tool is missing, the row shows the command that installs it and
  **Check again**.
- **Add API key** opens a masked key field in the row. Setup switches the key on
  right away. An **OpenAI** or **Gemini** key also brings live voice; any other
  key becomes the Brain when none is active yet.
- **Use a free local model** needs no account: **Download and use** installs
  Ollama if needed and downloads a model that fits this computer.

**Continue** moves on once something is connected. Until then the button says
**Skip for now**; chat and voice stay off until a provider is connected.

### 3. Choose how you talk

- Pick the realtime provider for calls. An account you already connected is
  offered when that provider supports it.
- Turn listening for **Dodaios** on, or leave it off. The wake model runs on
  this computer. On macOS, turning listening on requests microphone access.
- **Call shortcut** shows the keys that start a call, F3+F4 by default. Click
  them to record your own. On macOS a global shortcut may also require Input
  Monitoring to work while another app is in front.
- **Start at login** appears where the system supports it.

**Show me around** starts the tour.

## Take the Tour

The tour follows setup straight away. It dims the window, lights up one part of
the real interface at a time, and the pet explains it: the chat, voice, the
Agentic IDE, plugins, and the wake word setting.

- **Next** and **Back**, or the arrow keys, move through it.
- The tour navigates by itself where needed and ends in the chat. It never
  starts a call or any work for you.
- **Skip** ends it at any point; **Let's go** on the last stop finishes it.
- When the tour ends (or is skipped), setup is saved and the app restarts once,
  which takes about ten seconds, so every choice takes effect together.

## Recover a Skipped or Deferred Choice

- Change the interface and reply languages under **Settings > Language & app**.
- Connect and test models under **Settings > API Keys**; the same page connects
  coding agents by key or subscription.
- Repair macOS access in **System Settings > Privacy & Security**; when a feature
  you started needs a permission, Dodaios shows one short message with a
  button that opens it. [App Permissions](permissions) explains how to start over.
- Turn listening on or off under **Settings > Voice & wake word**. Change the Call
  shortcut under **Settings > Keyboard shortcuts**.
- Change login startup under **Settings > Language & app** where supported.
- To see the whole guide again, quit the app and run
  `dodaios --reset-onboarding` in a terminal. The next start shows it.

## How It Fits Together

1. Nothing asks for consent: neither the installer nor setup.
2. The setup window saves to the same settings as the pages the app has for
   them later, so everything can be changed there.
3. One key is enough to start. A starter plan points live voice and its
   thinking model at the same key; any other single Brain key works too.
4. The bundled local model detects **Dodaios**. The Call shortcut works
   with listening switched off.
5. Permissions allow an operating-system capability; they do not approve a
   later Computer Use action or bypass its safety check.
6. Setup and tour run as one flow; one restart after the tour applies every
   choice.

## Check That It Works

1. After the tour, confirm the app restarts and reopens on the home screen.
2. Open **Settings > API Keys**, choose your provider, select **Test**, and look
   for **Works**.
3. Send a harmless message in the chat. Confirm a reply arrives.
4. For voice, press the Call shortcut or say your wake word.

On a headless system there is no restart; verify text chat or the Control API.
Desktop-only features report their limits rather than prevent startup.

## Troubleshooting

| What you see | What it usually means | What to do |
|---|---|---|
| The Connect step still says **Skip for now** | No sign-in finished and no key was saved yet | Read the line under the key field, fix the key, or skip and connect a provider later |
| A card on the API Keys page reports a failing key | The provider refused the key or the account has no credit | Fix the account at the provider, or save a key from another provider |
| Microphone test reports quiet, missing, or blocked | The input has no usable signal | Check OS access and **Audio devices** under **Settings > Voice & wake word** |
| Saying Dodaios has no effect | The switch is off or the microphone is quiet | Use the Call shortcut and run **Check model and microphone** in **Settings > Voice & wake word** |
| The tour does not appear | The tour was already seen | Run `dodaios --reset-onboarding` and start the app again |
| App does not reopen | The restart could not start a fresh process | Open the app; setup was already saved |
| First-run setup returns every launch | The completion state is not read from the same writable data location | Follow [Troubleshooting](troubleshooting) for data-directory and version checks |

## Next Steps

- Follow [Start Your First Chat](start-your-first-chat) for a safe first test.
- Read [Providers and API Keys](providers-and-api-keys) before connecting a
  cloud account or changing fallbacks.
- Read [Local AI Providers](local-ai-providers) for Ollama setup and limits.
- Use [Audio and Wake Word](audio-and-wake-word) to set up the microphone,
  activation and shortcuts.
- Review [Permissions](permissions) before enabling Computer Use or global
  shortcuts on a new operating system.
