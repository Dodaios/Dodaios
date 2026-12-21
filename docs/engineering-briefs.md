# Engineering briefs

## Baseline and implementation plan

Reviewed at `7d3ddc8a2`. The chat and pane paths are distinct. See
[the input trace](engineering-intake.md) and [runtime delivery](engineering-delivery.md).
The five existing German fixtures exercise draft checks. They do not measure
the work order that reaches the coding thread.

| Step | Evidence at baseline | Acceptance condition, in dependency order |
|---|---|---|
| 1. Preserve intent | `briefs/assemble.quote_of` skips long utterances and synthesized orders. `prompt_blueprint.render_fallback` silently slices at 2,200 characters. | Direct requests survive byte for byte after existing chat normalization. A pane either delivers a complete order or reports its limit. |
| 2. Bound discovery | `briefs/synthesizer._seed_context` reads checks and glossary. The tool loop has a round limit but no total character limit. `RepoReader` can read sensitive files. | Constrain paths, reads, tool calls and context before exposing observations. No project execution, secrets, unrelated history or remote-to-local path confusion. |
| 3. Add engineering judgment | `prompt_blueprint._SHARED_RULES` asks for outcomes alone. `briefs/kit.Kit.as_dict` drops lenses and gaps. `field_terms.read` found no field for the professional video editor and inferred sprite sorting for a first-person shooter. | Keep useful specialist advice conditional, tie it to the request and a falsifiable observation. Skip trivial edits. Preserve unsupported or conflicting cases as uncertainties. |
| 4. Integrate | `handoff.synthesize` has no production caller. `SendMixin._send_prepare` forwards attachments, tool selections and screen context without translation. Lead, voice and society use a shared tool description. | One brief per eligible turn. No new provider selection on a coding seat, extra translation of a delegation or interference with commands, permissions, history, tools or cards. |
| 5. Verify | `briefs/acceptance.py` examines delegated work only. A successful turn alone cannot prove product behavior. | Compare original, frozen baseline and new deliveries. Check app events and runner input, execute independent outcome tests and report regressions, overhead and evidence boundaries. |

The change extends the existing writer, gate and delivery mechanisms. It keeps
language translation and general dictation formatting independent of coding.

## Why extend the shared pipeline

Repository indexing, the writer seat, the briefing rules, the code that checks
handoffs and the coding runners already serve different purposes. Replacing
all of them would risk changing the person's account, permissions or delivery
semantics. The new layer handles what was missing between those components.
It supplies specialist advice with a reason and a way to challenge it.
A writer can infer an unfamiliar discipline without adding a product to a
taxonomy. A local index provides limited coverage without a model.

```mermaid
flowchart TD
  A[Direct coding message] --> B{Eligible assignment?}
  B -->|No| C[Original payload]
  B -->|Yes| D[Scope and read-only project observations]
  D --> E{Selected writing path}
  E -->|Local or unavailable| F[Search failure modes and field terms]
  E -->|Auto with a selected writer| G[One structured advice call]
  E -->|Research opt-in| H[Bounded project tools and synthesis]
  F --> I[Filter scope, evidence and budget]
  G --> I
  H --> I
  I --> J[Original payload plus applicable notes]
  C --> K[Record once and dispatch]
  J --> K
  L[Delegated order] --> M[Prepare or validate the handoff]
  M --> K
  K --> N[Selected runner and question channel]
```

### How to use it

The coding composer needs no new command. A typed or dictated request in
a coding thread goes through the same admission path. The default UI shows
the person's own words. `user_message.text` records what the runner receives
before its protocol framing. The hidden context is **stored in chat history**,
including on subsequent API turns. Disabling brief logging controls the
separate delegated-order database.

The optional `[briefs]` setting `direct_mode` applies to direct coding threads.
The existing `check = "off"` disables this pass regardless of mode.

| Value | Behavior for an eligible turn |
|---|---|
| `"auto"` (default) | One optional structured call, with a six-second total deadline. It sees the request, brief wishes, relevant project vocabulary, recipient guidance and bounded [observations](engineering-discovery.md). It gets no tools, raw source, attachments or conversation history. |
| `"local"` | Local retrieval only, with no writer call. This setting does not change the receiving agent's network policy. |
| `"research"` | Opt into sending selected repository excerpts to the configured writer. Up to three tool rounds and one finalization call share twelve seconds. The writer can search the project, read files, query Git metadata and look up [reference leads](engineering-references.md). No shell tool or arbitrary network lookup. |
| `"off"` | Leave direct chat unchanged. Delegated orders and terminal composition keep their own settings. |

The writer is separate from the coding agent. A direct thread honors an
explicit `[agentic_ide] prompt_writer` selection. When that selection is
`auto`, only an explicitly chosen Tool Model qualifies for an extra call.
An unconfigured install uses local evidence. Direct chat does not silently
seek a different API key or subscription when its writer is missing or fails.
Configured writer calls can consume tokens or subscription quota. The agent
still runs on the selected seat with its own model, effort and permissions.
An explicit restriction on sending the prompt to another provider bypasses
the auxiliary writer. The selected coding agent still receives the request.

### Where expertise enters

