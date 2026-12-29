---
title: "Dodaios Board"
slug: jarvis-board
summary: "Explore personal activity, achievements, and optional sharing, including what data leaves the device."
section: "Knowledge and sharing"
section_order: 4
order: 3
diataxis: explanation
status: active
owner: maintainers
last_reviewed: 2026-12-28
phase: "-"
audience: end-user
tags: [board, activity, achievements, sharing, privacy]
related: [profile-and-contacts, socials-and-feedback, privacy-and-local-data]
---

Dodaios Board gives you a local overview of how you work with Dodaios:
dictation, voice sessions, chats, coding agents, and streaks. The desktop view
is a statistics dashboard with an image exporter. Achievements and the AI
profile exist beside it, but the view does not show them.

Opening **Board** does not publish anything. The AI profile is the one Board
service that can contact a configured brain provider, as explained below.

> [!info] The Board view shows local statistics and creates shareable images.
> Achievement history, the AI profile, and detailed tool charts are not
> displayed there. There is no pairing, friend list, or shared feed.

## Read the Board

1. Open the quick switcher with **Ctrl+Space** (**Option+Space** on macOS),
   type `Board`, and press **Enter**. The values load from the Dodaios server
   running on your device.
2. Wait for the placeholders to clear. While the view stays open, Dodaios
   checks for newer recorded activity every 30 seconds.
3. Switch between the **Usage**, **Agents**, and **Rhythm** tabs. The Board
   remembers the tab you used last.

| Tab | What it shows | Important limit |
|---|---|---|
| **Usage** | **Words per minute** and **Hours saved by speaking** for dictation, **Words you gave** your assistant, **How you use** it, and your day streak with a calendar | The speed and time-saved figures compare dictation with typing at 40 words per minute. |
| **Agents** | **Coding agents** on this computer with sessions, turns, and tokens, plus **Chats** and the tools used during voice turns | Coding-agent numbers come from the transcripts those command-line tools keep on this computer. |
| **Rhythm** | **When you work** by weekday and hour, **Words per week** for the last 26 weeks, and **Records** | An empty slot means nothing was recorded, not that you did nothing. |

The streak counts consecutive days with activity. The calendar shows 22 weeks
at a time and pages back through one year; brighter cells mean more dictations,
voice sessions, chat messages, and agent sessions on that day. They are not a
quality score.

The charts are primarily visual. Use `dodaios board summary` or
`dodaios board heatmap` when you need local activity as structured text.

These values are estimates, not a transcript or productivity rating. Missing
session data, a disabled recorder, or unsupported activity can leave gaps.

### Understand achievements

Dodaios evaluates a fixed local achievement catalog when selected tools, tasks,
Model Context Protocol connections, and Dodaios-Agent runs succeed. Each unlock
is saved once in the local Board database. If the app is connected to its local
event stream, a new unlock also appears as an **Achievement:** notification.

The current Board view does not show the achievement grid or earlier unlocks.
Run `dodaios board achievements` while Dodaios is running to see locked and
unlocked entries, including saved unlock times and evidence.

## Share a Snapshot

The **Share** action creates a square Portable Network Graphics (PNG) image in
the app. The card contains your all-time dictated and spoken words, your assistant's
spoken words, conversation count, active-time estimate, longest streak, the
project link, and an optional X handle.

1. Open **Board** and wait for the statistics to load.
2. Select **Share** and review the preview. Clear **Your X handle (optional)**
   if you do not want the handle on the card.
3. Select **Copy Image** to copy the PNG. If image copying is unavailable,
   Dodaios saves the file instead and tells you what happened.
4. Select **Save as PNG** when you want a local file.
5. Select **Share on X** only when you want to contact that service. A capable
   device opens its share sheet with the image. The desktop fallback copies the
   image and opens a prepared composer so you can paste it yourself.
6. Review the final post before publishing it.

The image is rendered on your device. The optional handle stays in the app's
local browser storage until you clear the field. Card labels and the prepared
X post text follow the chosen app language.

## Current Limits

Some Board services are reachable without being visible in the Board view.

| Part | What works now | What is missing from Board |
|---|---|---|
| Achievements | Local evaluation, one-time persistence, notifications, API, and `dodaios board achievements` | The achievement grid and history view |
| AI profile | Local history, generation after an unlocked achievement, API, and the `dodaios board bio` commands | The profile card and feedback buttons |
| Tools and task records | Detailed tool endpoint, plus `dodaios board records` | The detailed per-tool chart and task or tool records |

There is no shared Board. Dodaios does not ship a Board server, and the app
never starts a Board sync. The `[board.federation]` configuration keys still
exist, but changing them has no effect.

## Local Data and Network Behavior

