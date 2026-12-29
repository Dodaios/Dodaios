# Dodaios' self-learning loop

Tier: **T2 memory surface**. Code: `dodaios/memory/learning/`. Config:
`[memory.learning]` (`JarvisLearningConfig` in `dodaios/core/config.py`).

Dodaios learns from its own conversations with the user, spoken and typed, and
carries what it learned into every later conversation: who the user is, what
they prefer, what they are working toward, and how they want Dodaios to behave.
The Society agents have had this since their notebooks shipped
(`docs/agent-society/self-learning.md`); this loop gives the same ability to
Dodaios itself, tuned for a voice assistant.

## How it works

1. **Collect.** Every finished voice turn (`VoiceTurnCompleted`, published by
   all voice engines) and every typed turn on Dodaios' own chat (the `jarvis`
   surface kit's `turn_completed` hook) is filed per conversation. Society
   agent chats never feed this loop, and routine or agent-injected chat turns
   (`direct_user = false`) are ignored. A live call is archived as one row,
   but its event carries each utterance with the reply that followed
   (`VoiceTurnCompleted.learning_turns`, built in `dodaios/live/recording.py`),
   and the loop files them one by one.
2. **Filter (free).** A deterministic filter (`signals.py`, English, German
   and Spanish) marks the few turns in which the user talks about themselves,
   states a preference, corrects Dodaios, or names a plan, goal or deadline.
   Requests and questions ("play some music", "what's the weather") are not
   marked. A conversation with no marked turn never reaches a model.
3. **Explicit requests (immediate, into the memory vault).** The conversation
   model saves "remember X" / "merk dir X" itself, while the conversation
   runs, through the `remember` tool (`dodaios/plugins/tool/remember.py`):
   one self-contained sentence, dated, into the personal memory vault
   (`data/memory/vault.db`, ADR-0044) with `origin: user`, applied at once
   without a model call. Only while no vault is running does the tool fall
   back to the `society/jarvis/MEMORY.md` notebook (importance 10). On GPT-Live the tool sits in the voice
   tool set (`BrainSupervisorToolGateway._voice_tools`; the router stays a
   pure dispatcher, ADR-0011) and the session instructions carry
   `REMEMBER_DIRECTIVE` plus the learned snapshot, so a call both sees what
   earlier conversations saved and saves a new request before it ends. The
   live sessions declare `remember` and `memory-search` as functions of their
   own (`_DIRECT_TOOLS` in `dodaios/live/tools.py`), also when the rest of the
   catalog is found on demand. As a
   free fallback the loop finds the request in the user's own words, without
   a model: at the start of a turn ("remember that X") or after what it
   points at ("I want short reports. Remember that."), where the sentence
   before it becomes the entry. A request the tool already saved is not
   filed twice: the turn named the tool and its call succeeded, or a tool save
   in the last six hours covers it. A `remember` call that failed does not
   count, in chat (its result must confirm the write) or in a live call (the
   receipt is kept per utterance), so the fallback still saves the request.
   Only a bare "remember that" with nothing before it in
   the turn is reviewed right away with the turn before it.
   Such a fallback save is judged once afterwards, because no model has said
   whether it is private and it would be always in mind (the same goes for a tool
   save in which the model did not say it): one tiny call with that
   sentence alone, on the same seat as a review, with a `review` line in the
   ledger. It is skipped when the word list has marked the sentence already or
   the owner has said "Not private". Without an answer, and while learning is
   paused, the list of "Do Not Record" terms decides.
   A private request leaves the always-on part, so an outdated sentence it
   corrects would stand there alone. While anything is in mind, a review of that
   request alone therefore follows (step 4, with its retries): it sees the
   nearest memories and those always in mind, and may only update or end ones
   stored before the request. An ended one becomes the request's earliest
   version, so its timeline and Forget reach it. A rewritten one is private when
   the review calls it that or says nothing. It runs while learning is paused
   too: the request is the user's own. A memory the owner called "Not private"
   stays in mind in its new version.
