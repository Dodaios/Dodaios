# Context & Glossary — work-resume

Domain vocabulary for the summary of the person's open work fronts and the rail
tile that reopens them after an app restart or a new day.

## Glossary

### Roles

| Term | Meaning |
|---|---|
| **Person** | The one human who owns this Dodaios install and its connected accounts. The only role that sees fronts, the work summary and the resume tile. |
| **Remote channel** | Anything that reaches the app on the person's behalf without being the person's own app window: the mobile companion device, the Telegram bot, a guest or society surface, an agent's own tools. Not entitled to the work summary in v1. |

### Domain objects

| Term | Meaning |
|---|---|
| **Front** (*frente*) | One unit of work the person started and may come back to. Kinds: a **coding thread** (a coding-agent conversation in a project, any runner), a **team thread** (one front for the whole team), a **terminal front** (a terminal pane running an agent), a **routine run** (a scheduled routine or mission), and a **conversation** (the main conversation or a side chat). Each front has exactly one **front state**. |
| **Front state** | The last known lifecycle of a front. **Needs you** waits for an answer, **Interrupted** stopped before finishing, **Running** has a live turn, **Open** has no active turn, and **Finished** was concluded, cancelled, or idle past the idle-out period. A lifecycle state alone does not prove the person still considers a front ongoing. |
| **Concluded** | A mark the person sets with **Conclude** (*Concluir*): "this front is done for me". It holds across every window of the install and is reversible with **Reopen**. Archiving an Open thread in the IDE list concludes it and unarchiving reopens it; archiving never concludes a front in Needs you, Interrupted or Running. New activity on a concluded front clears the mark. |
| **Idle-out period** | How long an Open front can go without activity before it counts as Finished on its own: 3 days (owner decision 2026-12-12). |
| **Work summary** (*resumo*) | The page that lists fronts in state sections (Needs you, Interrupted, Running, Open, Recently finished) followed by **All fronts** (every front by most recent activity, searchable and filterable by kind and project), each with its title, kind, project, age, state reason and a one-line **front line**. |
| **Front line** | The one line under a front's title saying where it stopped. By default it is built from what the app already has (pending question, error reason, last message excerpt); with **AI front lines** switched on, a model writes "where it stopped / what's next". |
| **AI front lines** | An opt-in setting, off by default, that has a model write front lines. The person picks the **agent** (any connected subscription, API key or local model); the app runs it on that agent's fast model, never its flagship (owner decision 2026-12-13). The setting states which agent and model receive the thread content and whether it is Included (subscription or local) or billed (paid key). |
| **Resume tile** | The tile on the conversation rail, in the same area as the rail notices (for example a spent usage limit), showing an in-progress symbol and the count of fronts that are not Finished. A click opens the **quick list**. It is not a rail notice: notices are only what needs the person; the tile is always there as the way back in (owner decision 2026-12-12). |
| **Quick list** | The compact list the resume tile opens, with four tabs: **Recent** (up to 20 relevant fronts, prioritizing the person's red flags, live turns, needs-you cards and owner-started conversations), **In progress** (live turns, needs-you cards, selected red flags, pending limit resumes, and recent recoverable owner-started failures), **Recently finished** and **All**, plus a link to the full work summary. Cancelled turns and stale auxiliary failures are not in progress; All retains them for retrieval. |
| **First-open notice** | A notice on the first app window after each app start and on the first window of each new local calendar day: counts per front state and one click to the work summary. Once per start and once per day for the person, never once per window. |
| **Last visit** | When the person last opened the work summary page. The Recently finished section shows fronts finished since the last visit, and never less than the last 24 hours. |
| **Resume** (*Retomar*) | Asking an Interrupted front's agent to continue from where it stopped, in the same front. It starts a model turn. Offered only where the front's runner can continue that front. |
| **Resume all** (*Retomar todas*) | Resume every Interrupted front at once (at most 3 starting together; the rest stay Interrupted, marked as queued, until a slot frees), after one confirmation that shows how many fronts, which run on a subscription (Included) and which bill a paid key. |
| **Scheduled resume** | A resume the limit-auto-resume feature already scheduled for a usage-limit reset (see `docs/features/limit-auto-resume/CONTEXT.md`, "Pending resume"). |
