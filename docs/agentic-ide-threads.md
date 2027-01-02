# Agentic IDE: thread layout

Coding work shows in the main area in one of two layouts:

- **Threads** — one conversation with a coding agent at a time.
- **Terminal grid** — workspaces of terminal panes, each running a coding CLI.

The top bar switches between them (**Chat** and **Grid**, `layout/TopBar.tsx`).
There is no switch between the assistant and the coding agents. The app has one
sidebar, the same on every page, and what is
clicked in it decides what the main area shows: the assistant's row opens its
conversation, a thread row opens that thread, and a workspace row, listed while the
grid is on screen, opens its panes. Nothing stops when the main area changes:
the grid stays mounted behind the thread view, both stay mounted behind the
assistant's conversation, so terminals, running turns and a call go on and
come back exactly as they were. What was typed and not sent is kept per
conversation.

## What a thread is

A thread is an agent-chat session on the IDE's own surface (`agent`). The
coding CLI — Claude Code, Codex, OpenCode, Grok Build, Antigravity, … — is
driven through its own binary (`dodaios/agent_chat/runner_cli/`), so its
tools, skills, MCP servers, permissions and subscription login are the CLI's,
and the conversation is the CLI's own session (resumed with its own id). No
second harness sits in between.

A thread belongs to a project: the one it was started in, else the deepest
connected project folder that holds the thread's folder.

## Forking at an answer

A fork stores its own event log through the selected completed answer, even
when the parent is still running a later turn. Its first send never loads
the parent's mutable provider session. The last copied `turn_finished`
marks the boundary between inherited history and the branch's own work.

API runners receive the inherited user and assistant messages in their
original roles. CLI and ACP runners that accept a single prompt receive the
same text as quoted JSON before the new question when opening a session.
Subsequent sends resume the branch's own session when supported. A runner
without resume receives the conversation again. No historical tool calls,
approvals, or handover packets are sent. The provider's context window and
the system command length limit for argument-based runners still apply.
A same-folder fork shares files on disk. A worktree fork can restore the
selected checkpoint when one exists.

## Changed files under a finished turn

Every finished turn that changed files shows a card with them, for every
runner. When a turn ends, `agent_chat/turn_file_report.py` asks Git on a worker
thread and stores the answer as a `turn_files` event. `agentic_ide/turn_files.py`
reads three sources: the files the editing calls named, the commits the turn's
commands made, and changed files that were written while one of its commands
ran. Worktrees the agent made and other repositories it edited are read too.
Both sides of each diff are kept as Git objects under `refs/dodaios/turn-files/`,
so a row opens the same change after a commit or after the worktree is gone.

In a folder another running thread shares, a command-written file counts only
when a command of the turn names it. The card then says that some changes may
not be listed. Without the event (an older turn, a thread on another computer,
a folder without Git) the card lists what the editing calls name. Undo opens the
time machine and shows only when the turn worked in the thread's own checkout.


## Time machine

Use [Time machine](coding-time-machine.md) under a completed coding answer
to undo individual edits. A saved entry in the chat opens a new preview to
reverse the operation without losing later messages or unrelated changes.

## Sidebar

The sidebar has two columns on two grounds. The rail on the left shares the
window frame's darkest ground with the caption: the house (it always brings
the list back; from another page it returns to the chat page that was open
last, from the assistant's conversation it shows the coding chats, and from a
coding chat it opens the assistant's conversation), the pages reached most
(Plugins, Dictation, Nodes, Code Review, Ideas & Implementation, Factory,
Appshots), what needs the person, and at its
foot the marketplace, the update button and the person's own button. It is
52 px wide with 36 px tiles. The list beside it is a panel one step lighter,
with a line along its left and top edge; the top line runs straight on over
the main area, whose corner is square. The first caption button folds the list
away and brings it back, and the list can be dragged wider or shut; shut, the
rail stands alone with the assistant under the house. On a page that fills the
window (Docs, Memory, Factory) or lies over it (the Settings pages) there is no
sidebar, so the first caption button is Home there and does what the house does
(`SectionNavButtons.tsx`, `lib/fullscreenSections.ts`). Plugins, MCPs and Skills
stand beside the rail with a list of their own, which the button folds. Beside it stand Back and Forward over the places
visited (`store/viewHistory.ts`). A place is the page plus what is open in it:
the thread, the file, the side panel's tab, a page's own detail. One press is
one step; typing, and what the app changes on its own, is none. Back passes
over what was deleted and stays disabled with nowhere to go. A store adds its
part with `registerPlacePart`, a page keeps its open detail in `useNavState`.

Every row of the list is 30 px high. Groups are set apart by space and a
quiet heading, with no lines between them. Top to bottom:

- **The head**, which does not scroll: a title whose menu holds what one starts
  now and then (New team thread, Dodaios Live, Connect project, the quick
  switcher), search over the coding chats as a small icon at its right end,
  and two rows: New chat (in the project in view, else the pinned or first
  one) and the assistant.
- **The assistant's row** shows its face, the name the person gave it, a dot
  for the voice path (green ready, amber starting, red broken) and a mark for
  the conversation (a spinner while a turn runs, a blue dot for what arrived
  while another page was on screen).
- **Pinned:** above the projects, and only while something is pinned. A thread
  gets in with the pin on its row (shown on hover), from its row menu ("Pin
  chat"), or by being dragged onto the group. A pinned thread leaves its
  project's list and returns there when it is unpinned.
- **Projects:** every connected folder (the folder icon connects another). A
  folder with threads is open until the person shuts it; it lists twenty of
  its threads, newest first, with day lines, then "Show more", and its
  archive. The chats' names stand flush under the folder's name. The person
  can set an order of their own: drag a thread within its folder, press Alt
  with Arrow Up or Down on its row, or use "Move up" and "Move down" in the
  row menu. A folder ordered by hand shows no day lines, and "Sort project by
  recent activity" in the row menu returns it to newest first. A shut
  project with a working thread shows a spinner. The folder's menu also starts a terminal workspace in it.
- **Chat groups:** inside a project, chats of one task can stand under a name
  of their own. A group is not a folder: it creates nothing on disk and changes
  nothing about where its chats run. Groups stand above the chats in none.
  Their heading folds them, shows how many chats they hold and, folded, what
  the most pressing one needs. A group starts from the project's menu ("New
  chat group") or from a chat's ("Add to group…", which finds a group by typing
  or creates one). Chats are dragged onto a heading or between a group's rows,
  and out again beside a chat in no group. The heading's menu starts a new chat
  in the group, renames, moves and dissolves it; dissolving keeps the chats.
  "Icon and color…" there offers forty icons and takes any emoji. A new group
  starts with the stacked layers in a colour its project does not use yet. Dragging a heading, or Alt with an arrow key on it, moves the group.
  A pinned or archived chat keeps its group and returns to it. A fork, a
  handover into a new chat and the same first message for one more model join
  the group of their source.
- **Workspaces:** while the grid is on screen, the list shows its workspaces under
  their projects instead of the threads (`IdeProjectTree.tsx`).

There is no "Recent" group: one was tried for half a day (2026-12-01) and
listed every thread a second time.

Groups, pins, the archive, flags and a folder's manual order are stored with
the chats (`dodaios/agent_chat/thread_groups.py`, `thread_marks.py`), so every
window and every agent sees the same ones. `GET /api/agent-chat/thread-groups`
and `GET /api/agent-chat/thread-marks` list them; a change is announced to open
windows under the topics `thread_groups` and `thread_marks`. The window keeps a
copy of the marks in `localStorage` to draw the list before the backend
answered, and hands over once what it kept there before they moved. Which
folders and groups are folded, what is unread and the flags' names stay in the
browser profile. A group decides which project its chats are listed in.

A thread is named by the title its
CLI gave the conversation (Claude Code's session title, Codex's thread name —
`cli_title` on `GET /api/agent-chat/sessions?surface=agent`), until the person
renames it; before the CLI names it, the first message is the name. The row
starts with the CLI's logo; its end shows how long ago it last moved, a spinner
while it works, an amber dot while it waits for an approval and a blue dot for
news since it was last opened.

The pull request icon belongs to the thread that opened the pull request
and to any later thread that published an update through the landing script.
All runners share the same tool events. For a creation, GitHub's creation
time must match the recorded call. For an update, the script's push and
confirmation must name the same repository and head branch GitHub reports
for that number. This works even after the worktree is gone. Reading a link
or a log alone cannot prove an update. A runner that reports neither a
receipt nor a branch can only be matched from a call-free turn's answer
and the creation time. Verified links survive restarts.

A fork starts with a copy of its source's calls, which alone prove nothing:
the fork may turn to something else. A pull request named there gets the
icon on the fork's row once the fork goes on with it: it commits to that
branch, a push to it shows up in a call or in a landing log it reads, or it
marks the pull request ready or merges it.

## Thread view

- **New thread:** the "New chat" row in the sidebar's head, or the pen on a hovered project row. The empty thread asks what
  to build in the project; the project name is a picker.
- **Title bar:** an open thread has the same controls as a grid pane's
  header: review the changes in the thread's folder, show them in the Git
  tab, more actions (rename, new thread, archive), fold the sidebar's list
  away for more room, a new thread in the project, and close — which
  moves the thread to the archive (not while it works or waits for an
  approval). After the title stands the thread's code (`#3f9a2c`); a click
  copies it for Dodaios (see "Pointing Dodaios at a coding agent").
- **Export as Markdown:** the title bar's download button (also in its menu)
  saves the whole conversation as `<title>.md`. The file starts with the
  title; every message follows in the order it was written, under a heading
  with who wrote it and when: date, time and time zone of this computer
  (`## You — 2026-12-03 19:17:05 UTC+01:00`). A message stored without a
  time gets its speaker alone. The bodies are the messages as written,
  Markdown and code fences included. It is read from the stored conversation
  at the click, so messages the window has not loaded are in it; the agent's
  work is not (thinking, tool calls and their output, approvals, usage,
  status lines), nor a message taken back with Escape. The desktop app
  writes the file into Downloads and says where; a browser gets a normal
  download. When it fails, a message says so and no file is written. The
  same for every coding agent (`components/agentic/threads/exportThread.ts`,
  `lib/conversationMarkdown.ts`).
