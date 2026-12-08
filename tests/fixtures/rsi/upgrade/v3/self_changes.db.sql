BEGIN TRANSACTION;
CREATE TABLE changes (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL UNIQUE,
    surface TEXT NOT NULL,
    target TEXT NOT NULL,
    version INTEGER NOT NULL,
    before_text TEXT,
    after_text TEXT,
    diff TEXT NOT NULL DEFAULT '',
    author TEXT NOT NULL,
    turn TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL,
    core INTEGER NOT NULL DEFAULT 0,
    core_reasons TEXT NOT NULL DEFAULT '[]',
    gate TEXT NOT NULL DEFAULT '{}',
    note TEXT NOT NULL DEFAULT '',
    ref TEXT NOT NULL DEFAULT '',
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL
, waits TEXT NOT NULL DEFAULT '');
INSERT INTO "changes" VALUES(1,'3fa7b95b2e8245cd','parameter','recall.min_score',1,'{"base":0.0,"value":12.0}','{"base":0.0,"value":8.0}','--- recall.min_score (before)
+++ recall.min_score (after)
@@ -1 +1 @@
-{"base":0.0,"value":12.0}+{"base":0.0,"value":8.0}','tuner','','on the practice tasks: +0.652 score, inf% dearer (12.0 -> 8.0, best of 83 moves)','live',0,'[]','{"status": "pass", "checks": [{"name": "hygiene", "status": "pass", "detail": "", "score": null}, {"name": "parameter", "status": "pass", "detail": "a declared parameter within its limits", "score": null}]}','held on 43 guard tasks','',1796157350421,1796157350717,'measurement');
INSERT INTO "changes" VALUES(2,'795c4498f96149a5','parameter','recall.turn_limit',1,NULL,'{"base":6,"value":2}','--- /dev/null
+++ recall.turn_limit (after)
@@ -0,0 +1 @@
+{"base":6,"value":2}','tuner','','on the practice tasks: +0.000 score, 67% cheaper (6 -> 2, best of 87 moves)','blocked',0,'[]','{"status": "pass", "checks": [{"name": "hygiene", "status": "pass", "detail": "", "score": null}, {"name": "parameter", "status": "pass", "detail": "a declared parameter within its limits", "score": null}]}','no clear difference on 63 tasks','',1796157350902,1796157350923,'measurement');
CREATE TABLE evaluations (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    change_id TEXT NOT NULL,
    ts_ms INTEGER NOT NULL,
    suite TEXT NOT NULL,
    status TEXT NOT NULL,
    score REAL,
    detail TEXT NOT NULL DEFAULT ''
);
INSERT INTO "evaluations" VALUES(1,'3fa7b95b2e8245cd',1796157350424,'hygiene','pass',NULL,'');
INSERT INTO "evaluations" VALUES(2,'3fa7b95b2e8245cd',1796157350427,'parameter','pass',NULL,'a declared parameter within its limits');
INSERT INTO "evaluations" VALUES(3,'795c4498f96149a5',1796157350904,'hygiene','pass',NULL,'');
INSERT INTO "evaluations" VALUES(4,'795c4498f96149a5',1796157350907,'parameter','pass',NULL,'a declared parameter within its limits');
CREATE TABLE evidence (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    change_id TEXT NOT NULL,
    ts_ms INTEGER NOT NULL,
    step TEXT NOT NULL,
    verdict TEXT NOT NULL,
    body TEXT NOT NULL
);
INSERT INTO "evidence" VALUES(1,'3fa7b95b2e8245cd',1796157350691,'admit','accept','{"alpha": 0.05, "baseline": "fp_535a35f9a9ad95", "others": [], "reason": "better on 63 tasks", "split": "select", "target": {"cost_diff": 150.0, "diff": 0.5238, "domain": "recall", "high": 0.665, "low": 0.345, "n": 63}, "verdict": "accept"}');
INSERT INTO "evidence" VALUES(2,'3fa7b95b2e8245cd',1796157350715,'settle','accept','{"alpha": 0.0, "baseline": "", "others": [], "reason": "held on 43 guard tasks", "split": "guard", "target": {"cost_diff": 150.0, "diff": 0.5814, "domain": "recall", "high": 0.805, "low": 0.36, "n": 43}, "verdict": "accept"}');
INSERT INTO "evidence" VALUES(3,'795c4498f96149a5',1796157350920,'decline','reject','{"alpha": 0.05, "baseline": "fp_b1704b3454c252", "others": [], "reason": "no clear difference on 63 tasks", "split": "select", "target": {"cost_diff": -100.0, "diff": 0.0, "domain": "recall", "high": 0.09, "low": -0.09, "n": 63}, "verdict": "reject"}');
INSERT INTO "evidence" VALUES(4,'3fa7b95b2e8245cd',1796157350940,'settle','accept','{"alpha": 0.0, "baseline": "", "others": [], "reason": "held on 43 guard tasks", "split": "guard", "target": {"cost_diff": 150.0, "diff": 0.5814, "domain": "recall", "high": 0.805, "low": 0.36, "n": 43}, "verdict": "accept"}');
CREATE TABLE history (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    change_id TEXT NOT NULL,
    ts_ms INTEGER NOT NULL,
    src TEXT NOT NULL,
    dst TEXT NOT NULL,
    actor TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT ''
);
INSERT INTO "history" VALUES(1,'3fa7b95b2e8245cd',1796157350421,'','proposed','tuner','recorded');
INSERT INTO "history" VALUES(2,'3fa7b95b2e8245cd',1796157350693,'proposed','trial','gate','better on 63 tasks');
INSERT INTO "history" VALUES(3,'3fa7b95b2e8245cd',1796157350717,'trial','live','gate','held on 43 guard tasks');
INSERT INTO "history" VALUES(4,'795c4498f96149a5',1796157350902,'','proposed','tuner','recorded');
INSERT INTO "history" VALUES(5,'795c4498f96149a5',1796157350923,'proposed','blocked','gate','no clear difference on 63 tasks');
CREATE TABLE locks (
    surface TEXT NOT NULL,
    target TEXT NOT NULL,
    set_ms INTEGER NOT NULL,
    PRIMARY KEY (surface, target)
);
INSERT INTO "locks" VALUES('coding_policy','fake-cell',1796157351125);
INSERT INTO "locks" VALUES('parameter','recall.fetch_factor',1796157351128);
CREATE INDEX changes_target ON changes(surface, target);
CREATE INDEX changes_ref ON changes(ref);
CREATE TRIGGER history_no_update BEFORE UPDATE ON history
BEGIN SELECT RAISE(ABORT, 'the self-change history is append-only'); END;
CREATE TRIGGER history_no_delete BEFORE DELETE ON history
BEGIN SELECT RAISE(ABORT, 'the self-change history is append-only'); END;
CREATE TRIGGER evaluations_no_update BEFORE UPDATE ON evaluations
BEGIN SELECT RAISE(ABORT, 'evaluation results are append-only'); END;
CREATE TRIGGER evaluations_no_delete BEFORE DELETE ON evaluations
BEGIN SELECT RAISE(ABORT, 'evaluation results are append-only'); END;
CREATE TRIGGER changes_no_delete BEFORE DELETE ON changes
BEGIN SELECT RAISE(ABORT, 'a recorded self-change is never deleted'); END;
CREATE INDEX evidence_change ON evidence(change_id, seq);
CREATE TRIGGER evidence_no_update BEFORE UPDATE ON evidence
BEGIN SELECT RAISE(ABORT, 'measurement evidence is append-only'); END;
CREATE TRIGGER evidence_no_delete BEFORE DELETE ON evidence
BEGIN SELECT RAISE(ABORT, 'measurement evidence is append-only'); END;
DELETE FROM "sqlite_sequence";
INSERT INTO "sqlite_sequence" VALUES('changes',2);
INSERT INTO "sqlite_sequence" VALUES('history',5);
INSERT INTO "sqlite_sequence" VALUES('evaluations',4);
INSERT INTO "sqlite_sequence" VALUES('evidence',4);
COMMIT;
PRAGMA user_version = 0;
