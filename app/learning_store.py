"""Additive learning storage. Private snapshots must be filtered by the future API."""
from contextlib import closing,contextmanager
from datetime import date
import hashlib
import json
from pathlib import Path
import sqlite3
import time
import uuid

from content_catalog import content_hash, exposure_key
from learning_config import validate_learning_config
from storage import today

SCHEMA = Path(__file__).with_name('learning_schema.sql').read_text(encoding='utf-8')
SCHEMA_V2 = Path(__file__).with_name('learning_schema_v2.sql').read_text(encoding='utf-8')


def _schema_signature(c):
    # Version 1 DDL is immutable: compare constraints, partial indexes and FK SQL too.
    return [(r[0], r[1], r[2], ' '.join((r[3] or '').split())) for r in c.execute(
        "SELECT type,name,tbl_name,sql FROM sqlite_master WHERE name GLOB 'l_*' ORDER BY type,name")]


with closing(sqlite3.connect(':memory:')) as _schema_db:
    _schema_db.executescript(SCHEMA)
    EXPECTED_SCHEMA = _schema_signature(_schema_db)
    _schema_db.executescript(SCHEMA_V2)
    EXPECTED_SCHEMA_V2 = _schema_signature(_schema_db)


class StoreError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _require(value, message, status=400):
    if not value: raise StoreError(status, message)


@contextmanager
def _borrow(connection):
    _require(connection.in_transaction,'Command requires active transaction',409)
    name='learning_command_'+uuid.uuid4().hex
    connection.execute('SAVEPOINT '+name)
    try:
        yield connection
        connection.execute('RELEASE '+name)
    except Exception:
        connection.execute('ROLLBACK TO '+name)
        connection.execute('RELEASE '+name)
        raise


def _json(value):
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise StoreError(400, 'Invalid JSON payload') from exc


def _id(value):
    return isinstance(value, str) and 0 < len(value.strip()) <= 128


def _backup(storage, target):
    # Use a separate reader: backup on the connection holding BEGIN IMMEDIATE can hang.
    with storage.db() as source, closing(sqlite3.connect(target)) as destination:
        source.backup(destination)


def migrate(storage):
    """Explicit opt-in only; backup includes WAL and precedes transactional DDL."""
    path = Path(storage.path)
    _require(path.is_file(), 'An existing Storage database is required')
    backup_path = None
    with storage.db(write=True) as c:
        existing = c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='l_migrations'").fetchone()
        if existing:
            versions = [r[0] for r in c.execute('SELECT version FROM l_migrations ORDER BY version')]
            _require(versions in ([1],[1,2]), 'Unknown or incomplete learning schema', 503)
            expected=EXPECTED_SCHEMA if versions==[1] else EXPECTED_SCHEMA_V2
            _require(_schema_signature(c) == expected, 'Learning schema structure differs from its version; restore an isolated verified copy for investigation', 503)
            if versions==[1,2]:return {'version': 2, 'backup_path': None}
        else:
            _require(c.execute("SELECT name FROM sqlite_master WHERE name='d_learners'").fetchone(), 'Legacy learner table missing')
        backup_path = str(path)+'.before-learning-'+('v2-' if existing else 'v1-')+uuid.uuid4().hex+'.bak'
        _backup(storage, backup_path)
        # executescript implicitly commits; execute each DDL inside the existing transaction.
        if not existing:
            for statement in SCHEMA.split(';'):
                if statement.strip(): c.execute(statement)
            c.execute('INSERT INTO l_migrations VALUES(1,?)', (time.time(),))
        for statement in SCHEMA_V2.split(';'):
            if statement.strip():c.execute(statement)
        c.execute('INSERT INTO l_migrations VALUES(2,?)', (time.time(),))
    return {'version': 2, 'backup_path': backup_path}


def _decode(row):
    result = dict(row)
    for key in list(result):
        if key.endswith('_json'):
            result[key[:-5]] = json.loads(result.pop(key))
    return result


