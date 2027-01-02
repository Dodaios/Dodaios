# Direct lighting commands

An opted-in lighting shortcut runs in the chat service before provider selection,
CLI startup, attachment processing or a model call. It works in a new or existing
coding, assistant or society chat regardless of the selected model. It uses the
Home Assistant connection saved in Plugins on the machine hosting Dodaios.
It does not use a shell, a cloud model or an external skill installation.

## Configure

Connect Home Assistant in Plugins first. The optional `[home_lights]` config
section registers exact phrases in any language. It is disabled and empty by
default. Enabling a phrase explicitly authorizes that phrase's light action:

```toml
[home_lights]
enabled = true

[home_lights.commands."turn off the bedroom light"]
entity_id = "light.bedroom"
action = "off"

[home_lights.commands."turn on the bedroom light"]
entity_id = "light.bedroom"
action = "on"
```

Use the actual entity ID from Home Assistant. Register each desired wording;
no substring matching or model-based intent inference runs. Matching ignores
case, accents, surrounding/repeated whitespace and final periods/exclamation
marks. Questions, quoted commands, multiline instructions and unregistered
compound/negative/deferred instructions do not match these examples. Conflicting
normalized phrases are rejected. At most 128 phrases of 256 characters are
accepted. Automated config edits must use `core.config_writer`.

Changing `enabled` to `false` or removing a phrase revokes future and queued
commands. The normal agent path remains available for other messages.

## Boundaries

- Only direct user messages qualify. Attachments, tool selections, delegated
  messages, routines, background continuations and native goals use their normal
  path. Plain text-only chats and plan/read-only turns cannot use this shortcut.
  Society agents restricted to a sandbox cannot execute these host actions.
- Only `light.*` entities and explicit `on`/`off` actions are valid. There is no
  toggle, area/group expansion, arbitrary service, shell command or lock action.
- The existing Home Assistant tool's approval policy remains unchanged. The
  shortcut's separate authorization is the enabled, exact phrase mapping plus
  the person's direct request in an unrestricted chat.
- A matched command never falls back to a model after attempting Home Assistant.
  It sends one service POST, with no discovery or preflight request. A connection
  pool is created lazily and reused. Commands are serialized across chats;
  cancellation and current authorization are checked again before execution.
- The request has a four-second budget and is not retried. Cancellation or a
  timeout cannot prove that a physical action did not happen.
- A returned state for the exact entity backs an on/off confirmation. An empty
  changed-state list only backs “command accepted, state not confirmed”; an
  unavailable or contradictory state is reported as unconfirmed.
- The timeline persists the message, local runner, tool call/result and final
  answer with zero model usage. Transport errors, credentials and response bodies
  are not copied into the chat. Logs record turn ID, outcome and duration.
- This change handles typed chat submissions, including dictated composer text.
  The separate live voice-call pipeline is outside this change.

## Verification

`tests/unit/agent_chat/test_home_light_shortcuts.py` drives the actual chat send
lifecycle and native connector with an in-memory chat store and simulated HTTP.
It checks single-request execution, no model calls, normal-message fallback,
restricted sources, honest responses, serialization, revocation and cancellation.
The send characterization, service, runner parity, cancellation and connector
suites cover the shared behavior. These checks do not establish physical-device
latency or hardware validation. No real light is switched by the tests.
