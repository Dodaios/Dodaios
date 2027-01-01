---
title: "Agentic IDE"
slug: agentic-ide
summary: "Give coding agents work in your own projects, follow every step in a chat, and review the changes before you merge them."
section: "Extend and automate"
section_order: 5
order: 8
diataxis: howto
status: active
owner: maintainers
last_reviewed: 2026-12-29
phase: "-"
audience: end-user
tags: [agentic-ide, coding-agents, chats, pull-requests, worktrees, cloud]
related: [terminal-grid, providers-and-api-keys, safety-and-approvals, jarvis-agents]
---

The Agentic IDE is where coding agents work on your projects. Each task is a
**coding chat**: you write what you want, the agent works in the project folder,
and the chat shows its answers, steps, and changed files.

The agents are the coding command-line programs (CLIs) you already use, with their
own sign-in, skills, and settings. The switch at the top of the window changes
between **Chat**, described here, and **Grid**, the same programs as live terminals.
See [Terminal Grid](terminal-grid).

To work beside a file, choose **Show coding chat** just left of the terminal
button at the top right. The left panel icon is highlighted when a chat is visible.
In **Chat**, choose **Open another coding chat** to keep both conversations
on screen. In the panel, use the top menu to find a chat in this project or
**+** for a new one. Pick the agent and model below the message box. The
first message starts the thread in the folder or worktree you are viewing
unless you choose a new worktree. An existing chat keeps its original folder.

With a file or Grid in front, choose a chat under the current project in the
left sidebar to open it in the panel. The selected row is highlighted. Use
the top left sidebar button to hide or show the list independently.

Drag the divider or focus it and use the arrow keys to resize. Double-click
to reset the width. On a small screen the panel floats over the workspace.
Close it with **×** or **Esc**. Reopening it in the same folder brings your
draft back.

To run a shell command yourself, open a project and choose **Show terminal**
just left of the side panel button at the top right. The shell opens below
the editor and **Folder** in both Chat and Grid. Choose **Hide terminal**
to keep it running in the background. Closing its tab ends the shell.

## Before You Start

- Install and sign in to at least one coding CLI, or connect a provider under
  **Settings > API Keys**. The agent list says what is not installed or connected.
- Install Git for branches, separate worktrees, and undo.
- Connect GitHub under **Plugins** if you want to clone your repositories or work
  with pull requests.

> [!warning] Never put passwords, API keys, or recovery codes in a coding chat.
> The text goes to the agent's provider and stays in the chat's history.

## Connect a Project

A project is a folder on your computer. Select the folder button beside
**Projects** in the sidebar, then choose a source:

| Source | What it does |
|---|---|
| **New project** | Starts a Git repository from a name |
| **Local folder** | Uses a folder you already have |
| **Git URL** | Clones a public HTTPS repository |
| **GitHub repository** | Clones one by owner and name |
| **Playground repo (safe demo)** | Opens an offline sample with one failing test, so you can try an agent without risk |

## Start a Coding Chat

1. Select **New chat** in the sidebar. It opens in the project you are looking at.
   For another project, use **New thread** in that project's menu. The app calls a
   coding chat a *thread* in several places; both words mean the same.
2. In the toolbar under the message box, choose the **agent and model**, how hard
   it thinks, and what it **may do without asking**.
3. In the strip below, choose **where it works**: the computer, the folder, and the
   branch. Select **New worktree** to give the chat its own copy of the folder on
   its own branch, so it cannot collide with other agents.
4. Describe the task and press **Enter**. Type `@` to name a file, `$` for a skill,
   or `/` for a command, where the agent offers them. You can also paste, drop, or
   attach files and pictures.

The app keeps your last choices for the next chat.

### Decide What the Agent May Do

Each agent offers its own access modes. Read the line under a mode before you pick it.

- **Claude Code** can wait for your approval before every edit and command
  (**Ask before edits**), approve routine actions itself (**Auto**), or ask nothing
  (**Bypass permissions**).
- **Codex** works inside a sandbox in **Auto**, and without one in **Full access**.
- An agent your assistant opens starts in the default mode of that agent's own settings.
- Most other CLIs cannot ask you in a chat. Their mode decides alone, even where its
  name contains "Ask".

