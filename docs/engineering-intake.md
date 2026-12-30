# How a request reaches a coding agent

The trace below starts at commit `7d3ddc8a2`. Paths are relative to
`dodaios/` unless stated otherwise. The last section identifies the new
integration points. [Engineering briefs](engineering-briefs.md) covers the
design and evaluation.

## Input routes

Some routes begin with the person's text. Others already contain an assignment
written by the assistant. That distinction determines where a writer can run.

```mermaid
flowchart TD
    Mic[Dictation] --> Box[Editable composer]
    Typing[Keyboard] --> Box
    Box --> API[Chat message route]
    API -->|coding thread| Turn[Chat service]
    API -->|assistant| Lead[Lead model and tools]
    Call[Live call] --> Tools[Workspace tool]
    Lead -->|delegate or workspace action| Tools
    Lead -->|addressed pane| Pane[Terminal composer]
    Tools --> Gate[Shared brief check]
    Society[Society coding tool] --> Gate
    Gate -->|thread| Turn
    Gate -->|pane| Terminal[Terminal input]
    Pane -->|wording check| Terminal
    Team[Team coordinator] -->|member step| Turn
    Turn --> Runner[Selected coding runner]
```

### Keyboard and dictation

1. `speech/pipeline_parts/dictation_control.py` starts a dictation.
   `dictation_session.py` feeds the microphone to `dictation/take.py`, drains
   captured audio and finalizes recognition. `_finish_dictation` cleans the
   transcript and rejects silence and punctuation-only output.
2. The optional `dictation/prompt_mode.py` writes a message for an existing
   conversation in the language spoken. It skips short replies and checks
   identifiers, numbers, quoted strings, growth and truncation. Success
   supersedes ordinary polish and target-language translation. Failure falls
   through to `dictation/polish.py`. The resulting `DictationTranscript`
   reaches the input field or an external insertion target. External insertion
   alone creates no coding turn.
3. In `ui/web/frontend/src/components/agentic/threads/ThreadComposer.tsx`,
   `submit` waits for final dictation, resolves mentions and includes the
   person's selected quotes, annotations, file comments and debugging material.
   `store/agentChat.ts` serializes admission, awaits pending settings and
   creates a session with the selected provider, account, model, effort,
   speed, folder, permissions and execution target. `lib/agentChatApi.ts`
   sends text, attachments, tool selections and reply metadata to
   `POST /api/agent-chat/sessions/{session_id}/messages`.
4. `ui/web/agent_chat_routes/threads.py:post_message` handles rituals, side
   questions, steering and side threads before `agent_chat/send_queue.py`
   starts or queues a turn. Native steering goes straight to the running
   writer in `agent_chat/service_parts/sessions.py`. A queued ordinary
   message enters `service_parts/send.py:SendMixin.send` when admitted.
5. That service checks the folder and session, intercepts coding commands,
   reserves the turn, expands references, prepares attachments and validates
   tools. The lead can receive screen context and tool selections. Native
   images depend on the runner and placement. The event's `text` carries
   the prepared prompt and `typed` preserves the displayed text when different.
   A `TurnHandle` carries history, images, approvals and cancellation to
   `_send_attempt`. At baseline this direct coding route added no engineering
   brief. The CLI modules called “translators” also parse **output** events.

### Assistant, voice and delegation

- `agent_chat/surface_kits.py` separates coding, assistant and society turns.
  The lead's `lead_turn_contract.py` resolves language, explicit or triggered
  skills and memory recall. `runner_brain.py` supplies the model and tool
  overrides. `brain/manager_parts/prompt.py` assembles identity, standing
  preferences, brief wishes, learned notes and turn context. CLI lead
  sessions use `agent_chat/dodaios_harness.py` for identity, transcript,
  per-message guidance and the app's MCP server. `tool_context.py` restores
  trusted turn identity across that server boundary.
- A call follows `speech/pipeline_parts/session_loop.py` into
  `speech/realtime_session_runner.py` and either browser or desktop audio.
  `live/config.py` and `live/native.py` include the shared brief rule.
  `live/tools.py` tracks corrected captions and request revisions. It
  supplies up to four recent segments (1,200 characters) for conversation
  continuity and the latest caption separately. `realtime/tools.py`
  handles tool declarations, transcript updates, vetoes and confirmations.
