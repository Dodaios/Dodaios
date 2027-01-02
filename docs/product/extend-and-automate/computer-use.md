---
title: "Computer Use"
slug: computer-use
summary: "Understand how Dodaios sees and operates desktop apps, when it asks for confirmation, and how to stop or recover a run."
section: "Extend and automate"
section_order: 5
order: 6
diataxis: howto
status: active
owner: maintainers
last_reviewed: 2026-12-29
phase: "-"
audience: end-user
tags: [computer-use, desktop, vision, permissions, safety, providers]
related: [permissions, safety-and-approvals, jarvis-agents, platform-support]
---

Computer Use lets Dodaios inspect and operate the graphical desktop on the
computer where Dodaios is running. It can open or switch apps, click controls,
type into fields, press keys, scroll, and drag when an app does not offer a
direct connection.

Dodaios works in a loop: it captures the target window or monitor, chooses an
action, performs it, and checks the visible result. This makes a run more
careful than a blind sequence of clicks, but it does not make the result
infallible. Watch the screen and start with a small, reversible task.

In a live voice call, the model you are talking to operates the screen itself,
step by step. It works from a picture of the whole monitor that holds the front
window, is instructed to ask before it pays, sends, or deletes, and refuses while a
separate run is using the desktop. A request from chat, a schedule, or the CLI
starts such a separate run with its own provider, called the Tool Model below.

## Before You Start

- Use a real desktop session. Computer Use has Windows, macOS, and Linux X11
  backends, but availability still depends on the display, installed desktop
  components, and operating-system permissions. Wayland and servers without a
  display refuse screen control. Automated tests cover the platform seams, but
  they are not a dated live sign-off for every macOS or Linux desktop. Test one
  harmless action on the computer you plan to use, and read [Platform
  Support](platform-support) for the current verification record.
- Open **Settings > API Keys** and turn on a provider whose model understands
  images. Dodaios uses your main provider for the Tool Model unless you choose
  another one; ask your assistant to "switch the computer use provider to" the
  one you want.
- On macOS, Computer Use needs **Screen Recording** and **Accessibility**.
  macOS asks the first time Computer Use needs each one. If you said no, use
  **Open System Settings** on the short message Dodaios shows (or start over, see
  [Permissions](permissions)); use **Quit and reopen** only when that message
  offers it.
- On Linux X11, keep `xdotool` installed when you need to type accented text,
  emoji, or non-Latin characters. The standard installer tries to provide it;
  without it, the fallback input backend can drop non-ASCII characters.
- Check the provider's usage terms and billing. A multi-step desktop task can
  make several model calls with screenshots.

> [!note] Fresh installations enable Computer Use. An existing installation
> can retain an older disabled setting, and the desktop app still has no
> on/off control. If Dodaios says the feature is off, set the environment
> variable `DODAIOS__COMPUTER_USE__ENABLED=true` or `enabled = true` under
> `[computer_use]` in the [configuration file](configuration-reference),
> restart Dodaios, and repeat a harmless check. `dodaios config set` refuses
> this protected setting.

> [!warning] A captured window can contain private information. A separate run
> stores its frames in the local flight recorder and sends the working screenshot
> to the Tool Model; if that provider is unavailable, a configured compatible
> fallback may receive it instead. A call sends its screenshots to the live voice
> provider and does not store them. Close unrelated private windows and never
> include a password, API key, token, or recovery code in the request.

## What Computer Use Can See and Do

| Part | Current behavior | Boundary |
|---|---|---|
| **View** | Captures the foreground target window by default and reads available accessibility labels; falls back to the selected monitor when it cannot isolate the window | Hidden windows and off-screen content are not visible until Dodaios brings them forward or scrolls |
| **Pointer** | Clicks, double-clicks, scrolls, and drags | A display or foreground-window change makes Dodaios discard stale coordinates and look again |
| **Keyboard** | Types text and sends keys or shortcuts to the focused control | Text can land in the wrong place if focus changes; Dodaios checks editable fields when the operating system exposes them |
| **Apps** | Opens an installed app or switches to an existing window | It cannot operate an app that is absent, blocked, or running with incompatible system privileges |
| **Verification** | Looks again after actions and stops after repeated misses, no progress, timeout, or the step limit | A visible change is evidence, not proof that an external transaction was correct |
| **Sensitive screens** | Stops when it detects a password field, two-factor prompt, or human-verification challenge | Complete that step yourself, then give Dodaios a new request |