| Action or service | Data used | Can it leave your device? |
|---|---|---|
| Open **Board** | Counts, dates, word totals, session totals, and streaks from the local dictation, voice, chat, Board, and coding-agent stores | No external request is required. The app calls only its local Dodaios API. |
| Preview, copy, or save a share card | The statistics shown on the card and the optional handle | No, unless you paste, attach, or upload the result elsewhere. |
| Select **Share on X** | The visible card, prepared post text, and project link | Yes. The action opens the device share sheet or X composer. |
| Generate an AI profile | Aggregate Board facts and, when available, summary data from awareness, missions, self-modification history, earlier bios, and feedback | Possibly. A cloud brain provider receives the generated facts prompt; a local provider keeps the call local. |

AI profile generation runs separately from the visible dashboard. An unlocked
achievement starts it, at most once every 24 hours; you can also start it with
`dodaios board bio-regenerate`. Nothing runs on a schedule or at startup. When
a subscription is connected, the profile uses that subscription or a local
model instead of a paid API key. If no suitable brain provider is available,
the old bio remains and the statistics dashboard continues to work.

The local Board database stores aggregates, achievement evidence, and generated
bios. It does not copy raw voice-turn text into daily statistics. The source
session database still contains the recorded turns according to its own
retention settings.

## Use Board from the Command Line

The curated `dodaios board` commands call the same local API as the app. Dodaios
must be running and reachable.

- `dodaios board summary` shows totals and streaks.
- `dodaios board heatmap` returns the daily activity cells.
- `dodaios board records` shows personal records that are hidden in the view.
- `dodaios board achievements` shows locked and unlocked achievements.
- `dodaios board bio` shows the latest generated AI profile.
- `dodaios board bio-regenerate` asks the configured brain provider for a new
  profile and can therefore send the facts prompt outside your device.
- `dodaios board profile` shows your Profile details, not Board statistics.

The mounted Board API also includes the insights behind the view, category
totals, a detailed tool histogram, a manual rebuild of the daily summaries,
achievements, and AI profile operations. Share-image generation
is part of the desktop interface and has no curated Board CLI command.

## How It Fits Together

1. **Dictation, voice sessions, chats, coding agents, and app events supply the
   data.** Dodaios keeps the source history in its normal local stores.
2. **The Board creates smaller daily summaries.** It counts words, sessions,
   activity, tool categories, task outcomes, and streaks in a local database.
   Raw voice-turn text is not copied into those daily rows.
3. **The desktop view reads the local stores and summaries.** It polls a
   mounted local API route. A failed update leaves previously saved rows
   intact.
4. **Achievements and AI profiles run beside the dashboard.** Achievements
   react to selected successful events. AI profile generation can use a brain
   provider, but neither history surface is mounted in the current Board view.
5. **Files and personal context remain separate.** A Dodaios-Agent deliverable
   stays in [Nodes and Files](outputs-and-files). Contact records and Profile
   fields stay in [Profile and Contacts](profile-and-contacts).
6. **Sharing requires a deliberate action.** The PNG leaves only when you send
   it. The app has no shared Board to send statistics to.

## Check That It Works

1. Complete and end a short voice conversation with several ordinary words.
2. Open **Board**, stay on the **Usage** tab, and wait up to a minute.
3. Confirm that **Words you gave** your assistant increases and that today's
   calendar cell is no longer empty.
4. Open **Share**, confirm that the preview contains only the information you
   expect, then close the dialog.

Success means the local statistics update and the preview opens without
publishing anything.

## Troubleshooting

| What you see | What it usually means | What to do |
|---|---|---|
| **Could not load stats** | The local Board store did not finish starting | Wait for Dodaios startup to finish and leave the view open for a minute, then use the main troubleshooting guide if the message remains. |
| Totals stay at zero or recent words are missing | No supported voice turn or dictation was recorded, the session is still open, or the recorder is unavailable | End the voice conversation, check that it appears under **Transcription**, then return to Board. |
| An achievement notification appeared but no history is visible | The evaluator works, but its grid is not mounted in Board | Run `dodaios board achievements` to inspect the saved list. |
| **Copy Image** saves a file instead | The browser cannot copy PNG images directly | Use the saved PNG and attach it in the destination you choose. |
| **Share on X** does not open a composer | The app shell or browser blocked the new window | Save the PNG, open the service yourself, and review the post before attaching it. |

## Next Steps

- Read [Privacy and Local Data](privacy-and-local-data) to understand the local
  stores behind conversations, activity summaries, and generated files.
- Use [Nodes and Files](outputs-and-files) to review actual Dodaios-Agent
  deliverables instead of aggregate Board activity.
- Review [Profile and Contacts](profile-and-contacts) to manage personal context
  that remains separate from Board statistics.
- Open [Social Links and Feedback](socials-and-feedback) to manage public links
  or send feedback without attaching Board data.
