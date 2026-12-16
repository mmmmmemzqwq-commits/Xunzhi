CREATE TABLE l_migrations(version INTEGER PRIMARY KEY, applied_at REAL NOT NULL);
CREATE TABLE l_rounds(
 id TEXT PRIMARY KEY, learner TEXT NOT NULL REFERENCES d_learners(id), day TEXT NOT NULL,
 stage TEXT NOT NULL CHECK(stage IN ('daily','remedial')),
 parent_id TEXT REFERENCES l_rounds(id), request_id TEXT NOT NULL,
 release_id TEXT NOT NULL, scope_id TEXT NOT NULL CHECK(length(scope_id)>0),
 config_snapshot_json TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'open' CHECK(state IN ('open','finished')),
 created REAL NOT NULL, UNIQUE(learner,id),
 CHECK((stage='daily' AND parent_id IS NULL) OR (stage='remedial' AND parent_id IS NOT NULL)));
CREATE UNIQUE INDEX l_one_daily ON l_rounds(learner,day) WHERE stage='daily';
CREATE UNIQUE INDEX l_one_remedial ON l_rounds(parent_id) WHERE stage='remedial';
CREATE TABLE l_items(
 id TEXT PRIMARY KEY, round_id TEXT NOT NULL REFERENCES l_rounds(id), position INTEGER NOT NULL CHECK(position>=0),
 question_ref_json TEXT NOT NULL, snapshot_json TEXT NOT NULL,
 release_id TEXT NOT NULL, scope_id TEXT NOT NULL CHECK(length(scope_id)>0), config_snapshot_json TEXT NOT NULL,
 mode TEXT NOT NULL CHECK(mode IN ('practice','check')), reason_json TEXT NOT NULL,
 state TEXT NOT NULL DEFAULT 'open' CHECK(state IN ('open','submitted','skipped')), UNIQUE(round_id,position));
CREATE TABLE l_sessions(
 session_seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL,
 learner TEXT NOT NULL REFERENCES d_learners(id), item_id TEXT UNIQUE REFERENCES l_items(id),
 question_ref_json TEXT NOT NULL, instance_id TEXT NOT NULL, exposure_key TEXT NOT NULL,
 snapshot_json TEXT NOT NULL, release_id TEXT NOT NULL,
 scope_id TEXT NOT NULL CHECK(length(scope_id)>0), config_snapshot_json TEXT NOT NULL,
 source TEXT NOT NULL CHECK(source IN ('daily','free')), mode TEXT NOT NULL CHECK(mode IN ('practice','check')),
 assigned_day TEXT NOT NULL, last_client_seq INTEGER NOT NULL DEFAULT 0 CHECK(last_client_seq>=0),
 state TEXT NOT NULL DEFAULT 'open' CHECK(state IN ('open','finished','skipped')),
 terminal_event_id TEXT REFERENCES l_events(event_id) DEFERRABLE INITIALLY DEFERRED,
 finished_day TEXT, created REAL NOT NULL, UNIQUE(learner,id),
 CHECK((source='daily' AND item_id IS NOT NULL) OR (source='free' AND item_id IS NULL AND mode='practice')));
CREATE TABLE l_events(
 server_seq INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT UNIQUE NOT NULL,
 learner TEXT NOT NULL REFERENCES d_learners(id), session_id TEXT NOT NULL REFERENCES l_sessions(id),
 client_seq INTEGER NOT NULL CHECK(client_seq>=1), kind TEXT NOT NULL,
 payload_json TEXT NOT NULL, payload_hash TEXT NOT NULL,
 outcome TEXT NOT NULL CHECK(outcome IN ('accepted','rejected')), response_status INTEGER NOT NULL,
 response_json TEXT NOT NULL, occurred_at TEXT NOT NULL, received_at REAL NOT NULL,
 UNIQUE(session_id,client_seq), UNIQUE(learner,session_id,event_id),
 FOREIGN KEY(learner,session_id) REFERENCES l_sessions(learner,id));
CREATE TABLE l_help_receipts(
 id TEXT PRIMARY KEY, learner TEXT NOT NULL REFERENCES d_learners(id),
 session_id TEXT NOT NULL REFERENCES l_sessions(id), event_id TEXT UNIQUE NOT NULL REFERENCES l_events(event_id),
 kind TEXT NOT NULL CHECK(kind IN ('hint','answer')), level INTEGER, content_hash TEXT NOT NULL, created REAL NOT NULL,
 CHECK((kind='hint' AND level BETWEEN 1 AND 3) OR (kind='answer' AND level IS NULL)),
 FOREIGN KEY(learner,session_id,event_id) REFERENCES l_events(learner,session_id,event_id));
CREATE TABLE l_skill_state(
 learner TEXT NOT NULL REFERENCES d_learners(id), scope TEXT NOT NULL CHECK(length(scope)>0), skill_id TEXT NOT NULL,
 stage TEXT NOT NULL CHECK(stage IN ('new','practising','assisted','verified','review_due')),
 streak INTEGER NOT NULL DEFAULT 0 CHECK(streak>=0), due_day TEXT,
 last_evidence_seq INTEGER NOT NULL DEFAULT 0, last_session_seq INTEGER NOT NULL DEFAULT 0,
 config_version TEXT NOT NULL, PRIMARY KEY(learner,scope,skill_id));
CREATE TABLE l_schedule_applied(
 terminal_event_id TEXT PRIMARY KEY REFERENCES l_events(event_id), config_version TEXT NOT NULL, applied_at REAL NOT NULL);
CREATE TABLE l_issue_reports(
 id TEXT PRIMARY KEY, learner TEXT NOT NULL REFERENCES d_learners(id), question_ref_json TEXT NOT NULL,
 session_id TEXT REFERENCES l_sessions(id), reason TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
 fingerprint TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('open','triaged','resolved')), created REAL NOT NULL);
CREATE UNIQUE INDEX l_one_open_report ON l_issue_reports(learner,fingerprint) WHERE state='open';
CREATE TABLE l_content_blocks(
 question_ref_json TEXT PRIMARY KEY, reason TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('held','withdrawn')),
 reviewer TEXT NOT NULL, updated REAL NOT NULL);
CREATE TABLE l_commands(
 learner TEXT NOT NULL REFERENCES d_learners(id), operation TEXT NOT NULL, request_id TEXT NOT NULL,
 payload_hash TEXT NOT NULL, response_status INTEGER NOT NULL, response_json TEXT NOT NULL, created REAL NOT NULL,
 PRIMARY KEY(learner,operation,request_id));
CREATE TABLE l_summary_snapshots(
 round_id TEXT NOT NULL REFERENCES l_rounds(id), revision INTEGER NOT NULL CHECK(revision>=1),
 evidence_watermark INTEGER NOT NULL, config_version TEXT NOT NULL, config_snapshot_json TEXT NOT NULL,
 payload_json TEXT NOT NULL, correction_reason TEXT, created REAL NOT NULL, PRIMARY KEY(round_id,revision));
CREATE INDEX l_sessions_exposure ON l_sessions(learner,exposure_key);
CREATE INDEX l_sessions_instance ON l_sessions(learner,instance_id);
CREATE INDEX l_events_session ON l_events(session_id,client_seq);
