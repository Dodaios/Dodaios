---
status: Draft
owner: "GVRO"
reviewers: ["Tech Lead", "Security Lead"]
updated_at: "2026-12-12"
feature_size: "L"
---

# Spec — work-resume

> **Glossary:** [CONTEXT](./CONTEXT.md)
> **Reference module / docs / channels used:** brownfield map of the session store, derived thread state, IDE thread list, terminal recaps and rail notices (`dodaios/agent_chat/store.py`, `dodaios/agent_chat/thread_state.py`, `dodaios/ui/web/frontend/src/store/ideThreads.ts`, `dodaios/ui/web/agentic_ide_routes/overview.py`, `dodaios/ui/web/frontend/src/components/layout/railNotices.ts`); `docs/features/limit-auto-resume/spec.md` + `CONTEXT.md`; `docs/architecture-map.md` (partial, chat subsystem).

## 1. Context

The person runs many work fronts at once: coding-agent threads in several
projects, agent teams, terminal panes with agents, scheduled routines, and the
main and side conversations. After an app restart, or the next morning, they
forget which fronts were still in progress, which stopped waiting on them, and
which finished overnight. The app keeps every conversation, but nothing gathers
"what did I leave open?" in one place. The IDE thread list sorts by recency,
its archive and pins live in one window only, and terminal panes are not
reopened after a restart.

Why now: the person reports losing fronts on every restart and day change
(owner report, 2026-12-12). Two recent features make the gap worse and the fix
cheaper: limit-auto-resume leaves fronts paused until a usage-limit reset, and
the rail already shows notices beside the conversation, such as a spent usage
limit. The person wants the way back in right there.

Committed approach (owner decisions, 2026-12-12): a **work summary** page that
groups every front by front state (Needs you, Interrupted, Running, Open,
Recently finished) and ends with All fronts, and a **resume tile** on the conversation rail, in the rail-notice
area, whose in-progress symbol and count open a **quick list** with the tabs
Recent, In progress, Recently finished and All. A **first-open notice** on the first
window after a restart or a new day points to the summary. The app derives
front state automatically, and the person can mark a front **Concluded** by
hand. Front lines are built from data the app already holds; **AI front lines**
are an opt-in setting. Interrupted fronts can be resumed one at a time or all
at once after one confirmation that shows the cost class.

Traceability:
- Prior art (competitive research, 2026-12-12): multi-session agent dashboards
  group by state (needs input, working, completed, failed). Inboxes (Linear,
  GitHub) teach that a resume list turns into noise without a way to clear items,
  and that new activity should bring a cleared item back. Restore-on-start
  features draw complaints when they cannot be turned off.
- Failure-mode review (2026-12-12) found that today the app only knows whether
  a front's **last turn** ended, not whether the **work** did. It also found that
  open questions and approvals may be lost across a restart, that terminal panes
  vanish after a restart, and that archive state is per-window. These shaped
  AC-05, AC-06, AC-09 and AC-13.
- Decision override: the resume tile sits in the rail-notice area even though
  the rail's rule is "work that merely runs is not a notice". Rationale: the
  person asked for it there. The tile is a separate, always-present entry, not
  a notice, so the notice rule stays intact for notices.

## 2. Goals

- After a restart or a new day, the person sees every front they left open, and
  what each one waits on, in one place, without remembering where it lived.
- Getting back into any front, or continuing an interrupted one, takes one
  click from the rail, on every supported platform, headless installs included.
- The summary stays trustworthy. A front that waits on the person is never
  shown as idle or finished, and cleared fronts stay cleared in every window.
- Nothing in the feature spends the person's money unless they asked for it.

## 3. Non-goals

- Exposing the work summary on the mobile companion, the Telegram bot or to
  agents' own tools. v1 is for the person's own app windows only; remote
  channels have their own access rules and are a later step.
- Resuming anything without a click from the person. Scheduled resumes at
  usage-limit resets stay with limit-auto-resume; this feature only shows them.
- Replacing the IDE thread list, its search or its pins. The summary is a new
  view over the same fronts, not a rewrite of the existing list.
- Deleting conversations or changing their history. Conclude only marks a front
  done; the conversation is untouched.

## 4. User stories

