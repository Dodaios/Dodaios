---
title: "Settings and Appearance"
slug: settings-and-appearance
summary: "Adjust startup, sound, keyboard shortcuts, the Dodaios Bar, overlays, and other everyday behavior."
section: "Personalize and connect"
section_order: 3
order: 4
diataxis: howto
status: active
owner: maintainers
last_reviewed: 2026-12-28
phase: "-"
audience: end-user
tags: [settings, appearance, startup, keyboard-shortcuts, jarvis-bar, sound]
related: [desktop-app-tour, audio-and-wake-word, permissions]
---

Use **Settings** to choose how Dodaios starts, sounds, looks, and responds to
keyboard shortcuts. Switches, sliders, and device choices save when you change
them, and a new shortcut saves when you let go of its keys.

Most controls update a running feature immediately. When live update is
unavailable, Dodaios saves the choice for the next compatible start.

## Before You Start

- Use the desktop app for login startup, on-screen overlays, and global voice
  shortcuts. A remote browser or headless server cannot control those parts of
  your local desktop.
- Finish or pause important work before you restart the app. Dodaios protects
  running Dodaios-Agent missions from a normal restart. Forcing a restart will
  stop them.
- Enter provider credentials only under **API Keys**. No setting on this page
  should ask for a credential in chat, voice input, or a keyboard shortcut.

## Find the Right Setting

Select your name at the bottom of the sidebar. **Settings** opens over the app
with its pages at the left. Type in **Search settings...** to jump to one
option.

| Page | What you can change | When it applies |
|---|---|---|
| **Profile** | Facts and preferences about you. See [Profile and Contacts](profile-and-contacts) | On new turns |
| **Language & app** | **Interface Language**, **Voice Recognition Language**, **Reply Language**, **Appearance**, **Launch app at login**, **Keep computer awake during runs**, **Open links**, and **Remote access** | Interface, reply, and appearance choices apply live. After changing recognition, end any running call; the next call uses the new language |
| **Notifications** | Desktop notifications, quiet hours, and approvals in Telegram or Slack | Immediately |
| **Spend** | Reports recorded usage; it configures nothing. See [Spend & Tokens](costs) | Not a setting |
| **Voice & wake word** | **Volume**, **Audio devices**, and the **Wake Word** switch | Live in running desktop voice; a newly connected device may need the next app start |
| **Keyboard shortcuts** | Call, hang up, dictation, appshots, the quick switcher, and zoom | Live with the desktop voice listener running; otherwise on the next voice start |
| **Appshots** and **Screen recording** | Capture shortcuts, sound, and recording quality | On the next capture |
| **API Keys** | Providers, live calls, and the Control Key. See [Providers and API Keys](providers-and-api-keys) | On the next request or call |
| **Computers** | Servers and virtual machines the assistant may work on | Immediately |
| The page with your assistant's name | Its character, your instructions, initiative, and memory files. See [Instructions and Persona](instructions-and-persona) | On the next reply |
| **Memory** | Opens the Memory page outside Settings | Not a setting |
| **Trust and privacy** | What runs without asking, stored credentials, and the activity log | Immediately |
| **Plugins** | Connected services. See [Plugins](plugins) | Immediately |

Read [Languages and Voices](languages-and-voices) before changing several
language controls at once. Read [Audio Devices and Wake Word](audio-and-wake-word)
for the complete microphone and wake setup.

### Settings Without a Page

Some options run on a default and have no control in Settings. Ask your
assistant to change one, or use `dodaios config set <path> <value> --yes` in a
terminal. The assistant asks you to confirm the change unless the permission mode
in use lets it run.

| Option | Path | Default |
|---|---|---|
| On-screen display during voice: `jarvis_bar`, `voice_orb`, or `none` | `ui.orb_style` | `jarvis_bar` |
| Keep the Bar visible while idle | `ui.bar_persistent` | `true` |
| Short sound effects, such as the ring while a call connects | `ui.sound_effects` | `true` |
| Turn down other audio during a voice session | `ducking.enabled` | `false` |
| Pause in a call before your turn is taken, in milliseconds; `0` keeps the provider's own turn detection | `speech.vad_silence_ms` | `0` |

`dodaios config list` shows every path of this kind and whether it needs a
restart.

### Realtime Voice and Providers

Every voice call runs on a realtime speech-to-speech provider, chosen in one
place: **API Keys & Providers > Live calls**. The providers include OpenAI
GPT-Live (with an OpenAI key or on a ChatGPT subscription), Gemini Live,
Vertex AI Live, and xAI Grok Live. The choice saves immediately; an active
desktop call reconnects when it changes, otherwise the next call uses it. The
model and speaking voice are configured on the same tab, see
[Providers and API Keys](providers-and-api-keys).

Dodaios skips a realtime provider that has no usable credential and opens the
call on another one that is ready. If none is ready, a call does not start: it
ends and says that no realtime voice provider is ready. During a call, the
status at the top of the tab names the provider and model it uses.

## Start Dodaios When You Sign In

1. Under **Settings > Language & app**, turn on **Launch app at login**.
2. Wait for the success message. Dodaios creates the appropriate login entry for
   the current operating system without requiring an app restart.
3. On Windows, accept the one-time permission prompt if it appears. This lets
   Dodaios create a scheduled login task for fast startup.
4. If that attempt falls back to a startup shortcut, **Enable instant start**
   appears. Select it to retry the permission prompt. If you decline, Dodaios
   still starts through the shortcut, but Windows may delay it on a busy
   machine.

