CREATE TABLE ict_accounts(
 id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL, display_name TEXT NOT NULL,
 password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('teacher','student')),
 disabled INTEGER NOT NULL DEFAULT 0 CHECK(disabled IN (0,1)), created REAL NOT NULL);
CREATE TABLE ict_sessions(
 token_hash TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES ict_accounts(id),
 csrf_hash TEXT NOT NULL, created REAL NOT NULL, last_seen REAL NOT NULL,
 expires REAL NOT NULL, revoked INTEGER NOT NULL DEFAULT 0 CHECK(revoked IN (0,1)));
CREATE INDEX ict_sessions_account ON ict_sessions(account_id);
CREATE TABLE ict_limits(bucket TEXT PRIMARY KEY, started REAL NOT NULL, count INTEGER NOT NULL CHECK(count>=0));
CREATE TABLE ict_classes(
 id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES ict_accounts(id), name TEXT NOT NULL,
 scope_id TEXT NOT NULL, curriculum_id TEXT, grade INTEGER NOT NULL CHECK(grade=7),
 status TEXT NOT NULL CHECK(status IN ('active','archived')),
 join_enabled INTEGER NOT NULL CHECK(join_enabled IN (0,1)), invite_generation INTEGER NOT NULL DEFAULT 0,
 created REAL NOT NULL);
CREATE TABLE ict_memberships(
 class_id TEXT NOT NULL REFERENCES ict_classes(id), student_id TEXT NOT NULL REFERENCES ict_accounts(id),
 state TEXT NOT NULL CHECK(state IN ('active','left','removed')), joined_at REAL NOT NULL,
 ended_at REAL, version INTEGER NOT NULL CHECK(version>=1), PRIMARY KEY(class_id,student_id));
CREATE TABLE ict_invites(
 class_id TEXT NOT NULL REFERENCES ict_classes(id), generation INTEGER NOT NULL,
 code_digest TEXT NOT NULL UNIQUE, encrypted_code BLOB, issued REAL NOT NULL, expires REAL NOT NULL,
 revoked INTEGER NOT NULL CHECK(revoked IN (0,1)), PRIMARY KEY(class_id,generation));
CREATE UNIQUE INDEX ict_one_active_invite ON ict_invites(class_id) WHERE revoked=0;
CREATE TABLE ict_join_intents(
 token_hash TEXT PRIMARY KEY, student_id TEXT NOT NULL REFERENCES ict_accounts(id),
 class_id TEXT NOT NULL, generation INTEGER NOT NULL, expires REAL NOT NULL,
 used INTEGER NOT NULL DEFAULT 0 CHECK(used IN (0,1)),
 FOREIGN KEY(class_id,generation) REFERENCES ict_invites(class_id,generation));
CREATE TABLE ict_class_commands(
 actor_id TEXT NOT NULL REFERENCES ict_accounts(id), command_id TEXT NOT NULL,
 operation TEXT NOT NULL, request_digest TEXT NOT NULL, result_json TEXT NOT NULL CHECK(json_valid(result_json)),
 created REAL NOT NULL, PRIMARY KEY(actor_id,command_id));
CREATE TABLE ict_audit(
 id TEXT PRIMARY KEY, actor_id TEXT REFERENCES ict_accounts(id), event TEXT NOT NULL,
 class_id TEXT, target_id TEXT, occurred REAL NOT NULL);
CREATE TABLE ict_record_access(
 kind TEXT NOT NULL, object_id TEXT NOT NULL, version INTEGER NOT NULL, digest TEXT NOT NULL,
 learner_id TEXT NOT NULL REFERENCES ict_accounts(id), class_id TEXT REFERENCES ict_classes(id),
 scope_id TEXT NOT NULL, student_visible INTEGER NOT NULL CHECK(student_visible IN (0,1)),
 shared_to_teacher INTEGER NOT NULL CHECK(shared_to_teacher IN (0,1)), created REAL NOT NULL,
 membership_version INTEGER,
 PRIMARY KEY(kind,object_id,version),
 FOREIGN KEY(kind,object_id,version,digest) REFERENCES ict_revisions(kind,object_id,version,digest));
