"""Daily learning records. No model calls; all publication gates live here."""
from contextlib import contextmanager, closing
from datetime import datetime, timezone, timedelta
import hashlib
import json
import re
from pathlib import Path
import sqlite3
import time
import uuid

from study import bank, BANK_DB


def dumps(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def today(timestamp=None):
    return datetime.fromtimestamp(time.time() if timestamp is None else timestamp,
                                  timezone(timedelta(hours=8))).date().isoformat()


SCHEMA = '''
CREATE TABLE IF NOT EXISTS d_learners(id TEXT PRIMARY KEY, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS d_groups(
 id TEXT PRIMARY KEY, learner TEXT NOT NULL REFERENCES d_learners(id), day TEXT NOT NULL,
 mode TEXT NOT NULL CHECK(mode IN ('group','instant')), source TEXT NOT NULL,
 created REAL NOT NULL, UNIQUE(learner,day));
CREATE TABLE IF NOT EXISTS d_tasks(
 id TEXT PRIMARY KEY, group_id TEXT NOT NULL REFERENCES d_groups(id), position INTEGER NOT NULL,
 question_id TEXT NOT NULL, content_hash TEXT NOT NULL, snapshot TEXT NOT NULL,
 UNIQUE(group_id,position), UNIQUE(group_id,question_id));
CREATE TABLE IF NOT EXISTS d_attempts(
 seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE,
 learner TEXT NOT NULL REFERENCES d_learners(id), submission_id TEXT NOT NULL,
 task_id TEXT NOT NULL UNIQUE REFERENCES d_tasks(id), payload_hash TEXT NOT NULL,
 answer TEXT NOT NULL, steps TEXT NOT NULL, hint_used INTEGER NOT NULL,
 occurred_at TEXT NOT NULL, received_at REAL NOT NULL, grade TEXT NOT NULL,
 UNIQUE(learner,submission_id));
CREATE TABLE IF NOT EXISTS d_jobs(
 id INTEGER PRIMARY KEY, attempt_id TEXT NOT NULL UNIQUE REFERENCES d_attempts(id),
 learner TEXT NOT NULL REFERENCES d_learners(id), state TEXT NOT NULL DEFAULT 'queued',
 tries INTEGER NOT NULL DEFAULT 0, next_at REAL NOT NULL DEFAULT 0,
 lease_until REAL, execution_id TEXT, error_type TEXT, error TEXT);
CREATE INDEX IF NOT EXISTS d_job_schedule ON d_jobs(state,next_at,learner,id);
CREATE TABLE IF NOT EXISTS d_job_audit(
 execution_id TEXT PRIMARY KEY, job_id INTEGER NOT NULL, raw TEXT NOT NULL,
 error_type TEXT NOT NULL, config_version TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS d_results(
 attempt_id TEXT PRIMARY KEY REFERENCES d_attempts(id), job_id INTEGER NOT NULL,
 execution_id TEXT NOT NULL, result TEXT NOT NULL, raw TEXT NOT NULL,
 config_version TEXT NOT NULL, created REAL NOT NULL, duration REAL NOT NULL);
CREATE TABLE IF NOT EXISTS d_evidence(
 learner TEXT PRIMARY KEY REFERENCES d_learners(id), version INTEGER NOT NULL,
 summary TEXT NOT NULL, covered_seq INTEGER NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS d_exposures(
 learner TEXT NOT NULL, task_id TEXT NOT NULL REFERENCES d_tasks(id),
 kind TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY(learner,task_id,kind));
CREATE TABLE IF NOT EXISTS d_control(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS d_plans(
 learner TEXT NOT NULL REFERENCES d_learners(id), day TEXT NOT NULL, state TEXT NOT NULL,
 execution_id TEXT, lease_until REAL, basis TEXT NOT NULL, result TEXT, raw TEXT,
 config_version TEXT, created REAL NOT NULL, error TEXT,
 PRIMARY KEY(learner,day));
CREATE TABLE IF NOT EXISTS d_self_reports(
 attempt_id TEXT PRIMARY KEY REFERENCES d_attempts(id), level TEXT NOT NULL,
 occurred_at TEXT NOT NULL, received_at REAL NOT NULL);
'''


class Storage:
    def __init__(self, path, bank_path=BANK_DB, *, demo_pending=False, self_assessment=False):
        self.path = str(path)
        self.bank_path = bank_path
        self.demo_pending = demo_pending
        self.self_assessment = self_assessment
        # Back up through SQLite, including any WAL contents, before first additive migration.
        if Path(path).is_file():
            with closing(sqlite3.connect(path)) as old:
                migrated = any(r[1]=='flow' for r in old.execute('PRAGMA table_info(d_groups)'))
                if not migrated:
                    backup = str(path) + '.before-daily-' + uuid.uuid4().hex[:12] + '.bak'
                    with closing(sqlite3.connect(backup)) as target:
                        old.backup(target)
        with self.db() as c:
            c.executescript(SCHEMA)
            if not any(r[1]=='flow' for r in c.execute('PRAGMA table_info(d_groups)')):
                c.execute("ALTER TABLE d_groups ADD COLUMN flow TEXT NOT NULL DEFAULT 'auto'")
            if self.self_assessment:
                # Existing evidence/jobs remain untouched; subsequent submissions use self report.
                c.execute("UPDATE d_groups SET flow='self' WHERE flow='auto'")

    @contextmanager
    def db(self, write=False):
        c = sqlite3.connect(self.path, timeout=15)
        c.row_factory = sqlite3.Row
        c.execute('PRAGMA foreign_keys=ON')
        try:
            if write:
                c.execute('BEGIN IMMEDIATE')
            with c:
                yield c
        finally:
            c.close()

    def create_learner(self):
        learner = uuid.uuid4().hex
        with self.db(True) as c:
            c.execute('INSERT INTO d_learners VALUES(?,?)', (learner, time.time()))
        return learner

    def learner_exists(self, learner):
        with self.db() as c:
            return c.execute('SELECT 1 FROM d_learners WHERE id=?', (learner,)).fetchone() is not None

    def question(self, question_id):
        if isinstance(question_id,str) and question_id.startswith('collected:'):
            if not self.self_assessment or not getattr(self,'library',None):raise ValueError('采集题库尚未接入当前自评日练。')
            from collected_daily import snapshot
            return snapshot(self.library,question_id[len('collected:'):],demo_pending=self.demo_pending)
        with bank.connect(self.bank_path) as c:
            row = c.execute('SELECT * FROM questions WHERE id=?', (question_id,)).fetchone()
        if not row or row['pool'] != 'practice' or row['review_status'] not in (
                ('approved', 'pending') if self.demo_pending else ('approved',)):
            raise ValueError('题目不在可用练习题库中；正式模式须先人工审核。')
        q = json.loads(row['payload_json'])
        q['review_status'] = row['review_status']
        q['demo_only'] = row['review_status'] != 'approved'
        return q, row['content_hash']

    def candidates(self,exclude=()):
        out = []
        for n in range(1, 7):
            skill = f'S{n:02}'
            out.extend(q for q in bank.get_candidates(self.bank_path, skill,
                       include_pending=self.demo_pending, limit=60) if q['primary_skill'] == skill)
        if self.self_assessment and getattr(self,'library',None):
            from collected_daily import candidates
            out=candidates(self.library,exclude=exclude,demo_pending=self.demo_pending)+out
        return out

    def create_group(self, learner, day, ids, *, mode='group', source='baseline', connection=None):
        if mode not in ('group', 'instant') or not isinstance(ids, list) or not 1 <= len(ids) <= 20 or len(set(ids)) != len(ids):
            raise ValueError('题组配置无效。')
        datetime.strptime(day, '%Y-%m-%d')
        def create(c):
            row = c.execute('SELECT id FROM d_groups WHERE learner=? AND day=?', (learner, day)).fetchone()
            if row:
                return row['id']
            gid = uuid.uuid4().hex
            c.execute('INSERT INTO d_groups(id,learner,day,mode,source,created,flow) VALUES(?,?,?,?,?,?,?)', (gid, learner, day, mode, source, time.time(), 'self' if self.self_assessment else 'auto'))
            for position, qid in enumerate(ids):
                q, content_hash = self.question(qid)
                c.execute('INSERT INTO d_tasks VALUES(?,?,?,?,?,?)',
                          (uuid.uuid4().hex, gid, position, qid, content_hash, dumps(q)))
            return gid
        if connection is not None:
            return create(connection)
        with self.db(True) as c:
            gid = create(c)
        return self.get_group_results(learner, gid)

    def group_for_day(self, learner, day):
        with self.db() as c:
            row = c.execute('SELECT id FROM d_groups WHERE learner=? AND day=?', (learner, day)).fetchone()
        return self.get_group_results(learner, row['id']) if row else None

    @staticmethod
    def _owned(c, learner, group_id):
        row = c.execute('SELECT * FROM d_groups WHERE id=? AND learner=?', (group_id, learner)).fetchone()
        if not row:
            raise ValueError('任务组不存在或不属于当前学习者。')
        return row

    def save_attempt(self, learner_id, submission):
        for name, limit in (('submission_id', 80), ('task_id', 80), ('answer', 3000), ('steps', 5000), ('occurred_at', 64)):
            value = submission.get(name, '' if name == 'steps' else None)
            if not isinstance(value, str) or len(value) > limit or (name not in ('steps','answer') and not value.strip()):
                raise ValueError('作答字段缺失或过长：' + name)
        if type(submission.get('hint_used')) is not bool:
            raise ValueError('帮助标记格式无效。')
        try:
            datetime.fromisoformat(submission['occurred_at'].replace('Z', '+00:00'))
        except ValueError:
            raise ValueError('作答时间格式无效。') from None
        payload = {k: submission.get(k, '') for k in ('submission_id','task_id','answer','steps','hint_used','occurred_at')}
        fingerprint = hashlib.sha256(dumps(payload).encode()).hexdigest()
        with self.db(True) as c:
            old = c.execute('SELECT * FROM d_attempts WHERE learner=? AND submission_id=?',
                            (learner_id, payload['submission_id'])).fetchone()
            if old:
                if old['payload_hash'] != fingerprint:
                    raise ValueError('同一提交编号的内容发生变化，原记录已保留。')
                return {'attempt_id': old['id'], 'duplicate': True, 'synced': True}
            task = c.execute('SELECT t.* FROM d_tasks t JOIN d_groups g ON g.id=t.group_id WHERE t.id=? AND g.learner=?',
                             (payload['task_id'], learner_id)).fetchone()
            if not task:
                raise ValueError('任务题不存在或不属于当前学习者。')
            if c.execute('SELECT 1 FROM d_attempts WHERE task_id=?', (task['id'],)).fetchone():
                raise ValueError('本题已有作答，旧页面不能覆盖已保存记录。')
            _, content_hash = self.question(task['question_id'])
            if task['content_hash'] != content_hash:
                raise ValueError('题目版本已变化，请联系团队复核；本地作答保留。')
            flow=c.execute('SELECT flow FROM d_groups WHERE id=?',(task['group_id'],)).fetchone()[0]
            grade = {'assessment_source':'student_self_report','not_graded':True} if flow=='self' else bank.grade_answer(self.bank_path, task['question_id'], payload['answer'])
            if flow!='self' and not grade['valid_input']:
                raise ValueError('答案格式暂不支持：' + grade.get('message', '请检查输入'))
            exposed = c.execute('''SELECT 1 FROM d_exposures e JOIN d_tasks t ON t.id=e.task_id
                WHERE e.learner=? AND t.question_id=? LIMIT 1''', (learner_id, task['question_id'])).fetchone()
            aid = uuid.uuid4().hex
            c.execute('''INSERT INTO d_attempts(id,learner,submission_id,task_id,payload_hash,answer,steps,
                hint_used,occurred_at,received_at,grade) VALUES(?,?,?,?,?,?,?,?,?,?,?)''',
                (aid, learner_id, payload['submission_id'], task['id'], fingerprint, payload['answer'],
                 payload['steps'], int(payload['hint_used'] or bool(exposed)), payload['occurred_at'], time.time(), dumps(grade)))
            if flow!='self':
                c.execute('INSERT INTO d_jobs(attempt_id,learner) VALUES(?,?)', (aid, learner_id))
        return {'attempt_id': aid, 'duplicate': False, 'synced': True}

    def get_group_results(self, learner_id, group_id):
        with self.db() as c:
            group = self._owned(c, learner_id, group_id)
            tasks = c.execute('''SELECT t.*,a.id AS attempt_id,a.answer AS user_answer,a.steps,a.grade,a.hint_used,r.level
                FROM d_tasks t LEFT JOIN d_attempts a ON a.task_id=t.id LEFT JOIN d_self_reports r ON r.attempt_id=a.id WHERE t.group_id=? ORDER BY t.position''', (group_id,)).fetchall()
            answered = sum(bool(t['attempt_id']) for t in tasks)
            assessed=sum(bool(t['level']) for t in tasks)
            complete = (assessed if group['flow']=='self' else answered) == len(tasks)
            visible = []
            for t in tasks:
                q = json.loads(t['snapshot'])
                item = {'task_id': t['id'], 'question_id': t['question_id'], 'content_hash':t['content_hash'], 'stem': q['stem'],
                        'options': q.get('options', []), 'demo_only': q['demo_only'], 'saved': bool(t['attempt_id']),
                        'question_type': q.get('question_type', 'choice' if q.get('options') else 'solution' if q['primary_skill'] in ('S04','S05') else 'fill'), 'self_rating':t['level']}
                for key in ('source_ref','sources','media','knowledge'):
                    if key in q:item[key]=q[key]
                if group['flow']=='self' and item['question_type']=='solution':
                    item['stem']=re.sub(r'[，,]\s*x\s*[＝=]\s*_+[。.]?', '。',item['stem']).rstrip('。')+'。请写出解题过程。'
                if t['attempt_id']:
                    item.update(user_answer=t['user_answer'], steps=t['steps'], hint_used=bool(t['hint_used']))
                exposure=c.execute("SELECT 1 FROM d_exposures WHERE learner=? AND task_id=? AND kind='self_check'",(learner_id,t['id'])).fetchone()
                released = bool(t['attempt_id']) and (bool(exposure) if group['flow']=='self' else (complete or group['mode'] == 'instant'))
                item['released'] = released
                if released:
                    if group['flow']!='self':item['correct'] = json.loads(t['grade'])['correct']
                    else:
                        item['self_revealed']=True
                        item['explanation']=q['explanation']
                    item['standard_answer'] = q['answer']['value']
                    if group['flow']!='self':c.execute('INSERT OR IGNORE INTO d_exposures VALUES(?,?,?,?)', (learner_id, t['id'], 'answer', time.time()))
                visible.append(item)
            # 推荐理由已经存在 d_plans.result 里，这里只做读取与归属校验，不重新生成。
            plan = c.execute('SELECT state,result FROM d_plans WHERE learner=? AND day=?',
                             (learner_id, group['day'])).fetchone()
            reasons = {}
            if plan and plan['result']:
                try:
                    for entry in json.loads(plan['result']).get('items') or []:
                        if isinstance(entry, dict) and entry.get('question_id'):
                            reasons[entry['question_id']] = entry
                except (ValueError, AttributeError):
                    reasons = {}
            for item in visible:
                entry = reasons.get(item['question_id'])
                if entry:
                    item['plan_reason'] = entry.get('reason')
                    item['plan_purpose'] = entry.get('purpose')
            return {'id': group['id'], 'day': group['day'], 'mode': group['mode'], 'source': group['source'],
                    'plan_source': 'agentarts' if reasons else 'baseline',
                    'complete': complete, 'answered': answered, 'assessed':assessed,'flow':group['flow'], 'total': len(tasks), 'tasks': visible}

    def groups(self, learner):
        with self.db() as c:
            return [dict(r) for r in c.execute('SELECT id,day,mode,source FROM d_groups WHERE learner=? ORDER BY day DESC', (learner,))]

    def get_explanation(self, learner_id, task_id):
        with self.db() as c:
            row = c.execute('SELECT group_id,snapshot FROM d_tasks WHERE id=?', (task_id,)).fetchone()
        if not row:
            raise ValueError('任务题不存在。')
        group = self.get_group_results(learner_id, row['group_id'])
        task = next(t for t in group['tasks'] if t['task_id'] == task_id)
        if not task['released']:
            raise ValueError('本题尚未达到答案公布条件。')
        with self.db(True) as c:
            c.execute('INSERT OR IGNORE INTO d_exposures VALUES(?,?,?,?)', (learner_id, task_id, 'explanation', time.time()))
        q = json.loads(row['snapshot'])
        return {'task_id': task_id, 'explanation': q['explanation'], 'demo_only': q['demo_only']}

    def reveal_answer(self, learner, task_id):
        with self.db(True) as c:
            task=c.execute('''SELECT t.*,g.flow FROM d_tasks t JOIN d_groups g ON g.id=t.group_id
                JOIN d_attempts a ON a.task_id=t.id WHERE t.id=? AND g.learner=?''',(task_id,learner)).fetchone()
            if not task:raise ValueError('请先保存自己的作答，或注明已在纸上作答。')
            if task['flow']!='self':raise ValueError('旧版任务须按原公布规则查看结果。')
            c.execute('INSERT OR IGNORE INTO d_exposures VALUES(?,?,?,?)',(learner,task_id,'self_check',time.time()))
            q=json.loads(task['snapshot'])
        return {'task_id':task_id,'standard_answer':q['answer']['value'],'explanation':q['explanation'],'self_revealed':True}

    def assess(self, learner, task_id, level, occurred_at=None):
        if level not in ('all_correct','method_correct','partial','cannot'):raise ValueError('请选择四档自评之一。')
        occurred_at=occurred_at or datetime.now(timezone.utc).isoformat()
        if not isinstance(occurred_at,str) or len(occurred_at)>64:raise ValueError('自评时间无效。')
        datetime.fromisoformat(occurred_at.replace('Z','+00:00'))
        with self.db(True) as c:
            a=c.execute('''SELECT a.id,g.flow FROM d_attempts a JOIN d_tasks t ON t.id=a.task_id
                JOIN d_groups g ON g.id=t.group_id WHERE t.id=? AND g.learner=?''',(task_id,learner)).fetchone()
            if not a or a['flow']!='self':raise ValueError('自评作答不存在。')
            if not c.execute("SELECT 1 FROM d_exposures WHERE learner=? AND task_id=? AND kind='self_check'",(learner,task_id)).fetchone():raise ValueError('请先查看答案再自评。')
            old=c.execute('SELECT level FROM d_self_reports WHERE attempt_id=?',(a['id'],)).fetchone()
            if old and old[0]!=level:raise ValueError('本题已保存自评，旧页面不能覆盖。')
            c.execute('INSERT OR IGNORE INTO d_self_reports VALUES(?,?,?,?)',(a['id'],level,occurred_at,time.time()))
            c.execute('INSERT OR IGNORE INTO d_jobs(attempt_id,learner) VALUES(?,?)',(a['id'],learner))
        return {'synced':True,'task_id':task_id,'self_rating':level}
