---
title: "Nodes and Files"
slug: outputs-and-files
summary: "Find generated files, preview them safely, open them in another app, and recover unfinished work when available."
section: "Everyday use"
section_order: 2
order: 5
diataxis: howto
status: active
owner: maintainers
last_reviewed: 2026-12-28
phase: "-"
audience: end-user
tags: [outputs, files, jarvis-agents, missions, previews]
related: [chats, jarvis-agents, privacy-and-local-data]
---

**Nodes** in the sidebar is the library of everything your assistant and its
agents made for you: documents, slides, sheets, analytics, whiteboards, clips,
pages, and the runs that produced them.

Nodes is not a chat attachment library. Review a result there, then keep a copy
when the file matters to you.

## Before You Start

- Ask your assistant for a page, such as "make a dashboard of it", or give it a
  task that produces a file.
- Use the local desktop app to reveal a file in the host's file manager. A
  remote browser cannot open folders on your computer.

> [!warning] Review every generated file. A protected preview reduces browser
> risk but does not prove the file is correct or safe.

## Know Where Your Files Go

| Experience | What happens | In Nodes? |
|---|---|---|
| **Chat** | A file you attach belongs to your message. | No. |
| **Agentic IDE** | An IDE pane edits the project folder you opened. Those edits remain in that project. | No. The project folder is the source of truth. |
| Work your assistant or its agents do for you | Pages and files are archived, and approved mission files get a visible copy. | Yes. |

## Find, Preview, and Open a Result

1. Select **Nodes** in the sidebar. **All**, **Favorites**, **Kept current**, and
   **Runs** narrow the library; **Search** and **Filter and sort** help with a
   long one. A run without a page of its own is under **Runs**.
2. Select an entry to open it. **Preview** draws the page or file, **Code** shows
   its source, **Files** lists what the run saved, and **Run** shows its steps.
3. Check the status of a run. A running result may change. **success** means
   review approved it, not that every fact is correct.
4. In **Files**, select a file to see it. Common text, data, configuration, and
   source files show up to 1 MiB; a larger one is shortened. The list holds up to
   200 files.
5. Use the menu for **Open in browser**, **Save a copy**, or **Show in folder**.
   **Share** prepares a file, a PDF, an image, or a link that opens in your own
   Dodaios. Nothing is uploaded.
6. To change a page, use **Edit** on its texts or **Add comment** at a place, or
   ask your assistant. **Undo last change** goes back one version.

In a browser or on a headless server, showing a file in its folder is
unavailable. Common text and source files open on a protected page up to 2 MiB,
plus PDF, HTML, and common images.

## Keep or Download a Generated File

**Save a copy** downloads the file you are looking at.

Files of an approved mission are also copied to a visible folder on the host
running Dodaios. Windows normally uses **Downloads > Dodaios-Outputs** (keeping an
existing `Jarvis-Outputs` folder if present), falling back to the Desktop or home
folder. macOS, Linux, and headless hosts normally use `~/dodaios-outputs`
(or an existing `~/jarvis-outputs`); an unwritable home can fall back to a
temporary folder.
The delivered copy uses the file name rather than the mission's internal path,
and name collisions never overwrite a different file.

Partial files of failed, cancelled, or unreviewed missions are not copied
automatically.

## Understand Incomplete and Recovered Results

| Status | Meaning | Next action |
|---|---|---|
| **running** | The mission is active | Wait, or use **Hold to abort**. |
| **success** | Review approved it | Inspect and use the delivered copy. |
| **Needs review** | A file remains without final approval | Inspect carefully or select **Restart**. |
| **cancelled** | You stopped it | Inspect partial files or select **Continue**. |
| **error** | It failed, timed out, or was recovered | Inspect partial files or select **Restart**. |
| **unknown** | A folder remains without a matching mission record | Use only files you can review; the status cannot be rebuilt. |

After an interruption, a recent card may stay **running** briefly. Recovery
then restores a recorded terminal status or marks abandoned work **error**
while preserving identifiable archived files.

**Continue** and **Restart** create a linked mission from the stored request;
they do not resume or alter the old run. A destructive request requires
**Confirm re-run**, unless **App actions** is on **Bypass**, the default (see
[Safety and Approvals](safety-and-approvals)). Request revisions to successful work in [Chats](chats).

## Retention, Deletion, and Privacy

- Runs that saved files stay until you delete them. At startup, folders without
  any saved file that are unchanged for at least 14 days are removed.
- **Delete…** in an entry's menu removes a node with its earlier versions, a file,
  or a run with everything it produced. This cannot be undone. Stop a running
  one first.
- Copies in the visible folder are separate. Delete them in the operating
  system's file manager.

The files of a run exclude worker settings, logs, review notes, credential state,
and scratch data, and normally key files such as `.env`. The preview is not an antivirus, secret, or correctness check.
Never put passwords, API keys, tokens, or private keys in a deliverable.

Delivered files, manual copies, chat uploads, transfers, and provider data have
separate lifetimes. [Privacy and Local Data](privacy-and-local-data) explains
why deleting one copy does not delete every trace.

## How It Fits Together

1. You ask for a page or a file, or a request is delegated when isolated work is
   needed.
2. The run archives its results; a mission also sends them through review.
3. Nodes shows results, partial files, and recovery actions. The assistant's panel
   lists its newest files under **Activity > Outputs**.
4. Approval of a mission creates a separate visible copy.
5. The chat can discuss a node; [Agentic IDE](agentic-ide) continues to manage its
   own project files.

## Check That It Works

1. Ask your assistant to create a small, non-private checklist page.
2. Open **Nodes**, select the newest entry, and wait until it is finished.
3. Confirm that its **Preview** appears.
4. Choose **Save a copy** and open the saved file.

It works when the result appears and the saved copy opens.

## Troubleshooting

| What you see | Likely cause | What to do |
|---|---|---|
| **Nothing here yet** | Nothing was made yet, or a filter hides it | Clear the filter, or ask your assistant for a page. |
| A page is missing from **All** | The run saved no page | Look under **Runs**. |
| **This session has no saved files** | No deliverable was archived | Read the status and reason, fix the underlying problem, then retry when offered. |
| An entry stays **running** after interruption | Recovery is protecting recent work from a false failure | Wait for reconciliation; restart if it later becomes **error**. |
| Preview is shortened or cannot be drawn | Its size or format is unsupported there | Use **Save a copy** and open it in a desktop app. |

For persistent loading, connection, or provider problems, see
[Troubleshooting](troubleshooting).

## Next Steps

- Read [Dodaios-Agents](jarvis-agents) for mission review and recovery.
- Read [Chats](chats) for attaching files to a message.
- Review [Privacy and Local Data](privacy-and-local-data) before sensitive work.
