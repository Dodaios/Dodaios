# ADR 0006 — Per-speaker memory is a subject column on the existing stores

Status: Accepted (design baseline only; pending owner/security review before implementation or release)
Date: 2026-12-31

## Context and drivers

Clarify (spec §8) changed what a voice match does: it now selects the matched speaker's personal memory inside the current authenticated session. The fork's memory has one subject today. `Dodaios.md` holds the owner's profile and the assistant's persona, the vault `memory` table holds the owner's facts (its `scope` column is a context filter: `global`, `work`, `private`), and the FTS `messages` log holds every turn. Notes about other people are facts *about* them, written from the owner's point of view, not their own memory. Drivers: no regression for the owner, no second memory stack, no work on the boot path, and no way for one speaker's turn to read another speaker's memory.

## Considered options

- Chosen: add a nullable subject reference to the vault `memory` rows and to `messages`. `NULL` means the principal (the owner), which is every existing row, so nothing migrates and the owner's behaviour is unchanged. A non-null value is an opaque voice-profile `subject_ref` for one household member. The selection rule lives in one place, the recall/profile selection in `dodaios/memory/vault/runtime.py`, and is applied per turn from the turn-bound identification result.
- Rejected: a separate workspace (own `Dodaios.md`, vault and recall DB) per speaker. Strongest isolation, but it duplicates the curator, learning loops and stores, and multiplies open connections.
- Rejected: reusing `scope` (for example `speaker:<id>`). `scope` is orthogonal to subject, since a member's memory can also be work or private, and `SCOPES` is a closed tuple the UI and export already rely on.
- Rejected: reusing people notes as the member's memory. Those notes are the owner's view of that person and must stay visible to the owner. Merging them would let the member's turns read what the owner wrote about them.

## Decision outcome

Selection per turn (speaker identification enabled):

| Turn | Personal memory used | Written with |
|---|---|---|
| Typed in the authenticated session, or voice matched to the owner | rows with subject `NULL` (today's behaviour) | `NULL` |
| Voice matched to household member M | rows with subject `M` only | `M` |
| Voice unknown, ambiguous or unavailable | none; persona and non-personal tools only | not written to personal memory |

With identification disabled, every turn is the first row, exactly as today. The assistant persona section of `Dodaios.md` is not personal memory and is always used. The owner's profile section and people notes count as the owner's personal memory. On a speaker change inside one voice thread, prior turns from a different subject are left out of the prompt history for the new turn. Erasing a voice profile (by the owner, or by the member saying the erase-my-voice command) deletes only the voiceprint. The member's rows stay, unreachable by voice, and the owner can review and delete them in the memory view, filtered by subject.

## Consequences

The owner keeps full behaviour, and only voice turns change when the feature is on. One filter point keeps the rule testable. A convincing replay or imitation of a member's voice reaches that member's memory inside the owner's session, a risk the owner accepted in clarify; it never reaches protected operations, secrets, settings or another principal. Curator and learning writers must carry the turn's subject; any writer that cannot must write nothing personal for member or unknown turns (fail closed). Export and backup include the subject column, and the restore rules for voice tombstones are unchanged.

## Verification

AC-05, AC-06 and AC-07 in the [spec](../spec.md); `test_session_isolation` and `test_speaker_memory_partition` in the [test plan](../test-plan.md). Review against the actual vault and recall symbols before code. No implementation is implied by this ADR.
