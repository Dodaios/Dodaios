# Delivery of engineering briefs

The contract is one complete active work order in the user input of each
receiving conversation. Instructions for operating the chat and the person's
permission settings remain the responsibility of the existing runner.
A new thread, a resumed conversation, a queued message and a replacement
runner all need the same constraints at the point where work starts.

## Delivery paths

| Entry | Where the payload is assembled | What is retained |
|---|---|---|
| Direct coding thread | `agent_chat/service_parts/send.py` prepares the message under the session reservation. It expands attached files, replies and references, resolves tool choices and adds applicable engineering notes before recording the turn. | The original sentence is the visible `typed` value when it differs. The complete input is `user_message.text`. Delivery retries reuse that work. |
| Delegated work | `agentic_ide/orchestration.py` obtains a decision once. `briefs/handoff.delivery_for` formats it per recipient. `agentic_ide/chat_threads.py` adds any approved local policy and image references. `society/coding_threads.py` uses the same checked delivery. | The writer's brief stays visible. Author metadata prevents the service from interpreting it as new dictation. The ticket supports the delegated job's acceptance check. |
| Steering and queuing | `ChatThreads._steer_order` and `agent_chat/send_queue.py` send the prepared payload even if the running CLI accepts input before the next turn. | A saved entry keeps the visible wording, author and distinct delivery text. Editing invalidates that preparation. A queue entry being delivered cannot simultaneously be steered. |
| Terminal pane | `ui/web/agentic_ide_routes.py`, `agentic_ide/control.py` and `Registry.send_prompt` use the strict sanitizer. | Control characters are removed. A payload over 6,000 characters is refused before writing or interrupting. The existing paste/submit detector can return an uncertain result. Inspect the pane before retrying. |

At baseline `7d3ddc8a2`, the busy-thread call preceded the selection of
`brief.text`. Queue recovery retained only the visible sentence. The terminal
sanitizer silently sliced long orders, including any final constraints. The
first six CLI arguments could also enter diagnostics. The runner now logs
the runner and protocol shape without the argument vector.

## Runtime matrix

The keys below come from `agent_chat/runner_cli/plans.py`,
`agent_runtimes.RUNNER_RUNTIMES` and `agent_chat/runner_api.BRAIN_BY_PROVIDER`.
Model-family formatting in `briefs/profiles.py` is independent of the wire
protocol. The same model family can be reached over different transports.

| Runner key | Current work order | Native features and limits |
|---|---|---|
| `claude-cli`, `glm-cli` | One user frame on streaming JSON stdin. The initialization frame carries no work order. | Native resume, questions, permission requests, image blocks and mid-turn input. Standing rules use the system prompt. Only the first exposes a separate effort flag. |
| `codex-cli` | Standard input on both start and resume. | Sandbox and review choice, model-specific effort, local image arguments. Slash commands keep their leading position. |
| `agy-cli` | Local coding threads use ACP. Print mode uses stdin. | ACP can negotiate mode, model, thought level, permissions and image support. A local catalog cannot replace a selected model on another host. |
| `devin-cli` | Local ACP text block. | Session mode and model checked before the prompt. No independent effort switch. |
| `grok-cli`, `opencode-cli`, `cursor-cli`, `kimi-cli` | One prompt argument. | Resume through native flags. Effort support varies. The last runner implements plan mode through text only. An unknown Windows batch shim flattens line breaks. |
| `dsh-cli`, `custom-cli` | One argument for the first. A custom command receives a single `{prompt}` substitution or stdin. | Harness-defined tool policy. Stateless unless the custom entry supplies a resume command. Duplicate substitutions are refused. |
| `hermes-cli`, `openclaw-cli` | The runtime launcher prepares the model route. `agent_runtimes/acp.py` writes one text block on `session/prompt`. | Runtime setup, identity, MCP grants and plan restrictions apply. Capability negotiation determines native features. |
| `api`, including `gemini` and `vertex` | `runner_api.run_api_turn` reconstructs prior messages, then appends the current user message. Protocols use system context. | The session supplies the provider, model and effort. Plan mode only exposes reading tools. Each provider round replays conversation history as required by its API. |

The CLI runner prepares a working directory, account-specific environment
and catalog before launch. Local repository instructions, tools, browser
control, skills and MCP connections depend on what the chosen runtime can
actually read or invoke. A hint from discovery grants no permission.
A CLI must verify access before relying on it. Check `runner_cli/cloud.py`
for the smaller set of provider cloud transports and their approval,
provisioning and continuation capabilities. A remote assignment cannot use
local files as proof. Its file criteria remain open unless the intended
project can be verified locally.

## Continuations and evidence

* `runner_cli/turn.py` supplies chat protocols when starting a vendor
  conversation. A known missing conversation can be retried fresh before
  work begins. Missing files and models no longer trigger that retry.
  Output and tool calls count as work on both original and reattached turns.
  ACP ignores duplicate initialization and session replies so a replayed
  acknowledgment cannot submit the work order twice.
* Existing account, model and provider failover settings still govern
  limits. A resumed coding session can continue without another copy of
  the brief. On live provider change, `mid_thread_switch.py` removes just
  the initiating message from the bounded history, retaining earlier turns,
  completed work and steering. The new runner gets the current order in
  full. An idle manual switch keeps its handover for the next turn.
* `briefs/acceptance.py` distinguishes confirmed, contradicted and open
  delegated criteria. A check over an inaccessible, private, linked or
  out-of-project file stays open. A passing command alone cannot confirm
  visible behavior. The final report should identify mocks, simulations,
  unavailable tools and gaps in coverage.

## How to verify

Run from the worktree with the project's test dependencies installed.

```bash
python -m pytest -q tests/contract/test_brief_delivery.py tests/contract/test_brief_pipeline_handoff.py
python -m pytest -q tests/unit/agent_chat/test_engineering_route.py
python -m pytest -q tests/unit/agent_chat/test_brief_transport.py tests/unit/agent_chat/test_send_queue.py
python -m pytest -q tests/unit/agentic_ide/test_compose_progress_route.py tests/unit/agentic_ide/test_send_gate.py
python -m pytest -q tests/unit/briefs/test_acceptance_and_record.py tests/test_provider_failover.py
```

The tests exercise the real service, store, queue, route and request
builders with scripted runners, a fake PTY and a replay API model. The HTTP
test follows two turns through a separate ACP subprocess and confirms the
session load and exact payloads. A second test carries a research question
through a deferred card, skips a second translation of the answer and rejects
another submission of the same card. Cancellation during writer setup also
releases admission without recording an unsent message.
They establish the payload at the application boundary. They cannot prove
that a third-party service processes it once after an ambiguous disconnect,
that a particular installation obeys its declared capabilities, or that a
reported result is correct. Provider context windows, command-line limits,
terminal normalization and stateless history replay still apply.
