# The ACP client

Antigravity and Devin coding threads run over the
[Agent Client Protocol](https://agentclientprotocol.com) (JSON-RPC 2.0 over
stdio): `agy acp` and `devin acp`. An upstream update keeps working as long as
the protocol does; capabilities are read from the `initialize` answer, not from
version strings.

`dodaios/agent_runtimes/acp.py` is the transport-free client for one turn:
`initialize` → `session/load` or `session/new` → `session/prompt`, translating
`session/update` notifications into agent-chat events (`text_delta`,
`assistant_text`, `reasoning`, `tool_call`, `tool_result`, `usage_delta`) and
answering `session/request_permission` from the chat's approval card. History
replayed during `session/load` is swallowed because the chat already shows it.

The chat's stance decides on a permission request: Bypass allows every one
without a card, an organisation's own rules included, Ask shows the card, Plan
refuses. Only a call that would send a key is refused in Bypass. After "Always
allow" on the card the agent hears "always", except for a connected tool that does
more than read: that answer is kept here for the turn, so a payment or a first
message to somebody still asks.

For a thread it sets the access mode and the model before the prompt
(`session/set_mode`, `session/set_config_option`), and it also passes on
sub-agents (`subagent_started`, `subagent_finished`), the agent's to-do list and
the command list the agent reports.

| Piece | File |
|---|---|
| The client | `dodaios/agent_runtimes/acp.py` |
| Antigravity and Devin planners | `dodaios/agent_chat/runner_cli/agy.py`, `devin.py` |
| Process, cancel, stall watchdog | `dodaios/agent_chat/runner_cli/drive.py` |
| Why a provider refused a call, in plain words | `dodaios/agent_runtimes/provider_errors.py` |
| Tests, with a scripted agent | `tests/unit/agent_runtimes/`, `tests/fakes/fake_acp_agent.py` |

## External agent runtimes were removed

Named agents could once run on Hermes or OpenClaw instead of Dodaios' own loop.
Named agents left the product on 2026-11-11, the assistant never used those
runtimes, and in December 2026 their drivers, setup, model gateway, API and CI
lane were removed.

What an older install stored stays readable: an archived agent and its chats
open as before (a chat that goes on starts a fresh conversation on its own
provider), and past costs keep their figures (`dodaios/costs/model.py`).
Runtime files the earlier versions installed stay on disk and may be deleted by
hand: the `agent_runtimes` folder in the app's per-user data folder.
