---
title: "Factory"
slug: factory
summary: "Watch your coding chats as a 3D scene, answer waiting agents, and start new orders from this early, experimental view."
section: "Extend and automate"
section_order: 5
order: 14
diataxis: explanation
status: active
owner: maintainers
last_reviewed: 2026-12-29
phase: "-"
audience: end-user
tags: [factory, coding-agents, 3d, orders, experimental]
related: [agentic-ide, ideas-and-implementation, desktop-app-tour]
---

Factory shows your coding chats as a place you can look at. Each chat with a coding agent
is an order, and what the agent produces becomes a workpiece. It is a second view of the
same work: everything you can do here you can also do in your coding chats.

> [!warning] Factory is an early preview. The app marks the walkable hall as **BETA** and
> says that it does not work properly yet. Use your coding chats when it matters.

## Before You Start

- Have at least one coding chat. Without one there is nothing to show. See
  [Agentic IDE](agentic-ide).
- The walkable hall needs 3D graphics. Without them your orders are still listed.
- The landscape **Fjord Works** needs a separate renderer on the same computer. The app
  does not install it; it is a developer project in the source code.

## Open Factory

Press **Ctrl+Space** (**Option+Space** on a Mac), type `Factory`, and press **Enter**.
Factory fills the window. There are two scenes:

| Scene | What it shows | How to reach it |
|---|---|---|
| **Fjord Works** | A landscape with building sites at **Summit**, **Valley**, and **Harbor**, one project per site | It opens first |
| The hall | A production line with one line per order that you can walk through | Select **Orders** at the top |

Select **Fjord Works** in the hall to go back.

## Use Fjord Works

1. **Choose a site** with **Previous site** and **Next site**.
2. **Assign a project.** Pick one under **Projects** and select **Build here**.
3. **Read the project.** **Crew** lists its agents and **Workpieces** its results. Select
   an agent to open its chat, or a workpiece to see that exact version.

This list works without the renderer. Then the picture is missing and the page says
**Waiting for the local Unreal renderer**. Which project stands where is saved on this
computer only.

## Use the Hall and the Handheld

The **Works handheld** is the list that belongs to the hall. Press **Tab** to open or
close it.

| Tab | Use it to |
|---|---|
| **Orders** | See every order, follow one, message its agent, or select **Open thread** |
| **Questions** | Answer an agent, or **Allow** or **Decline** what it asks to run |
| **New order** | Describe a result and choose the agents and the folder |
| **Settings** | Choose the graphics quality, or **Less camera motion** |

Walk with **W A S D**, run with **Shift**, jump with **Space**, and change the view with
**V**. Drag to look around.

> [!note] A new order is real work. Every agent you choose starts a chat of its own and
> uses your accounts.

## How It Fits Together

1. A coding chat is created, here or in the [Agentic IDE](agentic-ide).
2. Factory reads the same events as the chat: text, changed files, checks, and questions.
   It invents nothing. A check that did not run is shown as **No recorded check**.
3. An answer or message from the handheld goes to the chat named on it and to no other.
4. An allowed command runs with the permissions of that chat, as if you had allowed it
   there. See [Safety and Approvals](safety-and-approvals).

## Check That It Works

1. Open a coding chat and ask for a one-line summary of a project, without changes.
2. Open **Factory** and select **Orders**.
3. The chat appears in the handheld under **Orders**. **Open thread** leads back to it.

## Troubleshooting

| What you see | What it usually means | What to do |
|---|---|---|
| **Waiting for the local Unreal renderer** | The separate renderer is not running | Use the list on the right, or select **Orders** for the hall |
| **The Factory needs 3D graphics** | This computer or window offers no 3D graphics | Use the handheld, or your coding chats |
| The hall is slow | The graphics are too heavy for this computer | Open **Settings** on the handheld and choose **Reduced** |
| **No coding agent has an order right now** | There is no coding chat to show, or it is archived | Start a chat in the [Agentic IDE](agentic-ide) |

## Next Steps

- Read [Agentic IDE](agentic-ide) for the chats behind every order.
- Read [Ideas & Implementation](ideas-and-implementation) for work your assistant proposes
  in your projects.
- Use the [desktop app tour](desktop-app-tour) to find the other pages.
