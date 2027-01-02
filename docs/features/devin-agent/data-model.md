---
status: Draft
owner: "Backend Lead"
reviewers: ["Tech Lead", "Security Lead"]
updated_at: "2026-11-28"
feature_size: "L"
---

# Data model — devin-agent

The chat store is SQLite. `dodaios/agent_chat/store.py` creates tables from its inline `_SCHEMA` and upgrades old columns in `_migrate()`. It has no numbered migration tree. The SQL pairs under `migrations/` are staged design artifacts: implementation adds their `CREATE TABLE` statements to `_SCHEMA`, adds deletion handling to `delete_session()`, and verifies an old database opens with both tables. Nothing in this stage changes a live database.

The two new aggregates are a coding thread's Devin state and a folder's trusted Devin settings. Existing `agent_chat_sessions` owns the thread, and `agent_chat_provider_conversations` (present on `fork/main`) keeps separate native conversation ids for Devin and Devin Cloud. The new state row applies to any coding thread; `agent_chat_thread_owners.state` applies only to owned threads and cannot hold this feature's shared state.

## ER diagram

```mermaid
erDiagram
    agent_chat_sessions ||--o| devin_thread_state : has
    agent_chat_sessions ||--o{ agent_chat_provider_conversations : keeps

    agent_chat_sessions {
        TEXT session_id PK
    }
    agent_chat_provider_conversations {
        TEXT session_id PK
        TEXT provider PK
        TEXT vendor_session
        TEXT account_id
    }
    devin_thread_state {
        TEXT session_id PK
        TEXT mode
        TEXT cloud_session_id
        TEXT cloud_url
        INTEGER cloud_end_confirmed_ms
        TEXT history_choice
        INTEGER history_decided_through_seq
        TEXT cloud_git_consent_digest
        INTEGER updated_ms
    }
    devin_folder_trust {
        TEXT folder_key PK
        TEXT settings_digest
        INTEGER trusted_ms
    }
```

These are logical relationships. The chat store's tables do not declare foreign keys or enable SQLite foreign-key enforcement, so implementation deletes the Devin thread row with the chat session, as it already does for other session-scoped rows.

## Entities

### `devin_thread_state`

**Aggregate root:** `agent_chat_sessions`. One row per coding thread that has used Devin. The row is created on the first Devin setting or send; absence means Ask mode, no cloud session and no history choice.

| Column | SQLite type | Constraints | Purpose |
|---|---|---|---|
| `session_id` | `TEXT` | primary key | Existing chat session id. |
| `mode` | `TEXT` | not null, default `ask` | Devin mode shared by the local and cloud entries. If no longer offered, the application falls back to Ask and tells the person. |
| `cloud_session_id` | `TEXT` | not null, default empty | Devin's cloud work unit id, distinct from the ACP conversation id in `agent_chat_provider_conversations`. |
| `cloud_url` | `TEXT` | not null, default empty | Link shown after a quiet turn, Stop or restart; validate before opening. |
| `cloud_end_confirmed_ms` | `INTEGER` | not null, default `0` | `0` means no confirmed end. A positive value records Devin's confirmation, never a local assumption. |
| `history_choice` | `TEXT` | not null, default empty | `send` or `omit` for earlier local turns; empty means no choice. |
| `history_decided_through_seq` | `INTEGER` | not null, default `0` | Latest thread event covered by that choice. A later local turn prompts again. |
| `cloud_git_consent_digest` | `TEXT` | not null, default empty | Digest of the read-only repository check that the person accepted for the next new cloud session. Empty means none accepted. |
| `updated_ms` | `INTEGER` | not null | Application time in milliseconds, matching the chat store. |

**Access patterns:** Look up by `session_id` before a Devin send, mode change, thread reopen and Stop. The primary key serves each query. When a new cloud session starts, store its id and link and reset `cloud_end_confirmed_ms` to `0` in the same update. A nonempty cloud id with no confirmed end blocks a second cloud session and directs the next message to the existing one. Do not persist prompt text, local file contents or credentials in this row.

The cloud git consent digest hashes the normalized folder and the warning-producing git facts (remote, branch, tracked/untracked dirt and upstream comparison), never file contents. Record it only after an explicit send-anyway answer. Recompute just before the cloud prompt; a changed digest requires a new answer. Clear it after that new session starts. The existing history choice remains independent so it can be reused until new local turns arrive.

### `devin_folder_trust`

**Aggregate root:** the normalized local folder, independent of any one thread. Trust is for the settings at their current content digest, not for all future contents of that folder.

| Column | SQLite type | Constraints | Purpose |
|---|---|---|---|
| `folder_key` | `TEXT` | primary key | SHA-256 of the resolved absolute folder path, with platform path normalization; no raw folder path stored. |
| `settings_digest` | `TEXT` | not null | SHA-256 of the supported project Devin settings filenames and bytes. |
| `trusted_ms` | `INTEGER` | not null | Time the person trusted that digest. |

**Access patterns:** Compute `folder_key` and the current settings digest before every local Devin turn. Look up by primary key. A missing row or changed digest requires the trust dialog before the CLI starts. Cancelling does not write a row. Acceptance upserts the digest and time. Devin Cloud does not use this table.

### Reused chat tables

- `agent_chat_provider_conversations(session_id, provider, vendor_session, account_id)` keeps one native ACP conversation per Devin entry. The pair `(session_id, provider)` is its primary key on `fork/main`.
- `agent_chat_events(session_id, seq, ...)` supplies the event sequence used to detect new local turns. No duplicate transcript is stored in Devin state.
- `agent_chat_sessions(session_id, ...)` owns the coding thread. Its deletion must remove `devin_thread_state`.

## Indexes

| Index | Columns | Query it serves |
|---|---|---|
| `sqlite_autoindex_devin_thread_state_1` | `session_id` | Primary-key lookup by thread before send, Stop and reopen (§6 US-03 to US-06). |
| `sqlite_autoindex_devin_folder_trust_1` | `folder_key` | Primary-key lookup before a local Devin turn (§6 US-02, AC-12d). |

No secondary index is justified by the runtime flows. No foreign keys are declared, matching the existing chat store; therefore no FK index is missing.

## Test fixtures

- Add chat-store test fixtures for one thread state with a live cloud link, one with a confirmed end, and one folder trust digest. These are local test builders, never migration seeds.
- Exercise an existing SQLite file that predates both tables and verify `_SCHEMA` creates them on open. Verify deleting a chat session removes its Devin state, and that changing a settings digest asks for trust again.
