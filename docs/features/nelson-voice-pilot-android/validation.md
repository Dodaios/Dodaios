# Design validation and limitations

Status: draft design, not implemented. Baseline c0e60a502afcdd164b1df377075f9d6bb9150f58; reference b17508f0b3a995313b14b2f9684f09e6c69dfcac. Prepared via selective repository inspection and SDD skill-guided requirements, architecture, ADR, data/API/UX, task and test planning. No separate subagents, local checkout, app build, test execution, real device, license audit or independent code review performed. Repository-native landing scripts cannot be executed through the GitHub connector. Publication is docs-only on a dedicated branch. Do not treat draft decisions as authorization to collect voices, enable accessibility, pair devices or deploy.

Design review passes: product scope (preserve existing systems), security (voice hint vs authority, separate grants, fresh action approvals), failure analysis (uncertainty, cancellation, rollback), QA (AC-to-test/task mapping), operability (optional startup, no production evidence). Remaining: validate exact symbols/current branch, schema migration compatibility, OpenAPI and Mermaid lint, model notices, physical-device and consented speaker metrics; independent review after implementation. See [tasks](tasks.json).

## Local review on 2026-12-31

Rebased onto `main` 55b78c96a6 and checked in a local checkout:

- Every repository path cited by `survey.md` and the tasks exists on that `main`, and no
  commit touched those areas between the draft baseline and it.
- Staged migration: `up`, `down`, `up` runs on SQLite with foreign keys on. The `up` step
  now creates `nelson_voice_revocation` only if missing, because `down` keeps the
  tombstones on purpose and a second `up` failed on the existing table.
- OpenAPI: structurally valid under Redocly's recommended rules after adding `servers`
  and a `summary` per operation, as `devin-agent` does; only the `license` warning remains.
- Mermaid: all 17 blocks parse with the frontend's mermaid 11.17.2. One `sad.md` message
  used `;`, which mermaid reads as a statement separator.
- `tasks.json`: 26 tasks, no dangling dependency, every AC-01 to AC-26 mapped to a task.

Still not done: clarify pass, independent review, model license audit, measurements.
