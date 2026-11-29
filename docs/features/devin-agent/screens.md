---
status: draft
feature_size: "L"
tool: code
updated_at: "2026-11-28"
---

# Screens — devin-agent

## Source

- **Tool:** code; inline wireframes below. `docs/design-system.md` does not exist, so component picks refer to real frontend components rather than a design-system inventory.
- **Scope:** the existing desktop WebView and the same web interface on a remote device. SCR-03 and SCR-11 are external pages controlled by Devin or the git host; Dodaios controls only the link and return state.
- **Inputs:** [UX flow inventory](./ux-flows.md), [spec ACs](./spec.md), [SAD §6](./sad.md), and [API delta](./contracts/openapi.yaml).

## Screens

### SCR-01 — Thread composer and agent picker

| State | Trigger and visible result | Reused components |
|---|---|---|
| default | Devin or Devin Cloud picked; one shared mode, account name, local model picker only for Devin; message and Stop. AC-01, AC-05, AC-12b | `AgentPicker`, `ThreadComposer`, `ThreadPickers` |
| loading | Installation, sign-in or model list still being checked; preserve the draft. AC-01/02 | `AgentPicker`, `ThreadComposer` |
| empty | CLI absent: both rows offer Install; no send starts Devin. AC-02/20 | `AgentPicker`, `AgentInstallDialog` |
| error | Sign-in expired, folder absent or unoffered model: keep draft, show Connect, folder chooser or default-model notice. AC-03/06/13 | `ThreadComposer`, `ThreadFolderChip`, `AgentPicker` |
| validation | A mode disappears: fall back to Ask with a notice; Cloud shows account-controlled approval text if it accepts no mode. AC-12b | `ThreadPickers`, `ThreadComposer` |

```text
┌ Thread: project folder ──────────────────────────────┐
│ [Devin ▾ | Devin Cloud] [Ask ▾] [Model ▾ local only] │
│ Account: <account>     [Connect / Install if needed] │
│ [message draft, retained through every gate]        │
│ [Send]                                      [Stop]    │
└───────────────────────────────────────────────────────┘
```

### SCR-02 — Settings, subscription accounts

| State | Trigger and visible result | Reused components |
|---|---|---|
| default | Devin account row names the account in use; Connect or sign out requires the same settings authority as other accounts. AC-01/19b | `SubscriptionAccounts`, `LoginFlowBox` |
| loading | Browser or token flow in progress, with a cancellable status. AC-01/19 | `SubscriptionAccounts`, `LoginFlowBox` |
| empty | No account signed in; explain that all Devin threads on this installation share its account and credit before Connect. AC-19b | `SubscriptionAccounts` |
| error | Sign-in fails or is expired; reason and retry without echoing a token. AC-03/19 | `LoginFlowBox` |
| validation | Viewer without settings authority sees the account name but cannot change it. AC-19b | `SubscriptionAccounts` |

```text
Subscriptions
  Devin   <account or Not connected>
  Every Devin thread here uses this account and its credit.
  [Connect / Sign out]  [status or safe error]
```

### SCR-03 — Devin browser sign-in, external

| State | Trigger and visible result | Reused components |
|---|---|---|
| default | Dodaios opens the URL on the person's computer; Devin owns the page. AC-01 | `LoginFlowBox` (launch/status only) |
| success | Return to SCR-02, both picker entries connected, account named. AC-01 | `SubscriptionAccounts`, `AgentPicker` |
| error | Browser flow abandoned or rejected; SCR-02 remains disconnected with retry. AC-03 | `LoginFlowBox` |
| N/A: loading/empty/validation | External page states are not controlled by Dodaios. | — |

```text
Dodaios: [Open Devin sign-in] → external browser
Back in Dodaios: Connected as <account> / Retry
```

### SCR-04 — Headless sign-in token dialog

| State | Trigger and visible result | Reused components |
|---|---|---|
| default | Instructions point to sign-in on the viewer's own device; token input is masked and never echoed. AC-19 | `LoginFlowBox` |
| loading | Submit disabled while the token is handed to the CLI input; no server browser opens. AC-19 | `LoginFlowBox` |
| empty | No token pasted; Submit disabled. AC-19 | `LoginFlowBox` |
| error | Refused token: field cleared, safe reason and retry. AC-19 | `LoginFlowBox` |
| success | Dialog closes and SCR-02 names the connected account. AC-19 | `SubscriptionAccounts` |

```text
Sign in on your own device, then paste the token here.
[••••••••••••••••]  [Connect]  [Cancel]
<safe error only; no token echoed>
```

### SCR-05 — Thread conversation

| State | Trigger and visible result | Reused components |
|---|---|---|
| default | Stream text, steps and links as Devin works. AC-05/08 | `ThreadView`, `ThreadTimeline` |
| loading | A cloud session may be setting up; retain link and show working status. AC-08/11b | `ThreadTimeline` |
| empty | New thread: no turn yet; cloud link absent, no background session starts. AC-04 | `ThreadView` |
| success | Finished or waiting; show answer, files, pull-request link and conversation continuation. AC-05/08/11/17 | `ThreadTimeline`, `ThreadPullRequests` |
| error | CLI failure or account limit has a plain reason; work already shown stays. AC-07/10 | `ThreadTimeline` |
| warning | Ten quiet minutes, Stop without confirmed cloud end, or reopen after crash: may still work and use credit; link to end on Devin site. AC-11b/15/16b | `ThreadTimeline`, `ThreadView` |
| validation | Confirmed end is shown only after Devin reports it; transcript fallback states uncommitted work did not move. AC-16/18b | `ThreadTimeline` |

```text
<Devin text and steps in order>
[Open cloud session]  [Open pull request]
! Cloud session may still work and use credit. [End on Devin site]
<finished / waiting / account limit / interrupted>
```

