CREATE TABLE IF NOT EXISTS devin_folder_trust (
    folder_key       TEXT PRIMARY KEY,
    settings_digest  TEXT NOT NULL,
    trusted_ms       INTEGER NOT NULL
);