- `core/agent_brief.py` supplies the shared writer contract. The optional
  `skills/builtin/agent-brief/SKILL.md` has no automatic triggers. At
  baseline the guidance emphasized outcome, field terms, observable success,
  real limits and shipping defaults. It left most implementation knowledge
  to the coding agent. `brain/delegate_tool.py` passes task, context and
  criteria separately alongside the joined text. Its optional
  `options.prepare` requests repository facts without dispatch.
- `brain/workspace_tool.py` binds image selection, the person's words and
  dispatch scope. `agentic_ide/orchestration.py` resolves the recipient,
  checks the order before creation, and uses claims and receipts for retries.
  Live voice skips the slow repository lookup. `live/brief_retry.py` only
  repairs an explicit lone `no_done` rejection while the request is current.
  The ordinary lint rule records that finding as a note, so the repair is
  exceptional.
- `society/coding_threads.py` uses the same check and stores the ticket in
  thread owner state. Team requests instead converge at
  `ui/web/team_thread_routes.py`. Outside Bypass the team tool requires approval for a
  start. `agent_chat/team/engine.py` coordinates members using
  `prompts.py` or `plan_prompts.py`. The port sets `direct_user=False` and
  records the coordinator as author. At baseline the delegate team check
  could request revision, but an accepted team task used the original text.

### Terminal composition

`brain/manager_parts/turn_loop.py` can route a named terminal directly via
`agentic_ide/fanout.py`. Image assignments take the scoped workspace path.
`ui/web/agentic_ide_routes.py:terminal_prompt` also exposes explicit
composition and dry runs. The frontend helper `promptTerminal` had no caller
in the baseline frontend tree. Following it alone would miss coding chat.

`agentic_ide/prompt_composer.py` cleans speech, classifies the request, ranks
files from a cached index and reads excerpts. `prompt_blueprint.py` combines
the workspace profile, tree, excerpts, attachments, conversation, standing
wishes and terminology. `writer.py` resolves the configured writing provider
independently of the recipient. The original model target was 1,200 characters
and the nominal fast budget was 1.2 seconds plus up to 2.8 seconds for
excerpts. The original fallback could cut the text at 2,200 characters.
`briefs/handoff.composed` checks wording without a revision round. Writing
terminal input and confirming execution are separate outcomes.

## What the shared check knew

At baseline `briefs/kit.py` collected files and checks, glossary matches,
field terms, task lenses, open phrases, gaps, recipient profiles and effort.
`Kit.as_dict` omitted the lenses and gaps. `briefs/field_terms.py` ranked
phrases and weighted word matches across 27 fields and 240 terms. A local
`reading_for` probe on the first-person shooter example suggested 2D sprite
sorting. The video editor, shared document and selective undo examples
returned empty readings. A language model in a PDF editor also returned an
empty reading. These observations measure the matcher alone. A model writer
could independently supply knowledge. The separate read-only research loop
in `briefs/synthesizer.py` had no production caller of `handoff.synthesize`.

`briefs/gate.py` can return a structural or scope problem once for revision.
`assemble.py` orders the parts, suppresses repeated terminology and adds
short original quotes when applicable. `agentic_ide/chat_threads.py` adds any
applicable policy from `rsi/bind.py`, passes the author and display text to
the chat service and records the job. `briefs/acceptance.py` checks criteria
against recorded commands, subsequent edits, files and repository evidence.
Visual claims can remain open. The separate run recorder in
`orchestrator/verification/recorder.py` follows submitted jobs. A successful
send or terminal input receipt alone proves no implementation behavior.

## Integration and regression checks

- `SendMixin._send_engineering_notes` adds advice to eligible direct coding
  turns before the service records and dispatches the prompt. Authored
  delegations and internal continuations avoid a second writing pass.
- The workspace tool now uses the current caption for the brief while
  retaining the rolling context for the live conversation. A passed decision
  is reusable only for the same order, request scope, profiles and settings.
  The ten-minute retry cache holds at most 64 decisions. Revision tracking
  remains conversation-scoped so a corrected voice request can cross turns.
- Team creation performs one local translation after folder validation.
  Internal work state keeps the notes through resume. Each member receives
  them at first participation, before later user corrections. The original
  task remains the source of the title, language and visible history.
- `tests/unit/briefs/test_request_isolation.py` checks changed intent,
  settings, recipients, voice captions and retry scope.
  `tests/unit/agent_chat/test_team_thread_routes.py` exercises both team modes
  and resume through the HTTP route with scripted members.
  `tests/contract/test_brief_pipeline_handoff.py` exercises delivery and
  evidence with a scripted runner. These checks do not measure microphone
  accuracy, paid model quality or native CLI execution.
