# Risky actions: what asks, in which mode

One table (`dodaios/safety/action_policy.py`) decides which risky actions stop
for the person. The browser, the tool gate and the chat's approval bridge all
read it.

**Bypass permissions asks nothing.** Payments, final deletes, stored keys, phone calls and
a first message to someone new run there without a card, a spoken question or an item in the
approval queue. Only what is refused in every mode still stops
([safety-and-approvals.md](product/privacy-safety-and-support/safety-and-approvals.md)).

## Severities

| Severity | What | Ask | Accept edits | Auto | Bypass |
|----------|------|-----|--------------|------|--------|
| free | reading, searching, opening pages, filling forms | – | – | – | – |
| ask | send, publish, delete, book, cancel, accept terms | asks | asks | asks | runs |
| confirm | buy, pay, transfer money, type card or bank details, delete the account, grant an app access to the account, wipe a disk or the home folder, give a whole disk to a program that may write to it, read stored passwords or private keys, change the app's own safety records (audit log, standing rules, stops), its settings file or the settings a coding agent takes its access mode from, delete, start or end something through the app's own command line, call the app without saying who calls | asks | asks | asks | runs |
| block | dark web: `.onion`, `.i2p`, Tor and I2P gateways, starting Tor; a shell line that does what is the person's alone in the app | refused | refused | refused | refused |

A standing "always allow" rule removes `ask` cards, never `confirm` cards.
For an app action it covers that one action, never the tool that runs them all, and
nothing for an action after which something is gone for good (`GONE_FOR_GOOD` in
`app_actions/route_classes.py`: a chat, a skill, a memory).
Nothing the person clicks makes a `block` action run; the agent is told why
and does not try another way. One exception: in the person's own coding thread on an API
model, a line for what is theirs alone in the app asks each time, and in Full access it
runs and is logged. A message an agent sends to that thread gets no such right in Full
access, nor in the top mode of a coding CLI; work from outside gets it in no mode.

Outside Bypass only a person answers a `confirm` card. A mission or task grant and an
allow rule do not. Without a person the call does not run: an agent's chat leaves it in
the approval queue, everywhere else it ends as `approval-unavailable`. A routine asks
there for whatever cannot simply be taken back
([routines.md](routines.md#what-a-run-does-without-asking)).

## What Bypass covers

What asks is worked out the same way in every mode. In Bypass the question is answered at
once, in one place: the executor for the app's own mode (voice, phone, tasks, workflows,
missions) and the approval bridge for a chat's. The activity log keeps the answer and what
it was about (`bypass: money`, `chat-bypass: new_recipient`). The row of a browser step names
the click and the site as well.

Still refused, as in every mode: the deny list, the dark web, a tool above an agent's
ceiling, a message with a key in it, a stored vault read, what the owner stopped, a change
in Plan, the routes and fields that are the person's alone, sandbox and path limits.

Bypass is the owner's word, so it answers only for the owner's work
(`dodaios/safety/bypass.py`). Judged as in Ask, whatever the chat or the app says:

- what an event from outside started (origin `trigger`): a webhook, a named event, a watched
  source, mail on a thread a job follows, a call Dodaios placed, input a program hands in over
  MCP or with the app's key, a routine or workflow that somebody else's message or another such
  run started, and what that work hands on. The app's own events (a mission is done, a routine
  ran) and what the person hands in themselves start the person's work. After work that asks
  they do not: a routine behind it reads its words, so it asks too;
- the words of somebody else: a group, a server, a friend, a second allowed user of a chat
  bot, and whoever answers a call Dodaios placed;
- work ordered by a chat that asks. A message to a teammate, an order to a team
  thread or a coding thread the person opened, its loop, a mission, a routine, a scheduled
  task and a saved workflow keep that mark (`asks_first`), also while they wait in a queue or
  for a usage limit, when they go on after a restart, and when the person answers their
  question, their card or their sign-in. What work that asks tells running work brings the mark
  along: a mission it corrects asks from there on. A mission that is
  run again asks as its first run did, whoever starts it. A teammate's answer and the report of
  a coding thread bring the mark the chat that asked had been given itself; whether that
  chat asks of its own accord is read when they arrive. On an agent whose CLI cannot
  ask, such work does not start. The mark says whether the work came from outside or from a
  chat of the person's; one stored before it said so counts as from outside;
