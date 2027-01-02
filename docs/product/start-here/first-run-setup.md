---
title: "Complete First-Run Setup"
slug: first-run-setup
summary: "Your pet explains the app, then you add one key, connect a subscription, pick a wake word and try ten first steps."
section: "Start here"
section_order: 1
order: 3
diataxis: tutorial
status: active
owner: maintainers
last_reviewed: 2026-12-29
phase: "-"
audience: end-user
tags: [setup, onboarding, tour, language, permissions, microphone, wake-word, providers]
related: [providers-and-api-keys, audio-and-wake-word, permissions, start-your-first-chat]
---

First-run setup happens inside the real app. There is no separate setup
screen: the window dims and your pet (chosen under **Settings > My
Pets**) walks you to the places where each thing is really set, explains them
in a speech bubble, and waits there. A short tour and ten small first steps
follow and let you try the assistant for real.

## Before You Start

- Open the installed desktop app. The first launch may take several seconds.
- Have one API key ready (OpenAI or Google Gemini is the shortest path), or run
  Ollama with one installed model for a keyless Brain.
- On macOS, launch the installed app from its application bundle; permissions
  belong to that exact app identity. Setup does not ask for any of them.

> [!warning] Paste a provider credential only into the masked key field on the
> **API Keys** page. Never paste one into chat, speak it, put it in a wake word,
> add it to configuration, or include it in a screenshot.

## Complete the Setup

While setup runs, only the highlighted part of the app and the card can be
used. The dots on the card show where you are. **Back** returns to the
previous step, never to the welcome. If the window reloads, setup reopens on
the step you were on.

### 1. Welcome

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

Before anything is set up, the pet walks the real interface and explains how
everything runs through one assistant: you talk to it in the composer, it
thinks with an AI model, uses tools (your computer, the browser and connected
apps from **Plugins**), hands bigger jobs to **Agents**, works with coding
agents in the **Agentic IDE**, keeps results in **Artifacts**, remembers what
matters, and asks before anything with real consequences. **Next** and
**Back** move through it, the dots show where you are, **Skip** goes straight
to the keys. Nothing is changed while the pet explains.

### 3. Add one API key

Setup opens the **API Keys** page and highlights it. Paste one key into a
provider card and save it:

- An **OpenAI** or **Gemini** key is enough on its own and also brings live
  voice: setup points live voice and its thinking model at it and confirms
  **Connected**.
- Any other provider's key becomes the Brain when none is active yet. Chat
  works, and voice runs the classic way (speech to text, answer read aloud),
  a little slower. The card says which of the two you have.
- For a keyless start, turn on **Local Mode** on the same page and use Ollama.

Once a key is saved, the card points on to the subscriptions.

**Continue** unlocks once a key is saved. **I'll add a key later** moves on;
chat and voice then stay off until a key exists.

### 4. Connect a subscription for your agents

Setup switches the API Keys page to its **Agents** tab and scrolls to the
**Coding CLIs** rows. Agents do the bigger
background jobs, and they run best on a subscription you already pay for:
**Claude** (Pro or Max) or **ChatGPT** (Codex) are recommended. Select
**Connect** on that row; your browser opens once to sign in. A subscription is
a flat monthly price; without one, agents use your API key and each job is
billed per use.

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

### 5. Choose your wake word

Setup opens **Settings** at the **Wake Word** group. **Hey** is fixed; type
your own word after it and save. The word also becomes the assistant's name,
for example **Hey Nova** makes an assistant called Nova. The card confirms when
the wake word is on, and **Continue** unlocks once one is saved. Without a
wake word, choose **Skip, I'll use the Call shortcut**; the Call keyboard
shortcut then starts a conversation. On a Mac, switching the wake word on is
the moment macOS asks for microphone access, and choosing the Call shortcut is
the moment it asks for Input Monitoring, which lets a shortcut work while another
app is in front; setup has no separate permissions step.

### 6. All set

The last card reads back the active Brain, the connected agent subscriptions
and how voice starts, and offers **Start at login** if your system supports
it. **Show me around** starts the tour.

## Take the Tour

The tour follows setup straight away. It dims the window, lights up one part
of the real interface at a time, and the pet explains it: the voice bar, a new
chat, the agents' world, Voice, and Settings. What the setup walk already
covered is not repeated.

- **Next** moves on; clicking the highlighted part yourself does the same.
- The tour navigates by itself where needed (into the agents' world and back)
  and ends on the home screen. It never starts a call or any work for you.
- **Skip tour** or **Escape** ends it at any point.
- When the tour ends (or is skipped), setup is saved and the app restarts once
  so every choice takes effect together.
- Do it all again anytime under **Settings > App > Do the onboarding again**.
  The replay starts at the pet's explanation and never restarts anything.

## Meet Your Assistant

After the restart, the chat opens with your assistant introducing itself. It
asks three things, one at a time:

1. What it should call you. The name goes to your Profile and to memory.
2. What you want help with. Tap any of the suggestions or type your own; the
   answer is saved as a memory.
3. Which accounts to connect. Each suggestion has a **Connect** button that
   runs the same sign-in as the Plugins page.

If nothing that can answer is connected yet, it also offers **Use a free
local model** (see [Local AI providers](local-ai-providers)). Every question
has **Skip**, and **Skip introduction** ends it at once. It appears only once,
and only on a new install.

## Try the First Steps

After the first tour, the pet stays in the bottom-right corner with ten small
things to try for real: wake the assistant, ask a first question, let it use a
tool, let it look at your screen, teach it something, have it make an
artifact, hand a big job to an agent, meet your agents, connect an app, and
open the Agentic IDE.

- Each step shows one example. **Send it for me** sends exactly that message;
  it is a real request and bills your connected model like any other.
- The pet waits until the app reports that the step really happened, then
  explains what went on and where to see the result.
- **Skip this one** moves on; the arrow tucks the pet into a small pill; the
  cross closes the guide. It never blocks the app.
- Start it again under **Settings > App > First steps**.
- Stuck at any point? Ask the assistant; it can open any part of the app for
  you.

## Recover a Skipped or Deferred Choice

- Change the interface and reply languages under **Settings > Languages**.
- Connect and test models under **API Keys**; the same page connects coding
  agents by key or subscription.
- Repair macOS access in **System Settings > Privacy & Security**; when a feature
  you started needs a permission, Dodaios shows one short message with a
  button that opens it. [App Permissions](permissions) explains how to start over.
- Change the phrase, spoken wake language, activation switch, or local wake
  pack under **Settings > Wake Word**, and the Call shortcut under **Settings >
  Voice Keybinds**.
- Change login startup under **Settings > App** where supported.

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

1. After the tour, confirm the app restarts and reopens on the home screen.
2. Open **API Keys**, select **Test** on the active Brain card, and look for
   **Works**.
3. Start a new chat and send a harmless message. Confirm a reply arrives.
4. For voice, press the Call shortcut or say your wake word.

On a headless system there is no restart; verify text chat or the Control API.
Desktop-only features report their limits rather than prevent startup.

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
- Use [Audio and Wake Word](audio-and-wake-word) to finish microphone, wake
  language, activation, or shortcut setup.
- Review [Permissions](permissions) before enabling Computer Use or global
  shortcuts on a new operating system.