1. `briefs/engineering.depth` estimates the space available for advice,
   independently of reasoning effort. Commands, routine controls, narrow
   cosmetic edits and orders over 12,000 characters bypass it. A consequential
   operation can override a cosmetic cue. Language and risk heuristics can
   miss short requests. A writer can return an empty result.
2. Discovery samples validated metadata. File names and declarations are
   leads to verify, never proof that a dependency is installed or a CLI is
   authorized. A remote placement cannot confer access to a similarly
   named local folder. Reusable results are project-scoped and bounded.
3. `briefs/synthesizer` asks the writer to infer the relevant disciplines
   from the whole scenario. Each proposed technique has a short exact
   supporting phrase, a reason and a check with an expected observation.
   The phrase is validated and omitted from delivery. Repeated checks,
   incomplete pairs, unsupported paths, unrelated specialist terms, obvious
   authority escalation and over-budget items can be dropped. A quoted
   basis is evidence of relevance, never a proof of technical correctness.
4. Without a writer, `briefs/practices.py` indexes the bundled
   [failure-mode reference](../dodaios/skills/builtin/agent-brief/references/failure-modes.md)
   lazily on a worker. It ranks local co-occurrence of an operation and a
   failure using inverse document frequency. It can combine multiple
   independent mechanisms. It abstains on weak evidence. Exclusions stay in
   the original even when omitted from positive lookup. A compact existing
   field reading or pertinent project lead can help if no mechanism fits.
5. The chat service adds the notes once to the complete message. An existing
   reply quote, tool selection and attachments stay with the runner. A
   consequential question from research reaches that runner as an unresolved
   decision for its normal native or deferred question channel. A proposed
   answer never counts as permission. A cancellation unwinds admission.
6. In delegation, `options.prepare` returns the expanded kit. Lead, voice
   and society writers share the specialist instruction. A short handoff
   missing criteria can carry up to two local suggestions, outside its
   acceptance ticket. A full delegated order already containing criteria
   stays with its original writer. Teams compute local notes once before
   seating members. The terminal composer keeps its existing spoken budget.
   See the [runtime matrix and exceptions](engineering-delivery.md) for
   steering, restarts, provider handover and the pane limit.

## Before and after

These are condensed readings of the recorded runs. The baseline direct
thread sent A unchanged. B below is the previously available separate
synthesizer, given the same input and synthetic project. C is the new direct
chat path with a recorded writer. The checks describe work to be done by
the receiving agent. They do not claim a finished game or editor.

| A · person's request | B · earlier writer | C · additional engineering advice and evidence |
|---|---|---|
| Make Save blue in Settings and leave other buttons alone | Described the shared color table and several combinations to verify. | Sent the original sentence unchanged with no writer. |
| Make a professional first-person shooter with weapons, enemies and a story | Asked how much of the story the first version should cover. | Build one encounter with a narrative consequence. Keep shots and damage on simulation time. Replay a fixed trigger interval at two render rates and compare shot counts. Profile lighting under combat load. |
| Cut videos, apply effects and export | Asked which platform to target. | Share non-destructive source ranges between preview and export. Seek from an earlier keyframe to the requested presentation timestamp. Compare numbered frames and a visible clap across the cut. |
| Let people edit the same document together | Asked about live changes versus saved revisions. | Consider a replicated document per ID using compatible editor bindings. Replay concurrent changes and compare clients. The proposed disconnected typing check still needs an offline scope decision. |
| Undo a change from an earlier coding prompt while keeping later edits | Asked which units to select. | Derive hunks from the turn's before and after checkpoints. Use the original post-turn version as the three-way merge base. Verify disjoint later edits survive and a same-line conflict writes nothing. |
| Ask a language model questions about selected PDF pages | Asked where answer links lead. | Restrict retrieval to the selected pages, ask before sending document content externally and validate citation IDs against document revision and page coordinates. Check a rotated page and an excluded answer. |
| Subtitles drift after an hour at 23.976 fps | Read the frame rate constant and supplied a correct WebVTT cue. | Explain why rounding each duration drifts. Convert absolute boundaries at 24000/1001 if confirmed. Frames 86400 and 86401 map to 01:00:03.600 and 01:00:03.642. Both approaches passed the trial. |

## Evaluation and limits

See [method, timings and failures](../tests/fixtures/engineering_briefs/method.md)
for the 60-case panel, 17 matched follow-ups, 12 additional cases, coding
trials and reproduction commands. Run the transport tests in
`tests/unit/agent_chat/test_engineering_route.py` to check HTTP, WebSocket,
event replay and a real local ACP subprocess with a scripted agent.

The no-writer path has limited vocabulary, especially across languages.
The term lexicon, local retrieval and model outputs can all be wrong.
Discovery is bounded and intentionally avoids exhaustive workspace, hardware,
credential and account inspection. Official documentation beyond local
manuals is requested from the receiving agent when tools and permissions
allow it. Automatic retrieval does not browse the web. Prompt safeguards
are defense in depth. The runner and tool approval policies are the
security boundary.

This work does not change the language resolver, transcription engine,
clarification UI, provider failover settings or the acceptance system's
ability to prove visual behavior. Explicit checks are still required in
the actual application, device or engine. In-flight steering, third-party
context limits and ambiguous transport failure are documented separately.
