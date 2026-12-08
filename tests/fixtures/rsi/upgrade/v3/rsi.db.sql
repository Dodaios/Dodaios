BEGIN TRANSACTION;
CREATE TABLE policies (
    target      TEXT PRIMARY KEY,
    text        TEXT NOT NULL,
    updated_ms  INTEGER NOT NULL
);
INSERT INTO "policies" VALUES('fake-cell#active','{"domain_block":"","evidence_wait_s":600,"hold":true,"p_max":1}',1796157351124);
COMMIT;
PRAGMA user_version = 0;
