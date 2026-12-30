# Event triggers for the lead

Mail, calendar changes, code-host notifications and CI results, automation
events and chat messages that are not requests are input for the assistant.
They reach it through one intake (`dodaios/lead_triggers/`) that is quiet by
default.

## Flow

1. **One event shape.** Every producer builds a `TriggerEvent`: source, scope,
   sender, thread key, summary, ids, received time, raw reference. The body is
   never copied; the reference says where to read it again. All of it is data.
2. **Stage 1, code only.** Per source the owner picks `explicit only`
   (default), `candidate` or `ignore`. Candidates pass allow-lists (senders,
   repos or calendars), bot and self filtering, a per-source rate limit and
   dedupe by event id and by thread key. Every drop is counted by reason and
   shown in the app.
3. **Stage 2, a model on candidates only.** The owner's prose rules (for
   example "tell me when a customer writes about an invoice") are applied to
   all candidates that arrive together in one call. The answer per event is
   `ignore`, `note` (a line in the next brief), `act` (a one-shot lead
   routine, so jobs, the billing hold and approvals apply) or `ask` (one
   written notice). Any action must cite a rule that exists and covers the
   event's source, otherwise code turns it into `ignore`.
4. **Accept mode.** `off`, `observe` (default) or `auto`. While observing,
   nothing acts and nothing is written to the owner; the decision list records
   "would have done X because rule Y". A single rule can be promoted to act
   while the install keeps observing.

## Safety

- External text is quoted data inside a fenced block of the prompt and inside
  the work order of an `act` job. A trigger cannot widen what the assistant may
  do; sends, changes and deletes still go through the risk tiers and approvals.
- An `act` job runs in the `ask` permission mode, a coding CLI's own shell and file
  tools included. It may look, and write a draft into its own folder. Every other call
  that asks goes to the owner's approval queue, and the job is told so. On a model that
  cannot ask in a background chat the job does not start. A teammate the job writes to, on
  a coding CLI in Bypass for example, works under the same rule for that turn, and so does
  every routine the job sets up, such as the one that keeps a page current. An artifact is
  built by a worker with a shell of its own, so the job asks before it starts one. The job
  cannot rewrite a standing task or add to its notes; it may propose a new one.
- What the owner changes while the model decides counts: only a rule that still stands,
  word for word, may act, under the accept mode of that moment. A notice held during
  quiet hours is dropped when the owner has turned triggers down since.
- A rule that names a source the intake does not know covers nothing. `gmail` and `email`
  mean `mail`, `google_calendar` means `calendar`.
- The model runs on a connected subscription only. With none connected,
  candidates wait (up to a day); no API key is ever used.
- Notices are written, never spoken, deduplicated per rule and thread for a
  day, and held during the owner's quiet hours.

## Producers

Code-only pollers (`dodaios/lead_triggers/producers/`) read the owner's own
connected accounts through the plugin token store, with the same refresh the
tools use. They never call a model and never use an API key.

| Poller | Reads | Incremental by |
| --- | --- | --- |
| Gmail | new inbox mail: id, thread, sender, subject, snippet, labels | history id (a 404 starts again from now) |
| Google Calendar | new invites, changes, cancellations, "starting in 15 minutes" | `updatedMin` plus a remembered set of starts |
| GitHub | notifications: review requests, mentions, CI results | ETag, `X-Poll-Interval`, remembered update times |
| Own inbox | mail that reached the assistant's own address (see below) | timestamp plus remembered ids |

- The first poll of a source only marks the present; old mail is never replayed.
- Interval 180 s by default (60 s to 1 h, `poll_interval_s`). Errors back off
  exponentially up to 30 min, a rate limit waits what the provider says, a dead
  token is retried every 15 min and shown as "reconnect".
- A poller asks its provider nothing while its toggle is off, the accept mode
  is `off`, its source is not set to `candidate`, or a stop hold covers triggers
  (`wiring.set_hold_check`). It keeps its cursor and resumes.
- Only the instance that owns ambient duties polls. Cursors and per-poller
  state (connected, state, last event, last error) live in the society store and
  are shown with a toggle in the triggers settings.
- Other producers: `POST /api/agent-chat/lead/triggers/events`, integration
  events on the app bus, finished missions and chat messages that are not
  requests.

## The assistant's own mail address

