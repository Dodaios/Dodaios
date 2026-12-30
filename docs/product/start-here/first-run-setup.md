---
title: "Complete First-Run Setup"
slug: first-run-setup
summary: "Connect detected coding CLIs, an API key, or local Ollama in under a minute, then enter your workspace with optional voice and tour."
section: "Start here"
section_order: 1
order: 3
diataxis: tutorial
status: active
owner: maintainers
last_reviewed: 2026-12-29
phase: "-"
audience: end-user
tags: [setup, onboarding, tour, language, permissions, microphone, wake-word, providers, cli]
related: [providers-and-api-keys, audio-and-wake-word, permissions, start-your-first-chat]
---

First-run setup opens inside the desktop app on one compact screen so you can
start coding in under a minute. Dodaios automatically checks your machine for
all ten built-in coding CLIs, custom CLIs, saved API keys, and local Ollama
models, lets you switch the interface language in the top-right corner, and
enters your workspace without an unnecessary app restart.

## Before You Start

- Open the installed desktop app. On first launch, the assistant name defaults
  to **Dodaios** (you can rename it anytime in **Settings**).
- If you already use a coding CLI such as **Claude Code**, **Codex**, **Cursor
  CLI**, **OpenCode**, **Kimi Code**, **GLM Coding Plan**, **Grok Build**,
  **Antigravity**, **DeepSeek Harness**, or **Devin**, Dodaios detects it
  automatically.
- Otherwise, have one provider API key ready or use the one-click **Use a free
  local model** option powered by Ollama.
- On macOS, launch the installed app from its application bundle; permissions
  belong to that exact app identity. Setup does not ask for any OS permissions
  unless you turn on wake-word listening.

> [!warning] Paste a provider credential only into the masked key field in setup
> or on the **API Keys** page. Never paste one into chat, speak it, put it in a
> wake word, add it to configuration, or include it in a screenshot.

## Complete the Setup

### 1. Check detected CLIs and connect an AI

The setup window opens straight on the connection screen and groups providers
by what is already ready on your machine:

1. **Detected on this machine (green summary banner):** Lists every coding CLI
   with a confirmed sign-in, saved API key, or local Ollama model. Only these
   are marked **Ready**.
   As soon as at least one provider is ready, select **Start coding** to enter
   the workspace immediately.
2. **Installed on this computer:** Shows coding CLIs found on your `PATH` that
   are not ready yet, and what each one needs:
   - **Not signed in:** Select **Sign in**. The row says whether the sign-in
     opens in your browser or in a terminal window. Where a key works too,
     expand **Add API key** on the same row.
   - **Needs its own API key:** A plan that runs through another CLI's program
     is ready only once its own key is saved. The program alone is not enough.
   - **Dodaios can't check whether it is signed in:** Some CLIs keep their
     login to themselves. Select **Use it** to start with one anyway, or
     **Sign in** to see the command that signs it in.
3. **More providers & local model (Ollama):** Collapses uninstalled CLIs,
   key-only providers, and **Use a free local model** out of the way when
   something is already detected (or shows them directly on a fresh machine).
   Every uninstalled CLI offers a collapsible **Install command** helper with a
   copy button and **Check again**, so you never have to trigger a failed click
   just to find the install command.

Each installed CLI also shows its version. Where its login file names them, the
row shows the account and the plan, for example *Claude Max* or *ChatGPT Plus*.

If you already use a second subscription, its login sits in a folder beside the
CLI's own, such as `~/.claude-work` or `~/.codex-work`. Setup lists it as
**Already signed in on this computer**. Select **Add** to use it without signing
in again. Dodaios never adds one by itself, because running work can move on to
another added subscription when one is used up. It uses the folder as it is and
never changes or deletes it. Logins in other places are not found; add those
under **Settings > API Keys**.

Use the language pills in the top-right corner (**EN**, **DE**, **ES**, **中文**,
**PT**) if you prefer another interface language. Select **Skip for now** if you
want to explore the app first and connect a provider later on the **API Keys**
page.

### 2. Configure voice and wake word (optional)

Select **Configure voice & wake word** at the bottom-left of the setup window
only if you want voice chat, wake-word listening, a custom **Call** shortcut,
or **Start at login**:

- Choose a live voice provider if you want full-duplex voice calls.
- Turn on **Always listen for the wake word** to recognise **Dodaios** locally,
  or leave it off and use the **Call** shortcut instead. On macOS, turning
  listening on requests microphone access at that moment.
- Click the **Call shortcut** field and press a key combination to customize it.
- Select **Start coding** when finished, or **Back** to return to the provider
  screen.

### 3. Take the 30-second tour (optional)

Setup does not force a spotlight tour before you can work. If you would like a
quick walkthrough, select **Take 30s tour** from the setup footer. To see setup
and the tour again later, quit the app and run `dodaios --reset-onboarding`:

- Your pet highlights **Chat**, **Voice chat**, **Agentic IDE**, **Plugins**,
  and **Wake word** without starting any paid call or agent task.
