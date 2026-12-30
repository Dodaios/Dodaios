# The learning book

One page for everything the assistant learned and changed by itself. It answers,
for all four learning loops at once: what did it learn, where does that come
from, what was it expected to do, and what did it do.

The four loops keep their own pages. Those stay the detail views, and every
entry of the book links into its own:

| Loop | Its page | What the book reads | Read path |
| --- | --- | --- | --- |
| Memory and notes | the assistant's profile (`agent-instructions`) | the notebooks' entries from the learning ledger, and the vault's learned memories with their current state | `soul_routes._ledger_lines` (the raw lines, folded per entry), `MemoryVault.audit_log` then `MemoryVault.get` |
| Ideas & Implementation | `folio` | lessons, and the checks a merge kept (in use or archived) | `FolioStore.lessons`, `FolioStore.checks` |
| Built for you | `self-build` | builds that went live | `BuildLedger.list`, `SelfBuild.status` |
| Self-improvement | `self-improvement` | changes in effect and taken back | `rsi.overview.build`; for those taken back `ChangeStore.list(states=(REVERTED,), by_move=True)`, each as `rsi.overview._change` words it |

The book adds no store and changes no loop. `dodaios/learning_book/` maps each
loop's own answer to one shape (`loops.py`) and puts them side by side
(`book.py`); `dodaios/ui/web/learning_book_routes.py` hands it the running
loops.

## One entry shape

Every entry, whatever loop it comes from (`entries.py`):

- `what`: one sentence. The loop's own words where it keeps some (a memory, a
  lesson, a build's title); for a learned setting, a coding rule or a value of
  Folio's own rules the page words it with the Self-improvement page's own
  strings (a value of Folio's rules by its title, and an order by its names), so
  both pages call the same change by the same name.
- `source`: the loop, the section that shows it in full, the loop's own id for
  it, and the evidence it rests on (what the person said, how many requests,
  how many tasks, or for a value of Folio's rules how many decisions drawn by
  lot).
- `expected`: what it was expected to do, as facts: a build's case, the
  measurement that let a change in, where a check runs. `null` when nothing was
  stated beforehand.
- `observed`: what was seen so far, in counts ("Runs passed: 7 of 9"). With
  `measured: false` the page says "Not measured" (a memory, a lesson), "Not used
  yet" or "Not run yet". A note shown in fewer requests than the loop's own
  minimum says "too few to say".
- `at_ms`: when it was learned or went into effect (a Folio check: when Folio
  saw the merge that kept it, not when a run first named it; one kept before
  Folio wrote that down, when it was noted). Taking it back does not change it:
  a change taken back keeps the time it went into effect (the registry's first
  move to trial or live).
- `state`: `on_trial`, `in_effect`, `taken_back`, `archived` or `locked`. It is
  the state the loop holds now, never the last event's name: a memory the vault
  ended or replaced is `archived`, and each version of it is listed once.
- `ended_ms`: when a `taken_back` or `archived` entry ended (when the loop
  recorded it), else `null`. An entry's time is when it last changed, the later
  of `at_ms` and `ended_ms` (`book.news_ms`): its row shows that time, and the
  lists are ordered and paged by it, so they read newest first by the times
  they show. An entry that ends moves up to when it ended.
- `ended_by`: for a change taken back, `person` (from a page) or `assistant`
  (its own gate or the loop, by itself); `""` when the record does not say.
  The memory keeps no record of who ended a memory, so a memory says `""`,
  except a how-to taken back in Self-improvement (below).
- `actions`: the loop's own routes for "Take back" and "Lock", or `null`.
- `facts`: the loop's own row, for wording.

Every number on the page is a count. What a learned change was expected to do
is said in tasks or requests ("better than without it, measured on 159 tasks";
"60 of 65 requests passed, against 42 of 65 without it"), and for a value of
Folio's own rules in decisions drawn by lot ("merged as built in 9 of 24
decisions drawn by lot, the fixed rule in 6 of 24"); the differences in points
and the shares stay on the Self-improvement page, one click away. What was seen
after a value of Folio's rules went in says what it was measured on: "Held on
16 new decisions drawn by lot" (its trial), "Held again on 48 decisions drawn by
lot from the half the learner never sees, across the whole log" (a kept value's
check, every round, against the rules without it), or "Taken back: it had no
effect in this version".

## Two tracks, never mixed

- **Learned** (the fast clock): memories and notes from reviewed
  conversations, the how-tos the assistant wrote for itself after a tool failed,
  Folio's lessons and the checks a merge kept. They apply from the moment they
  are written, a check from the merge that kept it. The book offers no button
  for them, except the one Self-improvement offers for a how-to; forgetting a
  memory stays on the assistant's profile.