**Plan Mode** makes the agent read and plan first. Kimi Code does not enforce it.

### Ask Several Models at Once

The plus beside the model of a new chat adds up to three more models. Each gets the
same message in a chat and a worktree of its own, so you can compare the results.
This needs a Git repository on this computer.

### Run It Somewhere Else

Open the computer button in the strip below the message box:

- **This computer** is the default.
- **Computers** lists machines you connected in **Settings > Computers**.
- **Cloud** appears for Claude Code, Codex, and Devin and runs the work in your
  subscription's own cloud.

You can switch while the agent works; the move happens after its current answer. In a
chat that runs on this computer, **Continue in Cloud** hands over the work with a
summary and files that you review first.

## Work with the Agent

- **While it works**, you can keep writing. Claude Code and GLM read the message right
  away. Other agents get it when they are done; until then it waits above the message
  box, where you can edit, remove, or send it now.
- **Questions, approvals, and plans** appear as a card above the message box. On a
  plan, choose **Build it** or **Keep planning**. **Open plan** lets you edit the plan
  and comment on passages first.
- **Side questions:** with Claude Code and GLM, `/btw` and a question gets an answer
  without disturbing the work.
- **Quote:** select text in an answer, then **Quote** it in your next message or choose
  **Ask in side chat**. The side chat is a plain chat in the side panel that does not
  touch your project.
- **Find:** **Ctrl+F** (**Cmd+F** on a Mac) searches the open chat. **Search** in the
  sidebar searches all chats and their messages.

### Talk to the Agent

Some coding CLIs have a voice mode of their own. For those, the sound-wave button beside
the microphone starts a call in the chat. The CLI itself listens, on your own
subscription; an API key is not enough.

1. Select the sound-wave button. The edge of the message box lights up for whoever
   speaks: blue is you, orange is the agent.
2. Talk, or type into the box at the same time. What you said and the answers appear as
   messages in the chat; a small sound wave marks what the agent said aloud. While it works
   you see its current step, and the square button stops it.
3. Select **End call** when you are done. Call again at any time: the same conversation
   goes on, and you can type in between.

| Agent | What it can do |
|---|---|
| **Codex**, **Antigravity** | A spoken conversation. The agent answers aloud, and you can mute your microphone |
| **Claude Code** | A spoken call if Anthropic has switched it on for your account. Otherwise it writes down what you say, you send it with the button, and you read the answer |
| **Grok Build** | Writes down what you say; you send it with the button and read the answer |

Other agents have no voice mode, so the button is missing. The microphone beside it is the
app's own dictation and works with every agent.

Approvals are answered in the agent's own window: a blue button above the message box opens
it when one waits, and the terminal button in the box opens it at any time. Claude Code
listens in the language set in its own settings; change it there with `/config`.

### Find the Chat in the Agent's Own App

- **Codex:** a new coding chat also appears in the ChatGPT desktop app, under the same
  folder.
- **Kimi Code:** the chat appears in its desktop app after the first answer.
- **Claude Code:** choose **Open in the Claude app** in the chat's menu.

Write in one of the two apps at a time.

### Branch Off, Go Back, or Hand Over

| Goal | Where | What happens |
|---|---|---|
| Try another direction | **Fork chat** under an answer | A new chat continues from that answer, in the same folder or in a new worktree |
| Return to an earlier state | **Revert to this turn** | The conversation goes back and, if you choose, the files do too; a safety snapshot is saved first |
| Undo part of one answer | **Undo** on the card with the changed files | You pick the changes and see a preview before anything is written |
| Switch to another agent | Pick it in the model list | The same chat continues, and the new agent gets the context |
| Continue in a new chat | **Hand over context…** in the chat's menu | Another agent or a fresh session takes over with the context |

## Review and Merge the Result

1. Under a finished answer, a card lists the changed files. Select one, or **View
   changes**, to see them.
2. **Review changes** in the title bar opens the **Changes** tab. Compare the last
   answer, the entire thread, or everything uncommitted. Comments you leave on lines go
   into your next message.
3. Use the Git button at the top right to commit, push, and open a pull request.
4. A pull request opens in a side panel tab with **Summary**, **Timeline**, **Code**,
   and **Artifacts**. There you can comment, review, resolve conflicts with an agent,
   and merge.

