-- A shared immutable artifact model, not parallel copies of student grades.
-- Kinds cover question, skill/mapping, paper, answer_key, rubric, submission,
-- attempt, grading, diagnosis, review, policy, scope, run, step, approval,
-- export and notification. Domain APIs add constraints before real use.
PRAGMA application_id = 1229149233;
CREATE TABLE ict_metadata(
 version INTEGER NOT NULL CHECK(version=1), mode TEXT NOT NULL CHECK(mode='fixture'),
 instance_id TEXT NOT NULL UNIQUE, created REAL NOT NULL);
CREATE TABLE ict_objects(
 kind TEXT NOT NULL, object_id TEXT NOT NULL, current_version INTEGER NOT NULL CHECK(current_version>=0),
 PRIMARY KEY(kind,object_id));
CREATE TABLE ict_revisions(
 kind TEXT NOT NULL, object_id TEXT NOT NULL, version INTEGER NOT NULL CHECK(version>=1),
 digest TEXT NOT NULL CHECK(length(digest)=64), payload_json TEXT NOT NULL CHECK(json_valid(payload_json)),
 created REAL NOT NULL, PRIMARY KEY(kind,object_id,version),
 UNIQUE(kind,object_id,version,digest),
 FOREIGN KEY(kind,object_id) REFERENCES ict_objects(kind,object_id));
CREATE TABLE ict_inputs(
 owner_kind TEXT NOT NULL, owner_id TEXT NOT NULL, owner_version INTEGER NOT NULL,
 input_kind TEXT NOT NULL, input_id TEXT NOT NULL, input_version INTEGER NOT NULL,
 input_digest TEXT NOT NULL,
 PRIMARY KEY(owner_kind,owner_id,owner_version,input_kind,input_id,input_version),
 FOREIGN KEY(owner_kind,owner_id,owner_version) REFERENCES ict_revisions(kind,object_id,version),
 FOREIGN KEY(input_kind,input_id,input_version,input_digest)
 REFERENCES ict_revisions(kind,object_id,version,digest));
CREATE TABLE ict_idempotency(
 key TEXT PRIMARY KEY NOT NULL, operation TEXT NOT NULL, request_digest TEXT NOT NULL,
 result_json TEXT NOT NULL CHECK(json_valid(result_json)), created REAL NOT NULL);
CREATE INDEX ict_inputs_target ON ict_inputs(input_kind,input_id,input_version);
