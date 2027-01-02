---
title: "Instructions and Persona"
slug: instructions-and-persona
summary: Shape how your assistant responds without changing providers, memories, or safety rules.
section: "Personalize and connect"
section_order: 3
order: 5
diataxis: howto
status: active
owner: maintainers
last_reviewed: 2026-12-28
phase: "-"
audience: end-user
tags: [instructions, persona, personalization, profile, safety]
related: [chats, profile-and-contacts, safety-and-approvals]
---

You can change how your assistant speaks and works with you without changing the
provider or model. Use standing instructions for personal preferences such as
tone, answer format, and default choices.

The character file, `SOUL.md`, describes who the assistant is, including its tone
and limits. Neither file can add tools, grant access, change the selected reply
language, or remove safety checks.

## Choose the Right Layer

| Layer | Use it for | Where to change it | What it does not change |
|---|---|---|---|
| **Standing instructions** | Free-form preferences for tone, answer shape, forms of address, and default choices | The file `<assistant name>.md` on the assistant's page in **Settings** | Providers, stored knowledge, tool access, or safety rules |
| **Packaged persona** | The built-in voice, warmth, and general response style | Used automatically; it has no editor | Facts about you, available tools, or permissions |
| **Character file (`SOUL.md`)** | Who the assistant is: its name, role, tone, limits, and what it has learned about its own character from your feedback | The file `SOUL.md`, or **Character > Edit**, on the assistant's page in **Settings**; the assistant keeps the name and its learned notes up to date itself | Facts about you, tools, or safety rules |
| **Profile** | Structured facts about you, including your name, preferred form of address, and communication preferences | **Profile** | A complete persona or project knowledge |
| **Memory** | Notes, projects, and facts Dodaios may use as relevant context | **Settings > Memory** | Standing behavior rules or provider selection |
| **Provider and model** | The service and model that produce a response | **Settings > API Keys**, or the model picker in the message box | Your locally saved character, instructions, Profile, or Memory |

The default assistant name and the wake word are both **Dodaios**.
When you correct how the assistant presents itself during a live voice
call, for example "be less formal", it
records that in its character file right away and follows it from the next
call on.

> [!warning] Dodaios sends the character and standing instructions to the
> model as request context. A remote provider receives that text. Do not save
> API keys, passwords, private records, or other secrets in either file.

## Before You Start

Choose the setting that owns the result you want:

- For a fixed response language, use **Settings > Language & app > Reply
  Language**.
- For your name, preferred form of address, or structured communication
  preferences, use **Profile**.
- For a free-form preference such as short paragraphs or a default answer
  format, use standing instructions.
- Edit the character only when you want to change who the assistant is, such as
  its tone or role.

Start with one or two clear preferences. A small set is easier to test and less
likely to contain conflicting rules.

## Add Standing Instructions

1. Open **Settings** and choose the page with your assistant's name. Under
   **Files**, open the file ending in `.md` that is labelled **Your
   instructions**. You can also open it from the assistant's panel, under
   **Library > Files**.
2. While the file is empty, **Start from template** adds headings for communication style,
   language and locale, actions to take or avoid, and facts about you. It fills
   the editor but does not save it.
3. Replace the prompts with short, direct preferences. For example, ask for
   plain language, short paragraphs, or a recommendation when several safe
   choices are available.
4. Select **Save**. Dodaios reads the saved text for the next reply without a
   restart.
5. Open [Chats](chats) and send a request that makes the preference easy to
   observe.

Select **Revert** to discard edits you have not saved. To clear all standing
instructions, select **Clear** and then **Save**. The saved instructions file is
removed.

## Change the Character

`SOUL.md` holds the assistant's role, tone, and limits. Runtime rules are added
separately and remain in force.

1. Open **Settings**, choose the page with your assistant's name, and select
   **Edit** beside **Character**.
2. Review the full text before editing it. Saving replaces the file.
3. Keep the text focused on behavior a model can follow, such as tone, response
   structure, and how spoken answers should sound.
4. Select **Save**. The change applies from the next reply.

