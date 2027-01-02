---
title: "Skills"
slug: skills
summary: "Understand how a skill gives Dodaios repeatable instructions, when it runs, and how drafts differ from enabled skills."
section: "Extend and automate"
section_order: 5
order: 2
diataxis: explanation
status: active
owner: maintainers
last_reviewed: 2027-01-02
phase: "-"
audience: end-user
tags: [skills, automation, triggers, safety, extensions]
related: [plugins, mcp-connections, jarvis-agents, safety-and-approvals]
---

A skill is a saved playbook for recurring work, such as briefings or file
reviews. Dodaios follows it with the capabilities you have connected. Skills
do not grant app access, add actions, or store credentials.

## Choose the Right Building Block

| Building block | What it gives Dodaios | Use it when |
|---|---|---|
| **Skill** | Repeatable instructions, optional triggers, and supporting files | You want Dodaios to follow your preferred method each time |
| **Command** | One defined action with known inputs, such as creating or listing something | You need a predictable operation that can be called from the app, command line, or conversation |
| **Plugin** | A packaged capability or integration | Dodaios does not yet have the action or service you need |
| **MCP connection** | Tools supplied by an external service through Model Context Protocol (MCP) | A skill needs to read from or act in a connected service |
| **Dodaios-Agent** | An isolated background worker for longer, reviewed work | The task needs several substantial steps or should continue outside the conversation |

Skills can use connected tools or hand mission instructions to a Dodaios-Agent.

## Before You Start

- You can create and manage a skill without an artificial intelligence (AI)
  provider. AI-assisted drafting and catalog ranking use the active provider
  when reachable and fall back to a basic editable draft or local search.
- Catalog installation needs an internet connection. A manually created skill
  does not.
- Connect any required service before testing the skill. Installing a skill
  does not install its plugin or create its connection.
- Keep credentials, private contact details, and other sensitive values out of
  a skill's name, description, trigger, and instructions. Enter credentials
  only in **API Keys** or the relevant connection screen.

> [!warning] A catalog label, source label, or star count is useful context,
> not a security guarantee. Read the source and the installed instructions
> before allowing a third-party skill to use connected tools.

## Find and Install a Skill

1. **Open Plugins and select Skills.** The table lists built-in and personal
   skills. A switch shows whether a skill is on; a broken skill shows **Error**.

2. **Select Browse to open Skill Finder.** Describe the outcome you want. You
   can narrow the catalog by trust label, popularity, category, language, and
   stated risk. Search still works without an AI provider, although its ranking
   is then based on the catalog text rather than an AI comparison.

3. **Review a promising result.** Read its description, stated risk, and
   categories, then open **Source**. Check what the instructions ask your assistant to
   do, which services they mention, and whether the source is one you trust.

4. **Choose Install.** A directly downloadable skill appears in the Skills
   list after installation. If the result says **Manual**, the app has not
   installed it; use **Source** to inspect the project and proceed only if you
   understand its separate installation steps.

5. **Select the installed skill and review it.** A skill from the catalog or
   from a link always lands as a **Draft** with its switch off. The detail page
   shows the complete `SKILL.md`; **Files** lists the references, scripts,
   assets, and agent notes in the skill folder (UTF-8 text previews only).

6. **Turn the switch on when you trust it.** Dodaios checks the instructions for
   blocked code patterns first and refuses to switch on a skill that fails.

The catalog refuses a second skill with the same name. Review the installed
copy before deleting it to make room; deletion is permanent.

> [!note] A direct catalog install downloads only `SKILL.md`. It does not clone
> the source repository or download sibling bundle folders. A catalog result
> marked **Manual** only opens its source page; Dodaios does not install it.

## Import a Skill from a Folder

Dodaios only reads skills from its own skills directory. A skill written
elsewhere — for example in a coding agent's project folder such as
`.claude/skills/<name>/` — is a **separate skill system** with a similar file
format, and stays invisible to Dodaios until it is imported:

```bash
dodaios skills import <path-to-skill-folder>
```

The command copies the folder's `SKILL.md` and its bundle folders
(`references/`, `scripts/`, `assets/`, `agents/`) into the Dodaios skills
directory and reloads the registry. It also accepts an `http(s)` link to a raw
`SKILL.md` and then behaves like a catalog install. In the app, use **Add >
Upload a folder or archive** or **Add > Import from a link**.

Import rules:

- A folder import is treated like a manual install: a valid file with no
  declared state arrives as **Validated** (on); a declared state is kept. A folder
  your assistant imports arrives as a **Draft**.
- Instructions containing code with disallowed calls arrive as **Draft**, with
  the findings reported. Review before promotion, as with an AI-written draft.
