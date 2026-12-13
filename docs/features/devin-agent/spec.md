---
status: Draft
owner: "GVRO"
reviewers: ["Tech Lead", "Security Lead"]
updated_at: "2026-12-12"
feature_size: "L"
---

# Spec — devin-agent

> **Glossary:** [CONTEXT](./CONTEXT.md)
> **Reference module / docs / channels used:** the thread agent picker and the coding-agent catalog, the agent-runtime protocol client already used by two external runtimes, and the cross-provider continuity work, all read at commit `5f8d876d9`; the Devin CLI's own help text, version 3000.15.14, read on the owner's computer; Cognition's public documentation for the Devin CLI and the Devin API, read on 2026-11-28.

## 1. Context

A person who also pays for Devin has to leave Dodaios to use it. Devin's work then lives in another window and another history, outside the threads where the same person already works with the other coding agents Dodaios drives. The owner asked for Devin as one more coding agent, the way the existing ones are offered.

Devin works in two places. On the person's computer, Devin's command-line program edits the project's files like the other coding agents do. In the cloud, the same agent works in a cloud session on a machine Cognition runs, keeps going when the computer is closed, uses the account's credit and delivers its work as branches and pull requests. The owner wants both.

The committed approach: two entries in a thread's agent picker, **Devin** and **Devin Cloud**, both signed in with the person's own Devin sign-in and driven through the Devin CLI. A turn shows Devin's work as it happens and ends when Devin finishes or waits for the person. Stop ends local Devin's work. On Devin Cloud, Stop cancels the current reply; the current CLI cannot confirm that the cloud session ended, so the thread warns that it may keep working and using credit and links to its page for the person to end it.

Decisions taken by the owner on 2026-11-28:

