---
status: approved
feature_size: "L"
updated_at: "2026-11-28"
---

# UX flows — devin-agent

> User flows for every UI-touching §4 user story of [spec.md](./spec.md), produced by `ux-flows` (after `clarify`, before `design`). Read by `design`, `sequences`, `screens` and `plan-tests`. Flow altitude only: no components, layout or styling.

## Platform decisions

- **Posture:** desktop-first. Dodaios is a desktop app that shows its web interface in a window, and remote viewers reach the same interface from a browser on another device. `docs/design-system.md` does not exist yet, so this follows the app's existing practice.
- Devin and Devin Cloud enter through the places every coding agent already uses: the thread's agent picker, the Install action in that picker, and the sign-in list under Settings for subscription accounts. No new page is added.
- Deviation, by the owner's choice: Devin's installer runs in the background with its progress shown in the picker, not in a visible terminal as for the other coding agents.
- Moving a thread between Devin and Devin Cloud uses Devin's own handoff only after its transfer behaviour has been verified for that direction. Otherwise the thread sends the conversation so far and says that uncommitted changes did not move.
- Every question Devin's work raises before it starts (folder trust, unpushed changes, sending the conversation to the cloud) is a dialog in the thread that blocks the send until it is answered. Cancelling one starts nothing.
- Every notice that does not need an answer (still working, could not confirm the end, account limit, a pull request) is a line in the thread's conversation, next to the turn it belongs to.
- External pages (Devin's sign-in, a cloud session's page, a pull request) always open in the person's own browser, never inside Dodaios.

## Screen inventory

| ID | Screen | Purpose | Entry | Exit |
|---|---|---|---|---|
| SCR-01 | Thread composer and agent picker | Choose Devin or Devin Cloud, its Devin mode and model, write and send a message, press Stop | Open a thread; switch agent between turns | Sending goes to SCR-05, or to a dialog SCR-07 or SCR-08 first |
| SCR-02 | Settings, subscription accounts | Connect, see the account in use, and sign out of Devin | The "connect first" hint in SCR-01; Settings | Browser sign-in SCR-03, token paste SCR-04, back to SCR-01 |
| SCR-03 | Devin's browser sign-in (external) | The person signs in to their Devin account | Connect in SCR-02 on a computer with a screen | Back to SCR-02, connected |
| SCR-04 | Sign-in token dialog | A remote viewer pastes the token Devin gives them on their own device | Connect in SCR-02 on a server with no screen | Back to SCR-02, connected or with the error |
| SCR-05 | Thread conversation | Devin's answer and steps as they come, the turn's end, notices, cloud session and pull-request links | Send from SCR-01 | Approval SCR-06; links to SCR-11; next message in SCR-01 |
| SCR-06 | Approval card in the thread | Approve or refuse an edit or command Devin asks for | Devin asks during a turn shown in SCR-05 | Back to SCR-05, turn continues or ends |
| SCR-07 | Folder trust dialog | Trust this folder's own Devin settings, or cancel | Send on Devin in a folder with untrusted Devin settings | SCR-05 if trusted; SCR-01 if cancelled |
| SCR-08 | Cloud send dialog | Before a cloud session starts: unpushed changes or no remote, whether the conversation so far may go to the cloud, and confirming exactly what a verified handoff would carry | Send on Devin Cloud when one of those holds | SCR-05 if sent; SCR-01 if cancelled |
| SCR-09 | Install progress | Cognition's installer runs in the background, its progress and its result shown | Install in SCR-01's picker | Back to SCR-01, entries re-checked |
| SCR-10 | Folder chooser | Pick a project folder for a thread on Devin | Send on Devin with no folder or a missing one | Back to SCR-01 |
| SCR-11 | Cloud session or pull request page (external) | See or end a cloud session, read a pull request | Links in SCR-05 | Back to Dodaios |

## Flows

### Flow: US-01 — Connect Devin

```mermaid
flowchart TD
    A["SCR-01 agent picker"] --> B{"Devin CLI found?"}
    B -->|no| C["SCR-01 both entries shown as not installed, with Install"]
    C -->|Install| D["SCR-09 install progress"]
    D -->|installed| B
    D -->|failed| D2["SCR-01 install failed, with the reason"]
    B -->|yes| E{"Signed in?"}
    E -->|yes| F["SCR-01 both entries connected, account named"]
    E -->|no| G["SCR-02 subscription accounts, Devin not connected"]
    G -->|Connect, screen present| H["SCR-03 Devin browser sign-in"]
    G -->|Connect, no screen| I["SCR-04 token dialog"]
    H -->|signed in| F
    H -->|abandoned| G
    I -->|valid token| F
    I -->|refused token| J["SCR-04 error, token not shown back"]
    J --> I
    K["SCR-01 send on an entry whose sign-in expired"] --> L["SCR-01 message kept, told to sign in"]
    L -->|sign in| G
```