You cannot save an empty character file.

> [!note] Earlier versions had a **System Prompt** editor. A prompt saved there
> still replaces the packaged persona. To go back to the packaged version,
> remove `custom_system_prompt.md` from the app's data folder.

## Write Instructions That Work Well

| Prefer | Avoid |
|---|---|
| One clear rule per bullet | Long paragraphs with several rules |
| A request you can observe, such as `Start long answers with a short summary` | A vague request such as `Be better` |
| A stated priority when two preferences could conflict | Requests to bypass approvals or permissions |
| A stable preference for future turns | A one-time task that belongs in the current chat |

Do not repeat the same preference in several places. If Profile and standing
instructions disagree, a model may apply the wording inconsistently. Keep
current tasks in the conversation, structured personal facts in Profile, and
project knowledge in Memory.

## How It Fits Together

1. You send a chat message or start a voice turn.
2. Dodaios loads the packaged persona and the character file, then adds the
   current standing instructions.
3. For normal brain turns, Dodaios can also add Profile details, relevant
   memory, conversation context, and the tools available for that turn.
4. The active provider and model receive that context and produce a response.
   Changing providers does not delete the locally saved layers, although a
   different model may follow the same wording differently.
5. Runtime controls add the actual assistant identity, provider and model
   context, tool boundaries, reply language, and safety rules. These controls
   take priority over either file.
6. If an action is requested, its safety tier decides whether it can run,
   needs approval, or is blocked. Prompt text cannot change that decision.

Standing instructions override the persona on ordinary style choices when they
conflict. The explicit **Reply Language** setting and runtime safety or tool
rules still win.

A live voice call receives the character file, your standing instructions, and
the assistant's memory files `MEMORY.md` and `USER.md`. Read
[Voice Conversations](voice-conversations) for how a call hands requests to the
normal brain.

## Check That It Works

Save one harmless standing preference, such as asking for a short summary at
the start of longer answers. Send a new multi-part question in the chat. The
next answer should use that structure.

Select **Clear**, then **Save**, and repeat the question. The cleared preference
should no longer guide the answer, unless the conversation itself still
suggests it.

## Current Limitations

- Instructions are guidance to a model, not a formatting engine. Long,
  ambiguous, or conflicting rules may be followed inconsistently.
- Models can interpret the same text differently. Test important behavior
  again after changing the active model.
- A live call includes at most the first 64,000 characters of standing
  instructions.
- The editors do not provide automatic spell checking.
- Character and instruction files are stored on this installation. They survive
  restarts and provider changes, but they are not copied automatically to
  another device.
- Changes affect later responses. They do not rewrite earlier messages or
  stored memories.

## Troubleshooting

| What you see | What it usually means | What to do |
|---|---|---|
| **Save** is unavailable | The editor has not changed, or the page is still loading | Make one small edit, wait for loading to finish, and try again |
| A language preference is ignored | The runtime **Reply Language** setting takes priority | Open **Settings > Language & app > Reply Language** and choose the intended option |
| Another preference is ignored | The rule is vague, conflicts with another layer, or the model interpreted it differently | Keep one observable rule, remove duplicates, and test it again |
| Old behavior remains after clearing | The current conversation, Profile, Memory, or character may still suggest it | Review each layer separately |
| The character file cannot be saved | The editor is empty or the save request failed | Restore some text, or select **Revert** |
| Dodaios still asks for approval | The action is controlled by safety and permissions | Review [Safety and Approvals](safety-and-approvals); do not add bypass instructions |

If either editor shows an error or fails to load, keep your draft in a temporary
local note, reopen the view, and follow [Troubleshooting](troubleshooting)
before saving again.

## Next Steps

- Read [Chats](chats) for how the conversation keeps its context.
- Review [Profile and Contacts](profile-and-contacts) to keep structured facts
  about you and other people in the right place.
- Use [Memory](wiki-and-memory) for project knowledge and facts you
  want Dodaios to recall when relevant.
- Read [Safety and Approvals](safety-and-approvals) to understand which action
  rules cannot be changed by instructions or a persona.
