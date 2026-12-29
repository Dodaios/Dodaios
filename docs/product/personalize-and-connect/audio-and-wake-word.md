---
title: "Audio Devices and Wake Word"
slug: audio-and-wake-word
summary: "Choose a microphone and speaker, enable offline detection of Dodaios and check the microphone level."
section: "Personalize and connect"
section_order: 3
order: 2
diataxis: howto
status: active
owner: maintainers
last_reviewed: 2026-12-28
phase: "-"
audience: end-user
tags: [audio, microphone, speaker, wake-word, voice, realtime]
related: [voice-conversations, speech-dictionary, permissions, troubleshooting]
---

Choose which microphone hears you, where replies play and how you start a
conversation. The desktop app includes a small offline model for **Dodaios**.
Listening is off on new installs. A connected microphone and permission to use
it are required only when you use a voice feature.

## Choose and Test Audio Devices

1. Open **Settings > Voice & wake word** and find **Audio devices**.
2. Keep **Voice output** and **Microphone** on **Automatic (recommended)** when
   possible. Automatic prefers a practical headset or microphone and adapts as
   devices appear or disappear.
3. Choose a named device when you need a fixed route, such as a USB microphone
   for input and desktop speakers for output. The selection saves immediately.
4. Select **Rescan devices** after connecting something that is missing. If the
   app says the change applies on the next start, restart before testing.
5. Use **Check model and microphone** to check that the host can hear a useful microphone
   level. Then test the actual selected route by saying the phrase end to end.
6. Test the speaker: ask one short question in a call and listen for the reply.

A disconnected named device remains saved. While it is absent, the audio
resolver can use an automatic fallback; reconnect it or select Automatic if
the route remains wrong.

The device pickers control audio on the computer running the native desktop
voice. A call started in a browser uses that browser device's permission and
operating-system routing instead.

## Choose Wake, Call, or Dictation

| Start method | What it does | Important difference |
|---|---|---|
| **Wake word** | Say **Dodaios** to start a voice conversation | The desktop app monitors the microphone locally while idle if you enable it |
| **Call shortcut** | A key combination opens the same voice conversation without spoken activation | Works when wake activation is off or unavailable; the shipped default is F3+F4 |
| **Dictation** | A shortcut or button turns speech into text at the cursor | It does not ask the assistant to answer or act |

Change Call and the dictation shortcuts under **Settings > Keyboard
shortcuts**; see [Dictate Into Any App](dictation).

Dictation owns the microphone while it runs, so wake and Call activation pause.
If a conversation is still open when you start Dictation, a call whose audio runs
in the app window, such as GPT-Live, stays open. It does not hear the dictated
words and listens again once the text is delivered. Any other call ends first, so
that Dictation gets the microphone.

## Enable the Wake Word

1. Open **Settings > Voice & wake word** and turn on **Listen for “Dodaios”**.
2. Allow microphone access if your operating system asks.
3. Select **Check model and microphone** and speak at your normal volume.
   This checks the installed model and microphone level. To test recognition,
   wait until the app is ready and say **Dodaios**.
4. To stop listening while idle, turn the switch off. The Call shortcut
   remains available.

An upgrade keeps the previous on/off setting. The only wake word is now
**Dodaios**, even if you previously chose a different name or a custom model.
The app ignores old wake files and does not download replacements. The wake
word works independently of the display and transcription languages.

## Privacy and Reliability

The detector processes audio in memory on your computer. It does not record
training clips, upload wake audio for confirmation or need an account. After
activation, your chosen voice and conversation providers may process requests
online. Use the shortcut if you prefer to avoid continuous microphone access.

The model was tested with synthetic voices. Real accents, microphone distance,
music and background speech may affect accuracy. Try speaking clearly near the
microphone. If a conversation starts by mistake, end it with the Hang Up shortcut.

## Operating-System and Remote Limits

- Windows, macOS, and Linux can use local wake detection when desktop audio and
  compatible packages are available.
- macOS requires Microphone permission; global shortcuts also require Input
  Monitoring, which macOS asks for when you save a shortcut.
- Linux global shortcuts need a supported X11 hotkey backend. Wayland normally
  blocks them, so use wake activation or an in-app control.
- A headless host has no native wake listener, Call shortcut, Dictation target,
  or local speaker route. Its text features remain available.
- A remote browser can use its own microphone for a call over localhost or a
  properly secured HTTPS connection. The host's Audio device pickers do not
  choose that remote microphone or speaker.

## How It Fits Together

1. The selected microphone supplies wake, Call, conversation, or Dictation
   audio, one owner at a time.
2. Wake or Call opens a conversation; Dictation opens a transcription-only
   lane instead.
3. The included detector checks for Dodaios locally.
4. The selected realtime provider handles the spoken request after activation.
5. Desktop calls reply through the selected output device; a browser call uses
   the browser's audio route.

## Check That It Works

1. Choose Automatic or the intended microphone and output.
2. Enable wake detection and check the microphone level.
3. Say **Dodaios** from **Ready**.
4. Confirm **Listening**, ask one short question, and hear the reply from the
   intended output.
5. End the call, use the Call shortcut once, then test Dictation separately.

## Troubleshooting

| What you see | Likely cause | What to do |
|---|---|---|
| No audio devices | Hardware, permission, or audio backend is unavailable | Connect a device, review OS audio settings, and select **Rescan devices** |
| Saved device is absent | The named device is disconnected | Reconnect it or choose Automatic |
| Self-test says quiet or no microphone | Wrong input, low gain, or blocked permission | Check the microphone and [Permissions](permissions), then retry |
| Missing or damaged model | Incomplete installation | Use the Call shortcut and repair the app installation |
| Microphone test passes but activation fails | The room or pronunciation affected detection | Check the switch and speak clearly closer to the microphone |
| Call shortcut does nothing | Shortcut permission/backend is unavailable or the binding conflicts | Record another key; on Wayland or headless systems use an available in-app control |

For persistent voice or provider failures, continue with
[Troubleshooting](troubleshooting).

## Next Steps

- Read [Voice Conversations](voice-conversations) for realtime providers and calls.
- Set up [Dictation](dictation) for speech-to-text without an assistant reply.
- Use [Local AI Providers](local-ai-providers) to see which speech parts can
  stay local.
- Review [Permissions](permissions) when capture or shortcuts are blocked.