### US-01: See what I left open
**As a** person
**I want** one page listing my fronts grouped by Needs you, Interrupted, Running, Open and Recently finished
**So that** after a restart or a new day I know what is still in progress without hunting through projects

### US-02: Get reminded on the first open
**As a** person
**I want** a notice on my first window after a restart or a new day with the counts per state
**So that** I don't need to remember the summary exists to benefit from it

### US-03: Jump back in from the rail
**As a** person
**I want** a resume tile on the rail, next to the usage-limit notices, with an in-progress symbol and a quick list of recent, in-progress and recently finished fronts
**So that** I can reopen any front in one click from wherever I am

### US-04: Continue interrupted fronts
**As a** person
**I want** to resume an interrupted front, or all of them at once, with the cost class shown first
**So that** work cut off by a restart, an error or a limit continues without retyping

### US-05: Mark a front as done
**As a** person
**I want** to conclude a front by hand and reopen it if I was wrong
**So that** half-finished work does not look finished, and finished work stops cluttering the list

### US-06: Know where each front stopped
**As a** person
**I want** a one-line front line under each front, optionally written by a model
**So that** I can decide what to pick up first without opening every front

### US-07: Keep my fronts to myself
**As a** person
**I want** the summary, the quick list and the notice to be visible only in my own app windows
**So that** titles and front lines of my work never show up on remote channels or to others

## 5. Acceptance criteria

### AC-01 (US-01) — happy path
**Given** the person has coding threads in two projects, a team thread, a terminal front, a routine run and a side chat, in mixed states
**When** the person opens the work summary
**Then** fronts with evidence of ongoing work appear once among Needs you, Interrupted, Running and Open, followed by Recently finished; cancelled turns, stale failures and ordinary idle conversations remain findable under All fronts, which contains every front however old; each row shows its title, kind, project, age, state reason and front line

### AC-02 (US-01) — happy path
**Given** the person last opened the work summary three days ago, and fronts finished yesterday and two days ago
**When** the person opens the work summary
**Then** Recently finished lists every front finished since that last visit; and when the last visit was under 24 hours ago, the section still covers the last 24 hours

### AC-03 (US-02) — happy path
**Given** the app has just started, or it is the first open on a new local calendar day, and at least one front is not Finished
**When** the person's first app window after that start, or on that day, appears
**Then** a notice shows the count of fronts per state (no titles or front lines) with one action that opens the work summary; a second window after the same start on the same day shows no second notice, while a later restart, or the next day, shows it again

### AC-04 (US-02) — domain invariant
**Given** every front is Finished
**When** the person's first window appears after a restart or on a new day
**Then** no first-open notice appears, because there is nothing left open

### AC-05 (US-01, US-04) — domain invariant
**Given** a front's turn was running when the app closed
**When** the app starts again and the person opens the work summary or the quick list
**Then** the front is shown as Interrupted with the reason "stopped when the app closed", never as Running, and it offers Resume

### AC-06 (US-01) — domain invariant
**Given** a front was waiting on the person for a question, approval, plan or sign-in before the app restarted
**When** the app starts again
**Then** the front is still in Needs you with what it waits on, never in Open or Finished; opening it lands on the waiting card

### AC-07 (US-03) — happy path
**Given** four fronts have evidence of ongoing work, one of them in Needs you
**When** the person looks at the conversation rail
**Then** the resume tile shows the in-progress symbol with the count four and a mark that one front needs the person; clicking it opens the quick list, and its In progress tab contains only fronts with live turns, needs-you cards, red flags, pending usage-limit resumes or recent recoverable owner-started failures; clicking a row opens that front where the person left it

### AC-08 (US-03) — happy path
**Given** no front is in progress
**When** the person looks at the rail
**Then** the resume tile is still there in a calm state without the in-progress symbol, and its quick list still opens on Recent, which ranks up to 20 fronts by deliberate focus, live state, owner initiation and then activity time, without letting repeated auxiliary failures crowd out owner work; Recently finished and All remain one click away

### AC-09 (US-04) — happy path
**Given** three ongoing fronts are Interrupted, two on subscription seats and one on a paid key
**When** the person chooses Resume all
**Then** one confirmation states three fronts, two Included and one billed to which provider; after confirming, each front continues from where it stopped in its own conversation, and its state moves to Running, or stays Interrupted marked as queued until a slot frees

