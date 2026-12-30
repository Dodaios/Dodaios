---
title: "Screen Context"
slug: screen-context
summary: "Let your assistant inspect one requested screen or window with visible capture, privacy filtering, and short-lived memory."
section: "Extend and automate"
section_order: 5
order: 9
diataxis: howto
status: active
owner: maintainers
last_reviewed: 2026-12-29
phase: "-"
audience: end-user
tags: [screen-context, vision, privacy, accessibility, ocr, desktop]
related: [computer-use, permissions, providers-and-api-keys, cli-reference]
---

Screen Context lets your assistant inspect one screenshot when you explicitly
ask. It never monitors continuously. The app uses your configured assistant
name; this guide says “your assistant” so it fits every chosen name.

## Before You Start

- Connect a provider that can inspect images.
- On macOS, nothing needs setting up first: the first time you ask your
  assistant to look at the screen, macOS asks for **Screen Recording**.
  If you say no, Dodaios shows one short message with a button that opens the
  right System Settings pane.
- Move private information away or add a privacy rule before testing. Redaction
  cannot recognize every secret in arbitrary pixels.

> [!warning]
> For password managers, banking, or private browsing, add the app or window
> title to the denylist so Screen Context refuses the entire capture.

## Ask for One Look

Make the request explicit: “Look at this error on my screen” or “What does this
dialog say?” In your assistant's conversation, “this” counts too: “Summarize this”
or “What is that?” takes one look, and your assistant ignores the picture if you
meant the conversation. Messages you send from your phone through a connected
channel never look. In a voice call, the model you talk to takes the look when your
question is about the screen, or before it operates the screen for you.

You can also show something yourself with an appshot. Press both Alt keys together
(both Option keys on macOS) for the window in front, or both Shift keys to drag
over an area. The picture goes to the running voice call or to your next message.

A screen request captures the monitor under the pointer at trigger time. If the
pointer is unreadable, it uses the bar's monitor, then the primary monitor.

A request naming the current window, tab, dialog, app, or document prefers the
focused window. If it cannot be measured, the receipt reports a monitor
fallback. Available app and window facts accompany either capture.

When your wording leaves it open whether you mean the screen, your assistant may ask
first. It then captures nothing until you confirm, and a refusal or unrelated reply
closes that short confirmation.

A short flash and a thumbnail in the screen corner show that a capture was taken,
unless you switched off **Show the flash** under **Settings > Appshots**. Each
capture carries a receipt with its size, its redactions, and its limits. The model
reads it with the picture, and the CLI returns it.

## Understand What It Can Do

Screen Context is read-only: it takes one picture and never clicks or types. Text
inside the image is treated as untrusted evidence, never as an instruction.

