---
title: "Terminal Grid"
slug: terminal-grid
summary: "Run several coding programs side by side as live terminals, arrange and address them by name, and find them again after a restart."
section: "Extend and automate"
section_order: 5
order: 11
diataxis: howto
status: active
owner: maintainers
last_reviewed: 2026-12-29
phase: "-"
audience: end-user
tags: [terminal-grid, terminals, coding-agents, workspaces, keyboard, voice]
related: [agentic-ide, cli-connections, safety-and-approvals]
---

The terminal grid shows coding command-line programs (CLIs) as live terminals side by
side. Use it when you want each program's own screen, or a plain shell next to it.

For one conversation per task, with cards for questions and a list of changed files, use
the coding chats of the [Agentic IDE](agentic-ide). The switch at the top of the window
changes between **Chat** and **Grid**; nothing stops when you switch.

To chat beside the grid, choose **Show coding chat** just left of the terminal
button at the top right. The left sidebar shows the project’s chats above
the workspaces. Pick an existing chat from this project, or choose
**+** and select an agent. A new chat starts in the active workspace folder
when you send the first message. Closing the chat leaves the terminals running.

To run your own commands while a pane is active or maximized, choose **Show
terminal** at the top right. This opens a separate shell below the grid in the
current workspace folder. It keeps the keyboard, including **Ctrl+B**, until
you move focus. Select a grid pane to use its shortcuts again.

| Term | Meaning |
|---|---|
| **Workspace** | A set of terminals that work in one project folder |
| **Pane** | One terminal in the workspace |
| **Call-sign** | The name you use for a pane: **T1**, **T2**, and so on, or one you give it |

## Before You Start

- Install and sign in to at least one coding CLI on this computer.
- Connect the project folder, as described in [Agentic IDE](agentic-ide).
- Open only folders you trust. The app marks the folder as trusted in the coding CLIs
  that support it, so their own trust question does not appear.

> [!warning] A pane runs with your user account and follows its CLI's own permission
> settings. It is not an isolated workspace.

## Open a Workspace

1. In the sidebar, open your project's menu and choose **New terminal workspace**. Once a
   project has a workspace, **New workspace** beside it in the grid's list adds another.
2. Choose how many sessions you want and which agent runs in each.
3. Choose the folder and branch. **New worktree** gives the workspace its own copy, so its
   agents do not collide with others.
4. If you connected other computers, choose where it runs.
5. Select **Create workspace**. The agents start now.

The menu of a workspace in the sidebar adds an agent, duplicates or renames the workspace,
moves it to another computer, or removes it. Removing it stops its agents. The folder and
its files stay.

### Add a CLI of Your Own

Open **Add coding agent** and select **Add a CLI**. Enter a name and the command that
starts it. The CLI then appears in every list, and you can say its name. If the command
only opens a shell, such as `ssh` to another computer, you type into that pane
yourself; your assistant does not.

Under **Run in threads (optional)** you can also enter a **Headless command**, which lets
the CLI answer in coding chats.

## Arrange the Panes

- Drag a pane by its title. An edge of another pane places it there; the center swaps the
  two.
- Use **+** in a pane's title bar to open another agent beside it.
- Open the menu in the title bar to rename, zoom, fork, move, or close the pane, to read
  its history, or to continue it with **Open as thread** in a coding chat.
- **Balance layout** in the workspace options gives every pane the same space.

Closing a pane stops its agent.

### Use the Keyboard

Press **Ctrl+B**, also on a Mac, and then another key. A bar at the bottom shows what you
can press; **?** lists everything, and **Esc** goes back to typing.

| Keys after Ctrl+B | What happens |
|---|---|
| An agent's letter, then an arrow | Opens that agent beside the current pane |
| **V** or **-** | Opens the same agent to the right or below |
| Arrows | Move to the next pane; with Shift, swap the two |
| **Z**, **R**, **F**, **Q**, **E** | Zoom, rename, fork, close, even out the sizes |
| **1** to **9**, **N**, **P** | Go to a workspace by number, the next, or the previous |
| **W** | Opens the workspace keys, such as new, rename, close, and Git |
| **M** | Shows or hides the voice bubble |