When the picker opens, Dodaios looks for the Devin CLI (also inside Devin Desktop). If it is missing, both entries are listed as not installed with an Install action, and no turn can start on them. Install runs Cognition's installer in the background and shows its progress; on success the entries are checked again, on failure the reason is shown and the entries stay not installed. If the CLI is found but nobody is signed in, the "connect first" hint leads to the subscription accounts in Settings. On a computer with a screen, Connect opens Devin's sign-in in the browser. On a server with no screen, it opens a dialog where the remote viewer pastes the token Devin gave them on their own device; a refused token shows an error without showing the token back. Once signed in, both entries show as connected with the account's name, without a restart. A send on an entry whose sign-in expired starts nothing, keeps the message in the composer and offers the sign-in. None of these checks starts a Devin conversation or a cloud session.

### Flow: US-02 — Work with Devin on my files

```mermaid
flowchart TD
    A["SCR-01 pick Devin, its mode and model"] --> B{"Project folder exists?"}
    B -->|no| C["SCR-10 folder chooser"]
    C --> A
    B -->|yes| D{"Folder brings Devin settings not trusted as they are now?"}
    D -->|yes| E["SCR-07 folder trust dialog"]
    E -->|cancel| A
    E -->|trust| F["SCR-05 Devin answers and its steps appear as it works"]
    D -->|no| F
    F -->|Devin asks approval| G["SCR-06 approval card"]
    G --> F
    F -->|Devin finishes| H["SCR-05 turn ends, edits in the folder"]
    F -->|Devin asks a question| I["SCR-05 turn ends with the question"]
    F -->|Devin program ends unexpectedly| J["SCR-05 turn ends with the reason, work so far kept"]
    H --> A
    I --> A
    J --> A
```