- Use **Next**, **Back**, or the arrow keys to step through, or press **Skip**
  or **Escape** at any time.
- Fast-track completion (**Start coding** or **Skip for now**) marks the tour
  as seen so no spotlight overlay blocks your workspace.

### 4. Finish without unnecessary restarts

When you select **Start coding** (or **Skip for now**), Dodaios saves setup and
opens your workspace in place with zero app restart. A single fresh restart
(about ten seconds) happens only when you actually changed a restart-requiring
setting during setup, such as enabling wake-word activation or switching the
interface language.

Finishing setup also decides which provider answers your first message. The
assistant's conversation moves to what you connected during setup. If you
connected nothing new, it takes the first one that works on this computer, in
this order: a signed-in subscription, a saved API key, a local model, and last
an installed coding CLI that does not say whether it is signed in. A
conversation that already got an answer keeps its provider. If your messages
only failed so far, it moves to what you connect next, and **Retry** works.

If you skip setup, the empty chat says **Connect an AI to start chatting** and
its button opens the **API Keys** page.

## Your First Coding Task

After setup, the empty start page offers **Try your first coding task** until
you have a project. Select **Open the sample**: a small sample project opens
with one failing test, your coding agent and a task that is already written.
Select **Send** to start it. Nothing is sent before that.

## Optional First Conversation on Chats

The first time you open the **Chats** view after a fresh setup, your assistant
can ask three short optional questions (what to call you, what you want help
with, and which plugin accounts to connect). It never blocks the **Agentic IDE**
or coding workflow:

- Select **Open Agentic IDE** to dismiss the introduction and jump straight into
  your coding workspace.
- Select **Skip introduction** to dismiss it immediately and start chatting.
- Every question can also be skipped individually, and the introduction appears
  at most once on a new install.

## Recover a Skipped or Deferred Choice

- Change the assistant name or interface and reply languages under **Settings**.
- Connect, test, or switch coding CLIs, subscriptions, and API keys under
  **API Keys**.
- Configure Ollama or local OpenAI-compatible servers anytime (see [Local AI
  providers](local-ai-providers)).
- Turn wake-word listening on or off under **Settings > Voice & wake word** and update
  the **Call** shortcut under **Settings > Keyboard shortcuts**.
- Repair macOS permissions in **System Settings > Privacy & Security** (see
  [App Permissions](permissions)).

## How It Fits Together

1. Setup opens directly on CLI and provider detection — there is no empty
   welcome splash and no forced consent screen.
2. Coding CLI detection reads the same generic agent registry and catalog as
   the Agentic IDE, covering all ten built-in CLIs plus custom CLIs and local
   Ollama.
3. One ready CLI, API key, or local Ollama model unlocks **Start coding** on
   the first screen. So does choosing a CLI whose sign-in cannot be checked.
4. Voice, wake word, and the 30-second tour are opt-in during first run. Voice
   and wake word are always reachable later in **Settings**.
5. Desktop restarts only happen when wake-word activation or interface language
   changed during setup; fast-track setup enters the workspace in place.
6. System permissions are requested just in time when a feature needs them. What
   asks first is a separate choice: a new chat with your assistant asks, while
   voice and scheduled work start in **Bypass**, where nothing asks. See [Safety
   and Approvals](safety-and-approvals).

## Check That It Works

1. Confirm the setup window closes cleanly and opens your workspace without
   restarting when you did not change voice or language settings.
2. Open **Agentic IDE** or **Chats** and confirm your detected CLI, API key, or
   local Ollama model is ready to select.
3. Send a harmless message or test prompt and confirm a reply arrives.
4. If you enabled wake-word listening or switched UI language during setup,
   confirm the app restarts once and reopens directly in the workspace.

On a headless system there is no desktop restart; verify text chat, coding
threads, or the Control API directly.

## Troubleshooting

| What you see | What it usually means | What to do |
|---|---|---|
| An installed coding CLI is listed as not installed | The binary is not on the `PATH` visible to the desktop app | Open the collapsible **Install command** helper, verify the CLI is on `PATH`, then select **Check again** |
| **Start coding** is replaced by **Skip for now** | No coding CLI, API key, or local Ollama model is ready yet | Sign in to an installed CLI, paste an API key, run **Use a free local model**, or choose **Skip for now** |
| A CLI you are signed in to says its sign-in can't be checked | The CLI keeps its login where Dodaios cannot read it | Select **Use it** and send a message; the answer shows whether it works |
| A provider card reports a failing key | The provider refused the key or the account has no credit | Fix the account at the provider or save a key from another provider on **API Keys** |
| Saying Dodaios has no effect | Wake-word listening was left off during fast setup, or the microphone is quiet | Use the **Call** shortcut or enable listening under **Settings > Voice & wake word** |
| The optional tour does not appear automatically | Fast-track completion marks the tour seen so it never blocks work | Quit the app, run `dodaios --reset-onboarding`, and start it again |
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