4. **Review (one small call per conversation).** When a call ends
   (`VoiceSessionEnded`), the conversation has been quiet for
   `idle_review_seconds` (default 300), or after `review_every_turns`
   (default 30) in a very long conversation, one model call sees only the
   marked user turns (at most eight, each with the assistant line just before
   it, cut to 240 characters) and the two small notebooks. It returns at most
   three changes (`add`, `replace` to update or merge, `remove` only when the
   user retracted something), capped at 800 output tokens; proposals below
   importance 5 are dropped. The call runs on the provider the person uses
   by default, on its subscription whenever it can (see "Which seat a review
   runs on and how it bills" below). A failed review is retried after a
   growing pause, and after four failures in a row its turns are dropped with
   one log line and a `dropped` line in the ledger. A configuration fault is
   different (a spent usage limit or quota, a 401 or 402, a missing or invalid
   key, a signed-out subscription): retrying cannot fix it, so the turns stay
   pending, and ONE written notice (`memory_health`) in the lead conversation
   names the seat and the fix. The notice is posted again only when the cause
   or the seat changes, or after a review answered and a new fault follows. It
   is never spoken.
5. **Validate (Python decides).** A change is written only when:
   - its `evidence` is a verbatim quote (12 characters or more) of the
     **user's** own words the review was shown. Anything only the
     assistant, a web page, an email or a tool said proves nothing;
   - the quote is about the change: it shares a content word with the new
     text, or, for a `remove`, with the entry being removed;
   - every link, host, e-mail address or long number in the text was said by
     the user or is already in the notebooks (dates the reviewer derived from
     "next Friday" are allowed, and so is a number the user said in words when
     those words can stand for that many digits; ten digits and more must have
     been said as they are). This is a check of spellings and best effort, like
     the phrase lists below;
   - its text passes `guard.refusal`: no credentials, no instruction-like or
     injected text (English, German and Spanish patterns), no orders phrased
     as entries, no invisible, private-use or unassigned characters, at most
     300 characters;
   - it tells nothing private of a person (health, religion, politics,
     sexuality), unless the user asked to remember it or it replaces an entry
     (`core/profile_vocabulary.private_topic`, a word list for the shipped
     languages that knows the plain cases only);
   - a `replace`/`remove` names an existing entry that has not changed since
     the review read it (an edit in the UI or Obsidian wins), and an `add` is
     not an exact duplicate. At most eight changes per review.

   Entries are written in the language the user spoke, so the quote and the
   entry share their words.
6. **Write.** Changes go through `dodaios.society.memory_books`, the same
   locked, journaled layer the agents use, into the lead identity's notebooks:

   | File (in the vault) | Holds |
   | --- | --- |
   | `society/jarvis/USER.md` | who the user is: identity, people, preferences, style, goals, plans with absolute dates |
   | `society/jarvis/MEMORY.md` | Dodaios' working notes: environment facts, conventions, lessons from corrections |
   | `society/jarvis/.learning-ledger.jsonl` | every applied change with its old and new text and the evidence, and one `review` line per review or merge call |

   Nothing is ever lost: a replaced or removed entry stays in the ledger.
7. **Use.** A cached snapshot of both notebooks is added to the classic brain
   prompt (`BrainManager._build_system_prompt`, right after the user profile)
   and to the live voice instructions (`dodaios/live/identity.py`, right
   after the user's standing instructions). It is framed as background
   knowledge, never as instructions; the user's current words always win. The
   snapshot is re-read only when a notebook file changes, so an edit made in
   the lead avatar's knowledge view or in Obsidian applies on the next turn,
   and the prompt stays byte-stable for the provider cache otherwise.

## Where a review writes while the memory vault runs

The memory vault (`data/memory/vault.db`, ADR-0044) is on by default, and
while it runs it is the store, for every write of this loop:

- a review does not read or write the notebooks of steps 4 to 6. One
  reconcile call (`dodaios/memory/vault/reconcile.py`) sees the marked turns
  and the nearest stored memories, and its operations (add, update,
  invalidate) are applied to the vault under the same rules: a verbatim quote
  of the user, no link, mail address or account number the user never said, no
  instruction to the model, no invisible characters, nothing private without a
  request except in an update (else the outdated sentence would stay in every
  prompt; the new version is a private entry, unless the owner has said "Not
  private" of this memory). Three differ: the quote
  need not share a word with the text (people reverse a preference in other
  words), a standing rule may be phrased as one, and a mere host or a shorter
  number is refused only when it stands in what the assistant or a tool said
  and not in the user's words (people speak numbers, the model writes them);
- an explicit "remember X" goes into the vault as well (step 3);
- the prompt carries the vault's profile block first, then whatever the
  notebooks still hold (`notebook.snapshot_block`);
- the ledger still gets one `review` line per call, with the seat of the
  reviewer that was asked (the vault's).

So on such an install `society/jarvis/USER.md` and `MEMORY.md` stay as they
were when the vault took over: empty on a new install, imported once into the
vault on an older one. The notebooks are written only when no vault runs
(`[memory.vault] enabled = false`).

The assistant's profile page (`GET /api/soul`, `dodaios/ui/web/soul_routes.py`)
therefore fills its MEMORY.md and USER.md pages from the vault
(`dodaios/memory/vault/pages.py`):

| Page | Shows |
| --- | --- |
| USER.md ("About you") | the set fields of the person's profile (`data/workspace/USER.md`, read-only here, edited on the Profile page), then the vault's memories of kind `profile`, `preference`, `relationship` and `project` |
| MEMORY.md ("Remembered") | what the person asked to remember (`origin: user`, any kind), then the kinds `procedural`, `reference`, `episode` and `ephemeral` |

A notebook note the vault does not hold is listed after them, and a memory the
one-time import copied from the profile is shown once, as the profile's line.
"Recently learned" merges the vault's audit log with the ledger, and Forget
erases a vault memory with every version of it. Regression this fixes
(2026-11-12): the page read the notebook files alone and showed "0 notes" and
"0 things remembered" while the vault held what the reviews of that day had
learned.

## Which seat a review runs on and how it bills

The loop is the one kind of background work that is not held off per-token
keys (`dodaios/brain/background_policy.py`): it may cost money, but it bills
the subscription of the provider the person uses by default whenever it can
(maintainer decision, 2026-10-20). `review.seat_choices` picks, in order:

1. **An explicit `[memory.learning].provider`** (with its `model`) wins, on
   that provider's ordinary credential.
2. **The default seat** is the Dodaios lead's (`seat_brain.jarvis_seat`), with
   exactly one definition, `agent_chat.lead.lead_seat`: the lead
   conversation's own provider, model and effort, and the runner
   `AgentChatService.send` picks for it. Only while there is no lead
   conversation does it fall back to the Agents selection (`[brain.worker]`),
   else the Agents tier. When it runs on a subscription
   CLI or a keyless local model, the review runs there.
3. **A default seat that bills a per-token key** is moved onto the same
   provider family's subscription when that login is signed in right now
   (`seat_brain.subscription_twin`; the family comes from the chat catalog's
   `ProviderRow.family`, so the OpenAI key goes to the ChatGPT login through
   Codex and the Anthropic key to the Claude login through Claude Code). The
   chat's model is kept when the subscription offers it, else the
   subscription's own default answers. If that subscription cannot be built
   or does not answer, the same review falls back to the key seat.
4. **Otherwise the key seat answers**, as before, and the key is billed.

Example: the front-page chat runs on the OpenAI API key with `gpt-5.5` and
the ChatGPT login is signed in. The review runs on Codex with `gpt-5.5` and
bills the subscription; if Codex fails, that review runs on the OpenAI key.
Signed out, every review runs on the key.

Another family's subscription or a local model is never picked on the
person's behalf, even when one is connected: the review would then run on a
model the person did not choose for their assistant, and spend another plan's
allowance on work they never assigned to it. Setting
`[memory.learning].provider` is how they pick one. The merge calls of
compaction follow the same rule. The Society agents' own reviews keep their
rule (an agent on a key waits while a subscription is connected,
`docs/routines.md`).

Every review and merge call appends one line to the ledger:

```json
{"operation": "review", "source": "review: call ended", "outcome": "answered",
 "changes": 1, "seat": "openai-codex/gpt-5.5", "seat_label": "OpenAI Codex",
 "runner": "codex-cli", "billing": "subscription"}
```

`outcome` is `answered`, `failed` or `dropped`; `billing` is `subscription`,
`local` or `metered` (a per-token API key). Changes the call wrote carry the same `seat`,
`seat_label`, `runner` and `billing` fields. The assistant's profile page
shows the newest call under "Recently learned" (`GET /api/soul` returns it as
`last_review`), and the log names the seat and billing of every call.

Turns stay pending until a review has really looked at them. When no reviewer
answers, the turns are handed back and the next attempt waits 1, 2, 4 ...
minutes (at most an hour) instead of firing on every turn; a call ending or a
quiet conversation still tries again. Shutdown never waits on a slow reviewer.

The prompt path never waits on a writer and never creates files: it reads the
notebooks under a 50 ms lock attempt and otherwise serves the last good text.
Typed chat turns contribute only what the person typed, never attachments.

## SOUL.md: the assistant's own character

The third target, `soul`, is the assistant itself. It lives in
`data/workspace/SOUL.md` (`dodaios/memory/soul.py`), not in the vault:

| Part of SOUL.md | Maintained by |
| --- | --- |
| `- **Name:**` line under `## Who I am` | the loop at start (`JarvisNotebook.warm`), mirrored from the wake word; the wake word stays the only control for the name |
| `## Calibration` between the `curator:calibration` markers | the live conversation model, during the call, through the `update_soul` tool: id-tagged entries in the Society notebook format, under a file lock, ledgered like the other two |
| role, vibe, `## Tone rules`, `## Limits` | the user, by hand; nothing rewrites them |

The writer is the model that already heard the correction, not the review.
`update_soul` (`dodaios/plugins/tool/update_soul.py`) sits in the live voice
tool set only (`BrainSupervisorToolGateway._voice_tools`, ADR-0011 stays a
pure dispatcher), so on GPT-Live the thinking model calls it through
`call_tool`; the identity block it receives carries one extra sentence
(`SOUL_UPDATE_DIRECTIVE`) telling it to. Every note passes `guard.refusal`,
the notebook budget and the ledger. The review neither shows nor accepts the
`soul` target: no review call and no reviewer tokens are spent on the
assistant's character. The name itself is never stored as an entry.

SOUL.md is not part of the learned snapshot below. `dodaios/brain/identity.py`
renders it, after a name directive ("YOUR NAME IS GEORGE ... Dodaios
is the name of the app you run inside, not your name"), at the very top of
every surface: the classic brain prompt (and with it the CLI chat seats), the
realtime voice instructions and the GPT-Live session, both its voice model
and its thinking model. The render is cached on the file's modification time,
so a tool write or a hand edit applies on the next call. It costs about 350
prompt tokens (name directive about 90, character about 260 with an empty
learned section), at the start of every prompt, so provider prompt caches
cover it after the first request. Regression this fixes: a
GPT-Live call answered "I'm Personal Jarvis" (the product's name then) although the wake word named the
assistant George (2026-10-02); the live instructions hardcoded the product
name and never read SOUL.md.

## Size and compaction

The notebooks ride along on every brain turn and every realtime instruction
update, so they stay small: `user_budget_chars` 1,500 and `memory_budget_chars`
1,000 by default (about 650 tokens together at most; the compact realtime
profile for small local models uses half). One entry is one short sentence,
at most 300 characters. Entries beyond the prompt budget stay on disk; the most
important and most recent ones reach the prompt. Explicit entries (`origin:
user`) do not count against `memory_budget_chars`: they render first, under
"What the user asked you to remember", within their own 2,000-character
allowance (`EXPLICIT_PROMPT_CHARS`, half in the compact profile).

Compaction (`compact.py`) keeps the files themselves small:

1. **Duplicates (free, after every write and at start).** An entry equal to,
   or contained in, another entry of the same notebook is removed.
2. **Merge (one cheap call, at most every 12 hours per notebook).** Once a
   notebook passes 80 percent of its budget, a model proposes merged entries
   and outdated ones. Python accepts a merge only when it is shorter than its
   sources and invents nothing: every number and link, every capitalised name
   and at least 60 percent of its words come from the sources. An entry is
   dropped as outdated only when it names a date that has passed; lasting
   facts such as birthdays are kept. Explicit entries are never shown to the
   merging model: they are the user's, and their date prefix would otherwise
   read as a passed deadline. The cooldown survives restarts
   (`.learning-state.json`).
3. **Hard ceiling.** A review may not grow a notebook past 125 percent of its
   budget (a replace that does not grow it is fine). Only an explicit
   "remember" request passes the ceiling, and the next merge shrinks it.
4. **Bounded ledger.** `.learning-ledger.jsonl` rotates at 256 KB and keeps one
   previous file, so the audit trail never exceeds about 0.5 MB.

Privacy: reviews and merges send the reviewed turns only to the provider
family the Dodaios chat already talks to (its API or its subscription CLI) or
to the explicit `[memory.learning]` override; the loop adds no new vendor. `enabled = false` switches it off.

## Cost

- An ordinary conversation (requests, questions, small talk): no model call.
- "Remember that X": no model call of its own when the voice model saves it with its
  tool. When the loop saves it (the typed chat), one tiny call asks whether X is
  private, unless the word list has marked it. In both cases one review call follows a
  private X, to end what it corrects.
- A conversation with a personal fact, preference, correction or plan: one
  call of roughly 1,300 input tokens and at most 800 output tokens, on the
  default provider's subscription when it is signed in, else on its key.
- Every turn: at most about 650 prompt tokens for the notebooks, usually far
  less, and byte-stable between reviews so provider prompt caches apply.
- Compaction: nothing while a notebook is below 80 percent full; then at most
  one small call per notebook every 12 hours.

## Design reference

The loop is a bounded
USER/MEMORY pair, a review that runs after the reply instead of during it,
declarative entries instead of imperatives, and an explicit list of what not
to keep. Dodaios adds the evidence rule of its Society agents (every change
quotes the user), a ledger for every change, voice-first triggers (call end,
quiet period, explicit requests) and a single snapshot shared by both voice
engines. No upstream code was copied.

## Verification

`tests/unit/memory/learning/test_dodaios_learning.py` covers the evidence and
safety rules, ledger and budgets, every trigger, the dead-reviewer fallbacks,
the voice and chat inputs, and both prompt integrations;
`test_soul_learning.py` covers the `soul` target end to end;
`tests/unit/plugins/tool/test_update_soul.py` covers the live tool;
`tests/unit/memory/test_soul.py` and `tests/unit/brain/test_identity.py` cover
the file format and the identity block on every surface;
`test_compaction.py` covers deduplication, safe and refused merges, the
outdated rule, the cooldown, the hard ceiling and the bounded ledger. The loop uses only
`pathlib`, JSON, asyncio and the existing `filelock` dependency, so it runs
unchanged on Windows, macOS and headless Linux.
