# Devin data model audit — 2026-11-28

## Source and convention

- Base: `fork/main` at `5f8d876d9`, including `agent_chat_provider_conversations`.
- `dodaios/agent_chat/store.py` uses SQLite, inline `_SCHEMA` with `CREATE TABLE IF NOT EXISTS`, `TEXT` identifiers, integer millisecond times, and application-managed deletion of session-scoped rows. It has no chat-store migration directory or foreign-key enforcement.
- The new tables are `devin_thread_state` for any coding thread and `devin_folder_trust` for the current digest of a folder's project Devin settings. `agent_chat_thread_owners.state` cannot cover ordinary coding threads.

## Staged SQL

| Up | Down | Result |
|---|---|---|
| `migrations/01_create_devin_thread_state.up.sql` | `migrations/01_create_devin_thread_state.down.sql` | Per-thread mode, cloud link, confirmed end, history choice and accepted git-check digest. |
| `migrations/02_create_devin_folder_trust.up.sql` | `migrations/02_create_devin_folder_trust.down.sql` | Per-folder settings digest trust. |

The SQL is staged in this feature folder. It is **not** in a live migration tree and has not run against the person's database. At implementation, add these `CREATE TABLE` statements to the chat store's inline `_SCHEMA`; there is no sequence number to reserve. Add application-managed removal of `devin_thread_state` when a chat session is deleted. Do not add the generic parked-work boot rehydration for Devin.

## Checks and drift

- The only queries shown by §6 are lookups by `session_id` and `folder_key`; both are primary keys. No secondary or foreign-key index is needed.
- Each staged `CREATE TABLE` has a matching `DROP TABLE`. The up files are idempotent. There are no seeds, backfills or changes to existing columns.
- `agent_chat_provider_conversations` is an existing prerequisite on `fork/main`; its `(session_id, provider)` key matches separate Devin and Devin Cloud conversations. No schema drift was found for that referenced table. The two new tables have no domain implementation yet, so field-to-column drift is not applicable until implementation.
- The implementation gate must exercise an old SQLite chat database, new table creation, deleting a thread, rechecking a changed settings digest, a stopped cloud session with no confirmed end, and a later confirmed end.
- API derivation found that a send-anyway decision about repository warnings needs to survive until the message is sent. `cloud_git_consent_digest` records only the accepted read-only check and is consumed on starting a new cloud session. Recheck it immediately before the prompt; a changed git state asks again.