- **Overview:** while no side panel is open, a card stands at the top right of
  the conversation and says what the thread's agent touched. Four rows lead
  into the side panel or the terminal: **Changes** with the folder's
  uncommitted files and their lines, **Files** with the folder's name,
  **Terminal** with how many the folder has open, **Git** with the branch.
  Below them, each only when the thread has it: the **dev servers** running out
  of the thread's folder, each with its address, what runs and for how long, and
  a button that stops it; the **background tasks**
  running beside the agent right now (a shell it sent to the background, a
  background agent, a monitor), each with how long it has run; its **pull
  requests** with how each stands (checks running or failed, awaiting review,
  in the merge queue, merged; the same wording as the Agents tab); the
  **files the agent edited**, newest first, with the lines of all its edits to
  each (its sub-agents' included); the **links** the agent named in its
  answers, newest first, each address once, under the name the conversation
  gives it; and its **to-do list** as a progress bar with the step it is on
  while entries are open. A click on a row opens what it names: the tab, the
  terminal drawer, the pull request or link in the Browser tab, the file
  beside the conversation with what the agent changed in it, a background
  agent's conversation (a background shell has nothing to open). Longer lists
  fold after three pull requests and four files, tasks or links.

  A dev server is a web server whose process works in the thread's folder,
  whoever started it: the agent, the terminal drawer or a terminal outside the
  app. It is still listed after the turn has ended and after a restart of
  Dodaios. Threads that share a checkout share its servers; a worktree inside
  the folder keeps its own. Only what answers HTTP counts, so a database does
  not, and never this app, a coding CLI, an MCP server or a browser. A server
  inside a container or a virtual machine works in no folder of this computer
  and is not found. Stop ends the server and everything below it, and what
  restarts it by itself (a reloader); the command around it goes on or ends as
  if the server had quit. It takes only a handle the last reading gave out, for
  the process that was measured. The list is read when the card shows, after a
  step of the thread and every ten seconds, never while card or window is
  hidden. A thread on another computer has none, and a person looking at the
  app from another device sees what runs but cannot open or stop it
  (`dodaios/agentic_ide/dev_servers.py`, `threads/ThreadServers.tsx`).

  Background tasks come from the `background_tasks` event, which the runner
  sends whenever the list changes, also while the agent still writes; a turn
  that only waits adds what it waits for by name (`background_wait`), and the
  list is gone once the turn is over. Claude Code's stream names its tasks and
  says which of them the agent waits for in its own message (a slow command, a
  sub-agent it called): those are not background tasks and are not listed
  until the agent sends them to the background. Grok Build's tool results name
  what was started in the background; a CLI that names no background work sends
  nothing, and its threads show no such section
  (`components/agentchat/backgroundWork.ts`). A link is what an answer of the
  thread's own agent shows as one: a Markdown link, a bare address, or a code
  span that is nothing but an address (a dev server). Addresses in a code
  block, pictures, a sub-agent's report, the person's own messages and a pull
  request already listed above are left out (`threads/threadLinks.ts`). Opening any side panel takes the card
  away; closing it brings the card back. The title bar's overview button folds
  it away for every thread, and the choice is kept. A wide column keeps the
  conversation centred beside the card; a narrower one moves the conversation
  over as far as the card needs; in a column too narrow for both, the card
  opens over the conversation from the title bar's button and closes on a
  press elsewhere. The main column only: a side column, a new thread without
  a message and a team's shared view have none (a member's own thread has it). Every count is read from the thread
  (its tool calls, its folder, GitHub's answer for it), so the card is the
  same for every coding agent, and a row shows no number before it is known
  (`components/agentic/threads/ThreadOverview.tsx`, `threadOverviewModel.ts`,
  `store/threadOverview.ts`).
- **Conversation:** the person's messages on the right, the agent's answer as
  reading text, the work in between as folded rows ("Ran 3 commands, read 2
  files") that open to each call, its diff or its output. A running turn ends
  in a live "Working for 12s" line; a finished one says how long it worked and
  which files it changed. When the agent has written its message but still
  waits for background tasks it started (a test run, a push), the line says
  so instead: "Waiting for 2 background tasks · 21m 40s", with the tasks
  named. The agent picks up again when they finish. Grok Build's stream
  names only the tasks its tool results mention (a background shell, a
  sub-agent, a `monitor`); when it waits on work none of them named, the
  wait shows one task called "background work". While tasks are open the turn
  waits as long as they run; there is no clock.
- **Files an answer names:** a path in inline code (`core/config.py:3134`,
  `docs/`) or a link worded as its file (`[app.ts:42](src/app.ts#L42)`) is
  drawn as a file reference: the explorer's file-type glyph (a folder glyph
  for a folder), then the name and the line in the accent colour
  (`config.py · L3134`). Two named files with the same name get the parent
  folder that tells them apart (`memory.py · society`). The path as written
  shows on hover. A click opens a file in the side panel's File tab at that
  line, marked and in view. Code opens with [syntax highlighting](code-editor.md#syntax-highlighting)
  even when the File tab is showing its initial preview.
  A folder opens there too, as a list of its
  entries, and each entry opens the same way.
  A relative path that is not in the thread's folder as written is looked
  for in the project: the one file or folder whose path ends in it (agents
  often name a file from inside a package, `core/config.py` for
  `dodaios/core/config.py`), with the project folder's own name in front
  removed, or the one file of that bare name. Several that fit open
  nothing, so no guess opens the wrong file. After that the home folder is
  tried. The candidates come from the composer's file search (`@`) in the
  thread's own folder, so it works whichever workspace is open; the match
  lives in `components/agentic/threads/projectPathMatch.ts`.
- **Visuals:** an answer can show a picture instead of describing it. A
  fenced `mermaid`, `svg` or `html` block is drawn as a figure, and a picture
  or a self-contained HTML page the agent saved is shown where it is linked
  with image syntax. Every coding agent is told so
  ([`thread-visuals.md`](thread-visuals.md)).
- **To-do list:** a coding agent may keep a to-do list for a longer job and
  tick its entries off as it goes. The conversation shows the list as one
  checklist card: a check on what is done, a turning ring on the entry in
  work, a dashed ring on what is still open. The card stands where the agent
  last changed the list, so the work on the entry it began reads right under
  it; a finished turn folds the card with the rest of its work. Earlier
  changes are steps of the folded rows ("Completed the draft, started the
  review"), and each opens to the list as it stood then. A checked entry says
  at its right end how long it took: from the call that began it to the call
  that checked it off, working time only (the time between two turns, while
  the agent waited for the person, does not count). An entry the agent ticked
  off without beginning it took the time since the entry before it was
  checked off; when one call ticks several such entries at once, or the
  entry took under a second, no time shows. A list of more than
  eight entries folds the finished ones on top and the far ones below. The
  list is read from the agent's own tools: Claude Code's task tools or
  `TodoWrite`, Codex's plan, an ACP agent's `plan` update, and the list tools
  of the other CLIs. Claude Code gives its list tools to its newer models
  only when the host asks, so a coding thread starts it with
  `CLAUDE_CODE_ENABLE_TODO_TOOLS=true`; the variable set to `false` in the
  app's own environment leaves them off. Codex's stream says only whether an
  entry is done, so a Codex list has checks and open entries and no ring.
- **Sub-agents:** an agent that starts sub-agents shows each one in the
  conversation. Every runner, the ACP ones included, reports them as
  `subagent_started` and `subagent_finished` from one shared table of spawn
  tools (`dodaios/agent_chat/subagent_events.py`; the frontend copy in
  `threads/subagents.ts` must stay in step). Codex, Antigravity, OpenCode and
  Grok Build do not name every sub-agent in their stream, so the thread also
  reads their transcripts from disk while a turn runs
  (`GET /api/agent-chat/sessions/{session_id}/subagents`, every four seconds,
  up to four levels deep). The catalog row's `subagent_discovery` flag says
  which runners need that.
- **When a turn ends:** as soon as the CLI sent its final answer, is idle
  and has nothing running in the background. A background task that ends
  after an answer wakes the agent again, and its next answer still belongs
  to the turn. Behind the finished turn the CLI shuts down by itself
  (SessionEnd/Stop hooks, a session-file flush); it is ended only after it
  printed nothing for two minutes (15 s once the thread's next turn waits
  for it). Stop also ends that wait. A process the CLI left behind that
  still holds its output open does not hold the turn either.
- **Composer:** one toolbar — coding agent and model, reasoning effort, access
  mode — beside the paperclip and the send button. Between turns a started
  thread can move to another connected coding agent: the new one is handed the
  thread's history, and the access mode is carried over to its closest level.
  A thread keeps at most one conversation of each agent: going back to one it
  used resumes it, told only what happened since its last answer. A new thread
  starts new ones, and so do a cleared thread and a changed folder or computer.
  Claude threads load the connectors of the signed-in Claude account, which adds
  context to every message; the switch for them is on the Subscriptions tab
  (`[agentic_ide] thread_account_connectors`).
  While a turn runs, and in a team member's thread, the agent stays. A new
  thread starts on the
  agent, model, effort and access the person picked last (else the newest
  thread's). The model list of Codex, Antigravity, Grok Build and OpenCode is
  the CLI's own, saved in `agent_chat/cli_models.json` in the data folder and
  read again in the background; the catalog answers at once and sets
  `models_loading` while a read runs (`dodaios/agent_chat/model_lists.py`).
  Drop, paste or attach files and images. Use `@` for file mentions where
  supported and `/` for the agent's commands and skills. If a skill shares
  a command name, choose its `/skill:name` entry. The thread translates
  the skill back to the runner's native spelling when sending it.

  In a coding thread, type `$` for Dodaios actions. Pick `$ship` and select
  a GitHub pull request or paste its URL. Assign code review, security,
  privacy and approval separately. A connected runner can fill multiple
  roles. Each selected provider receives the diff. Turn off merging before
  starting for a read-only review. You can copy feedback to a draft.
  With merging enabled, approval applies to the selected revision. A
  changed revision, missing checks or unresolved discussions block merging.

  On Claude Code and GLM the `/`
  list is the one the CLI itself reports: its built-in commands (`/goal`,
  `/compact`, `/context`, ...), the skills and the plugin commands, each with
  its description, and the line under the list says what the highlighted one
  takes after its name. A thread that has not run a turn asks the CLI for the
  list (about a second, no model call, no session kept, no hook run); a turn
  refreshes it as it runs. The message goes to the CLI as typed, so the
  command runs there and its answer is the turn's answer (`/btw` and `/clear`
  are the two Dodaios carries out itself, below). Every other coding agent
  has a `/` list too (`TRIGGERS_BY_RUNNER` in
  `dodaios/agent_chat/typeahead.py`; only a custom CLI has none). The list has
  two parts. The first is the commands the thread carries out itself, with no
  model turn (`dodaios/agent_chat/thread_commands.py`): `/clear`, `/rename`,
  `/status` and `/diff` everywhere, `/model`, `/effort`, `/plan` and
  `/permissions` where the CLI has that switch, `/usage` on Grok Build and
  `/ask` on Cursor. Their answer is a notice in the thread (`thread_command`).
  The second part is the CLI's own: its skills and saved commands read from
  disk, or the list the CLI reports (Devin reports it over ACP). Codex
  `/review` runs `codex exec review`, Codex `/compact` compacts the
  conversation through the Codex app server, and an OpenCode command goes to
  the CLI as `--command <name>`. A message with an attachment is never read
  as a thread command. Nothing is put in
  front of a message that opens with a command (not even the effort note),
  because the CLI runs a command only as the message's first word. The menu groups
  adjacent suggestions and shows icons, filenames and parent folders. A file pick
  inserts the full relative path. Provider descriptions stay visible. Built-in
  commands can supply localized descriptions for display and search.
  In the text box a command the seat knows, a known skill and a picked
  `@file` are drawn in blue; a name the seat does not know stays plain, which
  shows a typo before it is sent. An approval or a question the
  agent waits on opens at the top of the composer. A message sent while the
  turn is open goes into that turn on Claude Code and GLM, pictures included:
  while the agent works, and while it waits for its background tasks after
  an answer. It shows in the turn as the person's own line and the agent
  answers it at once; the wait for the tasks goes on. Every other coding
  agent, and a message with tool picks, queues it as the next turn; after
  Stop the queue waits.
- **Earlier messages:** Arrow Up in the empty composer brings back what the
  person sent in this thread, one message per press; Arrow Down goes forward
  again to the empty box. A changed message is a new draft, and the arrows
  move the caret again. Quotes and files are not brought back
  (`threads/usePromptRecall.ts`).
- **Find in conversation:** Ctrl+F (Cmd+F on a Mac) searches the whole thread
  for words in the person's messages and the agent's answers, also in messages
  the page has not drawn yet. It starts at the newest one; Enter goes to the
  one before, Shift+Enter to the one after, Escape closes. Work folded behind
  "Worked for" is not searched. In a terminal, in an editor and in the side
  panel the keys keep their own meaning (`threads/ThreadFind.tsx`).
- **Side questions (`/btw`):** on Claude Code and GLM, `/btw <question>`
  asks the agent something without stopping or steering its work, at any
  time. Print mode has no `/btw`, so Dodaios answers it
  (`dodaios/agent_chat/aside.py`): a copy of the conversation
  (`--resume --fork-session --no-session-persistence --max-turns 1`) answers
  once from what the conversation holds so far and is not saved. The copy
  runs the thread's own command line (model, system prompt, tools, MCP
  servers), so it reads the conversation from the prompt cache the thread
  already warmed; only its permission mode is `default`, and every tool call
  it tries is refused. A background task the thread has open (a shell
  command, a sub-agent) shows up in the copy as a stopped task; Claude Code
  answers its notice first with an empty result, which the copy skips, so the
  answer is always the one to the question. The question and its answer are
  one card in the thread, marked as not part of the conversation, with a
  Close button; the agent never sees either. A question that needs tools says
  so and should be sent as a normal message; a run that fails names its error
  on the card. Other coding agents get `/btw` as plain text.
- **Clear (`/clear`):** `/clear` (also `/reset` and `/new`, the names Claude
  Code lists for it) starts the thread's conversation over, on every coding
  agent. The thread shows empty with one line, "Conversation cleared", and
  the agent's next turn opens a new conversation of its CLI with an empty
  context. Dodaios does this itself (`dodaios/agent_chat/thread_clear.py`):
  no turn runs and no message is written. Run as a turn, the CLI's own
  `/clear` answered with a new, empty conversation while the thread went on
  resuming the old one, so nothing was cleared. A `conversation_cleared`
  event marks where the conversation starts; the events before it stay in
  the chat database, and no reader returns them (the timeline, the thread
  search, a report on the thread, a fork). A name after the command
  (`/clear login bug`) becomes the thread's title; without one, a title the
  first message gave makes room for the next first message, and a title the
  person typed stays. Typed while the agent works, the command waits like any
  other message and clears once the turn is over; it is never typed into the
  running turn. In a thread that does not exist yet it does nothing. Only the
  person's own command clears: a `/clear` another agent writes into the
  thread, or one sent with a file, is a message. In the `/` list its line
  says what the thread does with it, not what the CLI's terminal does (the
  CLI's own line points to `/resume`, which a thread does not have).
- **Under the composer:** a strip that says where the agent works — the
  current checkout or a fresh git worktree for a new thread — and on which
  branch (the base of the worktree, or the branch to switch the checkout to),
  plus the machine picker (`ThreadMachineChip.tsx`) for targeting this
  computer, a paired SSH computer, or the active runner's subscription cloud.
- **One message, several models:** the plus beside a new thread's model pick
  adds up to three further models, also the same one again. A bar above the
  composer lists them. Sending starts one thread per model, each in a git
  worktree of its own from the same branch, and shows them side by side as far
  as columns are free (four in all unless **Settings → Threads side by side**
  says otherwise, from two to eight; the list holds every one). Each is an
  ordinary thread from then on. Attached files are copied into each worktree.
  The first model's thread starts first: when that fails, no other starts, and
  the words come back with the picked models. A further
  model that cannot start leaves neither thread nor worktree, and a message
  names it. The backend starts them, so closing the window afterwards loses
  none. They take over the first thread's effort and its access mode, or the
  closest one their agent has. Not every coding CLI has one as strict (some
  cannot ask back in a chat), so the bar says which one each gets, in amber
  when it does more without asking than the one picked, whatever the mode is
  called, or when its access could not be read. In Plan it names the plan and
  the mode it is built in. Escape does not take
  back a message that went to several. Offered in a Git repository on this
  computer only; it works for every coding agent, whatever its CLI
  (`agent_chat_routes/siblings.py`, `threads/AlsoModels.tsx`).
- **Caption buttons:** at the right end of the window caption, beside the
  window buttons. Chat and Grid both show the coding chat, terminal drawer
  and side panel buttons in that order. Over the assistant's conversation the same place holds
  the button of the assistant's own panel. That panel starts shut; a badge at
  the top centre of the conversation (the assistant's pet above its name)
  opens and shuts it too, and the choice is kept in `localStorage`. A shut side panel leaves no rail on the window edge. Its
  button gets an amber dot while an agent of the active workspace waits for
  the person.
- **Coding chat panel:** the left panel icon lights up when a chat is visible,
  including the main conversation. The button opens or hides a separate
  column to the left of the workspace, even with the side panel maximized.
  The column uses the same `ThreadView`, agent picker and first-message
  workflow as a regular thread. Its own chat store keeps the main
  selection and composer intact. New drafts use the editor or grid's
  checkout. The picker follows the sidebar's project assignments and groups,
  omitting archived chats, team members and already visible conversations.
  Changing folders scopes the panel and unsent text to the new checkout.
  When the main chat is covered, picking a chat in the same project from
  the navigation sidebar targets this column and highlights that row. Grid
  shows the active project's history above its usual workspace list while
  the column is open. The sidebar toggle stays independent of the column.
  The panel width is stored locally. Narrow windows use an overlay.
- **Terminal drawer:** the first press opens a plain shell in the folder
  shown by the IDE. The drawer gets its own space below the editor, grid
  and side panel, even when the panel is maximized. Type directly into the
  shell, including Ctrl+B. Grid shortcuts still work in the grid panes.
  After editing a file or drafting a message, click the selected terminal
  tab or the space around the prompt to type in the same shell again.
  Press again to hide the drawer or drag its top edge to resize it.
  Each folder keeps its own tabs and running shells across layout changes.
  Closing a tab ends that shell, and the drawer goes down with the folder's
  last one.
- Changes, files, git and more terminals live in the IDE's side panel, as in
  the grid layout.
- **Agents board:** the side panel's Agents tab shows every thread and every
  terminal agent of the project as a card: the coding agent's mark, the goal,
  the branch or the pull requests the work lives in, and a footer with the
  state and the time of the last activity. Nobody moves a card. Its column
  says what the agent does right now:

  | Column | What stands there |
  |--------|-------------------|
  | Building | the agent works |
  | Waiting | the agent waits for its background tasks, for a usage limit to reset, or sits out one long command, or it is done and its pull request still runs checks, waits for a review or merges by itself |
  | Needs you | the agent asks a question, wants an approval, shows a plan, needs a secret or failed, or it is done and its pull request has failed checks, a merge conflict or requested changes |
  | Ready | the agent is done |

  What the agent does comes first: while it works, its pull requests do not
  move its card. A command counts as waited for once the agent has done
  nothing else for 30 seconds, so a card does not jump between two columns
  during normal work. A waiting card names what it waits for. The thread list
  carries these readings (`waiting_on`, `needs` and `outcome`, from
  `dodaios/agent_chat/thread_state.py`). A Claude Code terminal's waits come
  from its transcript (`dodaios/agentic_ide/claude_waits.py`); a terminal of
  another CLI shows Building until its turn ends.

  Merged or closed work folds into **Finished** at the foot once it has rested
  for a day. So does a failed turn. A card that works again comes back to the
  columns. In a column, the agent that asks comes first, then the ones at
  work, then the newest. Whether a card was looked at does not count, so a
  click never moves a card. A click on a card opens its thread. A terminal
  agent opens, live, in the same place (`PaneColumn.tsx`): it lies over the
  open thread, which keeps its draft and its scroll position underneath. The
  title bar's close button or a click on any thread leads back, and the agent
  keeps running. The bar's grid button shows the agent in the grid. With the
  grid on screen, a click on a terminal agent's card brings its pane forward
  there. A click on a pull request opens it. A thread at rest can
  be archived from its card. The board starts with the 40 newest threads;
  "Show older" lists the rest. A switch picks the project in view or all
  projects. GitHub is not asked again about a resting thread whose pull
  requests are finished.

### Cloud execution in the machine picker

Coding-agent runners that ship a subscription-backed cloud execution mode can
be targeted directly from the thread machine picker (`ThreadMachineChip.tsx`).
When a cloud target is selected, `Session.computer_id` stores `"cloud"`
(`CLOUD_TARGET`) or `"cloud:<env>"` (`CLOUD_PREFIX`), where `<env>` is an
environment or project identifier validated against
`^[A-Za-z0-9._:/@-]{1,160}$`.

Capabilities are declared in one shared table in
`dodaios/agent_chat/runner_cli/cloud.py` (`RUNNER_CLOUD` and
`cloud_capability()`) and exposed via `GET /api/agent-chat/catalog`; routes and
frontend views gate strictly on `cloud_capability()` rather than hardcoding
runner names:

| Runner | Mode | Environment / project ID | CLI execution (`cloud_runner.py` / `drive.py`) |
|---|---|---|---|
| `claude-cli` | `session` | Optional; self-hosted `ccpool_…` IDs only | `claude --cloud "<prompt>"` opens a session, with `--environment <id>` when a self-hosted one is picked; follow-ups run `claude -p --output-format json --cloud <session_id>` (`stream-json` is unsupported with `--cloud`); supports local apply/teleport and portal links |
| `codex-cli` | `task` | Resolved from the repository on creation | WHAM creates the task. A follow-up carries the stored task ID and the preceding assistant turn ID. The CLI fallback supports initial submission, status, diff and apply. |
| `devin-cli` | `session` | Provider default | The first cloud prompt opens a session. Follow-ups pass its ID with `-r`. |

All other CLI runners and ACP runtimes report `cloud_capability() -> None` and
omit cloud targets from the picker. Selecting a different cloud repository
or branch starts a new conversation. Reopening the same thread keeps its
cloud task.

For async cloud threads (`mode` `"session"` or `"task"`), the backing cloud
routes live in `dodaios/ui/web/agent_chat_routes/cloud.py`:

- `GET /api/agent-chat/cloud/environments?provider=...&surface=...&account_id=...`
- `GET /api/agent-chat/sessions/{session_id}/cloud/status`
- `GET /api/agent-chat/sessions/{session_id}/cloud/diff`
- `POST /api/agent-chat/sessions/{session_id}/cloud/apply`

A Claude Cloud turn reads the session's own event stream
(`claude_cloud_stream.py`) through the same translator as a local Claude Code
turn, so tool calls, sub-agents (`parent_tool_use_id`, `task_*` lines), edited
files and pull requests show the same way, and the cloud's `result` line fills
`turn_finished` with the turn's tokens and cost. A cloud turn has no wall-clock
limit, like a local one: the thread stops watching only once the stream has
been silent for 30 minutes and the session no longer reports it is running
(Codex Cloud: once the task shows no progress for 30 minutes). A provider
cloud takes text only, so a picture attached to a cloud thread keeps its
vision description in the prompt instead of going to the CLI as an image; the
same holds for Codex on a connected computer, whose `--image=` path names a
file on this computer (`plain_chat.native_images_reach`).

### Moving a thread between machines

`dodaios/agent_chat/thread_moves.py` decides what a move keeps. The picker
works at any time:

- **While a turn runs**, the pick is stored as `Session.pending_move`
  (`"here"` for this computer, otherwise the target `computer_id`) instead of
  being refused. The chip shows a clock and the waiting target. The move is
  made when the turn ends (`_send_turn_cleanup`, and `_carry_on` in
  `restore.py` for a turn reattached after a restart), or at the next send
  when the restart itself ended the turn. A pick of the current place
  cancels a waiting move. A target that is gone by then drops the move with
  a notice.
- **Between this computer and an SSH computer** (and between two SSH
  computers) a runner whose conversation lives in a file
  (`CONVERSATION_FILES`: `claude-cli` and `codex-cli`) keeps its
  conversation id. `Session.conversation_on` records where the file still
  is. Right before the next turn, `carry_for_turn` pulls the file here or
  pushes it to the target with `remote.pull_conversation` /
  `remote.push_conversation`, into the account's seat home and the remote
  project folder (`remote.remote_folder_of`, the same mapping as the code
  copy). If the copy fails, the turn starts a new conversation with the
  context handover summary and a `carry_failed` notice names the source.
- **From a provider cloud to this computer**, a runner whose capability sets
  `continues_locally` stores `vendor_session = "teleport:<cloud id>"`. Its
  next local turn runs with `--teleport <id>`: the CLI checks the git state,
  fetches the cloud session, checks out its branch and continues the same
  conversation; the stream's first line names the local id, which replaces
  the marker. `ThreadCloudBar.tsx` offers this as "Continue here".
  Teleport needs a clean working tree in the same repository and the
  subscription sign-in the cloud session ran under.
- **Every other move** (into a provider cloud, or a runner without a
  conversation file) starts a new conversation there; the first turn gets
  the context handover summary of the thread so far. A provider cloud cannot
  adopt a local conversation, so this direction is one-way by design.

Each move leaves a `thread_moved` notice in the timeline
(`ThreadNoticeLines.tsx`): where the thread runs now and whether the agent
kept its conversation, continues the cloud one, or starts fresh.

A Claude Cloud turn reads the session's own event stream
(`claude_cloud_stream.py`) through the same translator as a local Claude Code
turn, so tool calls, sub-agents (`parent_tool_use_id`, `task_*` lines), edited
files and pull requests show the same way, and the cloud's `result` line fills
`turn_finished` with the turn's tokens and cost. A cloud turn has no wall-clock
limit, like a local one: the thread stops watching only once the stream has
been silent for 30 minutes and the session no longer reports it is running
(Codex Cloud: once the task shows no progress for 30 minutes). A provider
cloud takes text only, so a picture attached to a cloud thread keeps its
vision description in the prompt instead of going to the CLI as an image; the
same holds for Codex on a connected computer, whose `--image=` path names a
file on this computer (`plain_chat.native_images_reach`).

### Moving a thread between machines

`dodaios/agent_chat/thread_moves.py` decides what a move keeps. The picker
works at any time:

- **While a turn runs**, the pick is stored as `Session.pending_move`
  (`"here"` for this computer, otherwise the target `computer_id`) instead of
  being refused. The chip shows a clock and the waiting target. The move is
  made when the turn ends (`_send_turn_cleanup`, and `_carry_on` in
  `restore.py` for a turn reattached after a restart), or at the next send
  when the restart itself ended the turn. A pick of the current place
  cancels a waiting move. A target that is gone by then drops the move with
  a notice.
- **Between this computer and an SSH computer** (and between two SSH
  computers) a runner whose conversation lives in a file
  (`CONVERSATION_FILES`: `claude-cli` and `codex-cli`) keeps its
  conversation id. `Session.conversation_on` records where the file still
  is. Right before the next turn, `carry_for_turn` pulls the file here or
  pushes it to the target with `remote.pull_conversation` /
  `remote.push_conversation`, into the account's seat home and the remote
  project folder (`remote.remote_folder_of`, the same mapping as the code
  copy). If the copy fails, the turn starts a new conversation with the
  context handover summary and a `carry_failed` notice names the source.
- **From a provider cloud to this computer**, a runner whose capability sets
  `continues_locally` stores `vendor_session = "teleport:<cloud id>"`. Its
  next local turn runs with `--teleport <id>`: the CLI checks the git state,
  fetches the cloud session, checks out its branch and continues the same
  conversation; the stream's first line names the local id, which replaces
  the marker.
  Teleport needs a clean working tree in the same repository and the
  subscription sign-in the cloud session ran under.
- **Every other move** (into a provider cloud, or a runner without a
  conversation file) starts a new conversation there; the first turn gets
  the context handover summary of the thread so far. A provider cloud cannot
  adopt a local conversation, so this direction is one-way by design.

Each move leaves a `thread_moved` notice in the timeline
(`ThreadNoticeLines.tsx`): where the thread runs now and whether the agent
kept its conversation, continues the cloud one, or starts fresh.

## A suggested next message

After a turn, a coding agent may predict what you will write next. The thread
shows that guess greyed in the empty composer, with the key that takes it
behind it. **Tab** (or Right Arrow) writes it into the box as if you had typed
it; it is never sent by itself, so you can edit it first and send it with
Enter. **Escape** waves it off, and Tab moves the focus again. Typing anything
hides it, deleting what you typed brings it back. It is gone once you send a
message, the agent goes on, or a question or plan card asks for the answer.

Every runner reports it as the same `prompt_suggestion` event
(`dodaios/agent_chat/events.py`), and both composers show whatever arrives: the
IDE's (`ThreadComposer.tsx`) and the chat's (`ComposerChipField.tsx`), with the
same keys (`usePromptSuggestion.ts`). In the IDE the key hint is also a button,
for a phone without a Tab key. The
guess comes from one of two sources, and neither runs on every turn: an agent
gives none when no next step is obvious.

| Runner | Source |
|---|---|
| `claude-cli` | The CLI's own prediction, asked for in the control handshake of a coding thread. It prints it about a second after its answer (`runner_cli/reap.py`), and none for the first message of a conversation. |
| `codex-cli`, `grok-cli`, `opencode-cli`, `kimi-cli`, `cursor-cli`, `agy-cli`, `devin-cli`, `dsh-cli`, `custom-cli`, the ACP runtimes and the API models | The agent writes it: the first message of a conversation carries `NEXT_PROTOCOL` (`dodaios/agent_chat/turn_prompts.py`), and the reply ends with a fenced `jarvis-next` block. |
| `glm-cli` | The same block, asked for in the system prompt. The CLI's own prediction would cost one more model call on an endpoint that never documented it. |

The block costs a few output tokens and no model call of its own.
`AgentChatService._emit` takes it out of the reply before the reply is stored,
so no reader of the thread sees it; the frontend hides it while it streams in
(`nextFence.ts`). A conversation that began before its runner knew the protocol
gets suggestions once a new conversation starts.

An ACP runtime that sends `prompt_suggestions_update` itself is shown too:
Dodaios announces `session.promptSuggestions`. Claude Code running in its
vendor's cloud gives no suggestion: that path has neither the handshake nor a
system prompt of ours.

## Questions, approvals and plans

Every coding agent gets the same cards at the top of the composer
(`dodaios/agent_chat/turn_prompts.py`):

| Moment | Claude Code, GLM | Every other CLI (Codex, Antigravity, Grok Build, OpenCode, Kimi, Cursor, DeepSeek Harness, Devin) |
|---|---|---|
| The agent has a question | Its own `AskUserQuestion` opens the question card mid-turn; the answers go back on the control protocol and it keeps working | It ends its reply with a `jarvis-ask` block (the protocol rides in front of every prompt); the card opens when the turn ends and the answers are the next message |
| The plan is ready | `ExitPlanMode` opens a plan card with the plan itself; **Build it** switches the thread back to the access mode its permission pill names and the same turn starts building | A turn that finished in plan mode opens a plan card; **Build it** switches the thread back to the access mode its permission pill names and sends the go-ahead |
| A tool needs permission | The approval card (Approve, Always allow, Decline) | The CLI cannot ask from a headless run: the access mode decides, as each mode's description says. Devin and, in a thread on this computer, Antigravity are the exceptions: they ask over ACP and the approval card opens. In Plan every request is declined, in Auto-accept edits a command waits for the card, and in Bypass nothing asks: what the organisation's Devin rules would ask about is answered with yes |

While Plan Mode is on, the permission pill names the access mode **Build it**
returns to: the mode the thread had when Plan Mode was switched on, or the one
picked on the pill since. The thread keeps that mode itself (`build_mode` on
the session), so it survives a restart of the app and is the same in every
window. After **Build it** the thread works in exactly that mode: a thread on
"Bypass permissions" asks nothing more in the building turn, one on "Ask
before edits" asks as it did before the plan. When the agent enters plan mode
on its own, in a thread the person never switched to Plan Mode, approving its
plan leaves the thread's access mode as it is. In a thread on "Bypass
permissions" nothing asks, so such a plan is approved at once and the thread
goes on building.

A thread in Plan Mode that kept no mode to return to (one from before the
field existed) shows and returns to the lowest rung of its ladder ("Ask before
edits" on Claude Code), never a wider one. A
fork keeps its source's mode. **Build it** sends the mode the pill shows, so
the button's words are what runs. "Always allow" on the plan card approves
the plan only: the CLI's own suggestion to switch the session to another
mode is not kept. No card switches a session to "Bypass permissions"; only
the pill does, and it answers the approval cards that are open then. Dodaios' own
tools read the pill for each call: a switch to "Bypass permissions" or away from it
counts at once, also in the middle of a turn. The CLI's own shell and file tools take
a stricter mode from the next turn on. In a thread you opened, a turn that an agent
in an asking chat ordered goes on asking, also after you approve its plan. A turn that
only reads goes on planning then. When a usage limit moves such a turn to another coding
agent, it keeps that limit there, and an agent that cannot be held to it is passed over;
the thread itself keeps the mode its pill names.

A CLI can keep a limit of its own in its top mode. Codex refuses `rm -f` and
`rm -rf` by itself, also in "Full access" and also when it runs without Dodaios.

A change of agent can still give a thread more access than the person picked:
Kimi, for example, has no mode that asks, so a thread in "Ask before edits" goes
on there in full access. The thread shows a line that says so, and going back
to an agent that knows the picked mode restores it. Dodaios' own tools go on asking
there until the person picks that mode on the pill. The same holds for a further
model that gets the first message in a thread of its own. Only the person makes such a
change, and only they put a thread in Plan Mode on an agent that nothing holds to a plan
(Kimi): an agent, or work that asks, is refused it.

In Plan Mode an earlier "Always allow" answers no change. A tool of the person's
own connector keeps its rule there only when its name says that it reads
(`list_issues`, `slack_read_channel`). The name is all Dodaios knows about such a
tool: one that changes something under a reading name is not held back.

### Changing the app from a thread

Asked in a thread, a coding agent changes the app itself: it pins, renames or
archives a chat, groups chats in the sidebar, changes the theme or a setting.
It searches the app's actions (`find-app-action`) and runs one
(`run-app-action`). Every call runs through the app's own gate, so the
person's choice per action, the action's class
([risky-actions.md](risky-actions.md)) and the audit log apply, and an
action that asks first shows its card in this thread. `this_chat` stands for
the id of the chat the call comes from.

The route differs per runner where the CLI leaves no choice
(`ROUTES` in `dodaios/agent_chat/app_tools.py`; a test fails when a runner has
none):

| Runner | Route |
|---|---|
| `claude-cli`, `glm-cli`, `codex-cli` | The app's tool server, in the turn's own MCP config. |
| `opencode-cli`, `kimi-cli` | The same, through an environment variable or a private file removed after the turn. Only the two tools are offered: the whole set would cost about 22,000 tokens on every turn. In place of the app's control key the CLI gets a key that opens these two and ends with the turn. |
| `agy-cli`, `devin-cli` | The same, handed over when the ACP session opens, if the agent takes HTTP tool servers. |
| `grok-cli`, `cursor-cli`, `dsh-cli`, `custom-cli` | `dodaios actions find` and `dodaios actions run` in the agent's own shell, when the `dodaios` command is on the PATH. Nothing is written into the project folder. |
| API and local models | The runner's own tool loop. |

`runner_cli.turn.app_actions_bound` names the thread to the tools and arms its
approval card in one step, and does so again when the app picks a running turn
up after a restart. The thread's access mode decides who is asked: Plan refuses
every app action, the top mode asks nothing, every other mode shows a card for an
`ask` action. A turn that work from outside ordered asks in every mode. This holds for
all of the app's tools a thread can reach, not only for these two.

Left out: a thread on another computer and one in a vendor's cloud, which
cannot reach this app's tool server and are not told about the tools, and a thread
that a team agent opened. Terminal
panes, society agents, mission workers, Hermes and OpenClaw do not have them on
purpose (ADR-0011).

### Reviewing a plan

**Open plan** on a plan card opens the plan in a large window
(`PlanReviewDialog.tsx`). There the person reads the plan as a document, types
into it to change it, and comments on a passage: select the text, then press
**Comment**. A field at the bottom takes a note on the whole plan. The window
can be closed and opened again; what the person did stays with the card until
it is answered, and the card shows it ("Edited · 2 comments"). The draft is
kept in the browser's storage (`planDraft.ts`), so it also survives a reload
of the window and a restart of the app, and no automatic reload happens while
the window is open.

The backend says in its catalog that it takes a review (`plan_review`). A
window newer than its backend (the app not yet restarted after an update)
shows the plan read only and says that a restart is needed: an edit sent to
the older backend would be dropped without a word.

Both answers carry the review (`dodaios/agent_chat/plan_review.py`):

| Answer | Claude Code, GLM | Every other CLI |
|---|---|---|
| **Build it** | The edited plan is the approved plan: it goes back as the input of `ExitPlanMode`, the CLI saves it to its plan file and builds it. Comments ride along as a closing "Notes from the person" section | The go-ahead message carries the edited plan and the comments |
| **Keep planning** | The comments, and the person's version of the plan when they changed its text, are the reason the agent reads for the declined plan | The same text is sent as the next message; the thread stays in Plan Mode and the agent presents a revised plan |

A plan the person did not touch is answered exactly as before. The plan's text
stays Markdown: a block the person did not change keeps the exact text the
agent wrote (the document editor's `DocMarkdown`). A comment keeps the words it
is about, not a position, so it stays with its passage while the text around
it changes.

The question card is the question and nothing else: no header row. It shows
the question, the agent's options as lettered rows (its recommendation first)
and a row for a typed answer behind the next letter. Its foot holds **Skip**,
which leaves that question to the agent, beside the main button; a series of
questions adds a dot per question on the left, **Back**, a review step before
one **Send answers**, and a small menu that leaves every open question to the
agent's recommendations. The same card is drawn on the front page, in the IDE
and in an agent's chat. Claude Code writes its recommendation into an option's
label ("… (Recommended)"); the card takes the suffix off and puts that option
first, under its own mark.

What stays of a card once it is answered, skipped or closed depends on the
view. A thread in the IDE and the work view keep one quiet line with the
answers, which opens into the questions. The conversation with the assistant
(the front page, an agent's chat) keeps nothing: the card is gone the moment
the person sends it, and comes back only when the answer did not get through.
A reply the person typed to answer the card stays as their own bubble. **Keep planning** closes a plan card so the person can type
what to change. A card nobody answered closes when the person sends another
message instead. Cards are rebuilt from the session's event log, so they
survive reopening the thread and restarting the app.

## Threads a Dodaios agent starts

A Dodaios agent can start a thread too ("let Opus 5.5 build this in the
website project"). It picks the coding agent, model and folder the person
named — looking into the folder first when it needs context — and writes the
brief itself. The thread then appears under its project like any other; the
agent's messages carry its name above the bubble, so the person sees exactly
what it asked and what came back, and can step in at any time.

The agent's own chat shows a line that opens the thread. When a turn the
agent started finishes, asks a question, presents a plan or waits for an
approval, the agent is woken with the result: it checks the work, answers the
question or plan card, sends a follow-up, and tells the person the outcome.
The thread runs in that coding agent's own default access mode, whatever mode
the agent's chat is in
([below](#the-access-mode-of-an-agent-that-dodaios-starts)); the person can
change that in the composer. A turn the person types into the thread is theirs
and wakes no agent. After 25 automatic updates for one thread the agent stops
following it until the person writes in the agent's chat again.

## Threads a coding agent opens

A coding agent can open other coding agents. Tell one thread "fix the parser
and let a Gemini agent write the tests", and it opens the second agent with a
task it wrote itself. The new agent starts at once; nobody has to prompt it.

It is an ordinary thread. It stands at the top of the project like one you
opened, without the Dodaios mark on its logo, runs on its own and stays when the
first thread is done. Its first message carries the name of the agent that wrote
it. It does not report back to the thread that opened it. A **sub-agent** is
something else: it belongs to the thread that called it and is listed under that
thread, never as a row of its own.

- **Where:** the folder of the thread that opens it, a worktree included, so
  both work on the same files. Another folder only when you name one.
- **Which agent:** the one you named, by its CLI or its brand ("Gemini" is
  Antigravity, "OpenAI" is Codex). When you name none, the same agent and model
  as the thread that opens it.
- **Access:** that coding agent's own default access mode, whatever mode the
  opening thread is in ([below](#the-access-mode-of-an-agent-that-dodaios-starts)).
  A thread in Plan opens agents in Plan. When a thread cannot keep that mode, none
  opens, and the opening agent is told why in a sentence it can pass on to you.
- **Effort:** a level the opening agent names is folded onto the levels the
  chosen model has. When it names none, the size of the task decides: a small
  change gets a lower level than a bug hunt ([agent briefs](agent-briefs.md)). A
  model that has its level in its name, or a CLI without the setting, keeps its
  own.
- **When you are asked:** once, on a card in the opening thread, when the new
  agent could do more without asking than the thread itself, when its folder
  is not a connected project, or when the call names a folder that holds the
  settings of a coding agent. A yes on the card Claude Code shows for the call
  itself ("Ask before edits") counts. In Bypass permissions nothing asks, unless
  work that asks ordered the turn.
- **Limits:** at most eight agents per call. An agent that a coding agent opened
  opens none itself until you or Dodaios write to it, so a chain ends after one
  step. A thread that a team agent opened opens none: that agent does it itself. A
  mistake in one entry opens nothing, and the same call again in one turn returns
  the first receipt.

Every agent can be opened this way. Claude Code, GLM, Codex, Antigravity,
OpenCode and Devin can also open others. Cursor, Grok Build and Kimi Code cannot:
they read their tool servers only from a file in the project or the home folder,
which threads in one folder would overwrite for each other. The DeepSeek harness
and a CLI you added take no tool server. Threads on another computer or in a
provider's cloud do not reach this app and cannot open agents either.

The tool is `create_agent_threads` (`dodaios/society/thread_spawn.py`) on a
surface of its own, `/api/control/mcp/threads` ([agent MCP](agent-mcp.md)).

## Coding agents Dodaios starts for you

When you ask Dodaios for a new coding agent, by voice or in its chat ("start
two Claude Code agents in the website project and let them fix the tests"),
each agent opens as a thread, not as a terminal pane. The IDE opens in Chat,
so the new agent is where you look. Dodaios opens a terminal pane in the grid
only when you ask for one: a terminal, a pane, or the grid.

- **Where:** the folder of the workspace you named or see, else the project
  you named, else the folder you gave. No workspace has to be open. For a new
  project Dodaios makes the folder first; the thread connects it as a project.
- **Which agent:** the coding agent you named, else the one that has the
  model you named ("a Fable 5.2 agent"), else the one your newest thread runs
  on, else the first one installed.
- **Model and effort:** the ones you named ("Fable 5.2 on max"), else the
  coding agent's own defaults. A model name is looked up in the installed
  coding agents' own model lists before any thread or worktree is made
  (`dodaios/agent_chat/launch_models.py`). When several models fit, Dodaios
  asks which one you mean and starts nothing (`needs_clarification`). When no
  installed agent has the model, or the agent you named does not have it, the
  request is refused with the reason (`not_accepted`). A thread started
  without a model takes over the model its CLI reports, so the composer names
  the real one (Claude Code, Codex, OpenCode and Antigravity;
  `dodaios/agent_chat/thread_model.py`).
- **Several at once:** one request can start any number of agents, in
  different folders and on different coding agents, with at most 16 threads
  in one group. The same call again is a retry and returns the first receipt,
  not a second thread. The same brief or agent name with other details is
  refused unless the call carries a new `request_id` of its own
  (`dodaios/agentic_ide/creation_claims.py`).
- **Access:** that coding agent's own default access mode, in a thread and in
  a grid pane ([below](#the-access-mode-of-an-agent-that-dodaios-starts)). You
  can change it in the thread's composer. Dodaios can tell you which mode it is.
- **What you see:** after a spoken request the IDE comes forward in Chat on
  the new thread. Dodaios's chat adds no line for the start: you asked for it,
  and the thread is in the IDE.
- **The result:** when the turn Dodaios started finishes, fails, asks a
  question or waits for an approval, Dodaios tells you in the conversation
  that asked, in its own words, followed by its report card when it wrote
  one. The thread's own result is Dodaios's material and is not drawn in the
  chat. Only when no answer of Dodaios takes it up (you stopped the waiting
  turn, or the wait was lost in a restart) does the chat keep one line,
  "Claude Code is finished", that opens the thread
  (`components/agentchat/agentResults.ts`). A turn you type into the thread
  yourself is yours.
- **Later:** Dodaios can send a follow-up to the thread, read it, stop its
  turn and list it in its status ("how far are they"). Answering the thread's
  cards and archiving it stay with you.
- **Fallback:** a coding CLI you added yourself has no chat mode. Dodaios
  opens it as a pane and says so.

The code is `dodaios/agentic_ide/chat_threads.py`. The tool is
`workspace-orchestrate`: `create` and `open_workspace`, with `mode` `chat` or
`grid`, `model` and `effort`. The lead reaches it as `delegate` with the target
`coding_agent`. The app's own routes that open a grid workspace or grid
terminals are not offered as app actions, so a model cannot open a grid for a
new agent by another way.

### The access mode of an agent that Dodaios starts

A coding agent that an agent starts on your order runs in the access mode that
coding agent has by default: the one you set in its own settings, else the one
it starts a fresh session in by itself. The mode of the chat you ask in changes
nothing about it, and no agent can choose it. This holds for a thread and a
terminal, for several at once, for a thread a team agent or another coding thread
opens, a coding plan, a team thread Dodaios starts, an app action, and a copy an
agent makes of a thread or a terminal. What you open yourself keeps the app's own
default.

| Coding agent | Your setting | Nothing set |
|---|---|---|
| Claude Code | `permissions.defaultMode` in `~/.claude/settings.json` | Auto; Ask before edits when one of its settings switches Auto off |
| GLM on that binary | the same | Ask before edits: Auto needs Anthropic's models |
| Codex | `sandbox_mode` with `approval_policy` in `~/.codex/config.toml`, only as a pair | Auto, its workspace sandbox |
| Antigravity | `agentMode` and `toolPermission` in `~/.gemini/antigravity-cli/settings.json` | the app's default: Auto-accept edits, where commands ask |
| Grok | `ui.permission_mode` in `~/.grok/config.toml` | the app's default: a thread runs without asking, a terminal asks |
| Kimi | `default_permission_mode` in `~/.kimi-code/config.toml` | the app's default: a thread runs without asking, a terminal reads its own settings |
| Cursor | `approvalMode` in `~/.cursor/cli-config.json` | Ask, which only reads and changes nothing |
| Devin | `permission_mode` in `~/.config/devin/config.json` | the app's default: a thread asks for commands, not for edits; a terminal reads its own settings |
| OpenCode, DeepSeek Harness, your own CLI | none: it applies its own rules to every run | |

- **Only your own file counts**, in the folder of the login the agent runs on.
  A file of the project it works in never does, so a cloned project gives
  itself no rights. An added login has what you set for it, else what you set in
  the main folder, from the next agent on. One limit: in a Codex terminal in
  Auto, the `.codex/config.toml` of a project still adds folders and the network
  to the sandbox, as when you start Codex there yourself. A thread names both.
- **These files are yours.** Outside Bypass, Dodaios' own file tools, a shell
  command and the editor's routes ask before they change one, and no "Always
  allow" covers it. So does the list of your logins, which says whose settings
  count, and opening a coding agent in the folder that holds one or in a folder
  above it, such as your home folder: what it does there with its own tools is up
  to its own mode ([risky-actions.md](risky-actions.md)). Dodaios asks that
  once per order; the card says why and offers no "Always allow".
- **Never more than you set.** A mode the app's menu does not offer goes to the
  coding agent as it is (Claude Code's `acceptEdits`), or the next lower one
  counts. A file that is broken, or a word Dodaios does not know, gives the mode
  that asks, and the log says so. For Codex that is its read-only sandbox, and a
  permission profile of your own counts as such a word.
- **A mode a thread cannot keep.** Some coding agents cannot ask back in a chat
  (Kimi, Grok, Cursor, and Devin before an edit). When yours has to ask, no
  thread opens. Dodaios opens a terminal instead, where it asks, and opens the
  folder in the grid when no terminal is open there yet. Agents asked for in the
  same request then open as terminals too. A team agent has no tool for
  terminals, and a coding thread that opens agents only opens threads: they say so.
- **A mode that is switched off.** When a policy or your login does not allow
  the mode, the thread runs in the next lower one and shows a line about it.
- **On a connected computer** the settings there count for a terminal. They are
  read over the open connection; without one, and for a thread, the agent asks.
- **When an organisation lays down a mode** for Claude Code, the last of its files
  that names one counts, and the lower of that mode and yours.
- **Work from outside** (a stranger's message, a webhook) still asks, whatever
  the setting is: it gets the lower of your mode and the one that asks. In Codex
  that one is "Ask (auto-review)", where Codex's own reviewer decides what leaves
  the sandbox, so Auto and the sandbox alone stay as they are. Its message waits
  for the next turn of a thread that does more unasked, a question of that thread
  waits for you, and a terminal that would act on the message without asking does
  not get it.
- **A terminal you put in Bypass** although your setting says less: from a chat
  that is not in Bypass, Dodaios asks before it types an order or an answer there,
  whichever of its tools it uses. The card names the terminal and says that it is
  in Bypass.
- **A terminal an agent opened** stays the assistant's: what calls Dodaios' command line
  there counts as the assistant, also when you type it ([dodaios-cli.md](dodaios-cli.md)).
- **Afterwards** the thread's own mode counts, also for follow-ups. You can
  change it in the composer; an agent can only lower it. When an agent, or a used
  up limit, puts such a thread on another coding agent, it gets no more than you
  set for that one, also when the agent names a mode; when an agent moves a thread
  or a terminal to a connected computer, it does no more there than one the agent
  opens there. A running terminal that follows a switch of login keeps its mode.
- **Missions** run with nobody there to answer. The Claude Code worker uses your
  mode when you set Auto, `acceptEdits` or Bypass; otherwise, and for every
  other coding agent, missions keep their own fixed mode in their worktree.

Every runner declares its setting in `OWN_MODES`
(`agent_chat/runner_cli/plans.py`);
`tests/contract/test_agent_own_mode.py` fails for one that does not, and for a new
way to open a coding agent that picks its mode elsewhere. The code is
`dodaios/agent_own_mode.py`.

## Pointing Dodaios at a coding agent

When you say "agent" to Dodaios, it takes that as a coding agent: a thread or
a pane of the Agentic IDE. It means something else only when the conversation
says so (a named Dodaios agent such as a Scout, for example).

Dodaios reaches every thread, not only the ones that work right now:

- **By its code.** Every thread has a code, six characters such as `#3f9a2c`.
  It stands after the title in the thread's title bar; a click copies it. The
  thread's menu and its row menu in the sidebar have "Copy code for Dodaios"
  too. Give Dodaios the code ("look at #3f9a2c") and it knows which agent you
  mean. The code is the start of the thread's id, so it never changes and
  every thread that exists has one.
- **By words.** "The agent that fixed the Safari cookie" is enough: Dodaios
  searches the titles and the messages of all threads, old ones included, and
  asks when several fit.
- **Reading in.** Dodaios then reads the thread: its newest messages first,
  and the whole conversation in pages when it needs the history.

In its answer Dodaios names a coding agent as a link: the thread's title with
the coding agent's logo behind it. A click opens the thread in the Agentic
IDE. The link always shows the thread's current title, also after a rename; a
thread that was deleted leaves plain words.

For the model this is `workspace-orchestrate` `find` (`code`, or `query`, or
neither for the newest threads; `project`, `workspace` or `folder` narrow it).
A code also works as `terminal_id` for `observe`, `context`, `send`,
`interrupt` and `watch`. `context` pages through a thread with the `cursor`
it returns. Every thread row carries `link`, the markdown
`[title](thread:<session id>)` the chat draws as the link above
(`dodaios/agentic_ide/thread_finder.py`, `GET /api/agent-chat/thread-links/{ref}`,
`CodingAgentLink.tsx`).

## Team threads

The people icon on a project row gives one task to several coding agents on
different models. They plan alone, challenge each other, agree on one plan,
and one builds while the others review, all in one shared thread:
[`agentic-ide-team-threads.md`](agentic-ide-team-threads.md).

## Talking to the agent itself

Some coding CLIs ship a voice mode of their own. The wave button beside the
dictation microphone starts it, in a thread and in the title bar of a grid
pane. Dodaios adds no speech engine there: the CLI opens the microphone,
transcribes or speaks, and does it on the person's own subscription. An agent
without a voice mode shows no button. Dictation next to it is Dodaios' own and
works with every agent.

No CLI offers its voice mode to the headless runs a thread is made of. So the
button opens the thread's conversation in the CLI's own terminal and turns
voice on there (`agentic_ide/thread_voice.py`). The person stays in the thread:

- The terminal continues the thread's conversation by its id, on the thread's
  account, model and access mode. It has a workspace of its own, so the grid
  keeps its layout.
- The message box shows the call (`ThreadCallBar.tsx`, parts in
  `components/agentic/threads/call/`). What it shows is read off the terminal's
  screen (`agentic_ide/voice_call.py`) and pushed to the open thread as
  `voice_call`, an event that is never stored. "What the call looks like" below
  has the details.
- What both sides say arrives in the thread while the call runs, read from the
  CLI's own transcript as it grows. A call that ended by itself, or a restart of
  the app, brings the rest afterwards.
- The terminal button opens the CLI's screen over the thread. Approvals are
  answered there, and a button above the box says when one waits.
- A message typed into the box goes to the call's terminal and joins what is
  spoken. While the agent takes dictation, the words are sent first. The stop
  button presses Escape there, like the pane's own.
- A call is the person's own: the assistant and coding agents cannot start one,
  press its buttons or type into it, in any mode (`app_actions/catalog.py`).
- The thread takes no other turn meanwhile. A message sent to it from elsewhere
  waits in its queue, because two processes must not write one conversation.

### What the call looks like

The layout stays calm: messages and scrolling are instant, only light, dots and
labels move. Until the first words the start page stays as it is, then the box
glides to the foot of the chat.

- **Light.** The message box's own edge lights up (`edgeLight.ts`, a canvas over
  the box that is measured from its size and round corners): a bright line on the
  border and a soft light that stays close to it. Blue (`--accent`) is the
  person, the warm pair (`--call-agent`, `--call-agent-edge`) is the agent. The
  brightness follows the voice (`callLight.ts`): each syllable sets out in the
  middle of the top edge and runs around the box, the same on both sides, and so
  does the change of colour. While the call connects or the agent works a glint
  takes that way now and then. While nobody speaks the edge is a thin, still
  line, and with the microphone muted it is dark.
- **Bars.** The three bars in "End call" show the microphone and nothing else.
  They are three dots while the call connects.
- **Words.** What a dictation takes down stands in the box in italics, on one
  line that keeps its end in view, until it stands in the chat as a message.
  What the agent says runs above the box as a caption (`SpokenCaption.tsx`);
  each word blurs in and out on its own clock. That line, like the topic and the
  button for an approval, stands on a tab that slides out from behind the box,
  the same shape as the strip below it.
- **Work.** The line of work names the step under way, with a glyph for the kind
  of work (`CallWork.tsx`: thinking or running, reading or searching,
  sub-agents) and the turn's seconds. Once the agent speaks again it folds into
  its summary. The thread's title stands on the tab meanwhile.
- **Spoken or written.** An answer said aloud has a small wave in the margin.
  Its turn's id starts with `call-`; a turn that was dictated, whose answer is
  only written, starts with `voice-`.

Two things are estimates, because no CLI tells them. How loud the agent speaks
is not known, so its light swells at the pace of speech. Which word it is at is
not known either, so the caption runs at the pace of speech from the moment the
terminal says that the agent speaks. How loud the person speaks is the CLI's own
meter where the terminal draws one (the dictation of Claude Code and Grok
Build). For the others Dodaios passes on the level of the microphone it already
holds open for its wake word (`mic_level.watch`); it opens none for this. With
the wake word off or muted the light stays faint and the bars rest.

With reduced motion the light, the bars and the glyphs stand still.

What starts it is declared per CLI (`CliVoice` in `workspace/cli_voice.py`,
values in `workspace/agents.py`) and pressed by `agentic_ide/pane_voice.py`.
The start keys are toggles, so the pane's screen decides whether to press one.
A typed command goes into an empty prompt box only: behind an unsent draft it
would be sent as part of a message. When the CLI refuses, the person reads the
CLI's own sentence.

| CLI | Its voice mode | Started with |
|---|---|---|
| Claude Code | Spoken call, where Anthropic has switched it on for the account | `/voice call` |
| Claude Code, otherwise | Dictation. A tap of the space bar records, a second one sends | `/voice tap`, then space |
| Codex | Spoken conversation, on a ChatGPT login, 0.156 or later | F8 |
| Antigravity | Spoken conversation, 1.5 or later, not with an API key | `/voice live` |
| Grok Build | Dictation. Escape ends it and keeps the text | F8 |
| GLM, Cursor CLI, OpenCode, Kimi, Devin | None | |
| DeepSeek Harness | Dictation in its browser page only | |

`/voice call` is not in the vendor's documentation yet. An account without it
gets "Unknown mode", and Dodaios goes on with dictation. In a spoken call a
second agent of the vendor's talks for Claude Code and passes requests on; the
thread shows what reaches the coding session, not every spoken sentence.
`/voice tap` is saved in the person's own Claude Code settings, as when they
type it, and listens in the language set there. A thread or pane on another computer has no button: its CLI would
listen there. A thread that runs on an API key says that voice needs the
subscription.

## The same thread in the vendor's own app

A thread is the vendor's own conversation, so it should show in the vendor's
desktop app under the same folder. Whether it does is up to that app
(`runner_cli/vendor_listing.py`):

| CLI | In its desktop app |
|---|---|
| Codex | Listed under the thread's folder. Codex leaves `codex exec` conversations out of its list, so a new thread is opened and named through `codex app-server` and its turns resume it. Codex allows one writer: while the app has the thread loaded, a turn here says so |
| Claude Code | "Open in the Claude app" in the thread's menu, through `claude --desktop --resume`. The app lists only its own chats and there is no supported way to add one silently |
| Kimi | Imported for the app after the first turn, through Kimi's own local server, 2.10 or later |
| OpenCode | Listed when the CLI and the app are the same major version |
| Devin | Read from the same session store, by a user's report; not checked |
| Antigravity | Not listed. The app keeps chats of the CLI out of its list, and the vendor has open requests for it |
| Grok Build, Cursor CLI | Not listed. The CLI and the app keep separate stores |
| DeepSeek Harness | Listed without the folder |

Dodaios writes to no app's private storage and never records another program
as a conversation's author, even where that would make it show up. Only a
person's own coding threads are listed, not the assistant's helper tasks. When
listing fails the thread runs as before.

## Restarts do not stop a thread

A thread's coding CLI does not run as a child of the app. It runs in the
turn host (`dodaios/agent_chat/turn_host.py`), a small background process
that the app starts on first use and talks to over a loopback socket. The
terminal grid keeps its agents in the PTY host the same way. The host keeps
every line the CLI prints and streams them to the app.

- **Restart, update, crash:** the CLI keeps working. The next app start
  attaches again. It feeds the lines the old app already handled back into
  the translator without showing them twice, then carries the turn on live:
  new output, approval cards, the real ending.
- **Quit:** the turn stays open while the CLI works. A turn that ends while
  no app is attached is written to a spool folder, and the next start shows
  its answer.
- **Stop** ends the CLI; the turn reads stopped within about two seconds,
  even when a process the CLI started still holds its output open.
- **Another app process takes over** (a second start of the same instance):
  the old process hands its turns over without ending them.
- **The connection to the host drops:** the app connects again and attaches
  to its running turns (`turn_host_client.py`, `_recover_or_fail` and
  `reattach`). Only when that fails do the turns end with an error. Before a
  thread starts a new turn, a turn of the same thread that no app reads is
  ended, so two CLIs never write one conversation.
- **Other processes on the same data:** the app writes an owner record beside
  the chat database (`<database>.owner.json`). A test or script that opens the
  same database does not mark an open turn as ended while another process
  owns it (`service_parts/restore.py`).
- **Input after the answer:** Claude Code reads its input on while it waits
  for background tasks. The host keeps that input open while an app reads
  the turn, and the app closes it when the turn is over. A turn no app has
  read for two minutes gets it closed by the host, so the CLI still ends.
- **App updates:** the host outlives the app, so it can run older code. The
  app replaces a host of another build at the next thread start at which
  the host holds no turn; a host with turns is never touched.

## A model that hits its limit

When a thread's model hits the usage limit of its model family ("You've hit
your Fable limit · resets Nov 17 at 12am"), the same thread switches to the
next model of its CLI's fallback chain and goes on. Context, history and link stay in this
one thread (`dodaios/agent_chat/model_fallback.py`, called from
`runner_cli.run_cli_turn` after the subscription switch).

- **Detection:** the CLI's own stream decides. Claude Code prints a
  `rate_limit_event` with `status: "rejected"` and `resetsAt`, a message with
  `error: "rate_limit"`, and a result with `api_error_status: 429`. Codex
  limit codes count where its error carries them. The CLI's own error text is
  only a fallback; a tool's output or the CLI's stderr never counts (a tool
  that hit a 429 is not the model). A sub-agent's limit is not the thread's.
- **When it switches:** only for a limit that names one model family, in the
  sentence or in Claude Code's limit window (`seven_day_opus`). A limit that
  names no family is the whole account's, and a rate limit passes in a
  minute or two: another model would not help, so the thread keeps its model
  and the turn ends with the limit error. Such a limit also leaves the
  subscription switch to act; a one-family limit does not take the whole
  subscription out of rotation while the thread has another model to go on.
- **Switch:** the same CLI conversation resumes on the next model with
  "Continue where you stopped". A turn that was refused before it started
  gets the person's message again. The thread keeps the new model (stored,
  the composer follows) only once a run on it went through. A model the CLI
  cannot run at all ("There's an issue with the selected model", a login it
  cannot use) is skipped for the next one; any other failure ends the switch
  with its own error, on the model the thread had.
- **Chain:** `[agentic_ide] model_fallback_chains`, one list per runner, most
  preferred first. Without it, Claude Code uses Fable 5.2, Opus 5.5, Sonnet
  5.5, and Codex uses GPT-6.2 Sol, GPT-6.2 Astra, GPT-6.1 Terra. A thread walks down the chain
  from its own model and never up: an Opus thread goes on on Sonnet, not on
  Fable. A model outside the chain tries it from the top. A limit that names
  a family ("Fable limit") skips every model of that family. An empty list
  switches one CLI off.
- **What you see:** one quiet line in the thread, "Fable limit reached until
  17 Nov, 00:00 – continued on Opus 5.5". The result that goes back to the
  lead names the model that finished.
- **No loop:** each model is tried at most once per turn, and a spent model
  stays out until its reset. When no model is left, the turn stops once. A
  red line lists the models and when the first one is free again, and the
  failed-turn card shows the usage limit with that time. The thread stays on
  the model it had.
- **Off:** the switch "Switch models at a limit" in the Subscriptions bar, or
  `[agentic_ide] model_fallback = false`. The thread then stops with the
  limit error, as before.

Only coding threads switch. The lead's own chat and society agents keep the
model the person picked. A turn that the turn host carried over an app
restart ends with the limit error. The next message switches.

## Going on after a usage limit

When no other model, subscription or provider can carry a thread past a usage
limit, the turn ends in red. If the provider named the reset time, the failed
turn offers **Continue at 15:02**. One click, and the thread goes on by itself
at that time; the line under the turn says so and has **Don't continue**. Once
the reset has passed, the button reads **Continue now**.

- **For every thread:** the switch "Continue after a limit resets" in the
  Subscriptions bar, or `[agentic_ide] resume_after_limit = true` (off by
  default). It covers threads that the person or Dodaios wrote to last. A team
  thread, a Folio run and any other agent decide about their own threads.
- **What is sent:** an agent that had begun is told to continue where it
  stopped. A message the provider refused outright goes to it again. Either
  way the thread shows one quiet line and no bubble, since nobody typed it.
- **Reset time:** a provider timestamp takes precedence over a rounded clock.
  A same-day "try again at 9:57 PM" uses the local clock of the running app.
  A "resets 3pm" clock uses the next occurrence in the named time zone, or
  local time if none is given. An unknown zone or a time skipped or repeated
  by a daylight saving change leaves the decision to the person.
- **Only where the limit left it:** a newer message, a waiting message, a
  running turn or `/clear` ends the wait. So does a reset more than a day ago.
- **Refused again:** the thread waits for the new reset time. If the provider
  names none, it is tried again after 2, 5 and 15 minutes and then left to the
  person.
- **Restarts:** the wait is a one-shot task of the task scheduler, listed with
  the other tasks. It survives a restart; one that came due while the app was
  closed runs at the next start.
- **Everywhere the same:** the runner reports the limit as `usage_limit` on
  `turn_finished` (its own signal, else the words of the error), and each step
  is a `limit_resume` event in the thread. On the Agents board such a thread
  stands under Waiting, not under Needs you.

The code is `dodaios/agent_chat/limit_resume.py`,
`components/agentic/threads/LimitResume.tsx` and `components/agentchat/turnLimit.ts`.

## Scrolling back in a grid pane

A grid pane is xterm.js, and its scrollback lives in that xterm instance. The
instance is built again each time the pane is joined: after a switch of
workspace, a reload, an app restart, and whenever the grid was unmounted. It is
built from the replay that `ReplayBuffer` (`dodaios/agentic_ide/transcript.py`)
hands to the viewer, so the pane can be scrolled back exactly as far as that
replay reaches.

The replay has two parts:

- **The screen.** The last 128 KB of the agent's raw output
  (`REPLAY_LIMIT_CHARS`). A resize drops it, because cursor moves made for one
  grid do not fit another, and the agent is asked to paint again.
- **The history.** Every row that scrolled off the top of the screen, kept as
  text and colour by `ScrollbackMirror` (`dodaios/agentic_ide/scrollback.py`).
  It holds 10,000 rows (`HISTORY_LIMIT_ROWS`, the same number as the pane's
  own `scrollback` option) and at most 1 MB (`HISTORY_LIMIT_CHARS`). Text fits
  any grid, so a resize keeps it.

`ScrollbackMirror` replays the output onto a grid the way xterm does, and that
is how it knows which rows scrolled off. It must know the pane's size for this:
every place that resizes a PTY also calls `ReplayBuffer.resize`. The app and
the PTY host each keep one buffer per pane; after an app restart the host's
replay fills the app's.

A pane on the alternate screen (Claude Code with its fullscreen renderer, an
editor) gets the screen part only. There the CLI scrolls its own conversation
and the wheel is sent to it.

What the person sees:

| What happens | Are the earlier rows still there? |
|---|---|
| Another page, a thread or another workspace comes on screen, and the grid comes back | Yes |
| The pane is resized, maximized or moved | Yes. The agent draws its current screen again for the new size; the rows above it stay |
| The window is reloaded, or the app is closed and opened while the agent keeps running | Yes. The PTY host keeps them with the agent |
| The pane is restarted or closed, or the computer restarts | No. The rows belong to the process that printed them. A resumed CLI prints what it shows of its own conversation |

The book button in the pane header opens the conversation the CLI recorded.
That record does not have the 10,000-row limit.

Known limits. A CLI that answers a resize by painting only part of its screen
(Codex) leaves the rows that were on screen at that moment out of the next
viewer's replay; the rows above them are there. And xterm does two things on a
resize that the mirror does not repeat (see the module docstring of
`scrollback.py`), so a few rows next to the screen can appear twice.

Two tests hold the mirror to xterm. `tests/unit/agentic_ide/test_scrollback.py`
writes `tests/fakes/terminal_scrollback_cases.json`: for each case, the output
steps and the replay the mirror makes of them. The frontend test
`terminalScrollbackReplay.test.ts` plays each case through the real xterm
twice, once as a pane that stayed and once as a pane built from that replay,
and compares the rows. Run the backend test with `UPDATE_SCROLLBACK_CASES=1`
after a deliberate change to the mirror's output, then run the frontend test.

Right after the app starts, it attaches to the host on its own, before any
window opens a chat, so a waiting approval shows up without delay.

Only thread turns run there. A turn running as Dodaios, a goal turn and a
helper turn without tools need state inside the app and stay its children.
An installed (frozen) build starts the host by running its own executable
with `--turn-host`, since it has no `python -m`. Processes that are not the
desktop app or the web launcher, such as tests and scripts, never start or
attach to the host. Logs: `logs/turn_host.log` in the Dodaios data folder.

## Platforms

Nothing in the thread layout is OS-specific: paths are compared
case-insensitively only for Windows drive paths, the terminal drawer opens the
platform's default shell, and the git calls run the same `git` everywhere. The
layout choice, the last agent pick and the drawer's height are kept in the
browser's storage and fall back to defaults when storage is blocked. Drawer
shells are never kept: a reload does not restart them.
