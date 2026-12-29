# Agent routines

Routines run on the task store and scheduler (`dodaios/tasks`). Each routine
belongs to an agent, appears in its Routines rail, and executes
through that agent's canonical chat with its current instructions and permissions.
Creating a routine never grants additional plugin permissions.

A routine is a fixed prompt on a fixed schedule. Something the assistant looks after over
time with no end date, with notes carried from run to run and a pace it sets itself, is a
[standing task](standing-tasks.md); it runs on a routine of the lead. Something that should
happen when the owner says a short phrase ("good morning") is a [ritual](rituals.md).

## Ready or only set up

A routine can be stored while nothing it needs is reachable: the plugin it posts
with is not connected, the website has no login, the agent has no usable model.
Creating an agent or a routine therefore answers with a `readiness` block
(`dodaios/society/readiness.py`):

- `status`: `ready`, `blocked`, or `unverified` (nothing found missing, but the
  caller did not say which services a run needs);
- `checked`: what was looked at;
- `blockers`: each missing piece with the tool call that opens its card:
  `society_request_connect` for a plugin or CLI, `society_request_login` (with
  the agent) for a website, `society-switch-agent-model` for the model seat;
- `instruction`: what the assistant has to do with it.

What is checked: the services passed in `services`, unconnected marketplace
plugins the routine's own title and prompt name, the agent's focus capabilities,
and the model seat by the same rules a run applies before it starts. A named
service that is neither a plugin nor a CLI is a website and needs a stored login
of that agent. A state the app cannot read is never a blocker. Nothing is stored
with the routine; `society-check-readiness` asks again at any time, for example
after the person connected a service.

The assistant may call a job ready only on `ready`. On `blocked` it opens the
cards in the same turn and says the job is set up but blocked until the person
connects or signs in. The `delegate` front door reports such a routine as
`blocked`, not `done`. In its own chat the assistant has `society_request_login`
with an `agent` argument, so the login card for a team agent's browser appears
where the job was set up.

## Model seat

A routine is pinned to a model seat at creation: by default the seat its owner
runs on at that moment (provider, model, effort, subscription account). The run
stays on that seat — it is never silently rerouted onto another provider chain
(such as an API-key chain) when the seat has trouble. A failed seat fails the
run honestly with a readable error instead of billing a different credential.

The seat is part of the routine and can be changed afterwards: the routine
editor has a Model section (provider, model, effort, account) with a "follow
the agent" choice that clears the pin so the routine tracks the owner's live
seat again. Title, prompt or schedule edits keep the pinned seat untouched.

### Unattended runs and API keys

Background work follows one billing rule (`dodaios/brain/background_policy.py`):
once a subscription is connected (a subscription login seen within the last
30 days), work nobody started by hand never bills a per-token API key. For
routines this means:

- **Scheduled, triggered and webhook runs** on a seat that answers through an
  API key are skipped while a subscription is connected. The run starts no
  model turn and opens no routine chat. The routine's execution history shows
  the run as **Skipped** with the reason in plain words (the `skipped` step
  carries a reason `code`, e.g. `api_key_seat`, and the seat's `provider`),
  the owner's chat gets one "skipped" line saying why, and a recurring routine
  fires again at its next occurrence (a one-shot routine ends as failed with
  that reason). The routine is not moved to another seat: pick a subscription
  or local model for it to keep it running unattended.
- **A skipped webhook delivery** is settled as `skipped`, not replayed. The
  cause is a setting, not a passing outage: a timed retry would fail the same
  way every time, and replaying it once the setting changes would run an old
  event late. The next delivery runs normally once the seat may be used.
- **Run now** is the person's own start: it runs on the routine's seat as
  chosen, key included.
- **Subscription and local seats** run as before.
- **An install that never connected a subscription** keeps billing the seat it
  picked, so a single-key setup still runs its routines.

Routines an agent set up on its own (autonomous follow-ups) are stricter: they
wait for a subscription or local seat whenever their seat would bill a key.

The same rule covers an agent's unattended memory work (the post-turn review
and skill learning, `dodaios/society/seat_brain.py`): with a subscription
connected, an agent whose chat bills a key does not review on that key. The
review stays pending under its bounded retries and the agent's profile
(Learned working instructions) says why: `last_review` carries a
`reason_code` (`api_key_seat`, `no_seat` or `seat_failed`), the seat's
`provider` and the server's `reason` sentence. After the bounded retries the
review is dropped and `last_review.state` becomes `dropped` with its
`attempts` and the same reason, so the profile shows that it was given up and
why; the agent's next finished conversation gets a new review. An explicit
"remember that" request is still saved without a model call.
The assistant's own learning loop is the one exception: it runs on the
default provider's subscription when that is signed in and otherwise still
on the key (`docs/dodaios-learning.md`).

## Configuring routines by chat

Examples of supported requests:

