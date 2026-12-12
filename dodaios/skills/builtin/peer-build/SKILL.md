---
schema_version: "1"
name: peer-build
version: "1.0.0"
description: >-
  Start a Peers team build: several coding agents on different models plan
  independently, challenge each other, agree on one master plan, build, and
  cross-review until approved.
when_to_use: >-
  Use when the person asks for a Peer Build, Peers team build, cross-model
  plan-challenge-build-review, or explicitly selects this skill from Add or @.
category: meta
tags: [team, peers, peer-build, coding-agents, cross-model, review]
author: builtin
license: Apache-2.0
triggers: []
requires_tools: []
risk_policy:
  default_tier: ask
token_budget_estimate: 800
execution: inline
---

# Peer Build (Peers Team Thread)

Run the task as a **Peers** team thread (`mode: "peers"`): every member plans
alone without seeing the others, they challenge each other's plans and agree on
one master plan, the author of the agreed plan builds it in the repository, and
the other members review the diff until every reviewer approves.

## When to use

- The person explicitly selected `peer-build` (via Add / `@` / `/`) or asked
  for a Peer Build, Peers team, or cross-model plan-challenge-build-review.
- Best when a task benefits from independent competing designs before anyone
  edits code. If the person instead wants one dedicated planner owning a
  versioned step-by-step plan with a separate builder/worker and reviewers, use
  `planner-builder` (`mode: "planner_builder"`).

## Steps

1. **Resolve the folder and brief.** Identify the target project folder (`cwd`)
   and write a clear task brief: the desired outcome, non-obvious context from
   this chat (errors, prior decisions, file paths), and only real or
   person-set limits. Do not invent extra git brakes.
2. **Seats (only if needed).** Omit `seats` to let Dodaios pick the default
   ready cross-model team (up to three different model families). Only call
   `team_thread` with `action: "seats"` first when the person asked for
   specific providers, models, effort levels, or team size, or when you need to
   verify what is connected.
3. **Start the team thread.** Call `delegate` with:
   - `target: "team_thread"`
   - `task`: the full brief
   - `options`: `{"mode": "peers", "cwd": "<project folder>", "title": "<short title>"}`
     (plus `seats` only if the person specified them)
   Alternatively call `team_thread` with `action: "start"`, `mode: "peers"`,
   `task`, `cwd`, and optional `seats` and `title`.
4. **Track until done.** Starting returns a `team_id` and `job_id`. The team
   runs in the background — check progress with `job_status`, `await_jobs`, or
   `team_thread` (`action: "status"`, `team_id`). Never claim the work is done
   before the team thread finishes.
5. **Relay pauses cleanly.** If the thread pauses on a plan disagreement,
   review limit, or bound, summarize the open points for the person and pass
   their decision back with `team_thread` (`action: "answer"`, `team_id`,
   `text`) or `accept` / `resume` as requested.
