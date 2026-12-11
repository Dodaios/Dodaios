# Multi-agent orchestration integration design

## Goal

Make Dodaios' existing durable job system the coordinator for multi-agent work,
with capability-based scheduling, shared task context, progress reporting,
recovery, review, and user approval for consequential actions. Preserve the
current voice pipeline and all working runner integrations.

## Existing foundation

- `dodaios/orchestrator/jobs.py` stores job state and recovery evidence.
- `dodaios/orchestrator/async_tools.py` and `plugins/tool/job_tools.py` expose
  job creation, status, waiting, and stop behavior.
- `agent_chat/runner_cli/plans.py` and `agent_runtimes/acp.py` provide the
  shared contract for registered CLI and ACP runners.
- Workspace orchestration and subagent lifecycle tests already cover important
  dispatch and activity behavior.
- The existing voice path remains the entry surface; orchestration consumes its
  current workspace/task handoff and does not modify voice internals.

## Proposed change

Extend the existing task lifecycle rather than create a second scheduler or job
database. Add capability-based task planning and bounded parallel dispatch over
available runners, recording parent/child dependencies and agent events against
the existing durable jobs. Reuse current permission gates, cancellation,
checkpoint, and recovery mechanisms. Add workspace visibility only where the
current job/activity contracts lack it, and keep runner UI capability-driven
across CLI and ACP implementations.

Existing CLI and ACP integrations remain native runner integrations. A consumer
website's custom MCP feature may let the website call a third-party server; it
does not establish an answer-returning provider interface for Dodaios. Any
automated website workflow must be permitted by that provider's terms and
machine-readable rules. Consumer websites remain visible manual handoffs where
an authorized answer-returning interface is unavailable. Results are not
imported automatically, and no path extracts credentials or reuses cookies.

## Scope and safeguards

- Do not change voice capture, recognition, routing, or synthesis.
- Keep parallelism bounded by available resources and runner capability.
- Persist task, dependency, and event state; recover only from durable evidence.
- Require existing approvals for destructive, sensitive, or external actions.
- Report unavailable providers and unsupported website capabilities as such;
  never synthesize success.
- Do not claim first-party website E2E coverage without user-authorized account
  setup and an observed real execution.

## Verification

Use existing contract and unit coverage as the base. Add focused tests for
capability selection, parallel limits, dependency status, retries/fallbacks,
recovery, event visibility, and authorization gates. Run selected tests and
static gates. Separately record provider E2E evidence for only those real
integrations that can be authorized and exercised in this environment.

## Known constraints

Consumer website MCP features may be account- and availability-dependent and
operate in the opposite direction from a provider adapter. Current consumer
website surfaces do not establish a general-purpose agent runtime API. Provider
status remains `unsupported` for autonomous website execution until a permitted
official interface is verified.