Press **Ctrl+B** twice to send it to the agent itself. Change the shortcut under
**Settings > Keyboard shortcuts**.

## Send Work to a Pane

Type into a pane as in any terminal. To use your assistant instead, name the pane and the
work: "Tell T2 to review the failing tests." The assistant reads the project, writes a
fuller instruction, and types it into the pane. In a chat that asks before acting, you
confirm first when the pane itself works without asking, unless you made that the
default in its CLI's own settings.

- "Tell T1 and T2 to run the same checks" sends one instruction to both.
- "Have T1 and T2 split the accessibility audit" gives each its own part.
- "What is terminal three doing?" reads the pane and tells you.

When you ask for a *new* agent, it opens as a coding chat. Say "terminal", "pane", or
"grid" if you want it here.

A line in the pane shows what happened to the instruction:

| Line | Meaning |
|---|---|
| **Prompt sent** | The agent took it and started |
| **Prompt typed, not started** | The text waits in the input box; press **Enter** in the pane |
| **Prompt sent — start could not be confirmed** | Look at the pane before you send it again |

**Prompt history** in the pane's menu keeps every instruction word for word, on this
computer.

### Talk to an Agent in Its Pane

A pane whose CLI has a voice mode of its own shows a sound-wave button in its title bar. It
starts that voice mode in the pane. A second press ends it; Claude Code then sends what you
dictated. If the button reports that the input box is not empty, send or clear its text
first. [Agentic IDE](agentic-ide) lists which agents can talk.

### Hand Over Files

Drop a file on a pane to insert its path, then write what to do with it. Files from
outside the project and pasted pictures are copied into the project's `.jarvis/drops`
folder. Copies older than seven days are removed the next time you drop something.

## When Agents Stop and When They Continue

The agents run in a background process, not in the app window.

| What happened | What the agents do |
|---|---|
| You closed or restarted the app, or it crashed | They keep working; the workspaces come back with everything printed in the meantime |
| The computer restarted | Each agent that was running opens again with its own conversation. Claude Code finishes an interrupted task; the others wait at their prompt |
| An agent ended by itself, for example with `/exit` | It stays ended until you restart it |
| You closed every workspace before quitting | Nothing opens by itself; choose **Reopen workspace** in the sidebar |
| You chose **Stop all agents** in the **Agents** tab | Every agent in the grid ends |

You can scroll back through the last 10,000 lines of a pane. **Conversation history** in
its menu has no such limit, if the CLI keeps a record.

## How It Fits Together

1. You open a workspace in a project, or ask your assistant for a terminal.
2. Each pane runs one CLI with that CLI's own account, permissions, and history.
   [CLI Connections](cli-connections) are different: they give your assistant single
   commands to run.
3. The assistant can read and brief panes. Its own actions follow
   [Safety and Approvals](safety-and-approvals); a pane follows its CLI's rules.
4. The side panel, with **Changes**, **Git**, and **Agents**, works for the grid and for
   the coding chats of the [Agentic IDE](agentic-ide).

## Check That It Works

1. Create a workspace with one coding agent in a project without private data.
2. Say or write to your assistant: "Tell T1 to summarize this project without changing
   files."
3. The pane should show **Prompt sent** and then the agent's output.

## Troubleshooting

| What you see | What it usually means | What to do |
|---|---|---|
| No coding agent to choose | None is installed, or the app cannot find it | Install one, then open **CLIs** from the quick switcher and check it |
| An instruction reaches no pane | The name was missing or fits several panes, or the work was started by someone else's message or an outside event and the pane acts without asking | Use the call-sign in the pane's title, such as **T2**, or give the instruction yourself |
| A pane says it **stopped unexpectedly** | The CLI crashed | Choose **Restart agent** in the pane's menu |
| A workspace cannot be reopened | Its folder is not reachable | Restore the folder or connect its drive, then try again |
| The text is hard to read with many panes | Each pane is too narrow | Zoom one pane, or spread the agents over several workspaces |

## Next Steps

- Read [Agentic IDE](agentic-ide) for coding chats, reviews, and pull requests.
- Read [CLI Connections](cli-connections) to let your assistant run single commands.
- Review [Safety and Approvals](safety-and-approvals) before you give an agent more
  access.