For a read-only request, say what you want Dodaios to inspect and explicitly
say not to click or type. The loop can finish from visible evidence without
sending input, but the screenshot still goes to the Tool Model.

Visual tasks are slower than direct app launches and shortcuts. Computer Use
waits briefly for the interface to settle, sends a reduced-size view to the
Tool Model, and verifies the effect of each state-changing step. After a
verified missed click, it may inspect a close-up crop and retry once. This
close-up is internal; Computer Use does not enlarge or rearrange your windows
by default.

A browser is treated like any other desktop app. Computer Use reads its pixels
and available accessibility labels; it does not provide a separate headless
browser or Document Object Model automation mode. If you open Dodaios from
another device, Computer Use still controls the desktop on the Dodaios host,
not the device running the browser.

## Run a Bounded Desktop Task

1. **Prepare the target.** Close unrelated private windows and bring the app
   you want to use to the foreground. Keep login, payment, deletion, sending,
   and publishing steps for yourself.

2. **State one observable goal in chat or by voice.** Name the app, the action,
   and the result that should be visible. For example: "Open the system
   calculator, enter 25 times 4, and stop when 100 is visible." Do not include
   information that should not appear in a screenshot, transcript, or provider
   request.

3. **Wait for the acknowledgement.** Dodaios confirms that it will handle the
   task on screen, then continues in the background; in a call it works while you
   talk. Only one run controls the physical mouse and keyboard at a time. A second
   run waits for the desktop or reaches its own timeout; it does not race the
   active run.

4. **Watch the screen indicator.** On a supported desktop build, a thin blue
   border and a blue pointer appear while Dodaios can send input, with an
   **Esc to cancel** hint when the global shortcut is available. The capture
   path tries to keep the border out of Computer Use's own screenshots. If the overlay component or
   shortcut backend is unavailable, the run can continue without the border or
   hint.

5. **Avoid changing the target.** Dodaios may open an app, capture a fresh view,
   perform one or a few related actions, and capture again. Avoid switching
   windows, moving the target between displays, or typing into the same app
   while a step is in progress. A changed foreground window or display layout
   makes Dodaios discard stale coordinates and capture again.

6. **Handle any human-only screen.** When Dodaios recognizes a password,
   two-factor, or human-verification prompt, it stops. Complete that step
   manually, make the intended app active again, and send a smaller follow-up
   request.

7. **Check the completion message and the screen.** Dodaios reports success
   only after a final visual check. Confirm the actual app state yourself,
   especially when the result affects another person, an account, or money.

### Start and Inspect a Run from the CLI

Use the command line when you need a mission identifier, status polling, or a
stop control outside the desktop app:

```bash
dodaios computer-use start "Open the calculator and show 25 times 4" --yes
dodaios computer-use list
dodaios computer-use show <mission-id>
dodaios computer-use cancel <mission-id> --yes
```

The start command prints a mission identifier. A run started this way ends after 120
seconds unless you set `--timeout-s`. `list` includes active and recent runs, and
`show` reports the selected run's status and result. Use
`dodaios computer-use cancel-all --yes` only when you intend to stop every queued or
active Computer Use run.

### Understand Confirmations

Every desktop action passes through Dodaios's safety layer, where a blocked
policy stops it. The current Computer Use mouse and keyboard actions are
classified as **safe** or **monitor**, so a normal chat or voice run does not
show a confirmation before each click or typed value. The CLI's `--yes` confirms that
you want to start desktop control; it is not a preview of every later step.

If the surrounding request reaches a separate **ask** action, Dodaios waits for
approval outside Bypass and does not run that action after a denial or approval timeout.
Dodaios cannot reliably infer the real-world consequence of every on-screen
button from its label. Treat Computer Use as supervised control, not as a safe
way to approve purchases, delete data, send messages, or publish content.

## Stop and Recover a Run

- Press **Esc** while the control indicator shows **Esc to cancel**. This
  cancels every active Computer Use run through the global shortcut. If no
  hint is shown, do not assume that Escape is registered.
- During a voice session, say **hang up** or select the visible close control
  on the Dodaios Bar. This cancels every queued or active Computer Use run
  without cancelling a separate Dodaios-Agent mission.
- From a terminal, run `dodaios computer-use list`, then cancel one mission by
  identifier or use `dodaios computer-use cancel-all --yes`. The desktop app
  does not currently have a dedicated Computer Use run list or cancel button.
