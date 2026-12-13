---
status: Accepted
date: 2026-12-12
---

# ADR 0001: Extend the one native tool, open a WebSocket per action, decide risk per call

## Context

Registries, traces, repairs, logs, dashboards and backups exist only on Home
Assistant's WebSocket API; history, logbook, services, templates and config
objects are on REST. The tool must stay cheap in the model's tool list and keep
writes behind the ask gate while reads stay frictionless.

## Options

1. Several tools (`home_assistant_read`, `home_assistant_admin`, ...).
2. One tool, persistent WebSocket client kept alive across turns.
3. One tool, a short-lived WebSocket per action, per-call risk tier.

## Decision

Option 3. One `action` enum keeps the model-facing schema compact and the
existing entry point unchanged. A connection per action adds one handshake
(milliseconds on a home network) but needs no background task, no reconnect logic
and nothing on the boot path. `risk_tier_for_args` is the established mechanism
(Gmail, Drive, Calendar) for mixed read/write tools.

## Consequences

- Reads no longer prompt; every write still does.
- A future subscription feature (live events) would need its own design.
- The skill must list the new actions as "available now".