- A name that collides with an installed or built-in skill is refused.
- An unsupported field from another agent's format fails the import with the
  exact validation error; remove it from the source file and import again.

## Import from Installed Coding CLIs and Sync Back

In **Plugins > Skills > Add**, choose **Import from installed CLIs** to see
skill folders found on this computer. Select sources and import their `SKILL.md`
folders into Dodaios. Existing Dodaios skills with the same name are kept;
imported instructions that fail the safety lint arrive as drafts for review.
The source folders are not changed.

Choose **Sync skills to CLIs** to copy enabled Dodaios skills to selected CLI
skill folders. This is an explicit action, not a background sync. Built-in
skills are excluded unless you select the option to include them. A folder
created manually outside Dodaios is never overwritten. A later sync updates or
removes only folders marked as managed by Dodaios; review the selected targets
before syncing. The shared Agents skills folder is the default target.

## Create Your Own Skill

1. **Choose Add > Create a new skill in the Skills header.** Describe the
   outcome in **What should this skill do?** You can select **Write the whole
   skill with AI** or fill in the form yourself.

2. **Wait for an editable result.** If the active provider answers, the form is
   filled with an AI draft. If no provider is reachable, Dodaios supplies a
   simple starter version instead. In both cases, you remain responsible for
   the text that will be saved.

3. **Review every field.** Give the skill a clear name, a specific description,
   and instructions that say what to do, what not to do, and what a useful
   result looks like. Dodaios uses the description to decide when the skill may
   help, so avoid broad claims such as "handles everything."

4. **Add a voice trigger only when you need a direct shortcut.** Use a short,
   distinctive phrase and test it against ordinary conversation. Dodaios treats
   the field as a regular expression, so punctuation and special symbols can
   change what it matches. The current form does not offer schedule, language,
   or hotkey setup.

5. **Choose Create skill.** A skill you wrote entirely yourself can become
   **Validated** and ready to use after this explicit submission. Content
   supplied by AI or by the automatic starter must instead be saved as
   **Draft**. A draft cannot run until you switch it on.

6. **Review and activate an AI-created draft separately.** Open the saved
   definition and check its name, description, triggers, instructions, and any
   requested capabilities. Then turn on its switch, or run
   `dodaios skills enable <name>`. Dodaios checks the content for blocked code
   patterns before changing it to **Active**.

The form refuses a skill with no real instructions and a name that collides
with an installed or built-in skill. Do not copy AI-written text into the manual
path merely to skip the draft boundary. If an AI-created skill appears enabled
immediately, switch it off and report the behavior as a bug before running it.

## Review States and Changes

The switch uses two internal "on" states. They behave the same for everyday
use, even though their labels differ.

| State | Can it run? | What it means in the app |
|---|---|---|
| **Validated** | Yes | The definition could be read and is ready by default |
| **Active** | Yes | You explicitly switched it on |
| **Disabled** | No | You switched it off; that choice survives a restart |
| **Draft** | No | The definition needs a correction and shows **Error**, or it is waiting for you to review it and switch it on |

Select a skill to review or edit its complete definition. **Save** replaces the
whole file and reads it again. Invalid YAML, unsupported fields, or a trigger
without its required value move the skill to **Draft** with an error; fix the
named problem and save again. Saving does not check whether a voice regular
expression compiles, a cron expression runs, or a named tool is installed, so
test those parts before relying on them. A deliberate AI-created draft stays
unable to run until you switch it on.

Built-in skills are protected from deletion and editing one requires admin
access, but you can still switch one off. Personal skills can be deleted
individually or in a confirmed batch.

### Use the command line

The `dodaios skills` commands can list and inspect skills, draft and commit an
AI-assisted skill, search and install from the catalog, switch a skill on or
off, and reload the registry. They require a running Dodaios API. The curated
command group does not edit or delete skills.

`dodaios skills enable <name>` also activates a reviewed **Draft**. It refuses a
draft with a validation error or a blocked code pattern.

## When a Skill Runs

An enabled skill can start in two common ways:

- **Request matching:** Dodaios sees the names and descriptions of enabled
  skills. When your chat or voice request fits one, Dodaios loads the full
  instructions before answering. Your wording does not need to repeat an exact
  trigger phrase.
- **Direct trigger:** A matching chat or voice phrase selects one skill for the
  current turn. This is useful for a dependable shortcut, but an overly broad
  pattern can also match conversation you did not intend as a command.

Dodaios exposes the name and description of enabled skills within a bounded
list and text budget, then loads the selected skill's instruction body for the
turn; bundle files are not included automatically. An **inline** skill guides
the current turn. A **mission** skill hands the instructions to a Dodaios-Agent;
if worker dispatch is unavailable or fails, Dodaios follows them inline instead.

