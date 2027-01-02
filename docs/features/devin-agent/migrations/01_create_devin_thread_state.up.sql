CREATE TABLE IF NOT EXISTS devin_thread_state (
    session_id                   TEXT PRIMARY KEY,
    mode                         TEXT NOT NULL DEFAULT 'ask',
    cloud_session_id             TEXT NOT NULL DEFAULT '',
    cloud_url                    TEXT NOT NULL DEFAULT '',
    cloud_end_confirmed_ms       INTEGER NOT NULL DEFAULT 0,
    history_choice               TEXT NOT NULL DEFAULT '',
    history_decided_through_seq  INTEGER NOT NULL DEFAULT 0,
    cloud_git_consent_digest     TEXT NOT NULL DEFAULT '',
    updated_ms                   INTEGER NOT NULL
);
