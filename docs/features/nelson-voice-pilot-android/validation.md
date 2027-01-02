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

## Design revisit after clarify, 2026-12-31

Based on `main` 6288430ae3. Two further owner answers (spec §8): an unrecognized voice turn uses no personal memory, the owner's included, and "erase my voice" deletes the voiceprint only.

- New [ADR 0006](adr/0006-per-speaker-memory.md): per-speaker memory as a nullable subject column on the existing vault `memory` and recall `messages` tables; NULL keeps today's owner behaviour.
- `sad.md` §5, §6 (F1, F2, F3, F4, F5), §8, §9 and §11, `data-model.md`, `ux-flows.md`, `screens.md` (SCR-05, new SCR-09), `threat-model.md` and the glossary follow the clarify decisions.
- Staged `migrations/0002-speaker-subject.*`: `up`, `down`, `up` runs on SQLite 3.45.1 against the real vault `memory` and recall schemas. An empty subject is rejected, and `down` deletes member rows (the FTS index follows) instead of turning them into owner rows.
- OpenAPI: added `GET /api/nelson/native/devices` and the optional `subject` filter on the existing `/api/memory/vault/items`; Redocly recommended rules pass with only the `license` warning.
- Mermaid: all 17 blocks parse with the frontend's mermaid 11.17.2.
- Tasks: new T27 (erase-my-voice command), T06 rewritten for the memory partition, DoDs of T03, T07, T09, T11, T12, T15, T20 and T22 updated. 27 tasks, no dangling dependency, every AC mapped. The AC quotes in the task files and the test-plan oracles were regenerated from the spec, and the test plan gained `test_erase_my_voice_command` and `test_speaker_memory_partition`.

Still not done: independent review, model license audit, the four deferred §8 questions, measurements.

## Deferred questions answered, 2026-12-31

The owner answered the four questions clarify had deferred (spec §8): identification covers desktop mic, phone press-to-talk and Pilot voice, all compared on the desktop; the threshold is a release gate over every supported locale, with an enrollment closeness check; allowlists ship in code and can only be narrowed, and typing then Enter is a send; the phone reaches the desktop only on the local network with a QR-pinned certificate. A derived design default (each phone is assigned a subject at pairing) is marked for review.

- Spec AC-04, AC-07, AC-09, AC-12, AC-15, AC-19, AC-21, AC-22, NFR-03 and NFR-07, `sad.md` §6 F4/F5, §7 and §8, `data-model.md`, migration 0001 (`subject_ref` on the device grant), OpenAPI (`subject`, `certificate_sha256`), threat model and 9 task DoDs updated; task AC quotes and test-plan oracles regenerated.
- Migration 0001 `up`, `down`, `up` replays; Redocly recommended rules pass with only the `license` warning; all 17 mermaid blocks parse; 27 tasks, no dangling dependency, every AC mapped.

Still not done: independent review, model license audit, measurements.
