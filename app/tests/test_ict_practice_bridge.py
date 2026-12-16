"""Prospective authenticated practice only; all stores/content/accounts are synthetic."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sqlite3
import unittest

from content_catalog import ContentCatalog, content_hash, CHECKS
from learning_config import load_learning_config
from learning_store import StoreError as LearningError
from storage import Storage
from tests import test_content_catalog as content_fixtures
from tests.ict_local_fixtures import setup_local, PASSWORD, KEY
from ict_agent.identity import IdentityService, AccessError
from ict_agent.local_store import LocalStore
from ict_agent.store import StoreError

try:
    from ict_agent.practice_store import PracticeStore
    from ict_agent.practice_bridge import AuthenticatedLearningService
except ModuleNotFoundError:
    PracticeStore = AuthenticatedLearningService = None


class PracticeBridgeTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(PracticeStore, 'Instance-bound prospective practice store is missing')
        self.assertIsNotNone(AuthenticatedLearningService, 'Existing learning engine needs real authentication')
        self.root, self.store, self.clock = setup_local(self)
        self.auth = IdentityService(self.store, server_key=KEY, clock=self.clock)
        self.students = []
        for name in ('practice_one', 'practice_two'):
            self.auth.register(name, PASSWORD, 'student', display_name='相同昵称')
            self.students.append(self.auth.login(name, PASSWORD))
        self.auth.register('practice_teacher', PASSWORD, 'teacher')
        self.teacher = self.auth.login('practice_teacher', PASSWORD)
        self.practice = PracticeStore.create(self.store)
        f = content_fixtures.CatalogTests(); f.root = self.root / 'core'; f.root.mkdir()
        f.catalog = dict(schema_version=1, scope_id='scope', curriculum_id=None, grade=7,
                         skills=[dict(id='S01', title='测试知识点', prerequisites=[])])
        qs = [content_fixtures.question(k) for k in ('choice', 'written')]
        for q in qs:
            q['review'] = dict(status='approved',reviewer='SYNTHETIC TEST ONLY',
                reviewed_at='2026-11-15',reason='Synthetic contract fixture, not teaching approval',
                content_hash=content_hash(q),usage_scope='isolated tests only',checks=dict.fromkeys(CHECKS,True))
        self.refs = [q['ref'] for q in f.write(qs)]
        self.catalog = ContentCatalog(f.root, 'r1', content_mode='preview')
        self.config = load_learning_config()
        self.config.update(enabled=True, scope_id='scope', release_id='r1', content_mode='preview')
        self.service = AuthenticatedLearningService(self.store, self.auth, self.practice,
                                                   self.config, catalog=self.catalog)

    def invoke(self, operation, request=None, student=0):
        return self.service.invoke(self.students[student].token, operation, request)

    def home(self, student=0): return self.invoke('home', student=student)

    def session(self, student=0, kind=0):
        return self.invoke('create_session', dict(request_id='new-session-'+str(kind),
                                                 core_ref=self.refs[kind]), student)

    def event(self, session, kind='attempt', seq=1, payload=None):
        return dict(event_id='event-'+kind, session_id=session['id'], kind=kind, client_seq=seq,
                    payload={'answer':'A'} if payload is None else payload,
                    occurred_at='2026-11-15T00:00:00Z')

    def main_rows(self):
        with self.store._connection() as c:
            names=[r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
            return {n:[tuple(r) for r in c.execute('SELECT * FROM '+n+' ORDER BY rowid')] for n in names}

    def test_create_open_is_explicit_preserves_all_parent_tables_and_schema(self):
        before=self.main_rows(); self.assertEqual(len(before),24)
        reopened=PracticeStore.open(self.store)
        self.assertEqual(reopened.instance_id,self.practice.instance_id)
        self.assertEqual(reopened.parent_instance_id,self.store._instance_id)
        self.assertEqual(self.main_rows(),before)
        self.assertEqual(list(self.root.glob('*.bak')),[])
        with reopened.db() as c:
            self.assertEqual([r[0] for r in c.execute('SELECT version FROM l_migrations ORDER BY version')],[1,2])
            self.assertEqual(c.execute('SELECT count(*) FROM d_learners').fetchone()[0],0)
        with self.assertRaises(StoreError): PracticeStore.create(self.store)

    def test_missing_open_does_not_create_and_old_database_is_not_claimed_or_migrated(self):
        sub=self.root/'missing';sub.mkdir()
        parent=LocalStore.create(sub,db_path=sub/'ict.sqlite3',key_id=hashlib.sha256(KEY).hexdigest())
        with self.assertRaises(StoreError): PracticeStore.open(parent)
        self.assertFalse((sub/'practice-v1.sqlite3').exists())
        old=Storage(sub/'practice-v1.sqlite3',demo_pending=True)
        uid=old.create_learner();before=Path(old.path).read_bytes()
        with self.assertRaises(StoreError): PracticeStore.open(parent)
        with self.assertRaises(StoreError): PracticeStore.create(parent)
        self.assertEqual(Path(old.path).read_bytes(),before)
        self.assertTrue(old.learner_exists(uid))

    def test_wrong_instance_and_modified_schema_fail_closed(self):
        original=self.store._instance_id
        self.store._instance_id='0'*32
        try:
            with self.assertRaises(StoreError): PracticeStore.open(self.store)
        finally:self.store._instance_id=original
        with closing(sqlite3.connect(self.practice.path)) as c,c:
            c.execute('CREATE TABLE unexpected_history(id TEXT)')
        with self.assertRaises(StoreError): PracticeStore.open(self.store)
        with self.assertRaises(StoreError): self.home()

    def test_same_nickname_accounts_get_distinct_stable_nonaccount_learner_ids(self):
        one=self.home();two=self.home(1)
        self.assertNotEqual(one['learner'],two['learner'])
        for i,h in enumerate((one,two)):
            self.assertNotEqual(h['learner'],self.students[i].account['id'])
            ctx=h['authenticated_identity']
            self.assertEqual(ctx['account_id'],self.students[i].account['id'])
            self.assertEqual(ctx['learner_id'],h['learner'])
            self.assertEqual(ctx['practice_instance_id'],self.practice.instance_id)
            self.assertEqual(ctx['history_policy'],'prospective_only')
        self.service=AuthenticatedLearningService(self.store,self.auth,PracticeStore.open(self.store),
                                                  self.config,catalog=self.catalog)
        self.assertEqual(self.home()['learner'],one['learner'])
        with self.practice.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM p_bindings').fetchone()[0],2)

    def test_concurrent_home_allocates_once(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            homes=list(pool.map(lambda _:self.home(),range(4)))
        self.assertEqual(len({h['learner'] for h in homes}),1)
        with self.practice.db() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM d_learners').fetchone()[0],1)
            self.assertEqual(c.execute('SELECT count(*) FROM p_bindings').fetchone()[0],1)

    def test_old_uuid_teacher_invalid_and_logged_out_sessions_never_allocate(self):
        for token in ('a'*32,'not-a-session',self.teacher.token):
            with self.assertRaises(AccessError): self.service.invoke(token,'home')
        self.auth.logout(self.students[0].token)
        with self.assertRaises(AccessError): self.home()
        with self.practice.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM p_bindings').fetchone()[0],0)

    def test_disabled_account_and_expired_session_cannot_read_existing_content(self):
        session=self.session()
        with self.store._connection(True) as c:
            c.execute('UPDATE ict_accounts SET disabled=1 WHERE id=?',(self.students[0].account['id'],))
        with self.assertRaises(AccessError):self.invoke('session',{'id':session['id']})
        with self.store._connection(True) as c:c.execute('UPDATE ict_accounts SET disabled=0')
        self.clock.now+=1800
        with self.assertRaises(AccessError):self.invoke('session',{'id':session['id']})

    def test_real_existing_session_engine_enforces_actor_on_read_and_event_replay(self):
        s=self.session();e=self.event(s)
        receipt=self.invoke('event',e)
        self.assertEqual(receipt,self.invoke('event',e))
        self.assertEqual(receipt['schema_version'],1)
        self.assertTrue(receipt['data']['correct'])
        with self.assertRaises(LearningError):self.invoke('session',{'id':s['id']},1)
        with self.assertRaises(LearningError):self.invoke('event',e,1)
        changed=deepcopy(e);changed['payload']['answer']='B'
        with self.assertRaises(LearningError) as error:self.invoke('event',changed)
        self.assertEqual(error.exception.status,409)
        with self.practice.db() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM l_events').fetchone()[0],1)
            raw=json.loads(c.execute('SELECT payload_json FROM l_events').fetchone()[0])
            self.assertEqual(raw['input']['answer'],'A')
            self.assertEqual(json.loads(c.execute('SELECT question_ref_json FROM l_sessions').fetchone()[0]),self.refs[0])

    def test_learning_group_uses_existing_round_engine_not_retired_daily_groups(self):
        group=self.invoke('create_round',dict(request_id='group-command',stage='daily'))
        self.assertGreaterEqual(group['total'],1)
        self.assertEqual(group['id'],self.invoke('create_round',dict(request_id='group-command',stage='daily'))['id'])
        s=self.invoke('create_session',dict(request_id='group-session',item_id=group['items'][0]['id']))
        self.invoke('event',self.event(s))
        seq=2
        if s['assessment_mode']=='self':
            self.invoke('event',self.event(s,'reveal_request',seq,{}));seq+=1
            self.invoke('event',self.event(s,'self_report',seq,{'level':'partial'}));seq+=1
        self.invoke('event',self.event(s,'finish',seq,{}))
        current=self.invoke('round',{'id':group['id']})
        self.assertEqual(current['completed'],1)
        self.assertIn(group['id'],[r['id'] for r in self.invoke('history')['rounds']])
        with self.assertRaises(LearningError):self.invoke('round',{'id':group['id']},1)
        with self.practice.db() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM d_groups').fetchone()[0],0)
            self.assertEqual(c.execute('SELECT count(*) FROM l_rounds').fetchone()[0],1)
            self.assertEqual(c.execute('SELECT source FROM l_sessions WHERE id=?',(s['id'],)).fetchone()[0],'daily')

    def test_paper_first_answer_reveal_self_report_and_finish_are_separate_real_events(self):
        s=self.session(kind=1)
        self.assertEqual(s['assessment_mode'],'self')
        a=self.invoke('event',self.event(s,payload={'answer':'纸上作答','steps':'纸面过程另存'}))
        self.assertNotIn('correct',a['data'])
        reveal=self.invoke('event',self.event(s,'reveal_request',2,{}))
        self.assertTrue(reveal['data']['granted'])
        self.invoke('event',self.event(s,'self_report',3,{'level':'all_correct'}))
        self.invoke('event',self.event(s,'finish',4,{}))
        with self.practice.db() as c:
            rows=c.execute('SELECT kind,payload_json FROM l_events ORDER BY client_seq').fetchall()
        self.assertEqual([r[0] for r in rows],['attempt','reveal_request','self_report','finish'])
        first=json.loads(rows[0][1]);self.assertEqual(first['input']['answer'],'纸上作答')
        self.assertIsNone(first['facts']['grading']['correct'])
        self.assertFalse(first['facts']['help_before_attempt'])

    def test_client_cannot_select_learner_restore_admin_or_use_dynamic_method(self):
        for operation in ('restore','create_learner','create_group','next_day','reports','__dict__'):
            with self.assertRaises(AccessError):self.invoke(operation,{'learner':'a'*32})
        with self.assertRaises(AccessError):self.invoke('session',{'id':'not-owned','learner':'a'*32})
        with self.assertRaises(LearningError):self.invoke('create_session',dict(request_id='bad',core_ref=self.refs[0],learner='a'*32))

    def test_retired_daily_mutators_are_unavailable_even_on_new_sidecar(self):
        uid=self.home()['learner']
        for method,args in [('create_learner',()),('create_group',(uid,'2026-11-15',[])),
                            ('save_attempt',(uid,{})),('reveal_answer',(uid,'t')),('assess',(uid,'t','partial'))]:
            with self.assertRaises(StoreError):getattr(self.practice,method)(*args)
        with self.practice.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM d_groups').fetchone()[0],0)

    def test_read_connection_is_query_only_and_constructor_never_opens_old_sources(self):
        with self.practice.db() as c:
            with self.assertRaises(sqlite3.OperationalError):c.execute("INSERT INTO d_learners VALUES('bad',0)")
        before={p.name for p in self.root.iterdir()}
        PracticeStore.open(self.store)
        self.assertEqual(before,{p.name for p in self.root.iterdir()})
        self.assertFalse(self.practice.demo_pending)
        self.assertIsNone(self.practice.bank_path)


if __name__=='__main__':unittest.main()