### AC-09b (US-04) — happy path
**Given** an Interrupted front on a paid key, and another on a subscription seat
**When** the person looks at each front's Resume action
**Then** before anything runs, the first says which provider it bills and the second says Included; one click then resumes that front alone

### AC-10 (US-04) — error
**Given** an Interrupted front whose seat is still out of usage or signed out
**When** the person resumes it, alone or with Resume all
**Then** that front stays Interrupted with the reason in plain words, such as "the allowance returns at 14:00" or "sign in to continue"; the other fronts in a Resume all go ahead

### AC-11 (US-04) — domain invariant
**Given** a front is Running or in Needs you
**When** the person chooses Resume all
**Then** that front is left out and not counted in the confirmation, because a running front already runs and a waiting front needs an answer rather than a "continue"

### AC-12 (US-04) — cross-context
**Given** an Interrupted front already has a scheduled resume at its usage-limit reset
**When** the person views it or chooses Resume all
**Then** the front shows when it will come back on its own; Resume all leaves it out while its reset has not passed and says how many were left out for that reason, so it is never resumed twice

### AC-13 (US-04) — cross-context
**Given** an Interrupted terminal front or routine run whose runner cannot continue that front
**When** the person views it
**Then** it offers Open and not Resume, and Resume all leaves it out and says so; where the runner can continue it, Resume behaves as for a coding thread

### AC-14 (US-05) — happy path
**Given** an Open front the person considers done
**When** the person concludes it
**Then** it moves to Recently finished in this window and every other open window of the app, and Reopen puts it back where it was; archiving an Open thread in the IDE list concludes it the same way and unarchiving reopens it, while archiving a thread in Needs you, Interrupted or Running never concludes it

### AC-15 (US-05) — domain invariant
**Given** a Concluded front
**When** new activity arrives in it, such as a new message, a question or a scheduled resume firing
**Then** the Concluded mark clears and the front reappears in the state that activity implies

### AC-16 (US-05) — domain invariant
**Given** an unflagged Open front with no activity for longer than the idle-out period of 3 days
**When** the person opens the work summary
**Then** the front is in Recently finished, labelled as finished by inactivity rather than concluded

### AC-16b (US-01, US-03) — relevance correction
**Given** five owner-started coding threads have red flags and live turns, four newer auxiliary turns failed, and several old turns were cancelled
**When** the person opens In progress and Recent
**Then** In progress contains the five live threads, Recent ranks them ahead of the auxiliary failures, cancelled turns do not count as ongoing, and all historic turns remain searchable under All; a red-flagged front stays in focus after an ordinary turn ends until the person concludes or clears it

### AC-17 (US-06) — happy path
**Given** AI front lines are off
**When** the person opens the work summary
**Then** each front line comes from what the app already has (the pending question, the error reason, or the start of the last message) and no model is called

### AC-18 (US-06) — happy path
**Given** the person switches AI front lines on
**When** they confirm the setting
**Then** the setting first lets the person pick which connected agent writes the lines (a subscription, an API key or a local model) and, for the picked agent, names the model that will read the thread content and says whether it is Included or billed; the model is always that agent's fast model, never one the person picks, so the lines do not spend the allowance their work runs on (owner decision 2026-12-13); afterwards front lines say where each front stopped and what is next, each with its age, up to 50 written per day, after which the plain front line is shown

### AC-19 (US-06) — error
**Given** AI front lines are on and the summary model fails or is out of usage
**When** the person opens the work summary
**Then** the affected fronts show the plain front line instead, with a quiet note that the AI line is unavailable; the page never blocks or stays empty

