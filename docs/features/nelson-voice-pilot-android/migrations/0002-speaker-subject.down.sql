-- STAGED rollback (ADR 0006). A member's rows must never fall back to NULL,
-- because NULL means the owner. Export them for the owner first, then delete.
-- Requires SQLite 3.35+ for DROP COLUMN.

-- vault.db
DELETE FROM memory WHERE subject_ref IS NOT NULL;
DROP INDEX IF EXISTS memory_by_subject;
ALTER TABLE memory DROP COLUMN subject_ref;

-- recall database (messages log; FTS rows follow through the existing delete trigger)
DELETE FROM messages WHERE speaker_ref IS NOT NULL;
DROP INDEX IF EXISTS idx_messages_speaker;
ALTER TABLE messages DROP COLUMN speaker_ref;