- Devin is offered as a thread coding agent only, not as a background delegate.
- Two picker entries, not one entry with a switch.
- Devin Cloud uses the Devin sign-in. The owner's first request said "the Devin API". When asked, the owner chose the sign-in over an API key, so a key-based connection is a non-goal of this version.
- A turn ends when Devin finishes, waits for the person, or is stopped.
- Stop on Devin Cloud cancels the current reply and warns that the cloud session may keep working and using credit; the person can end it on Devin's site. Only a confirmed close may be called an ended session.
- The work ships in the owner's fork first and is then proposed to the upstream project.
- Size L, route full.
- What Devin may do without asking is chosen per thread among the modes Devin itself offers for the session, not the thread permission steps the other coding agents use (the owner vetoed that assumption). The protocol transcript of 2026-11-28 shows five: Ask (answers, no changes), Plan (plans, no changes), Code (writes and edits), Smart (also what Devin's own safety check judges safe) and Bypass (approves everything unless the organisation requires approval). Devin's approval requests appear in the thread.
- When the project folder has changes that were never pushed, Devin Cloud asks before it starts rather than only warning.
- After Stop on Devin Cloud, the next message goes to the same cloud session while it may still exist; after a confirmed end, a new session receives the conversation so far as allowed by AC-11c.
- Sending a conversation with local content to Devin Cloud is asked once per thread and asked again only after new local turns.
- In a folder with no remote repository, Devin Cloud asks and then allows the task, for work that does not need the folder's code.

Decisions taken by the owner during clarification, 2026-11-28: a local approval request keeps the turn open; folder trust is asked again when the folder's Devin settings change; a quiet cloud turn frees the thread after 10 minutes. The owner left the other clarifications to the recommended defaults.

Decisions taken by the owner while confirming the flows, 2026-11-28: Devin's installer runs in the background with its progress shown, not in a visible terminal as for the other coding agents; moving a thread between Devin and Devin Cloud uses Devin's own handoff only after its transfer behaviour is verified, otherwise it sends the conversation so far. The owner confirmed all seven flows and chose to keep Devin Cloud with the current Stop limitation shown explicitly.

Assumptions taken during specification, open to veto:

- Dodaios finds the Devin CLI wherever Cognition's installers put it, including inside Devin Desktop, and offers to install it when it is missing, as it does for the other coding agents.
- Signing in starts from Dodaios. On a computer with a screen it opens Devin's browser sign-in. On a server with no screen, the person pastes a sign-in token from another device.
- A thread starts on Devin in Devin's Ask mode (no changes), the safest Devin offers, also when it comes from another coding agent. One mode per thread serves both Devin entries.
- One Devin sign-in serves the computer account Dodaios runs under, as the Devin CLI keeps it. Every thread on that Dodaios uses the account signed in there, and the connection screen always names it.
- The model list for Devin comes from the models the person's Devin account offers. Devin Cloud has no model choice, because Devin chooses for its cloud sessions.
- Devin Cloud works on the repository and branch of the thread's project folder. Dodaios never sends unpushed local changes on its own.
- Changing a thread between Devin, Devin Cloud and the other coding agents between turns keeps the conversation, as the cross-provider continuity work already does for the others.
- The repository's rule against naming other coding agents' products is read together with the trademark page: a third-party name appears only where an integration must say what it connects to (the picker entry, its logo, its settings and its documentation), as the existing coding agents' names already do.

## 2. Goals

- A person who has Devin can work with it inside a Dodaios thread, locally or in the cloud, without opening another app.
- The person controls when Devin starts and sees the credit risk when stopping Devin Cloud: nothing starts without their message, except the auto-retry that resends the stopped continuation (or the person's waiting message) after a spent allowance or Devin's queue (on by default, stoppable from the limit card), local Stop ends local work, and cloud Stop cancels the reply with a warning and a link to end the session.
- Devin behaves like the other coding agents: the same picker, approval cards, stopping, continuing and switching, on every supported operating system, with Devin's own modes deciding what it may do without asking.

## 3. Non-goals

- Connecting with a Devin API key, or reaching Devin without the Devin CLI: the owner chose the Devin sign-in for this version, and a key-based connection can come later as its own feature.
- Managing the Devin account from Dodaios (knowledge, playbooks or skills, secrets, repository setup, schedules, billing): Devin's own app does that.
- Offering Devin to the main assistant, to background missions or to Society agents as a delegate: the owner asked for a thread coding agent.
- Devin's remote-machine extras (a shell into the cloud machine, port forwarding, letting a cloud session act on the local computer): they are separate Devin features, each with its own risks.
- Driving Devin Desktop: it is a code editor, not an agent Dodaios runs.

## 4. User stories

### US-01: Connect Devin

**As a** person
**I want** Dodaios to find or install Devin and sign me in
**So that** both Devin entries are ready without a terminal

### US-02: Work with Devin on my files

**As a** person
**I want** to send Devin a task in a thread and watch it work in my project folder
**So that** its edits land in my files like the other coding agents' edits

### US-03: Hand a task to Devin Cloud

**As a** person
**I want** to send a task to Devin Cloud from a thread and follow its cloud session there
**So that** long work runs on Cognition's machine and comes back as a pull request

### US-04: Decide what Devin may do

**As a** person
**I want** Devin to ask me before it edits files or runs commands, unless I allowed it
**So that** a task never changes more than I agreed to

### US-05: Stop Devin

**As a** person
**I want** Stop to end local work and cancel a cloud reply with a clear session warning
**So that** I can prevent further local edits and know when I must end a cloud session on Devin's site to stop credit use

### US-06: Continue and switch

**As a** person
**I want** my next message, also after a restart or a switch of coding agent, to continue the same conversation
**So that** I never repeat the context

### US-07: Use Devin on a server with no screen

**As a** remote viewer
**I want** to connect and use Devin on a Dodaios server that has no screen
**So that** Devin works wherever Dodaios runs

## 5. Acceptance criteria

### AC-01 (US-01) — happy path

**Given** a person whose computer has the Devin CLI and who is not signed in to Devin
**When** the person chooses to connect Devin and completes Devin's browser sign-in
**Then** Devin and Devin Cloud both show as connected with the account's name, without a restart of Dodaios

### AC-02 (US-01) — error

**Given** a computer without the Devin CLI
**When** the person opens the agent picker
**Then** Devin and Devin Cloud show as not installed, the person is offered Cognition's installer for their operating system, which runs in the background with its progress shown and ends in a clear success or a reason it failed, and no turn can start on them until one is found

### AC-03 (US-01) — error

**Given** a thread on Devin or Devin Cloud whose Devin sign-in is missing or has expired
**When** the person sends a message
**Then** no work starts, the person is told that Devin needs signing in and is offered the sign-in, and the message stays in the composer to send again

### AC-04 (US-01) — domain invariant violation

**Given** the rule that only a message from the person, or the auto-retry of a thread Devin stopped on a spent allowance or its queue (on by default, devin-queue-auto-retry AC-01), starts Devin's work
**When** Dodaios checks whether Devin is installed and signed in, starts, restarts, opens or reopens a thread, or prepares an agent ahead of the first message as it does for other coding agents
**Then** no Devin conversation and no cloud session is started, loaded, resumed or woken, no test or warm-up prompt is sent to Devin or Devin Cloud, and no credit is used; the only things Dodaios may ask Devin then are whether it is installed and signed in, the account's name, its models, and the status of a cloud session it already knows

### AC-05 (US-02) — happy path

**Given** a person in a thread on Devin in a project folder, with permission to accept edits
**When** the person sends a task
**Then** Devin's answer and each step (files read and edited, commands run, its plan) appear in the thread while it works, the edits are in the project folder, and the turn ends when Devin finishes

### AC-06 (US-02) — cross-context

**Given** a person whose Devin account offers several models
**When** the person opens the model choice on the Devin entry
**Then** the models listed are the ones the account offers, the chosen one does the next turn, and a model the account no longer offers is replaced by Devin's default with a notice

### AC-07 (US-02) — error

**Given** a turn on Devin in progress
**When** Devin's program ends unexpectedly or cannot open the project folder
**Then** the turn ends with the reason in plain language, the work shown so far stays in the thread, and the next message can continue

### AC-08 (US-03) — happy path

**Given** a person in a thread on Devin Cloud in a project folder whose repository Devin can reach
**When** the person sends a task
**Then** a cloud session starts, the thread links to its page, Devin's messages appear as they arrive, a pull request Devin opens is shown as a link, and the turn ends when Devin finishes or waits for the person

### AC-09 (US-03) — cross-context

**Given** a thread on Devin Cloud whose project folder has changes that were never pushed (commits missing from the remote, uncommitted edits, new files that are not ignored, or a branch the remote does not have), no remote repository, or no project folder at all
**When** the person sends a task that would start a new cloud session
**Then** before any cloud session starts the person is told that Devin Cloud works only on what its repository holds (with no remote repository, that it will see none of this folder's files) and is asked to send the task anyway or cancel, cancelling starts nothing, and local changes are never sent on their own

### AC-10 (US-03) — error

**Given** a person whose Devin account cannot start a cloud session (no cloud access, no credit left, a payment problem or a usage limit)
**When** the person sends a task to Devin Cloud
**Then** the turn ends with Devin's reason in plain language, shown as an account limit rather than a failure, and nothing is retried on its own except, for a spent allowance or Devin's queue, the default auto-retry described in devin-queue-auto-retry, which the person can stop from the card; no cloud access or a payment problem is never retried

### AC-11 (US-03) — happy path

**Given** a cloud session that waits for the person
**When** the person answers in the thread
**Then** the answer goes to the same cloud session, also when it was asleep, and no new cloud session starts

### AC-11b (US-03) — domain invariant violation

**Given** the rule that a thread has at most one cloud session working at a time
**When** a cloud session stays quiet for a long time (setting up its machine, a long build, asleep) or the turn that started it ended without a clear finish
**Then** the thread does not report a failure for a session that is still working; after 10 minutes with no news from Devin the turn ends as "Devin Cloud still working" with its link and the thread is free again; the next message goes to that same cloud session instead of starting a second one, and a cloud session counts as gone only when Devin reports it ended or failed

### AC-11c (US-03) — authorization

**Given** a thread whose earlier turns ran locally, on Devin or on another coding agent, and so may hold file contents or command output from the computer
**When** the person sends its first task to Devin Cloud, or a later one after new local turns
**Then** the person is told the conversation so far will be sent to Cognition's service and chooses to send it or start the cloud session without it, nothing from those turns leaves the computer before that choice, and the choice holds for that thread, so a new cloud session after a confirmed end or a lost conversation follows it without asking again until new local turns happen; when a cloud session is still alive and new local turns happened since, the person chooses to send those turns to it or only the new message

### AC-12 (US-04) — authorization

**Given** a thread on Devin in Devin's Ask mode
**When** Devin wants to edit a file or run a command
**Then** the person sees what Devin wants to do and decides, a refused action is not done and Devin is told so, and nothing is approved for the person when they do not answer: the turn stays open while the request waits, Stop refuses it and ends the turn, and after a restart of Dodaios the request is gone, the turn shows as interrupted and nothing was approved

### AC-12b (US-04) — happy path

**Given** a thread on Devin, or on Devin Cloud where Devin accepts a mode for its cloud sessions
**When** the person picks one of the modes Devin offers (today Ask, Plan, Code, Smart, Bypass)
**Then** each mode is explained in one line where it is picked, the mode applies from the next action Devin takes (also during a turn), the thread keeps one mode for both Devin entries and keeps it after a restart, a mode Devin stops offering falls back to Ask with a notice, and a thread that comes to Devin from another coding agent starts in Ask; where Devin Cloud does not accept a mode, its entry says that its approvals follow the account's cloud settings instead

### AC-12c (US-04) — cross-context

**Given** a cloud session that passes an approval request to the thread while the person is away
**When** nobody answers
**Then** the cloud session waits without the approval, the thread shows that Devin Cloud is waiting for the person's approval, and answering later lets it continue

### AC-12d (US-04) — domain invariant violation

**Given** the rule that a project's own Devin settings run nothing the person did not accept
**When** the person starts a turn on Devin in a project folder whose own Devin settings start tools or allow commands, and the folder is not trusted with those settings as they are now
**Then** before Devin starts, the person is told that this folder brings its own Devin settings and is asked to trust the folder or cancel, cancelling starts nothing and holds for that turn only, a trust holds for that folder until its Devin settings change, and a change (after a pull or a checkout, say) asks again; Devin Cloud is not asked, because those settings act on Cognition's machine

### AC-13 (US-04) — domain invariant violation

**Given** the rule that Devin, the local entry, works in the thread's project folder
**When** a thread on Devin has no project folder, or its folder no longer exists
**Then** no work starts and the person is asked to choose a folder

### AC-14 (US-05) — happy path

**Given** a turn on Devin in progress
**When** the person presses Stop
**Then** Devin stops, makes no further edits or commands, also from any part of Devin that keeps running in the background, the commands it had already started (a server, a build) are ended too, the thread says the turn was stopped, and the next message continues the same Devin conversation

### AC-15 (US-05) — happy path

**Given** a turn on Devin Cloud in progress
**When** the person presses Stop
**Then** the current reply is cancelled, the thread warns within 15 seconds that the cloud session may keep working and using credit, keeps the link to its page so the person can end it there, and does not claim the session ended without confirmation; while the session may still exist, the next message goes to that same session rather than starting a second one

### AC-16 (US-05) — alternate path

**Given** a turn on Devin Cloud after the person pressed Stop
**When** Devin later confirms the cloud session ended, or the person ends it on Devin's site and Devin reports that end
**Then** the thread records the confirmed end, keeps the link, and the next message may start a new cloud session with the conversation so far, subject to the choice in AC-11c; without that confirmation AC-15's warning and same-session rule remain in force

### AC-16b (US-05) — error

**Given** a turn on Devin Cloud in progress
**When** Dodaios closes, crashes or the computer sleeps before the turn ends
**Then** when the thread is next opened it says the cloud session may still be working, with its link, what the session did meanwhile is filled into the thread as soon as Dodaios can read it without waking the session, or else with the next message, and the next message goes to that same cloud session instead of starting another

### AC-17 (US-06) — happy path

**Given** a thread whose last turn ran on Devin or Devin Cloud
**When** the person sends the next message, also after Dodaios restarted
**Then** it continues the same Devin conversation, and when Devin no longer has it, a new one starts with the conversation so far (for Devin Cloud, as the thread's choice in AC-11c allows) and the person is told

### AC-18 (US-06) — cross-context

**Given** a thread that has run on another coding agent
**When** the person switches it to Devin or Devin Cloud between turns, or between those two
**Then** the next turn receives the conversation so far (for Devin Cloud, after the choice in AC-11c), and Devin Cloud is told that edits made locally are only in its repository once pushed

### AC-18b (US-06) — cross-context

**Given** a thread whose last turn ran on Devin in a project folder with uncommitted changes, or on Devin Cloud
**When** the person switches it between Devin and Devin Cloud
**Then** Devin's own handoff is used only where its transfer behaviour has been verified for that direction and this session supports it; before any uncommitted changes or conversation go to Cognition's service the person sees what will be sent and confirms or cancels, and cancelling moves nothing; when handoff is unavailable or unverified, the person is told that only the conversation so far is sent, and uncommitted changes are not claimed to move automatically or pushed by Dodaios

### AC-19 (US-07) — authorization

**Given** a Dodaios server with no screen, used by a remote viewer
**When** the remote viewer connects Devin
**Then** nothing tries to open a browser on the server, the remote viewer is guided to sign in on their own device and paste the token Devin gives them, the token is never shown back, kept in the conversation, written to Dodaios' settings or logs or placed where other programs on the server can read it, and the sign-in still holds after the server restarts

### AC-19b (US-07) — authorization

**Given** a Dodaios used by a person and by remote viewers, where Devin is signed in with one Devin account
**When** a person or remote viewer signs Devin in, signs it out or changes its account
**Then** only those Dodaios already lets change its settings can do it, they are told first that every Devin thread on this Dodaios will use that account and its credit, and each Devin entry names the account in use

### AC-20 (US-01) — cross-context

**Given** a Dodaios install that has never had the Devin CLI
**When** Dodaios starts and is used
**Then** it starts and works as before, and Devin appears only as entries that can be installed

## 6. Non-functional requirements

| Aspect | Target | Measurement |
|---|---|---|
| Dodaios' own time from send to the task reaching Devin, p95 (Devin's start-up and model time excluded) | ≤ 1500 ms | timed over 20 turns against a fake Devin |
| A Devin message or step reaching the thread after Dodaios receives it, p95 | ≤ 500 ms | same timed run |
| Stop on Devin: no further edit or command after Stop, background part of Devin included | ≤ 5 s | automated test against a fake Devin that keeps a background part, plus one manual run on Windows |
| Stop on Devin Cloud: reply cancelled, warning and session link shown | ≤ 15 s | one manual run on the owner's account, plus an automated test against a fake |
| Credit used by connection checks, start-up, warm-up and reopened threads | 0 sessions started or woken, 0 prompts sent | automated test of AC-04 |
| Cloud sessions working at once per thread | ≤ 1 | automated test of AC-11b and AC-16b |
| A quiet cloud turn freeing the thread | after 10 min with no news from Devin | automated test against a fake |
| Start-up cost of the feature without the Devin CLI | 0 ms added on the start-up path | start-up timing test |
| Platform coverage of AC-01 to AC-18 | 3 of 3 (Windows, macOS, Linux) | automated tests per platform branch, plus one manual run on Windows |
| Server with no screen | AC-19 passes, 0 attempts to open a browser | automated test |
| Languages | 100% of new texts in every supported locale | locale completeness gate |

Throughput and availability: not applicable. Each turn is one person's action on their own computer, and Devin's service availability is Cognition's.

## 6.1 Security / privacy

- **Data classification:** confidential. Prompts, code and command output go to Cognition's service under the person's own account. Devin Cloud also works on the person's repositories there.
- **Personal data touched:** nothing new is stored by Dodaios apart from each thread's reference to its Devin conversation and the link to its cloud session. The Devin sign-in stays in the Devin CLI's own store, and Dodaios neither reads nor copies it.
- **AuthZ/AuthN impact:** Devin acts with the one Devin account signed in for the computer account Dodaios runs under. Every Devin thread on that Dodaios uses it, the entries name it, and only someone allowed to change Dodaios' settings may sign it in or out (AC-19b). Devin's own mode, chosen per thread, governs its edits and commands, and Devin's approval requests are answered in the thread (AC-12 to AC-12c). A project's own Devin settings run nothing before the person trusts the folder (AC-12d).
- **Abuse cases:**
  - Instructions planted in a repository make Devin run a harmful command: in Ask mode, the default, Devin makes no change and the person sees the command before it runs. The everything mode stays an explicit choice of the person.
  - A repository's own Devin settings start a tool when the session opens, before any approval: the folder must be trusted first (AC-12d).
  - Spend runs away (warm-up prompts, retries, forgotten or duplicate cloud sessions): nothing starts or wakes a cloud session on its own; the only automatic resend is the default auto-retry after a spent allowance or Devin's queue, stoppable from the limit card and warning of on-demand credit (AC-04, AC-10, devin-queue-auto-retry AC-07), a thread never runs two (AC-11b), and Stop cancels the reply while warning that the cloud session may keep using credit (AC-15, AC-16, AC-16b).
  - Unpushed or secret local data reaches the cloud: local changes are never sent on their own (AC-09), and a conversation holding local content is sent only after the person chooses it (AC-11c).
  - The sign-in token leaks through the server flow: it is never shown back, logged, stored by Dodaios or left readable by other programs (AC-19).
  - A checkout of a pull request from outside the repository, opened in a thread, makes Devin run its code: the folder trust question (AC-12d) and Devin's Ask default reduce this, as the thread permission does for the other coding agents. Refusing such checkouts outright is the developer preview tool's job and stays out of scope here.
- **Security review:** Required. A new external service receives code, and a new agent process can edit files and run commands.

## 7. Metrics / KPIs

- **Devin turns that end without a Dodaios-side error** — baseline: 0 (no Devin turns today), target: ≥ 95% of the owner's Devin and Devin Cloud turns within 30 days of shipping.
- **Cloud Stop actions that show the session warning and link within 15 seconds** — baseline: 0 (no Devin Cloud turns today), target: 100% in the owner's first 30 days, checked in the thread against the session list on Devin's site.
- **Time from "connect Devin" to a first answer in a thread** — baseline: not possible today, target: ≤ 5 minutes on the owner's Windows computer, Devin CLI already installed, timed once.
- **Threads where the owner uses Devin or Devin Cloud** — baseline: 0, target: ≥ 3 different threads within 14 days of shipping.

## 8. Open questions

- [x] Does Devin's cloud connection end the cloud session on Stop? Resolved 2026-11-28 by the protocol transcript and owner choice: the cloud connection offers no close or delete (only listing sessions), so Stop cancels the current reply and AC-15's warning, with the link to end the session in Devin, applies. The local agent offers a forced close.
- [ ] Do Devin's modes and its approval requests reach the thread for Devin Cloud too? Partly answered 2026-11-28: the cloud connection advertises a local approval mode and a local tools approver, but modes appear only once a session exists, and the probe opened none. Default stays: the mode applies when Devin Cloud accepts it; otherwise its entry says approvals follow the account's cloud settings. — owner: Tech Lead, due: first acceptance run on Devin Cloud
- [x] How is a cloud session told which repository and branch to work on? Resolved 2026-11-28: the cloud connection accepts a repository mention in the prompt; Dodaios sends the thread folder's remote as that mention and names the current branch in the opening context.
- [x] Can Dodaios start Devin's handoff? Resolved 2026-11-28: the local agent offers a `handoff` command (local to cloud) and a pickup capability (cloud to local); Dodaios sends the command as the turn's prompt. What it leaves on the local branch is checked in the acceptance run; AC-18b's fallback still covers a failed handoff.
- [x] Can Dodaios' own tools be offered to Devin for one thread? Resolved 2026-11-28: the local agent takes HTTP and SSE tool servers per session, the cloud connection takes none. This version keeps Devin on its own tools (no session gets Dodaios' tools); offering them to local Devin is a later feature. The local agent also loads the person's own global Devin tool servers and skills, which is Devin's own behaviour and not changed.
- [ ] Which Devin plans allow the local Devin CLI and cloud sessions through the Devin sign-in? Default now: Dodaios shows Devin's own refusal (AC-10) and promises nothing per plan. — owner: GVRO, due: before the acceptance run
- [ ] Will the upstream project accept a new agent named after a third-party product, given the repository's rule against naming other coding agents' products? Default now: the fork ships it; the upstream proposal reads that rule with the trademark page, which allows a third-party name only to identify what an integration connects to, as the existing coding agents' names do. — owner: GVRO, due: before the upstream pull request