The creator writes a voice trigger without a language list, which currently
defaults to German and English. Add `es` to the trigger's `language` list if it
must match spoken Spanish. Chat matching uses the current text without that
spoken-language filter.

A skill with a schedule runs as a routine of your assistant and writes its
result into the assistant's conversation. It does not need the voice pipeline,
but it does not run while Dodaios is stopped. While a subscription is connected,
a scheduled run does not use a paid API key; it is skipped until its next
time instead. No built-in skill carries a schedule: a skill runs on its own
only when you gave it a schedule yourself. Earlier versions shipped a
morning-routine skill that ran every morning; an update removes it unless you
edited it, in which case it stays as your own skill. Hotkey definitions can be
stored and displayed, but no live skill-hotkey handler is connected to them; do
not rely on one to start work.

### Skills paired with plugins

Most built-in plugins ship with a paired skill: the connection
supplies tools and credentials, the skill supplies the matching words and
instructions that route a request to them. Enabling a paired skill does not
connect the plugin, and disabling it does not disconnect the service.

Only **Validated** and **Active** paired skills contribute their matching
capability after a registry load. After changing a paired skill's switch, use
**Reload skills** in Skills so the registry and capability map are rebuilt
together.

## Safety During a Run

A skill supplies instructions; it does not bypass the normal action policy.
Connected actions still pass through the same safe, monitored, confirmation,
and blocked decisions used elsewhere in Dodaios. A blocked skill or action does
not run. An unattended scheduled action that needs a decision may stop because
no person is present to approve it.

If a skill names a tool that is not installed or a service that is not
connected, the normal editor may not warn you before the run. During use,
Dodaios may skip the unavailable step or report that it could not complete it;
the skill does not gain the missing access. Read [Plugins](plugins) or [MCP
Connections](mcp-connections) before enabling instructions that depend on an
external capability.

## How It Fits Together

1. **A request or trigger starts the match** — chat, voice, or a schedule.
2. **The state is checked.** Validated and Active skills continue; Draft and
   Disabled skills are rejected before their instructions load.
3. **Dodaios loads the playbook** and renders it with the current request;
   bundle files stay separate unless requested.
4. **Commands and connections supply the actions.** The skill guides their use
   but cannot create them.
5. **Safety checks every action** — see [Safety and Approvals](safety-and-approvals).
6. **Inline work returns to the conversation;** mission skills delegate to
   [Dodaios-Agents](jarvis-agents), which have their own lifecycle.

## Check That It Works

1. Create **Three Point Check** manually. Describe it as turning a topic into
   three bullets, and instruct it to finish with `Check complete.`
2. Confirm that it appears with its switch on, then ask Chats to use it for a
   harmless topic. Success is three bullets followed by the requested words.
3. Switch it off, reload Skills, and confirm that Chats no longer use it. The
   row should remain **Off** after restarting Dodaios.
4. Ask AI to draft a second harmless skill and save it. Its switch should be
   off until you turn it on.

## Troubleshooting

| What you see | What it usually means | What to do |
|---|---|---|
| A row says **Error** instead of a switch | Its settings, trigger, or file structure could not be accepted | Select it, read the validation error, and fix only the named issue. |
| A newly installed skill does nothing | Installed and AI-written skills start switched off | Review it, then turn on its switch. |
| The switch is on but Dodaios ignores the skill | The description is vague, the skill fell outside the bounded discovery list, the request does not match it, or the direct trigger is too strict | Name the skill in a clear request, make its description specific, and test a distinctive trigger |
| A catalog installation fails | The download is unavailable, the network failed, or that name is already installed | Open **Source**, check the connection, and review the existing skill before deciding whether to delete it |
| The skill starts but cannot finish an action | A required plugin, MCP connection, permission, tool, or approval is missing | Connect the capability in the app, review its permissions, and retry; never put a credential in the skill |
| An automatic trigger does not run | Spanish is missing from the voice trigger's language list, Dodaios was stopped at the scheduled time, a scheduled run was skipped to avoid a paid API key, or the trigger is a skill hotkey | Add the required language, keep Dodaios running, pick a subscription for the assistant, or use chat or voice instead of a skill hotkey |

For repeated app, provider, or connection failures, see the main
[Troubleshooting](troubleshooting) guide.

## Next Steps

- Read [Plugins](plugins) when the skill needs a capability Dodaios does not yet
  have.
- Read [MCP Connections](mcp-connections) to connect external tools without
  putting credentials in the skill.
- Read [Dodaios-Agents](jarvis-agents) to run a longer skill as an isolated,
  reviewed background mission.
- Review [Safety and Approvals](safety-and-approvals) before enabling a skill
  that changes files, accounts, or connected services.