### AC-20 (US-07) — authorization
**Given** a remote channel (the mobile companion, the Telegram bot, a guest or society surface, or an agent's own tools)
**When** it asks for the work summary, the quick list or the first-open notice
**Then** it is refused and gets no front titles, front lines or counts, because v1 shows the person's fronts only in the person's own app windows

### AC-21 (US-01) — error
**Given** one kind of front cannot be read right now, for example the terminal fronts' host is not running
**When** the person opens the work summary
**Then** the other fronts still show, and a plain line says which kind could not be read; the page never pretends that kind has no fronts

### AC-22 (US-01) — happy path
**Given** the person has fronts that finished weeks ago alongside current ones
**When** the person opens All fronts on the work summary, or the All tab of the quick list
**Then** every front appears there by most recent activity, whatever its state or age, and the person can search it by title and filter it by kind and project

## 6. Non-functional requirements

| Aspect | Target | Measurement |
|---|---|---|
| Work summary first render after boot, cold, 500 fronts | ≤ 1.5 s p95 | timing test with 500 seeded fronts in CI; local trace in the Dev app |
| Quick list open from the resume tile | ≤ 300 ms p95 | frontend interaction test with 500 seeded fronts |
| Resume tile count after a front changes state | ≤ 5 s | integration test: state change → tile count |
| Boot critical path | 0 ms added; nothing computed until the first summary, tile or notice read | existing boot-path gate and boot timing |
| State correctness across restart | 100% of fronts waiting on the person before restart are in Needs you after restart; 0 running fronts shown as Running after restart | restart test over seeded question, approval, plan and sign-in fronts |
| Model calls with AI front lines off | 0 | test asserting no model call from the summary path |
| AI front lines when on | ≤ 1 model call per front per change; ≤ 50 per day | counter in the cost ledger |
| Resume all concurrency | ≤ 3 turns started at once, the rest queued and shown as queued | integration test with 8 Interrupted fronts |
| Platform parity | Windows, macOS, Linux and headless (summary reachable from the web UI; notice on the first UI window) | the OS-parity test matrix |
| Localization | every new string in every supported locale | locale-catalog gate |

## 6.1 Security / privacy

- **Data classification:** confidential. Front titles and front lines are compressed views of the person's work conversations, which can include client code and personal matters.
- **Personal data touched:** no new personal fields. New stored values: the per-front Concluded mark with its time, the last-visit time, and the app start and calendar day the first-open notice was last shown for. With AI front lines on, the generated front line and its age.
- **AuthZ/AuthN impact:** the summary, quick list and notice are available only to the person's own app session. Remote channels (mobile companion, Telegram bot, guest or society surfaces, agents' tools) are refused in v1. Conclude, Reopen, Resume and Resume all go through the same checks as acting inside the front itself.
- **Abuse cases:**
  - Remote channel asks for the summary: refused, without revealing whether any fronts exist.
  - Shared or projected screen at first open: the notice shows counts only, never titles or front lines. Details appear only when the person opens the summary on purpose.
  - Prompt injection inside a thread reaching an AI front line: the front line is shown as plain text only, with no links followed, commands run or formatting rendered.
  - Thread content sent to a second provider by AI front lines: never without the person switching the setting on after seeing which provider reads it.
  - Runaway spend through Resume all: one confirmation with the Included and billed split, at most 3 turns at once, and no automatic repeat.
- **Security review:** Required, because the feature adds a new view over confidential content and a new path that starts paid turns.

## 7. Metrics / KPIs

- **Forgotten fronts recovered** — share of fronts left in Needs you or Interrupted at the first open of a day that are reopened, resumed or concluded within 24 h. Baseline: TBD; measure from the local event log over 14 days before release. Target: ≥ 80% within 30 days of release.
- **Time to the first waiting front** — median time from the first app window of the day to the first answer on a Needs you front. Baseline: TBD, same measurement plan. Target: ≤ 10 min within 30 days.
- **Notice trust** — share of first-open notices followed by opening the summary. Baseline: 0 (new). Target: ≥ 50% after 30 days. Below that, the notice is noise.
- **Surprise spend** — model spend from AI front lines while the setting is off. Baseline: 0. Target: 0, always.

## 8. Open questions

- [ ] Which terminal-front runners can be resumed after a restart, given that panes are not reopened automatically today? Default now: only runners whose CLI can continue its own session; others offer Open (AC-13). — owner: Tech Lead, due: during sdd:design

Resolved by the owner on 2026-12-12 (defaults accepted): the idle-out period is 3 days (AC-16); archiving an Open thread in the IDE list concludes it and unarchiving reopens it; archiving never concludes a front in Needs you, Interrupted or Running (AC-14); AI front lines are capped at 50 per day and may use any configured model, local ones included (AC-18).
