-- Ownership indexes point at immutable ict_revisions, not duplicate question/paper JSON.
CREATE TABLE ict_workflow_commands(
 actor_id TEXT NOT NULL REFERENCES ict_accounts(id), command_id TEXT NOT NULL,
 operation TEXT NOT NULL, request_digest TEXT NOT NULL, result_json TEXT NOT NULL CHECK(json_valid(result_json)),
 created REAL NOT NULL, PRIMARY KEY(actor_id,command_id));
CREATE TABLE ict_teacher_questions(
 id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES ict_accounts(id),
 scope_id TEXT NOT NULL, created REAL NOT NULL);
CREATE INDEX ict_teacher_questions_owner ON ict_teacher_questions(owner_id,scope_id);
CREATE TABLE ict_papers(
 id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES ict_accounts(id),
 class_id TEXT NOT NULL REFERENCES ict_classes(id), created REAL NOT NULL);
CREATE TABLE ict_tasks(
 id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES ict_accounts(id),
 class_id TEXT NOT NULL REFERENCES ict_classes(id),
 paper_kind TEXT NOT NULL CHECK(paper_kind='paper'), paper_id TEXT NOT NULL,
 paper_version INTEGER NOT NULL, paper_digest TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('open','closed','withdrawn')),
 deadline REAL, published REAL NOT NULL,
 FOREIGN KEY(paper_kind,paper_id,paper_version,paper_digest) REFERENCES ict_revisions(kind,object_id,version,digest));
CREATE INDEX ict_tasks_class ON ict_tasks(class_id,published);
CREATE TABLE ict_task_recipients(
 task_id TEXT NOT NULL REFERENCES ict_tasks(id), student_id TEXT NOT NULL REFERENCES ict_accounts(id),
 membership_version INTEGER NOT NULL CHECK(membership_version>=1), assigned REAL NOT NULL,
 PRIMARY KEY(task_id,student_id));
CREATE INDEX ict_task_recipients_student ON ict_task_recipients(student_id,task_id);
CREATE TABLE ict_answer_events(
 id TEXT PRIMARY KEY, task_id TEXT NOT NULL, student_id TEXT NOT NULL,
 item_id TEXT NOT NULL, action TEXT NOT NULL CHECK(action IN ('save','hint','reveal','self_assess')),
 client_event_id TEXT NOT NULL, payload_json TEXT NOT NULL CHECK(json_valid(payload_json)), created REAL NOT NULL,
 UNIQUE(task_id,student_id,client_event_id),
 FOREIGN KEY(task_id,student_id) REFERENCES ict_task_recipients(task_id,student_id));
CREATE INDEX ict_answer_events_stream ON ict_answer_events(task_id,student_id,created,id);
CREATE TABLE ict_task_submissions(
 task_id TEXT NOT NULL, student_id TEXT NOT NULL,
 submission_kind TEXT NOT NULL CHECK(submission_kind='submission'), submission_id TEXT NOT NULL,
 submission_version INTEGER NOT NULL, submission_digest TEXT NOT NULL, submitted REAL NOT NULL,
 PRIMARY KEY(task_id,student_id,submission_version),
 FOREIGN KEY(task_id,student_id) REFERENCES ict_task_recipients(task_id,student_id),
 FOREIGN KEY(submission_kind,submission_id,submission_version,submission_digest) REFERENCES ict_revisions(kind,object_id,version,digest));
CREATE TABLE ict_feedback_releases(
 task_id TEXT NOT NULL, student_id TEXT NOT NULL, release_version INTEGER NOT NULL CHECK(release_version>=1),
 grading_kind TEXT NOT NULL CHECK(grading_kind='grading'), grading_id TEXT NOT NULL,
 grading_version INTEGER NOT NULL, grading_digest TEXT NOT NULL,
 released_by TEXT NOT NULL REFERENCES ict_accounts(id), released REAL NOT NULL,
 PRIMARY KEY(task_id,student_id,release_version),
 FOREIGN KEY(task_id,student_id) REFERENCES ict_task_recipients(task_id,student_id),
 FOREIGN KEY(grading_kind,grading_id,grading_version,grading_digest) REFERENCES ict_revisions(kind,object_id,version,digest));
CREATE TABLE ict_migration_history(
 version INTEGER PRIMARY KEY CHECK(version=3), source_version INTEGER NOT NULL CHECK(source_version=2),
 backup_name TEXT NOT NULL, backup_sha256 TEXT NOT NULL CHECK(length(backup_sha256)=64), applied REAL NOT NULL);