- If none of these controls is available and input continues, exit
  Dodaios. Reopen it only after checking what already changed.
- Moving the pointer into a screen corner is not a supported stop control in
  the current engine.
- Cancellation prevents later steps after the stop is observed; it cannot undo
  a click, keystroke, or submission that already finished. Inspect the app,
  undo the change manually when possible, then retry with a narrower goal.

## How It Fits Together

1. A chat or voice request, command-line start, scheduled action, workflow, or
   [Skill](skills) describes the goal. A simple app launch or shortcut can use
   a fast local action; a visual or ambiguous target goes to Computer Use.
2. Computer Use captures the target window, or the selected monitor when a
   window capture is unavailable, and asks the active, image-capable Tool Model
   for the next action. If that provider is unavailable, Dodaios can try another
   configured provider family that can see images. Learn how those choices are
   separated in [Providers and API Keys](providers-and-api-keys).
3. [App Permissions](permissions) decide whether Dodaios can capture the screen
   and send input. [Safety and Approvals](safety-and-approvals) evaluates each
   proposed action before the operating system receives it.
4. Dodaios performs the action, captures a fresh view, and verifies the visible
   effect. Desktop runs are serialized so two goals do not drive the same
   pointer at once. The tool calls appear in the
   [Activity log](safety-and-approvals) under **Settings > Trust and privacy**.
5. A [Dodaios-Agent](jarvis-agents) handles longer work in an isolated project
   workspace; it does not replace Computer Use for the live desktop. Prefer an
   [MCP connection](mcp-connections) or [CLI connection](cli-connections) when
   a service offers a structured action that avoids visual clicking.
6. A file saved through a desktop app remains an ordinary file in the place
   that app chose. It does not appear under [Nodes](outputs-and-files) unless a
   Dodaios-Agent mission created and archived it.

## Check That It Works

1. Use a non-private desktop with no login prompts open.
2. Ask your assistant to open the system calculator, enter 25 times 4, and stop when
   100 is visible.
3. Watch for the calculator to open and show **100** without taking control of
   the keyboard or pointer during the run. On a supported desktop build, the
   blue border is visible only while Dodaios can control input.
4. Confirm that Dodaios sends a completion message after the visible result.

Computer Use is working when the requested visible state is correct and the
completion message arrives after that state appears, not before it.

## Troubleshooting

| What you see | What it usually means | What to do |
|---|---|---|
| Dodaios says Computer Use is not active, or reports Wayland or no display | An older installation kept the feature off, desktop components are missing, or the session cannot provide global capture and input | Enable it in the configuration file as described above; otherwise use the full desktop install in a Windows, macOS, or Linux X11 session, then restart Dodaios and repeat the harmless check |
| Dodaios says no model can see the screen | The Tool Model is missing, text-only, out of credit, rate limited, or unavailable across all compatible fallbacks | Open **Settings > API Keys > Agents**, test a connected provider with an image-capable model, and turn on a healthy one |
| Dodaios cannot see or control the screen on macOS | Screen Recording or Accessibility is off, denied, or belongs to an older app identity, or a change needs a restart | Use **Open System Settings** on the message Dodaios shows for each item that is off, use **Quit and reopen** when it is offered, or start over with `dodaios permissions reset`, then try again |
| The pointer, drag, or typed text is wrong | Focus or display layout changed, an elevated Windows window blocked input, or Linux lacks `xdotool` for non-ASCII typing | Bring a normal non-administrator app window forward, keep the layout stable, install `xdotool` on X11 when needed, and retry one named control |
| Dodaios stops at a sensitive screen, reports no progress, or rejects completion | It needs a human-only login step, the interface changed, or the visible result could not be verified | Complete sensitive input yourself; otherwise check the screen and retry a shorter goal with one visible result |

For a failure that affects other app areas as well, use the main
[Troubleshooting](troubleshooting) guide instead of repeatedly retrying the
same desktop action.

## Next Steps

- Review [App Permissions](permissions) to grant only the screen and input
  access required on your platform.
- Check [Platform Support](platform-support) for the verified operating-system
  paths and the desktop checks that still depend on the current host.
- Read [Safety and Approvals](safety-and-approvals) to understand monitored,
  confirmed, and blocked actions before relying on automation.
- Learn when to use [Dodaios-Agents](jarvis-agents) for longer work that should
  run outside the live desktop.