- **Changed** (the slow clock): builds that went on trial or were kept, and
  the self-change registry's learned changes (settings, coding rules, values of
  Folio's own rules). Each went through a record that keeps the earlier state.
  "Take back" is offered exactly where the loop's own page offers it: a build on
  trial or kept, and an archived build that made something ("Built for you"
  removes that too); a change in effect, but not a coding rule's candidate on
  trial. "Lock" is offered where the loop keeps locks (a setting, a coding rule
  and a value of Folio's rules).

Left out because nothing was learned or changed by them: a build that is still
being made or checked, or that failed, and one that never went on trial (a
proposal an earlier version left and the app archived at start, a build undone
while it was still being made: `trial_started_ms` is 0); a candidate that waits
for its measurement; a Folio check that waits for a merge (a candidate: it
judges no change, and Folio's own page shows it as waiting); the person's own
changes; memories the vault imported
from another store or a calendar. A build the registry mirrors is listed
once, as the build. Folio's goals are measurements, not something learned or
changed, and stay on Folio's page.

A how-to is listed once, as the memory's note under Learned. The registry
keeps an entry for each from the night after it was written (`rsi.adopt`), with
no words of it, only the memory's id. That entry is not a second row: the
note's row takes from it what only the registry keeps (`LoopRead.lends`,
`entries.lend`): Self-improvement's Undo as its "Take back" while it is in
effect, the requests it was shown in as what was seen, and, once the person or
the gate took it back there, who did ("Taken back", "By you"). When the note
ends in the memory instead (the person ends or forgets it on the Memory page,
the learner replaces it), the registry's sync closes its entry at its next
round, as the memory learner. That close took nothing back: the note reads
"Archived", dated when the memory ended it, and names nobody. A forgotten note
is erased from the memory and is not listed. With Self-improvement unreadable
the note is still listed, without its Undo; with the memory unreadable it is
missing with the memory's other entries.

A how-to stays in effect for months, long after newer memories have pushed it
out of the memory's read window (see "Limits"). The memory lists every how-to it
holds in effect wherever it lies (`learning_book_routes._how_tos`, one read of
its current notes), so it is listed and counted as if it were in the window,
with Self-improvement readable or not. One the person or the gate took back
before the window is listed through Self-improvement's record of that: the book
asks the memory for the note by its id (`LoopRead.lookup`, `book._look_up`), so
while Self-improvement cannot be read it is missing, as is any memory that
ended before the window. A note the registry's sync only saw end keeps nothing
there and is not looked up. Read this way, a note is dated by the end the vault
gave it, which taking it back or replacing it sets to that moment. While the
vault is not running (switched off, or it could not be opened and the
notebooks are in charge), no how-to rides in a prompt and the memory's own
pages show none, so the book lists none either, whatever the registry keeps.

## The page

One calm column, top to bottom:

- **The title and one line under it**: how many entries are newer than the
  person's last look ("Since yesterday: 3 learned, 1 changed"); an entry that
  ended since then counts too, and carries the dot. Then, in a few
  words a loop that is paused, stopped or could not be read ("Built for you
  could not be read"). The window keeps the time of the last look in its own
  storage and sends it as `since_ms`; the backend stores nothing about it.
- **A row of pills**: All, then the four places it learns in. One is selected
  at a time and filters both lists. The backend filters (`loop`), so a loop's
  rows are all there under its pill however far back they lie. A pill carries
  no count.
- **Two lists**, Changed first, then Learned, each newest first by the time
  its rows show (when an entry began, or when it ended). A list shows
  six rows; when it holds more, or earlier ones exist, "View all" opens it in
  full, and there "Show earlier entries" pages back in time. When a loop
  changes, the open pages are read again from the newest down, each starting
  below the last entry of the page above as it reads now (one infinite query
  per list), so an entry that arrives, leaves or moves while earlier pages are
  open is never lost and never shown twice. A row is a state icon (glyph and
  tone together), a title on one line, one quiet line of facts ending in the
  time ("Built for you · Skill · On trial · 4 hours ago"; the facts alone when
  the loop keeps no time for the entry), and a dot when it is new since the
  last look. On a narrow window the facts give way, with an ellipsis; the time
  stands whole. A row has no button of its own.
- **The detail**: a row opens its entry over the list, with a way back. There
  the one entry shape reads in full (where from, with the link into the loop's
  page; expected; seen so far; for a change taken back, who took it back: "By
  you" or "By the assistant itself") and "Take back" and "Lock" / "Unlock" sit
  where the loop offers them. A row's time is when it ended, once it ended.
- **The menu beside the title** lists the four loops, each with its state in a
  word (running, paused, stopped, not started yet, could not be read) and the
  loop's own one button: Pause or Resume for Built for you, for Ideas &
  Implementation and for the memory (the Memory page's "Pause learning": paused
  from the book it stays paused until the person resumes it), Stop or Resume
  for Self-improvement.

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
| `before_ms` | page back in time: entries whose time (`news_ms`) is older than this |
| `track` | `learned` or `changed`: page only that track (the other is `null`) |
| `loop` | `memory`, `folio`, `self_build` or `self_improvement`: only that loop's entries, with their totals and `since`; `loops` and `unreadable` still name all four |
| `limit` | entries per page, 1 to 100 (`PAGE_SIZE`, 20) |

The answer holds `loops` (state, reason, control, how many entries), `unreadable`
(the loops whose entries are missing), `since`, and per track `entries`, `total`
and `next_before_ms`. Entries of one instant are never split between two pages.

The answer is cached while nothing it reads has changed (ADR-0049). The cache
key holds the change counter and file stamps of each store the book reads: the
vault, the learning ledger, the self-build ledger, the self-change registry,
Self-improvement's `bench.db` (where its stop is kept) and `folio.db`. It also
holds whether learning runs. So a change in any one of them is read on the
next request. What changes with the clock alone, such as a memory whose end
date passes, waits for the cache: an answer older than 20 seconds is served
once more while the book is read again, and one ten minutes old is not served
at all: the book is read first. `now_ms` is always the time of the request.

The route only reads. "Take back", "Lock" and each loop's button are the loops'
own routes, named in the entry and called by the page:
`POST /api/self-build/{id}/undo`, `POST /api/self-improvement/changes/{id}/undo`,
`POST /api/self-improvement/locks` and `/locks/remove`, the three `/pause`
routes, and `PUT /api/memory/vault/pause` (`{"forever": true}` pauses, `{}`
resumes). So an action from the book has exactly the effect it has on the loop's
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
  file and the one it last rotated into; the profile shows 12), the vault's
  memories named by the newest 1,000 rows of its audit log (200 at most; a row
  that writes a memory names it, and so does the row that ends or replaces it,
  so a memory learned long ago and ended lately is there; every how-to in
  effect is read wherever it lies, and one Self-improvement took back by its
  id), 200 builds, 200 lessons, and the 200 changes taken back most recently
  (by the time they were taken back, not when they were made).
- A notebook entry's state is the one its ledger lines leave it in: an add
  opens it under its notebook and its words' id (`society.notebook.identity`),
  a replace or a remove of that id in that notebook ends it. The id is the same
  in every notebook, so the same words in USER.md and MEMORY.md are two
  entries. An entry added before the oldest line read is known from its end
  alone and dated there.
- A vault memory that ended is dated by the vault's record of the end (the
  `invalidate` or `supersede` row), not by the date the fact stopped being true:
  that is when the book changed. A fact learned with an end already past
  ("worked at Acme until 2020") ended before it was learned: its row shows, and
  is ordered by, when it was learned.
- An entry of Self-improvement or of the memory opens the loop's page, not the
  single entry: those pages have no way to be opened on one item.

## Tests

`tests/unit/learning_book/test_learning_book.py` (the shape with all four loops
faked, each unreadable in turn, paging, rows from another version, a notebook
entry folded from its ledger, the same words in two notebooks, endings counted
since the last look, the lists ordered and paged by the time each row shows, a
how-to listed once and who ended it, a note read by its id when the memory's
read did not reach it, an entry that ended before it was learned, a Folio check
that waits for a merge left out, one kept before Folio dated its merge dated
when it was noted),
`tests/unit/folio/test_folio_runs.py` (a check enters the book dated by the
merge that kept it, new since a look between its judgement and that merge; an
archived one reads as archived and stays so after a later merge),
`test_learning_book_route.py` (the route over real stores; "Take back", "Lock"
and the loops' buttons, the memory's pause included, through the loops' own
routes; memories the vault ended, replaced, imported or purged by a tombstone;
the vault's read window and its 200 memories; quotes shortened as the profile
shortens them, 220 characters kept whole and 221 shortened; the same question
answered from the cache at the time it is asked, and a change in any one store,
or one loop's button alone, seen on the next read; a question that differs in
any one parameter read anew; a memory whose end date passed read again once the
answer is 20 seconds old, and first once it is ten minutes old; a how-to taken
back from the book, ended or forgotten on the Memory page, taken back twice, and
older than the vault's read window, alone or with others, with Self-improvement
switched off or unreadable, listed once, never in effect once taken back, and
none while the vault is not running; a fact learned with an end already past;
the real notebook with the same words in two notebooks, stamped in one second,
as two ids; changes taken back by the person and by the gate; builds that never
went live; a Folio check an older version kept while the file was open),
`views/LearningBookView.test.tsx` and `i18n/learning-book-i18n-parity.test.ts`.