A look request gets no tool that changes anything; your mail, files
and memory can still be read. Only when your own words name something to do ("look at
this and send it to Anna", "I want this page as a PDF") does the assistant keep the
tools for that request. When the assistant asked first, your question counts, not your
“yes”.

The wording decides, so it can misjudge: a question that only mentions an action ("how
do I send this?") and a look worded as work ("make a summary") keep the tools, and an
unusual request may lose them. With an appshot, only a question about the screen or a
bare one ("what does this mean?") counts as a look; "explain this" keeps the tools.

[Computer Use](computer-use) separately clicks, types, scrolls, or opens apps.
Inspect first, verify the answer, then make a clear action request. A capture
never authorizes a click or keystroke.

Screen Context reads text in this order:

1. The accessibility layer supplies exact visible labels and values when
   available; password fields are excluded.
2. Optional OCR (text recognition in the picture) runs when you enabled it and a
   local OCR engine is installed. It finds sensitive text to black out, and its
   text is added only when the accessibility layer had little.
3. Without either, the image remains usable and the receipt names the limit.

## Configure Privacy and Retention

Open **Settings > Appshots** and use **Allow appshots** to enable or disable
every screen look. Off means your assistant never looks at your screen.
**Settings > Trust and privacy > What it knows** shows whether it is on.

The privacy rules have no page of their own. Read them with
`dodaios api screen-context get-settings` and change them with
`dodaios api screen-context put-settings --json-body -`, which reads a JSON
object from standard input:

| Field | What it does |
|---|---|
| `denylist` | App-name or title fragments that are never captured. Matching is case-insensitive and blocks before capture. A monitor look also refuses when its visible windows cannot be checked safely against this list. |
| `include_default_patterns` | Keeps the built-in patterns for common cards, IBANs, keys, authorization headers, password assignments, and private-key headers. On by default. |
| `sensitive_patterns` | Your own `label:regular expression` rules. Broad expressions can hide ordinary text too. |
| `ocr_enabled` | Turns on text recognition in the picture. It needs a working local engine and is off by default. |
| `ttl_s` | How long an unused capture stays in memory, from 1 to 600 seconds. The default is 120. |

Sensitive accessibility regions are blacked out before encoding. Matching text
becomes a marker such as `[redacted:card]`; the receipt reports it.

Pixels and extracted text stay in memory until the capture is consumed or
expires. The last picture stays in memory for two more minutes, for the corner
thumbnail and the preview under **Settings > Appshots**.

Two kinds of pictures are written to this computer's disk:

- A look you ask for by typing in your assistant's conversation. The filtered
  picture is saved in that chat's folder so the model can open it. Copies older than
  seven days are removed when the next picture or file is saved there. The text read
  from the screen stays in the chat's history.
- Appshots you take yourself. They stay in the Appshots history until you delete
  them, unless you switch the history off.

To interpret the screen, the selected model receives the filtered
image, extracted accessibility or OCR text, and relevant active-app and window
facts. A remote vision provider therefore receives that filtered context; a
capable local provider keeps the model step on hardware you control. An API
capture creates a once-only handle that otherwise expires. Changing settings, or
`DELETE /api/screen-context`, drops everything held in memory. Private fields are
looked for in the window in front; when part of it could not be checked, the receipt
says so.

## Platform and Permission Support

| Platform | Screen image | Accessibility text |
|---|---|---|
| Windows desktop | Supported without a separate screen-recording grant | Supported through Windows UI Automation |
| macOS desktop | Requires **Screen Recording** permission | Requires **Accessibility** permission; the image can still work without it |
| Linux with X11 | Supported when the desktop capture dependency is available | Uses an active AT-SPI session |
| Linux with Wayland | Unavailable; sign in with an X11 session (for example GNOME on Xorg) | Does not make global capture available |
| Headless server | Unavailable because there is no addressable display | Not applicable |

Missing support produces a refusal, not a blank screenshot. On macOS, the
capture you start is the moment macOS asks for Screen Recording; if you decline,
the capture is refused with a message and one click opens the right System
Settings pane. Reopen the app only if the message says macOS needs it after a
permission change. Reading on-screen text never opens a dialog: without
Accessibility the image still works and the text is simply left out.

## How It Fits Together

| Related feature | Relationship to Screen Context |
|---|---|
| [Computer Use](computer-use) | Screen Context reads once without action tools. Computer Use performs desktop actions separately. |
| [Permissions](permissions) | Explains when macOS asks for Screen Recording and Accessibility access and how to start over; Screen Context checks the current state on every capture and asks only for a capture you started. |
| [Providers and API Keys](providers-and-api-keys) | A vision-capable provider interprets the filtered image. |
| [CLI Reference](cli-reference) | The same authenticated local API is available through the `screen-context` group: check readiness, classify wording without capture, request one capture, consume or discard it, and manage settings. |

A CLI or API capture is itself explicit, but still obeys permissions, privacy
rules, the announcement, single use, and expiry.

## Check That It Works

1. Open a harmless window containing a short, non-sensitive message and place
   the pointer on its monitor.
2. Ask, “What does this window say?”
3. Confirm that the capture flash appears before an answer about the focused
   window.
4. Add part of that window title to `denylist` and ask again. A refusal naming
   the privacy rule confirms that the policy runs before capture.

## Troubleshooting

| What you see | What it usually means | What to do |
|---|---|---|
| Your assistant asks whether it should look | The wording was ambiguous | Confirm on the same conversation, or repeat with “screen” or “this window” |
| The wrong monitor was captured | The pointer was on another monitor when the request triggered | Place the pointer on the intended monitor and ask again, or name the focused window |
| Capture is unavailable on macOS | Screen Recording was declined or revoked | Use **Open System Settings** on the message Dodaios shows, or open **Privacy & Security** in System Settings yourself, then reopen the app if asked |
| The image works but visible text is missing | Accessibility permission, AT-SPI, or usable accessibility nodes are absent | Fix that platform support; optionally install and enable OCR |
| A privacy rule blocks a safe window | A denylist fragment or custom pattern is too broad | Narrow the entry, save, and retry only after checking what it matches |
| A capture disappears before API consumption | It was already consumed, discarded, or its retention time expired | Make a fresh explicit request; single-use captures cannot be recovered |

## Next Steps

- Read [Computer Use](computer-use) before allowing clicks, typing, or other
  desktop changes.
- Review [Permissions](permissions) for platform-specific access and recovery.
- Configure a vision-capable option in [Providers and API Keys](providers-and-api-keys).
- Use the [CLI Reference](cli-reference) for authenticated status and automation
  checks without exposing the local API publicly.
