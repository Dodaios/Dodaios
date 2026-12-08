# The learning book

One page for everything the assistant learned and changed by itself. It answers,
for all four learning loops at once: what did it learn, where does that come
from, what was it expected to do, and what did it do.

The four loops keep their own pages. Those stay the detail views, and every
entry of the book links into its own:

| Loop | Its page | What the book reads | Read path |
| --- | --- | --- | --- |
| Memory and notes | the assistant's profile (`agent-instructions`) | "Recently learned": the learning ledger and the vault's audit log | `soul_routes._ledger_lines` and `_activity` (with the book's own limits), `memory.vault.pages.activity` |
| Ideas & Implementation | `folio` | lessons and checks | `FolioStore.lessons`, `FolioStore.checks` |
| Built for you | `self-build` | builds that went live | `BuildLedger.list`, `SelfBuild.status` |
| Self-improvement | `self-improvement` | changes in effect and taken back | `rsi.overview.build`, `SelfChangeRegistry.list` |

The book adds no store and changes no loop. `dodaios/learning_book/` maps each
loop's own answer to one shape (`loops.py`) and puts them side by side
(`book.py`); `dodaios/ui/web/learning_book_routes.py` hands it the running
loops.

## One entry shape

Every entry, whatever loop it comes from (`entries.py`):

- `what`: one sentence. The loop's own words where it keeps some (a memory, a
  lesson, a build's title); for a learned setting or a coding rule the page
  words it with the Self-improvement page's own strings, so both pages call
  the same change by the same name.
- `source`: the loop, the section that shows it in full, the loop's own id for
  it, and the evidence it rests on (what the person said, how many requests,
  how many tasks).
- `expected`: what it was expected to do, as facts: a build's case, the
  measurement that let a change in, where a check runs. `null` when nothing was
  stated beforehand.
- `observed`: what was seen so far, in counts ("Runs passed: 7 of 9"). With
  `measured: false` the page says "Not measured" (a memory, a lesson), "Not used
  yet" or "Not run yet". A note shown in fewer requests than the loop's own
  minimum says "too few to say".
- `at_ms`: when it was learned or went into effect. Taking it back does not
  change it: a change taken back keeps the time it went into effect (the
  registry's first move to trial or live), so its row stays where it was.
- `state`: `on_trial`, `in_effect`, `taken_back`, `archived` or `locked`.
- `actions`: the loop's own routes for "Take back" and "Lock", or `null`.
- `facts`: the loop's own row, for wording.

Every number on the page is a count. What a learned change was expected to do
is said in tasks or requests ("better than without it, measured on 159 tasks";
"60 of 65 requests passed, against 42 of 65 without it"); the differences in
points and the shares stay on the Self-improvement page, one click away.

## Two tracks, never mixed

- **Learned** (the fast clock): memories and notes from reviewed
  conversations, Folio's lessons and checks. They apply from the moment they
  are written. The book offers no button for them; forgetting a memory stays
  on the assistant's profile. A Folio check or lesson that Folio archived
  (a check that kept failing, a lesson whose runs ended worse with it than
  without it) reads `archived`.
- **Changed** (the slow clock): builds that went on trial or were kept, and
  the self-change registry's learned changes (settings, coding rules, notes the
  assistant wrote for itself). Each went through a record that keeps the earlier
  state. "Take back" is offered exactly where the loop's own page offers it: a
  build on trial or kept, and an archived build that made something ("Built for
  you" removes that too); a change in effect, but not a coding rule's candidate
  on trial. "Lock" is offered where the loop keeps locks (a setting and a coding
  rule).

Left out because nothing was learned or changed by them: a build that is still
being made or checked, or that failed; a candidate that waits for its
measurement; the person's own changes. A build the registry mirrors is listed
once, as the build. Folio's goals are measurements, not something learned or
changed, and stay on Folio's page.

## The page

One calm column, top to bottom:

- **The title and one line under it**: how many entries are newer than the
  person's last look ("Since yesterday: 3 learned, 1 changed"), and in a few
  words a loop that is paused, stopped or could not be read ("Built for you
  could not be read"). The window keeps the time of the last look in its own
  storage and sends it as `since_ms`; the backend stores nothing about it.
- **A row of pills**: All, then the four places it learns in. One is selected
  at a time and filters both lists. The backend filters (`loop`), so a loop's
  rows are all there under its pill however far back they lie. A pill carries
  no count.
- **Two lists**, Changed first, then Learned, each newest first. A list shows
  six rows; "View all" opens it in full, and there "Show earlier entries" pages
  back in time. When a loop changes, the open pages are read again from the
  newest down, each starting below the last entry of the page above as it reads
  now (one infinite query per list), so an entry that arrives, leaves or moves
  while earlier pages are open is never lost and never shown twice. A row is
  a state icon (glyph and tone together), a title on one
  line, one quiet line of facts ending in the time ("Built for you · Skill · On
  trial · 4 hours ago"), and a dot when it is new since the last look. A row
  has no button of its own.
- **The detail**: a row opens its entry over the list, with a way back. There
  the one entry shape reads in full (where from, with the link into the loop's
  page; expected; seen so far) and "Take back" and "Lock" / "Unlock" sit where
  the loop offers them.
- **The menu beside the title** lists the four loops, each with its state in a
  word (running, paused, stopped, not started yet, could not be read) and the
  loop's own one button: Pause or Resume for Built for you and for Ideas &
  Implementation, Stop or Resume for Self-improvement. The memory has no stop
  of its own, so it has no button.

Folio before the person's first visit reads "not started yet", and opening the
book is not that visit: the book reads `folio.db` directly and never asks for
Folio's page.

A loop that is not running or whose records cannot be read is named on the line
under the title, its entries are missing, and everything else still shows.

Nothing is announced: no toast after an action, no sound, no count on the
navigation row. The page speaks of learning rounds, never of nights.

## The route

`GET /api/learning-book` (shape pinned in `tests/unit/learning_book/`):

| Parameter | Meaning |
| --- | --- |
| `since_ms` | the person's last look; `since` then counts what is newer per track |
| `before_ms` | page back in time: entries older than this |
| `track` | `learned` or `changed`: page only that track (the other is `null`) |
| `loop` | `memory`, `folio`, `self_build` or `self_improvement`: only that loop's entries, with their totals and `since`; `loops` and `unreadable` still name all four |
| `limit` | entries per page, 1 to 100 (`PAGE_SIZE`, 20) |

The answer holds `loops` (state, reason, control, how many entries), `unreadable`
(the loops whose entries are missing), `since`, and per track `entries`, `total`
and `next_before_ms`. Entries of one instant are never split between two pages.

The route only reads. "Take back", "Lock" and each loop's button are the loops'
own routes, named in the entry and called by the page:
`POST /api/self-build/{id}/undo`, `POST /api/self-improvement/changes/{id}/undo`,
`POST /api/self-improvement/locks` and `/locks/remove`, and the three `/pause`
routes. So an action from the book has exactly the effect it has on the loop's
page, and the same rules apply (only the person locks; only the person at the
window resumes Folio).

## In the app

Sidebar, Workspace, before "Built for you" (section id `learning-book`;
`views/LearningBookView.tsx`, strings in `locales/learning_book/`). It repaints
on `SelfBuildChanged`, `SelfChangeChanged` and `FolioChanged` and polls every
five minutes for the memory, which has no such event. A build opens as its own
case file in "Built for you"; the other entries open their loop's page.

## Limits

- The book shows what each read path returns, read further back than the
  loops' own pages: the newest 200 changes of the learning ledger (its current
  file and the one it last rotated into; the profile shows 12), the newest 200
  of the vault's audit log, 200 builds, 200 lessons, the registry's newest 200
  rows for what was taken back.
- A taken-back setting is named by its title only: the registry's list does not
  carry its values.
- An entry of Self-improvement or of the memory opens the loop's page, not the
  single entry: those pages have no way to be opened on one item.

## Tests

`tests/unit/learning_book/test_learning_book.py` (the shape with all four loops
faked, each unreadable in turn, paging, rows from another version),
`test_learning_book_route.py` (the route over real stores; "Take back", "Lock"
and the loops' buttons through the loops' own routes),
`views/LearningBookView.test.tsx` and `i18n/learning-book-i18n-parity.test.ts`.