The person picks Devin in the composer, with one of Devin's modes and a model from the account's list (a model the account lost is replaced by Devin's default, with a notice). Sending in a thread with no project folder, or one that no longer exists, opens the folder chooser instead. If the folder brings its own Devin settings that are not yet trusted as they are now, the folder trust dialog comes first; cancelling starts nothing. Otherwise Devin's answer, its plan, the files it reads and edits and the commands it runs appear in the thread as they happen. An approval request opens the approval card (Flow US-04). The turn ends when Devin finishes (the edits are in the folder), when it asks a question, or with a plain reason when Devin's program ends unexpectedly or cannot open the folder; the work shown so far stays, and the next message can continue.

### Flow: US-03 — Hand a task to Devin Cloud

```mermaid
flowchart TD
    A["SCR-01 pick Devin Cloud, write a task"] --> B{"A cloud session of this thread may still exist?"}
    B -->|yes| C{"New local turns since?"}
    C -->|yes| D["SCR-08 send those turns to it, or only the message"]
    C -->|no| E["SCR-05 message goes to the same cloud session"]
    D --> E
    B -->|no| F{"Unpushed changes, no remote, no folder, or local turns not yet allowed to the cloud?"}
    F -->|yes| G["SCR-08 cloud send dialog"]
    G -->|cancel| A
    G -->|send| H["SCR-05 cloud session starts, link to its page"]
    F -->|no| H
    H --> I["SCR-05 Devin messages arrive"]
    E --> I
    I -->|pull request opened| J["SCR-05 pull request link"]
    J --> I
    I -->|Devin finishes or waits for the person| K["SCR-05 turn ends"]
    I -->|10 min with no news| L["SCR-05 turn ends as still working, with link"]
    I -->|account limit| M["SCR-05 turn ends, Devin reason shown as an account limit"]
    H -->|account cannot start a session| M
    K --> A
    L --> A
    M --> A
    I -->|session page link| N["SCR-11 cloud session page"]
```

The person picks Devin Cloud and writes a task. If a cloud session of this thread may still exist (working, asleep, waiting for them, or after Stop without a confirmed end), the message goes to that same session; when local turns happened since, the cloud send dialog first asks whether to send those turns too or only the message. Otherwise a new cloud session would start, and the cloud send dialog appears first if the folder has unpushed changes, has no remote or there is no folder, or if earlier local turns have not yet been allowed to go to the cloud. Cancelling starts nothing; Dodaios never sends local changes on its own. Once the session starts, the thread links to its page and Devin's messages arrive as they come, with a link for each pull request Devin opens. The turn ends when Devin finishes or waits for the person, after 10 minutes with no news ("Devin Cloud still working", with the link, the thread free again), or when the account hits a limit (no cloud access, no credit, payment, usage limit), shown as an account limit and never retried on its own.

### Flow: US-04 — Decide what Devin may do

```mermaid
flowchart TD
    A["SCR-01 Devin mode, Ask by default"] -->|pick another mode| B["SCR-01 mode explained in one line"]
    B --> C["SCR-05 applies from Devin's next action"]
    A --> C
    C -->|Devin wants to edit or run a command beyond the mode| D["SCR-06 approval card"]
    D -->|approve| C
    D -->|refuse| E["SCR-05 action not done, Devin told"]
    E --> C
    D -->|no answer| F["SCR-06 card waits, turn stays open"]
    F -->|Stop| G["SCR-05 request refused, turn stopped"]
    F -->|Dodaios restarts| H["SCR-05 turn shown as interrupted, nothing approved"]
    F -->|cloud session, person away| I["SCR-05 Devin Cloud waiting for approval"]
    I -->|person answers later| C
```

A thread starts on Devin in Devin's Ask mode (no changes), also when it comes from another coding agent, and one mode serves both Devin entries. Picking another mode shows a one-line explanation; the new mode applies from Devin's next action, also mid-turn, and stays after a restart. Where Devin Cloud does not accept a mode, its entry says its approvals follow the account's cloud settings. When Devin wants to do something its mode does not allow, the approval card shows what it wants to do. Approve lets it go on; refuse skips the action and Devin is told. With no answer the card waits and the turn stays open; Stop refuses it and stops the turn; a restart of Dodaios drops the request, the turn shows as interrupted and nothing was approved. On Devin Cloud, a request while the person is away leaves the session waiting, shown in the thread, until the person answers.

### Flow: US-05 — Stop Devin

```mermaid
flowchart TD
    A["SCR-05 a turn in progress"] -->|Stop on Devin| B["SCR-05 Devin, its background part and the commands it started all end"]
    B --> C["SCR-05 turn stopped, next message continues the same conversation"]
    A -->|Stop on Devin Cloud| G["SCR-05 reply cancelled; session may still work and use credit, link to end it"]
    G -->|end it on Devin's site| H["SCR-11 cloud session page"]
    G -->|no confirmed end| I["SCR-01 next message goes to the same session"]
    H -->|Devin confirms end| E["SCR-05 session ended, link kept"]
    E --> F["SCR-01 next message may start a new session after cloud send choice"]
    J["Dodaios closed, crashed or asleep during a cloud turn"] --> K["SCR-05 on reopen: may still be working, with link"]
    K --> L["SCR-05 what the session did is filled in when it can be read without waking it"]
    L --> I
```

Stop on Devin ends Devin, any part of it that runs in the background and the commands it had started, so no further edit or command happens; the thread says the turn stopped and the next message continues the same conversation. Stop on Devin Cloud cancels the current reply and warns that the session may still be working and using credit, with a link to end it on Devin's site. The current cloud connection offers no close operation. Without a confirmed end, the next message goes to that same session. Once Devin confirms an end, the thread records it and a later message may start a new session after the cloud send choice. If Dodaios closes, crashes or the computer sleeps during a cloud turn, reopening the thread shows the warning and link, fills in what the session did once it can be read without waking it (or else with the next message), and the next message goes to that same session.

### Flow: US-06 — Continue and switch

```mermaid
flowchart TD
    A["SCR-01 next message in a thread"] --> B{"Same entry as the last turn?"}
    B -->|yes| C{"Devin still has the conversation?"}
    C -->|yes| D["SCR-05 continues the same Devin conversation"]
    C -->|no| E["SCR-05 new conversation with the history, person told"]
    B -->|between Devin and Devin Cloud| K{"Devin handoff possible?"}
    K -->|verified for this direction, to the cloud| L["SCR-08 states exactly what goes to the cloud: confirm or cancel"]
    L -->|confirm| M["SCR-05 handoff continues verified work on the same branch"]
    L -->|cancel| A
    K -->|verified for this direction, back to local| N["SCR-05 verified handoff brings cloud work to the local branch"]
    K -->|unavailable or unverified| O["SCR-05 told only conversation moves; local changes require separate transfer"]
    O --> F
    B -->|switched from another coding agent| F{"Going to Devin Cloud with local turns not yet allowed?"}
    F -->|yes| G["SCR-08 cloud send dialog"]
    G -->|send| H["SCR-05 next turn receives the conversation so far"]
    G -->|without it| I["SCR-05 cloud session starts without the earlier turns"]
    G -->|cancel| A
    F -->|no| H
    H -->|Devin Cloud| J["SCR-05 told local edits are in its repository only once pushed"]
```

The next message in a thread, also after Dodaios restarted, continues the same Devin conversation when the entry is the same; if Devin no longer has it, a new one starts with the conversation so far and the person is told. Switching between Devin and Devin Cloud uses Devin's own handoff only after its transfer behaviour has been verified for that direction and this session supports it. Going to the cloud, the cloud send dialog states exactly what would leave the computer; confirming sends it, cancelling moves nothing. A verified pickup may bring cloud work to the local branch. When handoff is unavailable or unverified, the person is told that only the conversation so far moves; Dodaios does not claim uncommitted changes moved or push them. Switching from another coding agent to Devin or Devin Cloud gives the next turn the conversation so far. Going to Devin Cloud with local turns not yet allowed to the cloud opens the cloud send dialog first: send them, start without them, or cancel. Devin Cloud is also told that edits made locally reach its repository only once pushed.

### Flow: US-07 — Use Devin on a server with no screen

```mermaid
flowchart TD
    A["SCR-02 remote viewer opens subscription accounts"] --> B{"Allowed to change Dodaios settings?"}
    B -->|no| C["SCR-02 Devin sign-in shown but not changeable"]
    B -->|yes| D["SCR-02 told every Devin thread here will use this account and its credit"]
    D -->|Connect| E["SCR-04 token dialog, guided to sign in on their own device"]
    E -->|valid token| F["SCR-02 connected, account named, holds after a server restart"]
    E -->|refused| G["SCR-04 error, token not shown back"]
    G --> E
    F --> H["SCR-01 Devin entries usable, account named"]
```

A remote viewer of a Dodaios server with no screen opens the subscription accounts. Only someone Dodaios already lets change its settings can sign Devin in, sign it out or change its account; anyone else sees who is signed in but cannot change it. Before connecting, they are told that every Devin thread on this Dodaios will use that account and its credit. Connect never tries to open a browser on the server: it opens the token dialog and guides them to sign in on their own device and paste the token Devin gives them. The token is never shown back, kept in the conversation or written to Dodaios' settings or logs. Once accepted, Devin is connected with the account named, also after the server restarts, and the Devin entries in the picker are usable.

## AC coverage

| AC | Shown by | Notes |
|---|---|---|
| AC-01 | Flow US-01 → SCR-03 signed in → connected | |
| AC-02 | Flow US-01 → not installed → SCR-09 install progress, success or failure | |
| AC-03 | Flow US-01 → send on an expired sign-in | |
| AC-04 | Flow US-01 prose (checks start nothing) | Mostly invisible behaviour; the test lives in `plan-tests` |
| AC-05 | Flow US-02 → SCR-05 → finishes | |
| AC-06 | Flow US-02 → SCR-01 model pick | Lost-model notice in prose |
| AC-07 | Flow US-02 → program ends unexpectedly | |
| AC-08 | Flow US-03 → session starts → messages → pull request link | |
| AC-09 | Flow US-03 → SCR-08 cloud send dialog | |
| AC-10 | Flow US-03 → account limit | |
| AC-11 | Flow US-03 → same cloud session | |
| AC-11b | Flow US-03 → 10 min with no news; same session when still working | |
| AC-11c | Flow US-03 → SCR-08; Flow US-06 → SCR-08 | |
| AC-12 | Flow US-04 → SCR-06 approve, refuse, no answer, Stop, restart | |
| AC-12b | Flow US-04 → mode explained, applies from next action | |
| AC-12c | Flow US-04 → cloud session waiting for approval | |
| AC-12d | Flow US-02 → SCR-07 folder trust dialog | |
| AC-13 | Flow US-02 → SCR-10 folder chooser | |
| AC-14 | Flow US-05 → Stop on Devin | |
| AC-15 | Flow US-05 → reply cancelled → warning and link; same session next | |
| AC-16 | Flow US-05 → later confirmed end → new session may start | |
| AC-16b | Flow US-05 → Dodaios closed during a cloud turn | |
| AC-17 | Flow US-06 → same entry → still has it, or new with history | |
| AC-18 | Flow US-06 → switched from another agent → conversation so far; Devin Cloud told about pushes | |
| AC-18b | Flow US-06 → between Devin and Devin Cloud → handoff, confirm, or fallback | |
| AC-19 | Flow US-07 → SCR-04 token dialog | |
| AC-19b | Flow US-07 → allowed to change settings? | |
| AC-20 | N/A: no flow of its own | Start-up without the Devin CLI is shown by Flow US-01's "not installed" branch; the rest is invisible behaviour tested in `plan-tests` |
