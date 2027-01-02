# Idea backlog

`ideas.md` is the owner's idea backlog. When asked to add, pick, pull or refine an
idea, work here. Entries are written in English, whatever language the idea arrived in.

## Entry format

One `## BL-NNN · <title>` section per idea; the next free number, never reused. File
order is priority: the top entry goes first. Fields, in this order:
- `Status:` exactly one of `Idea`, `SDD done`, `Implemented`.
- `Slug:` the kebab-case feature folder `docs/features/<slug>/` (set at the first SDD stage).
- `Added:` and `Updated:` dates (YYYY-MM-DD). `PR:` numbers of the PRs that carried it.
- `Idea:` the owner's idea in a few sentences; add detail as it sharpens, never invent it.
- `Skipped stages:` an SDD stage skipped by its own N/A rule, with that rule's reason.
- `Log:` one dated line per change of status or scope.

## Statuses

**Idea.** Captured, no SDD stage finished. Anyone may refine the text.

**SDD done.** Every planning stage of the SDD backbone ran for the slug, in order, and
its artifact is in `docs/features/<slug>/`:
1. `specify` (classifies size first: `.size`, `.route`) writes `spec.md`.
2. `clarify` tightens `spec.md`.
3. `ux-flows` writes `ux-flows.md` (features with UI).
4. `design` writes `sad.md` and its ADRs.
5. `sequences` adds the runtime flows to `sad.md` §6.
6. `data-model` writes `data-model.md` and staged migrations (when data changes).
7. `api` writes `contracts/openapi.yaml` (when an API changes).
8. `screens` writes `screens.md` (features with UI).
9. `tasks` writes `tasks/` and `tasks.json`.
10. `plan-tests` writes `test-plan.md`, or the inline `## Test plan` in `spec.md` for XS/S.

A stage counts as done only when it ran or was skipped by the N/A rule of the SDD size
matrix, recorded under `Skipped stages:`. Never skip a stage for time or effort. Set the
status in the PR that lands the artifacts.

**Implemented.** The final status. Every item is true:
1. `implement`, `review` (PASS) and `ship` ran for the slug.
2. The PR is merged on GitHub (normal landing flow, root `AGENTS.md`).
3. The shared checkout's local `main` was fast-forwarded to contain the merge commit.
4. The frontend bundle was rebuilt there when the change touched the frontend (main
   tracks no `dist/`); dependencies were reinstalled there when they changed.
5. Dodaios was restarted (tray or `POST /api/settings/restart-app`) with the owner's
   consent, and the running app answers and shows the feature working.

A merged PR alone is still `SDD done`. A restart ends sessions running inside the app,
so the check and the flip to `Implemented` may happen in the next turn, after the
restart. The flip lands as a small docs PR.

## Working an idea

- "Pick an idea" without an ID: take the top entry not `Implemented` and say which.
- Advance one status at a time; never jump from `Idea` to `Implemented`.
- A status change updates `Updated:`, `PR:` and `Log:` in the same commit.
- Scope changes after `SDD done` go back through the affected SDD stages first.
