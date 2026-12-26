# Coding activity in a turn

The chat and IDE derive the activity panel from the same turn events. A command
counts as active from its call until its result. A detached process can outlive
that call. Only a separate task receipt lets the panel keep tracking it. A
runner's interactive terminal can expose more information than its headless
stream.

## Inputs by runner

This table describes what the adapters can consume. Availability depends on
the actual packets, runtime version and execution mode. The table records
code paths. Live account verification is a separate step.

| Runner ID | Evidence for a separate background task | Command updates while the call is open |
| --- | --- | --- |
| `claude-cli`, `glm-cli` | Task events identify shells, monitors, agents and other work. Status patches and notifications settle them. | Tool calls and results, with task labels while detached |
| `grok-cli` | Recognized launch receipts for shells, monitors and agents. Status responses and reminders can report an end. | Tool calls and results |
| `codex-cli` | Command execution alone gives no detached task ID. Spawned agents have their own events. | Updated command items can carry aggregate output. |
| `agy-cli` | Spawned agents can report a background launch. No separate shell list is inferred. | Shell step output |
| `kimi-cli` | A shell launch header supplies a task ID, description and PID. A task query or stop receipt can report an outcome. | Call and result |
| `opencode-cli` | Subagent launch receipts. No separate shell list is inferred. | Shell state output or metadata |
| `cursor-cli` | Subagent launch receipts. No separate shell list is inferred. | Shell result updates containing stdout |
| `devin-cli`, `hermes-cli`, `openclaw-cli` | The shared ACP adapter recognizes terminal session handles and process status receipts from compatible tools. | Content or raw text on an in-progress terminal tool |
| `dsh-cli`, `custom-cli` | No structured activity in the text plan | Final answer only |

The desktop and a remote computer use the same event translator for a given
plan shape. A placement must already support that plan. Remote execution does
not add local process inspection. The cloud paths differ.

- `claude-cli` feeds live worker events through the same stream translator.
- `codex-cli` can stream command output deltas over the cloud socket. Polling
  and status fallbacks cannot reconstruct those deltas.
- `devin-cli` cloud print mode returns a session reply without the local ACP
  event stream.

See [CLI plans](../dodaios/agent_chat/runner_cli/plans.py),
[stream dispatch](../dodaios/agent_chat/runner_cli/drive.py),
[ACP](../dodaios/agent_runtimes/acp.py) and
[cloud execution](../dodaios/agent_chat/runner_cli/cloud.py).

## Event contract and recovery

- Scope each event to its session and `turn_id`. A top-level `agent_id` in
  the payload of a task snapshot scopes it to the spawning tool's child.
- `tool_call` and `tool_result` share a `call_id`. `tool_output` replaces
  the live preview of an open call. It can include `pid`, `cwd` and a measured
  `progress` percentage. The terminal tracker limits updates to a 4,096-character
  tail at most four times a second per call and filters credential patterns.
  Previews do not advance the chat sequence. The result can carry an integer
  `exit_code`, separate `stderr`, a truncation flag and an explicit timeout
  or cancellation. A merged stream stays merged.
- `background_tasks.tasks` replaces the active list for that scope. Each row
  has `id`, `text` and `kind` (`shell`, `monitor`, `agent` or `task`). Optional
  `call_id` or row-level `agent_id` links a launch to its existing trace entry.
  Count the launch and the task once. A PID is display metadata.
- Optional `ended` entries report a task ID, `status` and optional `exit_code`.
  A missing outcome stays unknown. A launch result alone never proves that a
  detached process succeeded. `background_wait` names work an idle turn awaits.
- Explicit queued, paused and waiting states, reported dependencies and
  output updates travel on task rows. Grouping by parent uses the call path
  so two agents with identical names remain distinct. The interface remembers
  expansion for the last 100 opened panels in memory, never confirmations.
- The turn summary shows reported usage, context and metered charges. It
  does not assign a shared cost or model limit to each process. The working
  directory and permission mode reflect the turn at launch.
- Replay rebuilds history from stored calls, results and snapshots. For a
  running session the server sends the latest open previews after the last
  snapshot page, including on incremental reconnect. Their sequence is zero.
  The store checkpoints up to 128 tails per session in a separate table,
  first on arrival and then at most once per two seconds of continued output
  per cached call. Clean shutdown flushes pending updates. Abrupt termination
  can lose the latest burst. A result, turn closure or clear removes the
  corresponding previews. A closed turn provides no live evidence for
  unresolved work. Only a reattached host can resume an external stream.
  See [recovery tests](../tests/unit/agent_chat/test_activity_recovery.py).

## Actions and verification

Expand a row to inspect available details and copy displayed commands or
output. A linked agent opens in the IDE when the host supplies navigation.
Existing approvals and whole-turn cancellation retain their original scope.
When a local control stream advertises `can_stop`, the user can confirm a
request to stop that task. The server verifies the live session, turn and
active task ID again. An accepted request leaves the task running in the
panel until the provider reports its outcome. No OS process IDs are used
for control. Other streams are read-only. Pause, resume and retry require
a separate supported operation and are unavailable here.

[Stream tests](../tests/unit/agent_chat/test_background_wait.py) and
[terminal tests](../tests/unit/agent_chat/test_terminal_activity.py) use
synthetic packets. Verify a real integration separately with a harmless
command and a background launch on an authorized account. Record the runner
version, transport, emitted IDs, outcome and what survives a reload. Leave
unavailable signals unverified.
