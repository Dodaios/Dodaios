---
status: Accepted
owner: "GVRO"
reviewers: ["Tech Lead", "Security Lead"]
updated_at: "2026-11-28"
feature_size: "L"
ticket: "none"
---

# 0002 — Run the local Devin agent in-process inside the turn container

- **Status:** Accepted
- **Date:** 2026-11-28
- **Deciders:** GVRO (owner) with the agent, during the design walk on 2026-11-28

## Context

By default the Devin CLI runs its local agents in a background daemon shared by every `devin` command, Devin Desktop included. Killing the process Dodaios started would then leave the agent and the commands it started running in the daemon, the failure the runtime docs already record for another runtime.

## Decision drivers

- Spec AC-14 and the NFR: no further edit or command after Stop, background part included, within 5 s.
- Repository rule: nothing outlives the process; runtimes run in a Job Object or a process group.

## Considered options

1. **`--process-model in-process`** — the agent lives in the `devin acp` process Dodaios spawns inside the turn's container; killing the container ends the agent and every command it started.
2. **The shared daemon** — faster start-up and sessions shared with Devin Desktop and the terminal, but Stop cannot reach work that runs in the daemon.

## Decision outcome

**Chosen:** In-process. Stop must be a real stop (AC-14); the start-up cost is paid once per turn and stays outside Dodaios' own 1500 ms budget, which excludes Devin's start-up.

## Consequences

**Positive**
- Stop and app shutdown reuse the existing containment; the only runner change is the Devin Cloud quiet hand-over (ADR-0006), which moves a container instead of killing it.
- Turns of different threads never share an agent process.

**Negative**
- Each turn pays Devin's start-up; there is no warm process (ADR-0004).

**Neutral**
- A session opened in Devin Desktop can still be resumed by id, because Devin keeps its sessions in its own store, not in the daemon.

## Links

- Spec: [spec.md](../spec.md)
- SAD: [sad.md](../sad.md) §4
