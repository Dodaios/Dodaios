---
title: "Workflows and App Commands"
slug: workflows-and-commands
summary: "See how reusable workflows, natural-language actions, REST routes, and CLI commands connect to the same underlying capability."
section: "Extend and automate"
section_order: 5
order: 7
diataxis: explanation
status: active
owner: maintainers
last_reviewed: 2026-12-28
phase: "-"
audience: end-user
tags: [workflows, app-commands, automation, voice, cli, safety]
related: [tasks-and-reminders, skills, cli-reference, app-command-reference]
---

Use an **app command** when you want Dodaios to perform one known action now,
such as listing your tasks, testing a provider, or changing the voice volume.
Each command points to an existing app route with a defined input schema and
safety level.

Use a **workflow** when you want several saved steps to run in order, either
manually or on a schedule. Dodaios stores the definition, supplied inputs, step
outputs, and errors in its local workflow database.

App commands and workflows are separate. The Command Registry does not
currently contain a run-workflow command, so voice and chat cannot reliably
start a saved workflow by name.

> [!info]
> Workflows are experimental and have no page in the app. Use the CLI or the
> Control API to create, inspect, run, enable, and delete them. They run in the
> desktop app; a headless server does not start the workflow engine. For
> recurring work, a routine of your assistant is usually the better choice.

## Choose the Right Building Block

| Building block | What it provides | Choose it when |
|---|---|---|
| **App command** | One curated action with known inputs and one app endpoint | You want a predictable action now from chat, voice, the desktop, or CLI |
| **Workflow** | A named sequence that runs step by step and keeps run history | The order is fixed and you want to reuse or schedule it |
| **Routine or reminder** | One saved request that starts at a time, interval, or event | You need a reminder or one background turn, not a fixed multi-step sequence |
| **Skill** | Reusable instructions that guide how Dodaios handles a request | The method and quality rules matter more than a fixed sequence |
| **Dodaios-Agent** | Isolated, reviewed work with progress and output files | The work is longer, exploratory, or needs several substantial decisions |
| **Connection** | Access to tools from a plugin, MCP server, or command-line app | Dodaios needs a capability; the connection does not define the workflow |

A workflow is not a longer app command. An app command maps one request to one
validated app action. A workflow loads a separate saved definition, runs its
steps sequentially, and stops at the first failure.

## Use an App Command

You normally do not need to know a command ID. Ask for a concrete action in
**Chats** or by voice. When the active Brain supports tools, Dodaios can select
the matching command, validate its inputs, call the app, and report the app's
actual response.

Current command families include these examples:

| Area | Requests you can make |
|---|---|
| Providers | List or test providers, or switch a supported Brain, voice, speech, Realtime, Computer Use, or Dodaios-Agent provider |
| Voice and settings | Show or switch wake listening, choose the reply language, set volume, list audio devices, change the app design, or restart Dodaios |
| Work and history | List tasks or missions, read a mission result or recent voice turn, correct or cancel a mission, and cancel a task |
| Routines and rituals | Create, change, pause, or run a routine or a ritual |
| Skills and marketplace | List, enable, disable, or delete a skill, and browse, install, or remove marketplace entries |
| Coding workspace | Check, prompt, open, move, or resume terminals in the Agentic IDE |