macOS and Linux use their native desktop-login mechanisms. On a headless host,
the switch is disabled because there is no graphical login session to start
into. Use the host's service setup instead of expecting the desktop toggle to
work there.

## Choose the Bar or Overlay

`ui.orb_style` has three values:

| Value | What you see | Important limit |
|---|---|---|
| `jarvis_bar` (default) | A slim status bar for idle, listening, thinking, and speaking states | Available on a supported graphical desktop |
| `voice_orb` | An on-screen orb during voice activity | Available on a supported graphical desktop; changing from another visible style normally needs a restart |
| `none` | No on-screen voice surface | Hiding the current surface can usually apply live |

On a machine without a graphical display, Dodaios saves the style for a later
desktop start but cannot show it immediately.

Turning down other audio works differently per system. Windows handles
application audio sessions. macOS currently handles Apple Music and Spotify and
may ask for Automation access. Linux and headless hosts save the choice but do
not currently mute other applications. Turning sound effects off does not mute
Dodaios's spoken replies.

## Set Voice Keyboard Shortcuts

Open **Settings > Keyboard shortcuts**. The list holds every shortcut of the
app, including **Start a call with your assistant** (F3+F4 by default) and
**End the call** (F1+F2 by default). The field at the top shows what any
combination you press already does.

1. Select the pencil beside the shortcut you want to change.
2. Select **Record**, hold the complete combination, and let go of every key. It
   saves itself. You can also select the keys on the on-screen keyboard and then
   **Stop**.
3. Read the message under the row. A combination another action already uses is
   refused. Others, such as modifier keys alone or a key you also type with, are
   accepted with a note about what else will trigger them.
4. If Dodaios shows a restart message, restart after important work has
   finished; otherwise the running voice listener is already updated.
   On a Mac, the first save is the moment macOS asks for Input Monitoring, which
   lets a shortcut work while another app is in front; Clear never asks.

Press **Escape** while recording to keep the previous combination. **Reset to
default** restores the shipped keys, and **Clear** removes the shortcut.

You can complete this flow without a mouse. Use Tab to reach **Record** or
**Clear**, press Enter or Space to activate a button, enter the combination, and
press Escape to cancel recording.

## How It Fits Together

1. You change a control in **Settings**. The desktop interface sends that
   single choice to this Dodaios installation and shows the result.
2. For a connected control, Dodaios tries to store the choice for future starts
   and asks the running feature to adopt it.
3. [Audio Devices and Wake Word](audio-and-wake-word) supplies the local
   microphone, speaker, activation phrase, and spoken-language setting. Voice
   keybinds provide another way to start the desktop voice path.
4. [Languages and Voices](languages-and-voices) controls recognition and reply
   language. Local Volume and Audio device
   controls cover desktop voice, while a browser-owned call uses the browser's
   audio devices and volume.
5. [Permissions](permissions) decides whether macOS allows microphone input,
   global shortcuts, Keychain storage, screen capture, and computer control. A
   saved preference cannot override an operating-system denial.
6. [Providers and API Keys](providers-and-api-keys) supplies the credential,
   model, and voice for the realtime provider.
7. If a live capability is unavailable, Dodaios keeps a saved preference for the
   next compatible start. Platform-specific features can remain unavailable
   without stopping Chats or other text-based work.

## Check That It Works

Under **Settings > Language & app**, switch **Appearance** between **Dark** and
**Light**. The app changes at once. Reopen it and confirm that the choice is
still there.

For a shortcut check, record an unused combination for **Start a call with your
assistant**. Press and release it, then confirm that a call starts listening.
Use the shortcut for **End the call** and confirm that Dodaios returns to idle.

## Troubleshooting

| What you see | What it usually means | What to do |
|---|---|---|
| A changed display style does not appear | The new surface cannot be created safely during the current run | Finish active missions, restart the app, and check the chosen style after it returns |
| Restart is refused | One or more Dodaios-Agent missions are still running | Wait for them to finish; force only if stopping them is acceptable |
| **Launch app at login** is unavailable | The current host has no supported graphical login session | Use the desktop app on a supported host; a headless system needs its own service setup |
| A call ends at once and says no realtime voice provider is ready | No realtime provider has a usable credential | Connect a realtime provider, such as GPT-Live, Gemini Live, or xAI Grok Live, under **API Keys & Providers > Live calls** |
| Music keeps playing after you enable muting | The platform backend is unavailable, macOS Automation access was denied, or the media app is unsupported | Accept the macOS Automation prompt when offered. On Linux or for unsupported players, use the operating system or media app controls |
| A recorded shortcut is not saved | Another action already uses exactly this combination, or it holds no usable key | Follow the message under the row, then choose a distinct combination |
| A macOS feature remains blocked | The operating system has not granted the required access, or the new grant needs an app restart | Use the button on the short message Dodaios shows (**Open System Settings**, **Ask macOS now**, or **Quit and reopen**); [App Permissions](permissions) explains how to start over |
| A change works now but returns after restart | The live update succeeded, but the saved preference could not be written | Try the control again, then use [Troubleshooting](troubleshooting) if it still does not survive a restart |

## Next Steps

- Use [Providers and API Keys](providers-and-api-keys) to connect and choose a
  Realtime provider, model, and speaking voice.
- Use [Audio Devices and Wake Word](audio-and-wake-word) to set up the
  microphone, speaker, activation phrase, and wake self-test.
- Read [Permissions](permissions) before enabling microphone or computer-control
  features that depend on operating-system approval.
- Open [Languages and Voices](languages-and-voices) to choose interface,
  recognition, reply, and speaking-voice behavior separately.