The owner can give the assistant an address (`agent_address`, for example an
inbox of the connected AgentMail plugin) and the senders who may send it work
(`agent_senders`, default the owner's own addresses).

- Mail the owner delegates is sent from that address through the connected
  inbox tools, not from the owner's personal account. The brief and the
  AgentMail usage card say so.
- Mail that reaches the address (read by the own-inbox poller, or by the Gmail
  poller when the address is an alias) takes a separate route. From an
  allow-listed sender the provider authenticated it is a request: observing records
  "would have done", `auto` starts one lead routine (billing hold and approvals
  apply). From anyone else, a forged sender included, it is only a candidate for the
  owner's rules, whatever the mail source mode says; `ignore` still drops it.
- Authenticated means: Gmail's own check says DMARC passed for the sender's domain, or,
  for a domain without DMARC, DKIM or SPF did. AgentMail keeps mail that failed these
  checks out of its list. A payload that claims this route (an integration event, the
  events API) is an ordinary event.
- No mail server is built. Without a connected inbox plugin the setting is
  inert; the Gmail poller can still route mail to an alias of the owner's
  account.

Settings and the decision log live in the society store and are read and set
through `/api/agent-chat/lead/triggers`; the app has no screen for them since the
front page's activity panel was removed. The assistant can change the accept mode, the
rules and the preparation kinds for the owner; outside Bypass each such call asks first.

## Thread subscriptions and direct delivery

A job that starts from an event on a thread (a mail conversation, a PR, a chat
topic, a calendar invite) subscribes to that thread key: an `act` decision does
it itself, and the lead does it with `follow_thread` right after a hand-off.
The table is many-to-many (`thread_subscriptions.db`).

- Later events on the thread pass stage 1 and are then handed to the owning job
  by code, with no model decision, through the kind's own message path (an
  agent's chat for a society assignment, the pane prompt for a coding pane).
  An agent in Bypass asks in the turn such an event starts. A pane in Bypass
  cannot, so it gets none.
  The lead's model only sees events nobody owns, or that the job could not take
  (`busy`, `gone`, no direct path for the kind, a pane in Bypass): those fall back
  to the lead as ordinary candidates.
- A worker can return an event outside its task with `handback_event(event_id,
  reason)`, optionally unsubscribing. The lead gets it as a normal candidate; it
  never bounces back to the same owner.
- Authority is separate from information. The mandate the job started under
  (origin, policy, source, scope) is stored once and re-checked before every
  delivery; a delivered event is quoted data and grants nothing. A removed
  policy or another scope sends the event to the lead instead.
- An owner stop hold blocks direct delivery (`hold` hook of the service).
- Subscriptions end with their job (the jobs ledger's end listener).
- Measured in the trigger view (`delivery.direct`, `delivery.lead_decisions`,
  `delivery.handed_back`), the decision log (`deliver` entries) and
  `watchdog_status` (`event_routing`).

## Acting in advance (`prepare`)

A fifth decision, `prepare`, next to ignore / note / act / ask: a policy asks for
something to be got ready before the owner has asked for it. Three kinds exist,
each OFF until the owner switches it on (`PUT /api/agent-chat/lead/prepared/settings`):

- **meeting_invite**: reads the invite, finds conflicts with the owner's calendar
  (overlap in code, touching edges do not count), gathers earlier threads with the
  attendees from memory and mail, and drafts an accept / decline / propose reply. A
  conflict never yields "accept".
- **mail_reply**: drafts the reply the owner would probably write, in the style
  their memory vault records. The draft step may decide no reply is needed.
- **ci_failure**: only on the owner's own pull request. A bounded background job
  reproduces the failure in a throwaway worktree (budget: `ci_budget_s`, default
  900 s, cancelled when it runs out). A proposed fix (diff plus the passing test
  run) is kept only if the failure reproduces and a small fix passes (at most 120
  changed lines in 5 files). Anything else is silent: it is counted, nothing shows.

Rules that hold for all three:

- Nothing is sent, booked, bought or applied. Results are stored in
  `prepared_items.db` and carry `sent: false` / `applied: false`; using one still goes
  through the normal approval. The background job behind it may only look: any call that
  would change something is refused in code, a draft, a calendar entry, a saved note or a
  message to another agent included. The `ci_failure` job also gets a shell, which
  it needs to try the check; what a command does there is not limited by code.
- Delivery is passive: items show when the owner looks (`GET /api/agent-chat/lead/prepared`
  with an optional `thread_key`, the next brief, the `prepared` count and rows of the
  status light). Never a notification, never spoken. Unused items expire silently after
  `expire_days` (default 7).
- Only a subscription or local seat is used; with none connected the work is skipped.
  `observe` mode records "would have prepared"; an owner stop on the policy holds.
- Measured: the decision log (outcome `preparing` -> `prepared` / `prepared_silent`),
  `view().prepared` and the lead score's "Prepared in advance" component
  (prepared, used, discarded, expired, silent, use rate).
- Life-admin items (birthdays, renewals, bills) belong to the life-admin layer.
- Not done here: feeding the watchdog's critical findings to the urgent-call
  reporter; that waits until the urgent-call change is on main.