- what was asked for on a call while the app's mode is Ask, when it goes on in a chat.

A chat's or a coding thread's own mode counts, not the app's: the tools a thread reaches
through Dodaios ask on the thread's own card, or not at all in Bypass. A thread proves its
name with a signature of the app; under a bare name everything asks, and on nobody's card. The
name of a chat whose turn does not run answers for nothing. No agent puts itself, another
agent, a chat or the app into Bypass (`catalog._into_bypass`), or a thread on a coding agent
that does more unasked than the person picked (`service.picked_access`). Nor does it approve a
plan that would go on in Bypass (`service.builds_in_bypass`), except in a thread an agent opened
in that mode. Where the person changes the coding agent of a thread, Dodaios' own tools go on
asking until they pick that mode themselves.
Nor does an agent write an "always allow" rule, for itself or another, in any mode: it would
go on holding after a switch back to asking. Such a rule is left out of the change and the
answer says so (`society/inherit.rules_from_an_agent`), also when a program imports a team.
The agent can propose one; that is a card in Bypass too. An ask-first rule that a change of an
agent takes away stays, and the answer names it: only the person takes one away.

**A coding agent that an agent starts** is not handed the mode of a chat. It runs in its own
default mode, the one the person set in that coding agent's settings
(`dodaios/agent_own_mode.py`), as a thread or a terminal, also as a copy of one, and its
follow-ups run in the mode the thread stands in. An agent cannot choose that mode or raise it
later, also not by putting the thread on another coding agent (`service.no_more_than_own`) or
in the settings file itself: a change there asks like one of the app's own safety records
(`command_limits.changes_a_record`). Only work from outside gets the lower of that mode and
Ask, also through the app's command line. A routine that asks because a chat of the person's
does is not from outside. Where each coding agent keeps the setting, and what counts when none
is set, is in
[agentic-ide-threads.md](agentic-ide-threads.md#the-access-mode-of-an-agent-that-dodaios-starts).
A coding thread that opens other coding agents asks once on a card of its own, outside Bypass,
when one of them could do more unasked than the thread's turn or would work in a folder the
person did not connect (`society/thread_spawn.py`). "Always allow" covers that card, except in
a folder with such settings files.
Threads the app opens by itself with nobody there (Folio, self-building) keep full access.

Dodaios' own tools read the mode for each call, so a switch counts at once while a turn runs, to
Bypass and away from it, also for what the call hands on. A coding CLI that started its turn in
Bypass runs its own shell and file tools unasked until that turn ends. A switch to Bypass answers
the cards that are open in the chat, the browser's too, also one set aside because the person
wrote on, except a plan and a sign-in. A team agent's chat takes a new mode only between two
turns, so its open card waits for the person, as does what a routine left in the approval queue.
A call that goes on after its turn ended (a long browser task) follows the chat's mode as it is
then. A turn that work which asks ordered, or gave an order in the middle, goes on asking, also
after its plan is approved, on the next coding agent when a usage limit moves it, and in what goes
on after it: the thread at the reset of the limit, the app's own check of the work. The
exception is a thread an agent opened in its own default mode: there only a turn that work from
outside ordered does.

Nothing can lower what already runs, so work that asks gives no order to a running turn that does
more unasked, and does not answer its question, also when its thread was taken out of Bypass
since the turn began: the order waits for the next turn, the question for the person
(`service.taken_mid_turn`). An order or an answer typed into a terminal in Bypass asks first
outside Bypass, unless Bypass is what the person set as that coding agent's own default
(`pane_launch.acts_unasked`), also through the app's commands `agentic-ide-prompt` and
`agentic-ide-fanout`. The card names the terminal and says that it is in Bypass; "Always
allow" covers it. Work from outside gives no order there at all.

Not a permission question, and unchanged in Bypass: the agent asking what is wanted, a login
or a token only the person can enter, a proposal in which an agent would change its own
rules, "really hang up?", the level the person set on a task or project.

## Where each one is detected

| Surface | How |
|---------|-----|
| Browser click or key | the label of the control it presses and the text of the dialog or form around it (`society/browser/commit_gate.py`; English, German, Spanish, Portuguese and Chinese, which is read in English words, `chinese_labels.py`); a control without a readable label asks like `ask`. Words are recognised, not understood: an unusual wording, or another language, can be missed (docs/browser-use.md) |
| Browser typing | the field's autocomplete, name and label, 13 to 19 typed digits, or a card number (unbroken or in the groups printed on a card) or IBAN inside a longer text (`payment_step`) |
| Browser navigation | the destination, a link's destination and the current page's host (`host_risk`), and every request the managed browser sends (`request_guard.py`) |
| Any tool | `url` arguments, `command` arguments (`shell_risk`), money tools (`trust/hard_limits.py`) via `tool_call_risk` in `RiskTierEvaluator.evaluate` |
| Hard limits | money, credentials, deleting for good, a new recipient (`trust/hard_limits.py`). Names and arguments are compared in one spelling, at every depth; shell lines are judged in `safety/command_limits.py` |
| Chat in Bypass | `approval_bridge._decide_inline` answers at once; a prompt a coding CLI still sends is answered where every card opens (`service_parts/approvals._ask`) |
| The app itself, from a shell | every shell of the assistant and of an agent tells the app's command line who calls, and that refuses what is the person's alone ([dodaios-cli.md](dodaios-cli.md)). For any other program (`curl`, a script) the app looks who is at the other end of the connection, and judges it the same way: what asks first is refused outside Bypass, unless the person said yes to that line. A program under the debugger, and a hook of a repository, says the same when an agent's request starts it (`bypass.callers_env`). The app remembers the programs it started for an agent, so one that takes their place without the mark is still found (`core/calling_program.py`). A line that names this mark to change it or takes it off the app's command line, starts a program where it does not reach (`sudo`, `tmux`, `at`, `ssh` to this computer), or sends a change or the control key to the app's local address asks outside Bypass; it is refused in every mode when the running app keeps that route for the person (`safety/app_calls.py`). The app's WebSockets are routes as well: a program of the assistant opens none on which the person types, speaks or clicks (terminals, voice, the live browser). The person's own coding thread on an API model carries no mark, except where work from outside ordered the turn. A plain read (`curl .../api/health`) is free, and so is any other port |
| App action | the route's class, not its HTTP method (`app_actions/route_classes.py`); a changing route without a class asks. For a few routes one field of the body decides (`ASKS_FOR_VALUE`, `PERSONS_FIELDS`), or a file it names (`WRITES_FILES`). Code for the debugger (`RUNS_CODE`) is judged as the shell line that does the same. A message written into a chat asks, as it starts a turn there. What is the person's own click or word (a draft card, the answer to a question card) is not offered, and the search says who does it. `this_chat` is judged as the chat it stands for. The assistant's own CLI cannot ask, so outside Bypass the app refuses it there and names `run-app-action` |

On Linux without socket diagnostics, the TCP tables can still confirm the
account that owns a connection. When only hidden agent programs match,
the app applies agent restrictions without assigning a chat or carrying
over its approvals. A separate login in another control group does not
clear those restrictions for an agent in the app's group. When a personal
program in that group could own the connection too, the app cannot tell
them apart. The separate account check for local access still applies.

A command is judged in the words its programs get, not in the text the model
wrote (`safety/shell_words.py`, `command_impact.simple_commands`): quotes,
escapes, `;`, `( )`, `then`, `sudo`, `sh -c`, loops and here-documents change
nothing, and what the line sets itself (`D=~`, `for d in ~/*`) is put in. A disk,
a private key or a safety record asks for every program that is handed one,
except those listed as harmless (`ls`, `ssh -i`, `fdisk -l`, `grep /dev/sda`), so an
unknown program asks too. A sentence that mentions a key (`git commit -m "..."`) hands
over nothing; only the usual names `~/.ssh/id_...` also ask in a text and behind
`ssh -i`. A line nested so deeply, or so often, that reading it would take long asks
as well.

A command is judged from the folder it starts in: `rm -rf *` asks in a chat whose
folder is the home folder. A `cd` counts as long as it holds, so not after the `)` it
stands in; behind `cd $X` the first folder counts too. A `cd` is taken to succeed. A
list of the whole home folder that is handed to a deletion (`ls | xargs rm`) counts as
deleting it, unless `grep` picks names from it.

The same words are held against the deny list, also behind the usual programs that
start another one (`sudo`, `xargs`, `find -exec`, `ssh`, `npx`, `uv run`). It is a rule
about commands, not a wall around a program: a script, a copy under another name, code
in another language, or a name only the shell can finish (`"$@"`, `/bin/r?`) is not held
against it. A rule of the CLI catalog (`gh repo delete *`) refuses in the connected CLI
it was written for; when the shell starts the same program, under any of its names, the
call has the `ask` tier. Such a rule is compared with subcommands and options only,
never with the value of an option or a text (`program_rules.py`).

A command that is saved for later (a workflow step) is judged when it is saved,
and one whose program a `{{...}}` value supplies asks like a deletion. When the
step runs, the deny list is asked again. A value may not turn the step into something
that is the person's alone in the app, and outside Bypass not into something that asks
each time. A step that always asks without its values too keeps running: it was allowed
when it was saved.

This reads commands. A script file that a command starts, code in another
language (`python -c`) and a shell function are not read; code that names a private
key or a safety record, or deletes the home folder or the app's data folder by its
name (`shutil.rmtree("...")`), asks.

Who calls the app is read from lines, and by the app from the program behind a request.
Code that imports the app's own modules and changes its files directly is not seen, nor is
a program that writes into the databases of the chats and agents, and
neither are the few programs [dodaios-cli.md](dodaios-cli.md) names under "Limits".

**The settings files**, the app's own and those a coding agent takes its access mode from,
count by their name, by a pattern, and as part of what a line puts into their folder: a copy,
a download of that name, an archive, a patch, a checkout, a link or a folder in its place, a
list for the next program. So does the list of the logins (`agent_accounts.json`), which says
whose settings are read. An archive, a patch or a checkout in a folder above them (the home
folder) asks where the line names that folder or goes there. A coding agent that an agent opens
in such a folder asks as well, where the call names the folder. Not looked at, because that is
where the person works: an archive or a checkout in the chat's own folder, also when that is the
home folder, and a coding agent opened in a project or workspace by its name.

## The browser approval card

The card in the conversation (`ApprovalRequestCard.tsx`) shows:

- a chip: "Needs your OK", or "Always asks" for `confirm` steps (no rule skips them), plus the kind of step and the site;
- the question: the exact control, or "May I enter your payment details on …?" (typed values are never quoted);
- a small live picture of the paused browser; a click opens it large;
- **Allow**, **Deny** (also Esc) and **Take over**. Take over ends the agent's turn and hands the page to the person.

The buttons wait 500 ms after the card appears, so a click meant for
something else never answers it. Once answered, the card folds to one line.
A `block` shows a card without buttons that says what was refused and why.

## Changing the rules

- Kinds of committing click: `commit_gate._KINDS`; the Chinese words for them: `chinese_labels._DEEDS`.
- Which kinds no rule covers: `action_policy.commit_severity`.
- Which mode asks for what: `action_policy.prompts_in_mode`.
- Dark-web hosts: `action_policy._DARK_TLDS`, `_DARK_GATEWAYS`; Tor and I2P as a
  program, a service or an app: `_DARK_NAME`.
- Shell lines: `safety/command_limits.py` alone says what a line touches, for the hard
  limits and for this table; what counts as harmless is listed there. A few patterns over
  the raw text stand next to it in `action_policy._SHELL_RULES` and `trust/hard_limits.py`.
- A wipe of a whole home folder or drive is found by what the line aims at
  (`command_limits._is_everything`): quotes, variables, `cd`, `$PWD`, long options and a
  list handed on by a pipe or a loop are followed, and so are `rsync --delete` and
  `robocopy /MIR` into it. That covers the usual ways to write it, not every one: a script
  on disk and `mv ~ elsewhere` are not read. A line that sets `HOME` itself still aims at a
  home folder, unless it is a new one from `mktemp`.
- Hard limits (no standing rule covers them): the word lists in
  `trust/hard_limits.py` for tools, the program lists in
  `safety/command_limits.py` for shell lines. What cannot be told apart counts as
  the risky case: a `delete` on a connected service, whose tools do not say
  whether there is a trash (but not of an event, a label, a draft, a cache or
  part of a document), a program nobody listed that is given a file of stored
  keys, and a connected tool whose message names nobody known here (it asks once
  for the tool and what it says under a name like `member` or `topic`). Sharing
  with anyone who has the link asks each time. The lists hold the names and
  spellings we know; a tool or a line that says it in a new way is not seen.
- Deleting for good in a shell line also means a whole project, cluster, bucket or
  database at a provider, or all a tool has built there (`terraform destroy`,
  `pulumi destroy`, `rclone purge`, `aws s3 rb`, `gcloud projects delete`): one table,
  `command_limits._CLOUD_DELETES`. A plan and a dry run are free.
- Files of stored keys (`command_limits.names_a_key_file`): `Read` and `Grep` on one
  ask like `cat`, and a search through a folder names such a file without its lines.
  In a shell line `grep -r` asks when it looks for a key's name (`API_KEY`, not
  `OPENAI`) in the whole folder (`.`, `*`), unless `--include` or `--exclude` keep
  such files out; a folder named in the line is not asked about. The file tools of a
  coding agent, and what Claude Code takes for a mere look in its shell (`cat`,
  `grep`), follow that agent's own rules and do not reach the app, except as the next
  point says.
