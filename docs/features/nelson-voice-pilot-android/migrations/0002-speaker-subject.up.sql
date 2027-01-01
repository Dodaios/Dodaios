-- STAGED, not a live migration (ADR 0006). Adapt to the vault and recall
-- migration runners before use. SQLite has no ADD COLUMN IF NOT EXISTS, so the
-- runner must check PRAGMA table_info first to keep replay idempotent.
-- NULL subject_ref = the principal (owner): every existing row, unchanged.

-- vault.db
ALTER TABLE memory ADD COLUMN subject_ref TEXT CHECK (subject_ref IS NULL OR length(subject_ref) BETWEEN 1 AND 64);
CREATE INDEX IF NOT EXISTS memory_by_subject ON memory(subject_ref) WHERE subject_ref IS NOT NULL;

-- recall database (messages log)
ALTER TABLE messages ADD COLUMN speaker_ref TEXT CHECK (speaker_ref IS NULL OR length(speaker_ref) BETWEEN 1 AND 64);
CREATE INDEX IF NOT EXISTS idx_messages_speaker ON messages(speaker_ref) WHERE speaker_ref IS NOT NULL;
