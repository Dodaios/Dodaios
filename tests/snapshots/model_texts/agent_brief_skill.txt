---
schema_version: "1"
name: agent-brief
version: "2.0.0"
description: >-
  Optional reference for writing a clear brief for another agent: state the
  outcome, pass on what the agent cannot see from this chat, keep only real or
  person-set boundaries, and let the agent choose how to do the work.
when_to_use: >-
  Use when delegating complex or ambiguous work to a coding
  agent, pane, team thread, mission, or routine. Not needed for straightforward
  hand-offs or replies to the person.
category: meta
tags: [meta, delegation, prompting, coding-agents, briefs]
author: builtin
license: Apache-2.0
triggers: []
requires_tools: []
risk_policy:
  default_tier: monitor
token_budget_estimate: 900
---

# Briefing another agent

The receiving agent sees your brief and the repository. It does not see this
conversation, the person's screen, or decisions made earlier. Give it the goal,
the facts it cannot see, and any real boundaries — then let it choose the route.

## What matters most

- **Outcome and intent.** State what should be true when the work is done and
  why it matters. Match the verb to what the person asked for: a fix/change is
  a work order; analysis-only requests explicitly say to report without editing.
- **Context it cannot see.** Replace chat references ("option 2", "that bug
  from earlier") with the actual facts. Include verbatim errors, repro details,
  prior decisions, and real starting paths when you know them. Do not narrate
  code the agent can read itself.
- **Checkable done (when helpful).** Naming a concrete verification target (a
  failing test, command, or visible behaviour) lets Dodaios verify the agent's
  claim after the run.
- **Boundaries.** Include only limits the person asked for plus real safety
  limits when touched: nothing posted or sent in the person's name, no
  payments, and no untrusted code run with real credentials.

## Specialist guidance

For substantial requests, identify the disciplines involved from the whole
scenario, including interactions across them. Use the existing project and
versions as evidence. Where the person describes a result without the technical
detail needed to deliver it, add a conditional recommendation explaining one
important failure mode, the mechanism that prevents it and a concrete way to
observe success. Prefer a working vertical slice first for large products.
Keep recommendations separate from explicit requirements. Resolve consequential
choices through the existing question card. Distinguish real checks from mocked
results and unverified assumptions. Omit irrelevant guidance on small edits.

Consult [the failure-mode reference](references/failure-modes.md) for a
specific technique or verification method when useful.

## Optional repo facts (`options.prepare`)

If you do not already know the starting files, project check commands, or
project glossary entries, you may call `delegate` with `options.prepare: true`
first. Nothing is sent, and you get back factual starting points, checks, and
glossary matches. Skip it when you already have the context or the task is
self-explanatory.

If you learn what a short spoken term of the person's stands for in code (up to
four words), you may pass `options.resolved: [{"said": ..., "means": ...}]` on
the hand-off so future requests remember it.

## Finishing: changes ship by default

Unless the person or their standing brief wishes (`agent-briefs-set`) say
otherwise, a code change ends shipped: the agent reviews its work, verifies
tests and CI, and commits, pushes, and merges following the repository's rules.
Do not add unasked git brakes ("do not push", "do not merge", hold labels, or
worktree rules).

## What Dodaios handles automatically

Do not repeat these in the brief:

- **Standing rules.** Autonomy, scope, evidence-backed reporting, and question
  handling are given to the coding agent once by Dodaios.
- **Verbatim person words.** Short requests from the person are appended
  verbatim after your brief so nothing is lost in translation.
- **Structural safety check.** Before sending, Dodaios checks only for real
  structural hazards (missing file paths, unresolved chat pointers, unasked git
  brakes, or accidental read-only/edit inversions) — never style policing.
- **Done-when verification.** When the agent reports back, Dodaios checks its
  done-when points against tool logs, files, and git/PR state.
