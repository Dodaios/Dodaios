-- STAGED, not a live migration. Adapt to repository migration runner before use.
PRAGMA foreign_keys = ON;
CREATE TABLE nelson_voice_profile (
 id TEXT PRIMARY KEY NOT NULL, scope_id TEXT NOT NULL, subject_ref TEXT NOT NULL,
 model_version TEXT NOT NULL, consent_version TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>=1),
 state TEXT NOT NULL CHECK(state IN ('ACTIVE','REVOKED')), created_ms INTEGER NOT NULL,
 revoked_ms INTEGER, CHECK((state='ACTIVE' AND revoked_ms IS NULL) OR (state='REVOKED' AND revoked_ms IS NOT NULL AND revoked_ms>=created_ms))
);
CREATE UNIQUE INDEX nelson_voice_active ON nelson_voice_profile(scope_id,subject_ref,model_version) WHERE state='ACTIVE';
CREATE TABLE nelson_voice_template (
 profile_id TEXT PRIMARY KEY NOT NULL REFERENCES nelson_voice_profile(id) ON DELETE CASCADE,
 ciphertext BLOB NOT NULL CHECK(length(ciphertext)>16), nonce BLOB NOT NULL CHECK(length(nonce)=12),
 key_ref TEXT NOT NULL, algorithm TEXT NOT NULL CHECK(algorithm='AES-256-GCM'),
 dimensions INTEGER NOT NULL CHECK(dimensions=256), created_ms INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS nelson_voice_revocation (
 profile_id TEXT PRIMARY KEY NOT NULL, scope_id TEXT NOT NULL,
 revision INTEGER NOT NULL CHECK(revision>=1), revoked_ms INTEGER NOT NULL
);
CREATE TABLE nelson_native_device_grant (
 device_id TEXT PRIMARY KEY NOT NULL, scope_id TEXT NOT NULL,
 subject_ref TEXT CHECK (subject_ref IS NULL OR length(subject_ref) BETWEEN 1 AND 64), token_hash BLOB NOT NULL UNIQUE CHECK(length(token_hash)=32),
 public_key BLOB NOT NULL, scopes_json TEXT NOT NULL, issued_ms INTEGER NOT NULL, expires_ms INTEGER NOT NULL,
 last_seen_ms INTEGER NOT NULL, revision INTEGER NOT NULL CHECK(revision>=1), revoked_ms INTEGER,
 CHECK(expires_ms>issued_ms), CHECK(last_seen_ms>=issued_ms), CHECK(revoked_ms IS NULL OR revoked_ms>=issued_ms)
);
CREATE INDEX nelson_native_expiry ON nelson_native_device_grant(scope_id,expires_ms);
CREATE TABLE nelson_operation_receipt (
 scope_id TEXT NOT NULL, operation_id TEXT NOT NULL, actor_ref TEXT NOT NULL, device_ref TEXT NOT NULL,
 request_hash BLOB NOT NULL CHECK(length(request_hash)=32), generation INTEGER NOT NULL CHECK(generation>=0),
 status TEXT NOT NULL CHECK(status IN ('RESERVED','DISPATCHING','VERIFIED','DENIED','CANCELLED','UNCERTAIN')),
 reason TEXT NOT NULL, created_ms INTEGER NOT NULL, updated_ms INTEGER NOT NULL, expires_ms INTEGER NOT NULL,
 PRIMARY KEY(scope_id,operation_id), CHECK(updated_ms>=created_ms), CHECK(expires_ms>=created_ms)
);
CREATE INDEX nelson_receipt_expiry ON nelson_operation_receipt(scope_id,status,expires_ms);