- "Every day at 8 in the morning, summarize new email."
- "Every weekday at 09:30 Los Angeles time, prepare my briefing."
- "On the first of each month, summarize last month's results."
- "Every January 15 at noon, prepare the annual checklist."
- "Every 30 minutes, check for changes and report new findings."
- "In two hours, remind me to review the report."
- "When a mission succeeds, summarize its result in this chat."
- "Move the morning briefing to 9, pause it, resume it, or delete it."

The agent inspects existing routine IDs before editing and reads back the saved
schedule. Explicit requests use the existing direct-user authorization check;
suggestions require approval. Scheduled turns cannot authorize their own
configuration changes by quoting a previous user message. A routine you paused in the
app stays paused until you resume it there; the agent resumes what was paused by chat.

## What a run does without asking

In Bypass permissions nothing waits: the run does what it was set up for, a send, a payment
and a final delete included, and the activity log keeps each of them with its reason. A
routine runs in the mode of the chat an agent set it up in, else in its agent's own mode, for
the assistant that is the app's (Settings, Permission modes). What an event from outside
started never runs in Bypass, and neither does a workflow an agent saved from a chat that
asks. From outside is a webhook, a named event, a watched source, a call over MCP, input a
program hands in with the app's key, a phone call Dodaios placed, and an event that somebody
else's message or another such run caused. An event of the app itself ("when a mission
succeeds"), a routine after another one, a form the person fills in and "Run now" start the
person's own work. A routine that follows work which asks, for one a workflow that an agent in
an asking chat ran or switched on, asks as that work does. The rest of this section is about
runs that ask.

Nobody watches a run. What can be taken back, it does: reading, searching, a draft, a new
calendar entry, Dodaios' own pages and notes, a message to another agent, a file in the
agent's own folder. A send, a post, a share, a change to an existing entry, a delete, a
command that is more than a look and the start of a mission or a coding agent wait in the
approval queue. A command is a look when every part of it is on the list in
`dodaios/safety/command_look.py`, or when it is one plain Git reading on its own, which runs
without a shell (`dodaios/safety/shell_git.py`); a connected service's tool, when its name says
so, or the service does and the name agrees, and the call neither stores its result somewhere
nor holds a database statement that does more than look. That goes by names and words: a tool or a database function that changes something under a harmless name
is not noticed. A rule the person saved ("always allow" on the agent, or a rule on the Trust
page) covers such a call; deleting for good, credentials, money and a first message to someone
new ask every time. The classes are in `dodaios/safety/reversibility.py`
([ADR-0040](adr/0040-argument-and-origin-aware-risk-tiers.md)).

A waiting call is a card in the agent's chat that shows the whole request, where it goes
first. Keys and fields named like a credential are masked; a password written into a command is
part of the request and stays readable. The run goes on without it. A yes, also hours later,
starts one background run on the routine's own seat that may make exactly this call; whatever
else it tries waits for its own yes. The result comes into the chat. A browser task that stopped
at a step such as "Send" starts again and may take that step once, and answer the question the
page asks about it; the next such step waits for its own yes. While a call waits, the same
routine does not queue it a second time. (`dodaios/society/parked_calls.py`)

An agent or a team that is given work by such a run is held to the same: its calls wait in
the same queue and never hold its chat. In Bypass on both sides nothing waits. Not covered:
the shell and file tools a coding CLI brings itself. They follow the permission mode of the
run's chat, except for work that an event from outside or a chat that asks started: there a
CLI turn asks, whatever its chat allows, and it does not start on a CLI that cannot ask.

A routine an agent sets up or changes does no more than that chat may, and it does not start
on a model that cannot ask when the chat asks first. That includes the one that keeps a page
or a node current, also when the person changes its pace or stops and starts it again: the
limits belong to the words it follows. The update of its own page needs no question.

The repeating prompt of a thread counts as such work too, in its thread's mode, or asking
when work that asks set it up. So does a tool step of a workflow that a schedule or an event
starts, although the person wrote the step: the run stops there, the call waits in the queue,
and a yes makes it once. "Run now", or a rule on the Trust page, runs it without a question,
and so does the person's own schedule in Bypass permissions.

A routine an agent sets up or changes in a chat never does more unasked than that chat could
at that moment, and less when the chat has been narrowed since. The same holds when it starts
a workflow: the steps count as the person's own schedule only if that chat ran in Bypass.
"Run now" on such a routine does not lift the questions its chat would ask.

## Time and recurrence

The browser sends its IANA timezone with each chat message. Calendar routines
persist that zone together with a local `HH:MM` time. An explicitly requested
location overrides the browser zone. Without either, the agent asks; the server
timezone is not a substitute. Traveling does not silently move existing routines:
ask the agent to change their saved zone.

Calendar filters support Monday-based weekdays, days of the month, months, and
an optional starting date. Combined filters must all match. Invalid month dates
are skipped. A nonexistent spring-forward clock time is skipped, and a repeated
autumn clock time fires only on its first occurrence. Normal daily 08:00 runs
therefore remain at 08:00 across DST transitions.

