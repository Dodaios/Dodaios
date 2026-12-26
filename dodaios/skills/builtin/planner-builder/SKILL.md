---
schema_version: "1"
name: planner-builder
version: "1.0.0"
description: >-
  Start a Planner & Builder (planner-worker) team build: one planner owns a
  living step-by-step plan, one builder implements each step, and reviewers
  verify every step and the final diff.
when_to_use: >-
  Use when the person asks for a Planner & Builder or Planner-Worker build, a
  structured step-by-step team build with separate planner, builder/worker, and
  reviewer roles, or explicitly selects this skill from Add or @.
category: meta
tags: [team, planner, builder, worker, planner-builder, planner-worker, coding-agents]
author: builtin
license: Apache-2.0
triggers: []
requires_tools: []
risk_policy:
  default_tier: ask
token_budget_estimate: 850
execution: inline
---

# Planner & Builder (Planner-Worker Team Thread)

Run the task as a **Planner and builder** team thread
(`mode: "planner_builder"`): one **planner** owns a versioned, step-by-step
plan (each step with a title, goal, and `done_when` check), one **builder**
(worker) implements the plan one step at a time, and the **reviewers** verify
the plan, each step's diff against its `done_when`, and the final change. If a
step is blocked, the planner revises the plan and work continues from the first
unaccepted step.

## When to use

- The person explicitly selected `planner-builder` (via Add / `@` / `/`) or
  asked for a Planner-Worker build, Planner & Builder team, or structured
  role-separated planning, building, and step-by-step review.
- Best for multi-step features or migrations where one strong planner should
  steer execution while a builder executes step by step under review. If the
  person wants every member to draft and challenge competing plans first, use
  `peer-build` (`mode: "peers"`).

## Steps

1. **Resolve the folder and brief.** Identify the target project folder (`cwd`)
   and write a clear task brief: the desired outcome, non-obvious context from
   this chat (errors, prior decisions, file paths), and only real or
   person-set limits. Do not invent extra git brakes.
2. **Seats and roles.** A team needs two to eight members with exactly one
   `planner` and one `builder` (any further members are `reviewer`; with two
   members the builder reviews the plan and the planner reviews each step).
   - Omit `seats` to use the default ready cross-model team (position 1 =
     `planner`, position 2 = `builder`, remaining seats = `reviewer`).
   - If the person named specific providers, models, effort levels, or who
     should plan vs. build/review, call `team_thread` with `action: "seats"`
     first to get valid seat ids, then pass `seats` with explicit `role` values
     (`"planner"`, `"builder"`, `"reviewer"`).
3. **Start the team thread.** Call `delegate` with:
   - `target: "team_thread"`
   - `task`: the full brief
   - `options`: `{"mode": "planner_builder", "cwd": "<project folder>", "title": "<short title>"}`
     (plus `seats` when specified)
   Alternatively call `team_thread` with `action: "start"`,
   `mode: "planner_builder"`, `task`, `cwd`, and optional `seats` and `title`.
4. **Track until done.** Starting returns a `team_id` and `job_id`. The team
   runs in the background — check progress with `job_status`, `await_jobs`, or
   `team_thread` (`action: "status"`, `team_id`). Never claim the work is done
   before the team thread finishes.
5. **Relay pauses cleanly.** If the thread pauses on a plan objection, review
   limit, or bound, summarize the open points for the person and pass their
   decision back with `team_thread` (`action: "answer"`, `team_id`, `text`) or
   `accept` / `resume` as requested.