### SCR-06 — Approval card in the thread

| State | Trigger and visible result | Reused components |
|---|---|---|
| default | Exact edit or command request, Approve and Refuse; no default approval. AC-12 | `ApprovalActionCard` |
| loading | Answer submitted; card waits for ACP acknowledgement. AC-12 | `ApprovalActionCard` |
| empty | No pending request means no card. AC-12 | N/A: card absent |
| error | Expired request after restart: card closes, turn interrupted, nothing approved. AC-12 | `ApprovalActionCard`, `ThreadTimeline` |
| waiting | Person away: Cloud waits for approval, card remains visible. AC-12c | `ApprovalActionCard`, `ThreadTimeline` |

```text
Devin asks to run: <redacted preview of exact action>
[Approve] [Refuse]   Waiting for your answer…
```

### SCR-07 — Folder trust dialog

| State | Trigger and visible result | Reused components |
|---|---|---|
| default | Explain that project Devin settings can start tools or allow commands; name the folder and offer Trust or Cancel. AC-12d | `ThreadFolderChip`, `NEW: DevinFolderTrustDialog` |
| loading | Server recomputes the settings digest before recording trust. AC-12d | `NEW: DevinFolderTrustDialog` |
| empty | No project settings: dialog is not shown. AC-12d | N/A: dialog absent |
| error | Folder or settings changed while dialog was open (`409`); refresh details and require a new answer. AC-12d | `NEW: DevinFolderTrustDialog` |
| success | Trust recorded for this digest; the pending send continues. AC-12d | `NEW: DevinFolderTrustDialog` |

```text
This folder brings Devin settings that can run tools or commands.
Folder: <folder>    Settings changed since your last trust.
[Trust these settings] [Cancel]  <stale-settings error>
```

### SCR-08 — Cloud send dialog

| State | Trigger and visible result | Reused components |
|---|---|---|
| default | List repository warnings, explain what Cloud can see, offer Send earlier turns or Omit, and Send anyway/Cancel. AC-09/11c | `ThreadDiff`, `NEW: DevinCloudSendDialog` |
| loading | Read-only git and local history check; no cloud process yet. AC-09/11c | `NEW: DevinCloudSendDialog` |
| empty | No warnings and no new local turns: dialog absent, normal send. AC-09/11c | N/A: dialog absent |
| validation | Verified handoff names exactly what leaves the computer; unverified handoff says only conversation moves. AC-18b | `ThreadDiff`, `NEW: DevinCloudSendDialog` |
| error | Repository or thread changed after the dialog opened (`409`); recalculate and ask again. AC-09/11c | `NEW: DevinCloudSendDialog` |
| success | Decision recorded; message endpoint rechecks state before starting or resuming Cloud. AC-09/11c | `NEW: DevinCloudSendDialog` |

```text
Devin Cloud sees the remote repository, not your local edits.
! <unpushed changes / no remote / no folder>
Earlier local conversation: ( ) Send  ( ) Omit
Verified handoff, if offered: <exact content to transfer>
[Send task anyway] [Cancel]   <recheck error>
```

### SCR-09 — Install progress

| State | Trigger and visible result | Reused components |
|---|---|---|
| default | Install offered from either picker row. AC-02 | `AgentInstallDialog`, `AgentPicker` |
| loading | Background install progress and Cancel; no visible terminal required. AC-02 | `AgentInstallDialog` |
| error | Installer failure with the reason and Retry; both entries stay uninstalled. AC-02 | `AgentInstallDialog`, `AgentPicker` |
| success | Recheck binary and show both rows installed without restart. AC-02 | `AgentInstallDialog`, `AgentPicker` |
| N/A: empty | The absent CLI is represented by default Install, not a blank progress screen. | — |

```text
Installing Devin CLI…
<progress lines, with secrets filtered>
[Cancel] / Installed / Failed: <reason> [Retry]
```

### SCR-10 — Folder chooser

| State | Trigger and visible result | Reused components |
|---|---|---|
| default | Choose an existing connected project folder. AC-13 | `ThreadFolderChip`, `FolderPicker` |
| loading | Folder validation or remote project clone in progress. AC-13 | `ThreadFolderChip`, `FolderPicker` |
| empty | No connected folder: offer the existing connect-folder action. AC-13 | `FolderPicker` |
| error | Chosen folder disappeared; keep draft and ask for another. AC-13 | `ThreadFolderChip`, `FolderPicker` |

```text
Choose where Devin works locally
[Search folders…]  <folder list>  [Connect folder]
```

### SCR-11 — Cloud session or pull-request page, external

| State | Trigger and visible result | Reused components |
|---|---|---|
| default | Validated HTTPS link opens in the person's browser. AC-08/15 | `ThreadTimeline`, `ThreadPullRequests` (launch only) |
| success | On return, Dodaios refreshes known session status without waking it; only a reported end is confirmed. AC-16 | `ThreadTimeline` |
| error | Missing or unsafe link is not opened; the thread retains a plain warning. AC-15 | `ThreadTimeline` |
| N/A: loading/empty/validation | The external page is outside Dodaios' control. | — |

```text
In thread: [Open cloud session] [Open pull request]
External page opens in the person's browser; Dodaios shows its last known state.
```

## New components

| Component | Why an existing component is insufficient | Design-system registration |
|---|---|---|
| `DevinFolderTrustDialog` | The existing approval card answers an in-turn tool request; this gate must block before a CLI process starts and compare a settings digest. | Pending: no `docs/design-system.md` exists. |
| `DevinCloudSendDialog` | The existing confirmation dialogs do not combine read-only git warnings, history choice and an exact handoff disclosure before a cloud send. | Pending: no `docs/design-system.md` exists. |