Elapsed intervals retain their existing semantics. Older interval schedules are
not guessed into calendar schedules; ask to update them. The frontend's daily
composer and new template requests now include calendar timezone information.
Legacy template API requests without a timezone retain interval semantics.

Dodaios must be running for triggers to execute. The scheduler's existing misfire
policy skips stale recurring slots after sleep or downtime rather than replaying
a backlog. The rail shows the saved zone and the next run in the viewer's zone.

## Events

`society_routines` exposes loaded event names and fields. Routine creation rejects
unknown events, unknown filter fields, and unsupported filter operations. Filters
support equality, inequality, and `and`/`or`/`not`. `max_firings: null` means a
standing rule; finite limits are persisted through the event-delivery log.

A schema's presence does not guarantee a live publisher. External inbox, file,
or application events require an integration that actually publishes
them. If unavailable, the agent explains the gap and offers interval polling.

## Webhooks and integration event hooks

Ask an agent, for example: "Create a webhook routine that summarizes a new
customer, but only when customer.vip is true." The saved trigger is
`{"kind":"webhook","conditions":{"customer.vip":true}}`. A named integration
event uses `{"kind":"event_hook","event_name":"crm.customer.created"}`.
Both kinds accept optional `conditions`, `max_firings` and `cooldown_seconds`.
Conditions compare scalar JSON fields; dotted paths access nested objects.

Use **Connect webhook** on the agent's routine. The app shows the endpoint and
a masked, copyable credential. Credentials
are stored through the existing portable secret store and never included in the
routine specification or returned by the agent's routine tools. Rotation revokes
the old credential without changing other routines.

Send a JSON object to `POST /api/tasks/hooks/{task_id}` using
`Authorization: Bearer <token copied in the app>`. GitHub-compatible senders can
instead use the same token as their webhook Secret: the receiver checks
`X-Hub-Signature-256` against the exact raw body, following
[GitHub's signature format](https://docs.github.com/en/webhooks/using-webhooks/validating-webhook-deliveries).
External services need a reachable HTTPS address with the corresponding host
configured in Dodaios. Creating a routine does not open a tunnel or expose the
desktop automatically.

Authenticated integrations can publish named events to `POST /api/tasks/events`
with `{"event_name":"crm.customer.created","payload":{"customer":{"vip":true}}}`.
This endpoint needs the normal Control API credential or authenticated UI; a
single routine's webhook token cannot publish events or access other APIs.
It returns admission results for matching routines and cannot impersonate an
internal system event. Python integrations may publish `RoutineEventReceived`
on the existing EventBus after the task scheduler has bound its subscriptions.

### Delivery behavior

- A `queued` response means the payload was persisted, not that the task finished.
  Execution goes through the owning agent's current policy and canonical chat.
- Reuse `Idempotency-Key` for Bearer-authenticated retries. Signed requests use
  the signed body hash so changing an unsigned delivery header cannot replay it.
  The latest 4,096 delivery receipts per routine are retained for deduplication;
  pending deliveries are never pruned.
- Payloads are limited to 32 KiB, admission to 60 deliveries per minute per
  routine, and outstanding work to 100 deliveries. Cooldowns and finite lifetime
  budgets are checked before admission. Filtered payloads consume no budget.
- Pending work survives restart and waits while a routine is paused. New requests
  to paused or exhausted routines are refused. Deleting the task revokes its URL.
- Interrupted running work is recorded but never automatically replayed because
  an external side effect may already have happened. Inspect its result before
  manually retrying. Execution errors remain visible in the normal task history.
- External payloads are appended as untrusted data, not as new user instructions. A
  `{hook_payload}` or `{hook_delivery_id}` placeholder in a routine's text names the
  payload; it never puts what the sender chose into the text itself.
  Hooks grant no additional tool permissions and cannot authorize self-configuration.

`tests/contract/test_routine_hooks.py` covers scoped credentials, signatures,
tampering, replay, boolean filter roundtrips, durable queues, pause/resume,
limits and OpenAPI payload schemas. A live single-key Gemini check created a
webhook through chat, delivered an HTTP payload to fresh isolated SQLite stores,
executed the owner's chat, and suppressed a repeated delivery. Native macOS/Linux
execution and a completely fresh OS installation are not claimed.

## Verification

The portable calendar contracts exercise UTC persistence, DST gaps and folds,
fractional offsets, weekday/month/leap-day schedules, SQLite migration,
pause/resume/hydration, finite event limits, and HTTP timezone isolation.
Frontend tests cover schedule construction, both list projections and submission.
A live Gemini run with one credential and fresh isolated SQLite stores verified
chat creation and execution through the owning agent's canonical chat. This was
not a clean operating-system installation. Browser checks cover light/dark rendering
and creating a routine with the browser's timezone.