- An "always allow" never answers one of these, on a coding agent's card
  neither (`approval_bridge.rules_never_cover`). The card offers none for money, a key, a
  final delete and a `confirm` action, and says why it asks (`approval_card.REASONS`); nor
  for a tool that takes a click each time. `delegate` and the call it makes ask one question
  between them, except for a hard limit. Claude Code hears the rule it offered
  and from then on, until the turn ends, asks the app before each shell line, read, file
  edit and connected tool (`runner_cli/claude.py`, `claude_look`): one of these goes to the card whatever rule
  covers it, a stored key it only looks at too. An older Claude Code that does not ask
  first and a cloud session hear no "always" for a shell, a connected tool or "accept
  edits"; the app answers the repeats. The other agents hear none for a connected tool
  that does more than read. Their own shell does hear "always", and what that covers is
  up to the agent.
- A folder with such a key file in it, the app's data folder or that of a coding CLI with its
  sign-in, is treated like `~/.ssh` (`command_limits._hands_on_a_sign_in`, by the lists of
  `credential_broker/vault_guard.py`): packing or copying it, or the part with the key, asks, and
  so does handing it to a program nobody listed. A line that leaves the key out
  (`tar --exclude=auth.json`) does not. Not asked about, although the keys go along: a folder
  above it, so a backup of the whole home folder or of the project the data folder lies in; a
  list of its files that is handed on (`find ... | cpio -o`, `find ... -exec cp`); a script or
  code that does it; and a login kept in another folder than the usual one.