> [!warning] **Merge now** and **Enable auto-merge** change the repository on GitHub.
> The repository's own rules for reviews and checks still apply.

## Keep Many Chats in Order

- **Pin** a chat to keep it above the projects, or set a flag on it.
- **New chat group** in a project's menu collects the chats of one task under a name.
  Drag chats in and out. A group changes nothing on disk.
- **Open side by side** shows several chats next to each other.
- The **Agents** tab in the side panel sorts all agents into **Building**, **Waiting**,
  **Needs you**, and **Ready**.
- **Archive** hides a finished chat. You can restore it from the archive at the end of
  its project.

## Let Agents Work Together

- **Ask your assistant** by voice or chat: "Start two Claude Code agents in the website
  project and let them fix the tests." Each opens as a coding chat, and your assistant
  reports the result.
- **Ask a coding agent:** "Fix the parser and let a Codex agent write the tests." The
  second agent opens as a chat of its own in the same folder. Claude Code, GLM, Codex,
  Antigravity, OpenCode, and Devin can do this. You are asked first when the new agent
  could do more without asking than the chat that opens it.
- **New team thread** in a project's menu gives one task to two to eight agents. As
  **Peers**, each plans alone, they agree on one plan, one builds, and the others review.
  As **Planner and builder**, every member has a fixed role. A team uses many more turns
  than one agent.

## When a Usage Limit Is Reached

Open the **Subscriptions** tab in the side panel to see how much is left. Four switches
there decide what happens at a limit:

| Switch | Effect |
|---|---|
| **Switch automatically** | Running agents move to another of your subscriptions for the same tool |
| **Switch models at a limit** | The chat continues on the next model of the same agent; on by default |
| **Switch providers at a limit** | Another signed-in provider takes over with the context; off by default |
| **Continue after a limit resets** | The chat goes on by itself after the reset; off by default |

Without the last switch, a stopped answer offers **Continue at** the reset time when the
provider names one.

### Add a Subscription

Select **Add subscription** at the end of that tab and pick the tool. A tool that is not
installed is installed first. How you sign in depends on the tool:

| Tool | Sign-in | Several accounts |
|---|---|---|
| Claude Code, Codex, Grok Build | In the app, through your browser | Yes |
| Kimi Code | In the app, through your browser | No |
| Antigravity, Devin | In the tool's own terminal window, so the computer needs a screen | No |
| GLM Coding Plan | With its API key | No |

## How It Fits Together

1. You, your assistant, or another agent starts a coding chat.
2. The coding CLI does the work in your project folder with its own account and rules.
   [Safety and Approvals](safety-and-approvals) covers the assistant's own tools.
3. The agent runs in the background. Closing or restarting the app does not stop it; the
   next start shows what it did.
4. Changes stay in your folder or worktree until you commit and push them.
5. [Dodaios-Agents](jarvis-agents) are different: they are background missions in an
   isolated workspace, not agents in your project.

## Check That It Works

1. Connect the **Playground repo (safe demo)**. A first message is filled in for you.
2. Read it, choose an agent, and press **Enter**.
3. Watch the steps appear, then open the changed files under the answer.

## Troubleshooting

| What you see | What it usually means | What to do |
|---|---|---|
| An agent is marked **not installed** or **connect** | Its program or sign-in is missing on this computer | Install it or sign in, then open the agent list again |
| The chat shows **Needs answer**, **Needs approval**, or **Plan ready** | The agent waits for you | Open the chat and answer the card above the message box |
| **Queue paused after the agent stopped.** | You stopped the agent while messages were waiting | Select **Send next**, or remove the messages |
| **This turn failed** with a usage limit | The model or subscription is used up | Pick another model, or use **Continue at** the reset time |
| **Voice did not start** with a reason | The agent's CLI refused, for example because it is not signed in with a subscription | Follow the reason, then select the sound-wave button again |
| A chat's working folder no longer exists | The folder or worktree was moved or deleted | Start a new chat in an existing folder |

## Next Steps

- Read [Terminal Grid](terminal-grid) to work in live terminals instead of chats.
- Open [Providers and API Keys](providers-and-api-keys) to connect more agents or a
  second subscription.
- Review [Safety and Approvals](safety-and-approvals) before you give an agent full
  access.
