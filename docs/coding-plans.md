# Delegating independent coding tasks

In the lead chat, give one change request and the project's acceptance criteria.
For example, ask the lead to add an export endpoint and its settings panel, then
have a separate session check both. The lead can choose the division of work or
follow named model choices. A joint discussion still uses a team thread. A small
change still goes to one coding thread.

## What to expect

The lead proposes a single `delegate` call with target `coding_agent` and a
top-level `tasks` list. The plan uses the existing ask tier. It needs a direct
user chat turn and a Git project root. A worker cannot pass a plan through the
ordinary workspace creation tool. The example uses automatic runner selection.
Each task can also specify `cli`, `model`, `effort`, and `speed`.

```json
{
  "target": "coding_agent",
  "task": "Add the export endpoint and settings panel.",
  "completion_criteria": "Both the API tests and the settings tests pass.",
  "tasks": [
    {"id": "api", "task": "Implement and test the endpoint.", "owns": ["api", "tests/api"]},
    {"id": "ui", "task": "Add the panel using the agreed API.", "owns": ["ui"]},
    {"id": "contract", "task": "Check the response shape against the UI.", "after": ["api", "ui"]},
    {"id": "review", "task": "Check the combined diff and run both test suites."}
  ]
}
```

- A plan has two to eight sessions including the final reviewer. Up to four run
  concurrently. Cycles, missing prerequisites, overlapping ownership and
  unavailable targets are rejected before starting a session.
- The scheduler pins committed HEAD. Uncommitted files in the original folder
  are excluded. Each task gets a fresh worktree, without automatic project
  setup scripts. Install missing dependencies in the relevant worktree as needed.
- A writer commits on its own branch. Paths are literal, repository-relative
  files or directories. An empty ownership list means inspection only. Git
  checks the committed diff and clean state at handoff. This is a result check,
  not a filesystem sandbox. Runtime permissions still apply.
- Dependencies receive the recorded commits and bounded reports of their
  prerequisites. Combining distinct heads uses Git's `merge-tree --write-tree`
  and `commit-tree`. A failure blocks the affected paths through the plan.
  Independent tasks can finish. No source branch is switched, pushed or merged.
- Review always depends on all earlier tasks. A blocking finding, missing
  verdict, dirty checkout or missing recorded passing test after code changes
  prevents success. Local review does not certify external CI or user acceptance.
  The result identifies the local integration branch and exact commit.
- Use `job_status` with the returned ID and `full=true` to see task states,
  branches, session links and the saved result. Use `job_stop` on that ID to
  cancel the plan. Waiting for one child never requires polling a model.
  An interrupted coordinator does not start paid work again after restart.
  Inspect the saved task records and branches before issuing another plan.

Plans use the shared coding runner catalog and agent-chat turn path, including
compatible ACP runtimes. Terminal-only runners and modes that only allow
unrestricted execution are refused. A runner that supplies no test tool events
cannot provide the combined test evidence. For an image-specific request use
a single handoff with selected image references.