The registry is curated, so it does not contain every app control. Browse the
[App Command Reference](app-command-reference) to understand the fields, or
inspect the
[generated App Command catalog](https://github.com/Dodaios/Dodaios/blob/main/docs/commands-reference.md)
for the list generated from the current public registry source. The live
catalog in your installed version remains authoritative for that installation.

Each registry entry maps the action across four surfaces:

1. **Chat or voice:** Ask naturally. Dodaios runs a matching command only when
   the conversational tool path and the action's dependencies are available.
2. **Desktop:** Use the control in the command's named app section. The
   desktop does not have a separate command-catalog screen.
3. **CLI:** Use `dodaios commands list` or `dodaios commands show <command-id>`
   to browse the registry. These two commands are read-only; run an action
   through its feature command or the `dodaios api` interface.
4. **REST:** Each command points to one local control route, the validated
   app address used by the other surfaces. Most people do not need to call it
   directly.

A conversational action is complete only after Dodaios receives success from
the app; a spoken intention is not proof that a setting changed. Commands marked
**Requires confirmation** ask first unless the permission mode in use lets them
run, and policy can still block an action. Dangerous CLI operations require
`--yes`; `--dry-run` previews a supported request without sending it. A direct REST client does not receive an interactive confirmation
dialog from registry metadata.

## Use a Workflow

1. **List the workflows.** Run `dodaios workflows list`. Each entry shows its
   name, trigger, step count, enabled state, and last run.

2. **Inspect a definition before running it.** Use
   `dodaios workflows show <workflow-id>` to see the complete saved definition
   and recent run records.

3. **Check its requirements.** A Brain prompt needs a reachable Brain
   provider, a local command its program and files, an external message its
   connection. Keep the workflow off when any of them is missing.

4. **Run it.** `dodaios workflows run <workflow-id>` starts a manual run
   immediately. It moves through `pending`, `running`, and then `completed` or
   `failed`.

5. **Check the result.** `dodaios workflows run-history` lists the runs, and
   `dodaios workflows show <workflow-id>` includes the recent ones. A failure
   ends the sequence; later steps do not run.

6. **Control future runs.** Nothing Dodaios ships runs on a schedule by
   itself: the scheduled examples arrive switched off, and a schedule starts
   only once you enable it. Earlier versions shipped a **Morning Briefing**
   that was switched on; an update removes it unless you changed it. Enable a
   cron workflow to let the local scheduler
   start it while Dodaios is running. Schedules currently use the Dodaios host's
   local time, and the next-run value can take up to one minute to appear.
   Disable it to clear the next automatic run. A manual run still works for a
   disabled workflow.

Disabling a workflow does not stop a run that already started, and there is no
cancel control for one run. **Stop everything** and the emergency stop end every
running workflow with the programs its steps started. A step that runs into its
time limit ends its program and everything below it; only what a script left
open after it ended, such as a browser, stays. After **Stop everything**
no scheduled workflow starts until you resume; the emergency stop alone does not
hold back the next scheduled run. Deleting a custom workflow also deletes its
saved run history. Deleting a seed workflow only removes it until the next
startup seeds it again.

### Manage Definitions from the CLI or API

| Action | Current supported path | Important limit |
|---|---|---|
| List or inspect | `dodaios workflows list` and `dodaios workflows show <workflow-id>` | `show` includes only the most recent runs |
| Create | `dodaios workflows create --def <json>` or `POST /api/workflows` | There is no definition editor in the app |
| Edit | Submit a complete definition with the same ID through the create route | The whole definition is replaced |
| Enable or disable | `PATCH /api/workflows/{workflow_id}`, also under `dodaios api workflows` | It changes only `enabled` |
| Run | `dodaios workflows run <workflow-id>` or `POST /api/workflows/{workflow_id}/run` | The curated CLI sends an empty input object |
| Schedule | Save a five-field cron trigger, then enable the workflow | Only manual and cron triggers are supported |
| Delete | `dodaios workflows delete <workflow-id> --yes` or the REST delete route | Deletion removes the definition and its run history |

Every workflow route also appears under `dodaios api workflows`. The dynamic
run operation accepts an input object through `--json-body`, as does the REST
run route.

### Know Which Steps Work

| Step type | What it does | Current requirement or limit |
|---|---|---|
| Brain prompt | Sends text to the active Brain and saves its reply | A reachable Brain path is required |
| Speak | Publishes text to the voice output path | The step records success even when no text-to-speech output is available |
| Local command | Starts one local executable and saves standard output | The program, working directory, and files must exist on the Dodaios host; shell pipes are not interpreted automatically. See [Values in a Local Command](#values-in-a-local-command) |
| Telegram message | Sends text through the Telegram Bot API | A configured bot credential and chat ID are required |
| Tool call | Requests a named registered tool through the safety executor | The tool must be connected and allowed by the safety policy. A scheduled run outside Bypass, and any run an event started, stops for your approval at what cannot simply be undone, unless a rule covers it |
| Harness dispatch | Sends a prompt to a named harness, including Dodaios-Agent definitions | The named harness must be available on this computer; operating the desktop also needs `allow_computer_use` in the step |

Text fields can use `{{prev.output}}`, `{{step_N.output}}`, and
`{{input.key}}`. String values in tool arguments support the same substitution.
Workflows do not branch, retry a step, or run steps in
parallel.

### Values in a Local Command

A substituted value stays one argument; an empty one is left out unless quoted.
The step fails, and nothing starts, when a value would

- name the program, also behind `env`, `timeout`, `sudo`, `uv run`, `npx` or
  `find -exec`;
- stand inside a script on the command line: `sh -c`, `python -c`, `ssh host "…"`,
  `powershell -c`. Pass it to a script file instead, in PowerShell with `-File`;
- bring `;`, `&`, `|`, `<`, `>`, `$`, a backquote or a line break into a line for a
  shell: a quoted text after `--command`, `--exec`, `--run` or `--eval`, one for
  `tmux new-session`, `hyperfine` and the like, what follows `adb shell` or
  `plink host`, or any quoted text that starts like a command
  (`"echo {{prev.output}}"`, `"/srv/deploy {{prev.output}}"`);
- bring a character `cmd.exe` interprets, such as `&` or `%`, to a batch file.

A sentence takes any value: `assistant -p "find errors in: {{prev.output}}"`.

This is no sandbox. Not checked are a quoted text that reads like a sentence
(`runner "make {{prev.output}}"`), a value alone for a program that starts it
(`docker exec box {{prev.output}}`), a value that is an option (`--rsh=…` for
`rsync`), the languages of `awk`, `sed`, `make`, SQL and unknown interpreters, and
rare options that name a program (`tar --to-command`). Pass a value from a web page,
message or event only to your own script.

> [!warning]
> Treat a workflow definition as trusted automation. Starting a workflow does
> not add a fresh approval before each local command or Telegram step. When
> Dodaios saves a workflow for you, a local command in it is checked as if
> Dodaios ran it: a deny rule refuses the definition. A deny rule also stops a
> local command when the workflow runs, whoever wrote it, and outside Bypass no
> `{{...}}` value makes it one that needs your approval. Never
> place a password, API key, token, or recovery code in a definition or input.
> Review what may leave the computer before enabling a schedule.

The shipped **URL Summary** demonstrates input substitution only. It reasons
from the URL text and does not download or read the page.

## How It Fits Together

1. **A request, button, or schedule starts the path.** Chat and voice can start
   a curated app command. The CLI or REST API can start a workflow.
   A cron schedule can start an enabled workflow while Dodaios is running.
2. **Dodaios chooses one action or one definition.** The command registry maps
   one command to one existing app route and its accepted inputs. A workflow
   instead loads its saved steps and processes them in order.
3. **Adjacent features supply context or capability.** A Skill supplies
   repeatable instructions; a plugin, MCP connection, or CLI connection
   supplies a tool; a routine supplies a time or event trigger; a Dodaios-Agent
   supplies isolated work and review. None grants another feature access.
4. **Safety applies at the action boundary.** Conversational commands run
   through Dodaios's safety policy before their app route is called, and the CLI
   adds its own confirmation gate for destructive requests. Direct workflow
   steps have the limitation described above, so definition review and
   activation are the safety boundary. Read
   [Safety and Approvals](safety-and-approvals) before automating an external
   change.
5. **Unavailable capabilities fail clearly.** A command returns an error when
   its action or capability is unavailable. A Brain step uses the active provider
   and its configured fallbacks. If none can answer, the step fails. A workflow
   records the failing step and stops.
6. **The result returns to the starting surface.** A command reports the
   confirmed outcome where you asked. A workflow stores its state and step
   results in its run history.

## Check That It Works

Check a read-only app command first:

1. Run `dodaios commands show wake-word-get`.
2. Confirm that the result identifies `GET /api/settings/wake-word` and marks
   the command as non-dangerous. No setting changes.

Then check the workflow path:

1. Run `dodaios workflows list` with the desktop app open and copy the ID of
   **URL Summary**.
2. Start it through the dynamic layer, which accepts an input object. The
   address below is reserved for examples:

   ```bash
   dodaios api workflows run-workflow --workflow_id WORKFLOW_ID \
     --json-body '{"url": "https://example.com"}'
   ```

3. Run `dodaios workflows run-history --workflow-id WORKFLOW_ID`. Success is a
   `completed` state on the newest run. The result describes what can be
   inferred from the URL; it is not evidence that Dodaios read the web page.

This verifies the registry, a manual workflow run, its Brain step, and the run
history without changing an external account.

## Troubleshooting

| What you see | What it usually means | What to do |
|---|---|---|
| A workflow command answers `WorkflowStore not available` | The desktop app is still starting, or you are talking to a headless server | Wait for app startup, or use the desktop app; headless servers do not run workflows |
| A run is `failed` | The first unsuccessful step lacked its Brain, local program, input, file, connection, or runtime dependency | Inspect the run with `dodaios workflows show`, fix the failed step's requirement, and run a supervised test |
| A schedule never starts | The workflow is disabled, Dodaios was not running, the cron expression is invalid, or the host time differs from what you expected | Enable it, wait up to one minute for the next-run value, and verify the Dodaios host's local clock |
| A custom workflow needs input | `dodaios workflows run` sends an empty input object | Use the dynamic CLI or REST run route with an input object, then inspect the saved run input and result |
| Dodaios describes an app action or workflow run but nothing changes | The conversational tool path was unavailable, no app command returned success, or workflows are not exposed as conversational commands | Check the target state in the app, then use the documented CLI or app control |

For repeated provider, connection, or startup failures, follow the main
[Troubleshooting](troubleshooting) guide.

## Next Steps

- Read [Tasks and Reminders](tasks-and-reminders) when your assistant should run
  a saved job at a time, an interval, or an event.
- Read [Skills](skills) when you want repeatable instructions that can use
  connected capabilities.
- Use the [CLI Reference](cli-reference) to browse workflow and feature commands.
- Open the [App Command Reference](app-command-reference) for the generated,
  current catalog and each command's accepted inputs.