class LearningStore:
    def __init__(self, storage, *, catalog=None, config=None):
        self.storage = storage
        self.catalog = catalog
        self.config = validate_learning_config(config) if config is not None else None
        self.migration = migrate(storage)

    def _owner(self, c, learner):
        _require(_id(learner) and c.execute('SELECT 1 FROM d_learners WHERE id=?', (learner,)).fetchone(), 'Unknown learner', 403)

    def _command(self, learner, operation, request_id, payload, create, connection=None):
        _require(_id(request_id), 'Request id required')
        payload_hash = hashlib.sha256(_json(payload).encode()).hexdigest()
        with (_borrow(connection) if connection is not None else self.storage.db(write=True)) as c:
            self._owner(c, learner)
            old = c.execute('SELECT * FROM l_commands WHERE learner=? AND operation=? AND request_id=?',
                            (learner, operation, request_id)).fetchone()
            if old:
                _require(old['payload_hash'] == payload_hash, 'Request id reused with a different payload', 409)
                return json.loads(old['response_json'])
            result = create(c)
            c.execute('INSERT INTO l_commands VALUES(?,?,?,?,?,?,?)',
                      (learner, operation, request_id, payload_hash, 200, _json(result), time.time()))
            return result

    def _round(self, c, learner, round_id):
        row = c.execute('SELECT * FROM l_rounds WHERE id=? AND learner=?', (round_id, learner)).fetchone()
        _require(row is not None, 'Round not owned by learner', 403)
        result = _decode(row)
        result['items'] = [_decode(item) for item in c.execute('SELECT * FROM l_items WHERE round_id=? ORDER BY position', (round_id,))]
        return result

    def get_round(self, learner, id):
        with self.storage.db() as c:
            self._owner(c, learner)
            return self._round(c, learner, id)

    def _session(self, c, learner, session_id):
        row = c.execute('SELECT * FROM l_sessions WHERE id=? AND learner=?', (session_id, learner)).fetchone()
        _require(row is not None, 'Session not owned by learner', 403)
        return _decode(row)

    def get_session(self, learner, id):
        with self.storage.db() as c:
            self._owner(c, learner)
            return self._session(c, learner, id)

    def _trusted_catalog(self, config, release, scope):
        _require(self.catalog is not None and self.catalog.release_id == release
                 and self.catalog.mode == config['content_mode']
                 and self.catalog.catalog['scope_id'] == scope
                 and self.catalog.catalog['curriculum_id'] == config['curriculum_id'],
                 'Matching validated catalog is required for new assignments', 503)

    def _snapshot(self, snapshot, ref, release_id):
        try:
            _require(snapshot['ref'] == ref and ref == dict(namespace='core', question_id='C-'+content_hash(snapshot)[:24],
                     content_hash=content_hash(snapshot)) and snapshot['release_id'] == release_id, 'Snapshot reference mismatch')
            _require(_id(snapshot['instance_id']) and snapshot['exposure_key'] == exposure_key(snapshot), 'Snapshot exposure identity mismatch')
            _require(snapshot['pool'] == 'practice' and snapshot['evaluation_only'] is False, 'Reserved content cannot be assigned')
            _require(self.catalog is not None and self.catalog.release_id == release_id, 'Fixed catalog version unavailable', 503)
            _require(self.catalog.get(ref) == snapshot, 'Snapshot differs from fixed catalog version')
        except (KeyError, TypeError, ValueError) as exc:
            if isinstance(exc, StoreError): raise
            raise StoreError(400, 'Invalid content snapshot') from exc

    def create_round(self, learner, day, stage, release_id, scope_id, config_snapshot, items, request_id, parent_id=None, *, connection=None, restarted_from=None):
        """Trusted planner API, never pass an HTTP request directly to this method."""
        payload = dict(day=day, stage=stage, release_id=release_id, scope_id=scope_id,
                       config_snapshot=config_snapshot, items=items, parent_id=parent_id)
        if restarted_from is not None:payload['restarted_from']=restarted_from
        def create(c):
            _require(isinstance(day, str), 'Invalid assignment day')
            try: _require(date.fromisoformat(day).isoformat() == day, 'Invalid assignment day')
            except ValueError as exc: raise StoreError(400, 'Invalid assignment day') from exc
            _require(stage in ('daily', 'remedial') and _id(release_id) and _id(scope_id), 'Invalid round scope/stage')
            try: config = validate_learning_config(config_snapshot)
            except ValueError as exc: raise StoreError(400, str(exc)) from exc
            _require(config['scope_id'] == scope_id and config['release_id'] == release_id, 'Configuration snapshot mismatch')
            _require(isinstance(items, list) and 1 <= len(items) <= config['max_daily_items' if stage == 'daily' else 'max_optional_items'], 'Invalid round size')
            if stage == 'daily':
                _require(parent_id is None, 'Daily round has no parent')
                if restarted_from is None:
                    old = c.execute("SELECT id FROM l_rounds WHERE learner=? AND day=? AND stage='daily' ORDER BY generation DESC LIMIT 1", (learner, day)).fetchone()
                    generation=0
                else:
                    original=self._round(c,learner,restarted_from)
                    _require(original['day']==day and original['stage']=='daily','仅支持重置今日学习题组。',409)
                    latest=c.execute("SELECT id,generation,restarted_from FROM l_rounds WHERE learner=? AND day=? AND stage='daily' ORDER BY generation DESC LIMIT 1",(learner,day)).fetchone()
                    if latest['restarted_from']==restarted_from:return self._round(c,learner,latest['id'])
                    _require(latest['id']==restarted_from,'已有更新的题组，请返回首页继续当前题组。',409)
                    generation=latest['generation']+1;old=None
            else:
                _require(restarted_from is None,'补练不能作为重置题组。')
                generation=0
                _require(_id(parent_id), 'Remedial round needs parent')
                parent = c.execute('SELECT * FROM l_rounds WHERE id=? AND learner=?', (parent_id, learner)).fetchone()
                _require(parent is not None, 'Parent not owned by learner', 403)
                _require(parent['stage'] == 'daily' and parent['state'] == 'finished' and parent['day'] == day
                         and parent['scope_id'] == scope_id, 'Parent must be a finished daily round from the same day/scope')
                old = c.execute("SELECT id FROM l_rounds WHERE parent_id=? AND stage='remedial'", (parent_id,)).fetchone()
            if old: return self._round(c, learner, old['id'])
            self._trusted_catalog(config, release_id, scope_id)
            refs = set()
            for item in items:
                _require(isinstance(item, dict) and set(item) == {'question_ref', 'snapshot', 'mode', 'reason'}, 'Invalid item fields')
                _require(item['mode'] in ('practice', 'check') and isinstance(item['reason'], dict), 'Invalid item mode/reason')
                self._snapshot(item['snapshot'], item['question_ref'], release_id)
                key = _json(item['question_ref']); _require(key not in refs, 'Duplicate round question'); refs.add(key)
            rid = uuid.uuid4().hex
            c.execute('INSERT INTO l_rounds(id,learner,day,stage,parent_id,request_id,release_id,scope_id,config_snapshot_json,created,generation,restarted_from) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                      (rid,learner,day,stage,parent_id,request_id,release_id,scope_id,_json(config),time.time(),generation,restarted_from))
            for position, item in enumerate(items):
                c.execute('INSERT INTO l_items(id,round_id,position,question_ref_json,snapshot_json,release_id,scope_id,config_snapshot_json,mode,reason_json) VALUES(?,?,?,?,?,?,?,?,?,?)',
                          (uuid.uuid4().hex,rid,position,_json(item['question_ref']),_json(item['snapshot']),release_id,scope_id,_json(config),item['mode'],_json(item['reason'])))
            return self._round(c, learner, rid)
        return self._command(learner, 'create_round', request_id, payload, create, connection=connection)

    def create_session(self, learner, request, *, connection=None):
        _require(isinstance(request, dict) and set(request) in ({'request_id','item_id'}, {'request_id','core_ref'}), 'Only request_id and exactly one item_id/core_ref are accepted')
        def create(c):
            item_id = request.get('item_id')
            if 'item_id' in request:
                _require(_id(item_id), 'Invalid item id')
                item = c.execute('SELECT i.*,r.learner,r.day FROM l_items i JOIN l_rounds r ON r.id=i.round_id WHERE i.id=? AND r.learner=?', (item_id,learner)).fetchone()
                _require(item is not None, 'Item not owned by learner', 403)
                existing = c.execute('SELECT id FROM l_sessions WHERE item_id=?', (item_id,)).fetchone()
                if existing: return self._session(c, learner, existing['id'])
                _require(item['state'] == 'open', 'Item is already terminal', 409)
                q = json.loads(item['snapshot_json']); ref=json.loads(item['question_ref_json'])
                mode, source, day = item['mode'], 'daily', item['day']
                release, scope, config = item['release_id'], item['scope_id'], json.loads(item['config_snapshot_json'])
            else:
                _require(self.catalog is not None and self.config is not None, 'Published content is not configured', 503)
                try: q = self.catalog.get(request['core_ref'])
                except ValueError as exc: raise StoreError(400, 'Unknown fixed core reference') from exc
                from learning_clock import current_day
                ref=q['ref']; mode,source,day='practice','free',current_day(c,learner,today())
                release,scope,config=self.catalog.release_id,self.config['scope_id'],self.config
                _require(config['release_id'] == release and self.catalog.catalog['scope_id'] == scope
                         and config['content_mode'] == self.catalog.mode, 'Catalog/configuration mismatch', 503)
                self._trusted_catalog(config, release, scope)
                self._snapshot(q,ref,release)
                _require(not c.execute('SELECT 1 FROM l_content_blocks WHERE question_ref_json=?',(_json(ref),)).fetchone(),'题目已暂停发放。',409)
            sid=uuid.uuid4().hex
            c.execute('''INSERT INTO l_sessions(id,learner,item_id,question_ref_json,instance_id,exposure_key,
                snapshot_json,release_id,scope_id,config_snapshot_json,source,mode,assigned_day,created)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                (sid,learner,item_id,_json(ref),q['instance_id'],q['exposure_key'],_json(q),release,scope,_json(config),source,mode,day,time.time()))
            from learning_assessment import freeze
            session=self._session(c,learner,sid)
            freeze(c,session,new=True)
            return session
        return self._command(learner,'create_session',request.get('request_id'),request,create,connection=connection)

    def append_event(self, learner, event, *, connection=None):
        from learning_events import append_event
        return append_event(self, learner, event, connection=connection)

    def project_session(self, learner, session_id, *, through_seq=None):
        from learning_evidence import project_session
        return project_session(self, learner, session_id, through_seq=through_seq)