- Sending and publishing through a provider's own program asks like the workspace's git tool and
  the app action for the same: `git push`; `gh` for a pull request, issue or release it creates,
  a merge, an approval and an `api` call that changes something; `publish` of npm, pnpm, yarn,
  bun, cargo, uv and poetry, `twine upload`; and what opens this computer to everybody
  (`tailscale funnel`, `cloudflared tunnel`, `ngrok`). One table says it,
  `command_limits._PUBLISHES`. It is an `ask` step in the shell and in the connected program, so
  "always allow" covers it, also one saved on an agent. `--dry-run`, help and reading calls are
  free. Other `gh` commands, a deployment (`vercel deploy`), a request with `curl`, a line for
  another system (`docker exec`) and a script (`npm run release`) are not read as publishing. A
  coding agent's own shell follows that agent's rules.
- People an older version wrote to are taken from the activity log once. Channels and
  chats count from any send that ran, a person only where somebody allowed the call.
- Keys in outgoing text: `trust/outbound.py`. A call that carries a real key to a
  connected service is refused, whatever its tool is called, whatever label
  stands in front of the key and whoever said yes; a search and a link count
  too, and so does a key file that is uploaded. Three things ask instead: a tool
  made to hold keys, a browser or an unsent draft; a key that signs a call in
  through its address (`?key=`); and the words "password: ..." alone, unless the
  tool is simply a send. A sign-in header is free, and so is a made-up key from an
  example, but not in a tool that is simply a send.
- Phone calls, admin operations, marketplace installs, adding or enabling an MCP server,
  and switching on a skill that still waits for the person: each one asks in every mode but
  Bypass (`risk_tier._HUMAN_APPROVAL_TOOLS`, `_HUMAN_APPROVAL_ACTIONS`, `_switches_on_a_draft`).
- An agent's own ask-first rules (`require_approval`) also ask in every mode but Bypass, for
  Dodaios' own tools (`society/approvals.decide`).
- App routes: `app_actions/route_classes.py`. A test fails for a new changing route
  or WebSocket until it has a class. What copies, stores or deletes a login or key answers only at
  the app's window (`AT_THE_WINDOW`), whoever else asks.
