"""Actual source events, atomic observation cursor and current student-granted teacher access."""
from contextlib import closing
from copy import deepcopy
import json
import sqlite3
import unittest
from unittest.mock import patch

from tests import test_ict_practice_library as fixtures
from tests.ict_local_fixtures import KEY,PASSWORD
from ict_agent.classes import ClassService
from ict_agent.identity import AccessError
from ict_agent.models import ArtifactRef

try:
    from ict_agent.practice_observations import PracticeEvidenceService
except ImportError:PracticeEvidenceService=None


class PracticeObservationTests(unittest.TestCase):
    source=fixtures.PracticeLibraryTests.source
    token=fixtures.PracticeLibraryTests.token
    send=fixtures.PracticeLibraryTests.send
    write_sources=fixtures.PracticeLibraryTests.write_sources

    def setUp(self):
        self.assertIsNotNone(PracticeEvidenceService,'Actual practice must reach a scoped canonical observation and teacher receipt')
        fixtures.PracticeLibraryTests.setUp(self)
        self.classes=ClassService(self.store,self.auth,server_key=KEY,clock=self.clock)
        self.cl=self.classes.create(self.teacher.token,'真实练习联动验收班',command_id='observation-class')
        self.join_serial=0;self.join()
        self.evidence=PracticeEvidenceService(self.store,self.auth,self.service,self.lib,clock=self.clock)

    def join(self,student=0):
        self.join_serial+=1
        code=self.classes.get_invite(self.teacher.token,self.cl['id'])['code']
        preview=self.classes.preview_join(self.token(student),code)
        self.classes.confirm_join(self.token(student),preview['intent_token'],command_id='observation-join-'+str(self.join_serial))

    def core(self,answer='B',event_id='core-answer',*,student=0):
        token=self.token(student)
        s=self.service.invoke(token,'create_session',dict(request_id='observation-session',core_ref=self.refs[0]))
        e=dict(event_id=event_id,session_id=s['id'],client_seq=1,kind='attempt',payload={'answer':answer},occurred_at='2000-01-01T00:00:00Z')
        with patch('learning_events.time.time',return_value=self.clock.now):self.service.invoke(token,'event',e)
        return s,e

    def sync(self,student=0,**kw):return self.evidence.sync(self.token(student),**kw)
    def records(self,student=0,**kw):return self.evidence.records(self.token(student),**kw)
    def teacher_records(self,teacher=None,learner=None,**kw):
        return self.evidence.teacher_records((teacher or self.teacher).token,self.cl['id'],learner or self.students[0].account['id'],**kw)
    def share(self,item,command='share-record',**kw):
        args=dict(command_id=command,include_history=False,reason='我选择将这一条练习原始记录交给本班教师复核。');args.update(kw)
        return self.evidence.share(self.token(),self.cl['id'],item['observation_ref'],**args)

    def test_both_real_sources_import_once_with_canonical_account_and_raw_source_lineage(self):
        self.clock.now+=1;self.core();self.send('check','library-original',answer='B')
        first=self.sync();self.assertEqual(first['imported'],2);self.assertFalse(first['pending'])
        second=self.sync();self.assertEqual(second['imported'],0);self.assertEqual(first['cursor_ref'],second['cursor_ref'])
        rows=self.records()['items'];self.assertEqual({r['source_kind'] for r in rows},{'learning_v1','collected_library'})
        for row in rows:
            self.assertEqual(row['learner_id'],self.students[0].account['id'])
            self.assertNotEqual(row['source_learner_id'],row['learner_id'])
            self.assertEqual(row['course_mapping_state'],'unconfirmed')
            ref=ArtifactRef.from_dict(row['observation_ref']);parents=self.store.input_refs(ref)
            self.assertIn(ArtifactRef.from_dict(row['raw_event_ref']),parents)
            self.assertIn(ArtifactRef.from_dict(row['question_snapshot']),parents)
        self.assertEqual(self.teacher_records()['items'],[],'No automatic sharing based only on a grade/scope label')

    def test_explicit_new_record_share_reaches_only_its_current_bound_teacher(self):
        self.clock.now+=1;self.send('check','to-teacher',answer='B');self.sync();row=self.records()['items'][0]
        grant=self.share(row);self.assertEqual(grant,self.share(row))
        seen=self.teacher_records()['items'];self.assertEqual(len(seen),1)
        self.assertEqual(seen[0]['input'],dict(action='check',answer='B'))
        self.assertFalse(seen[0]['source_comparison']['correct'])
        self.assertEqual(seen[0]['assessment_state'],'teacher_review_pending')
        self.assertEqual(seen[0]['grant_ref'],grant['grant_ref'])
        self.auth.register('unrelated_teacher',PASSWORD,'teacher');other=self.auth.login('unrelated_teacher',PASSWORD)
        with self.assertRaises(AccessError):self.teacher_records(teacher=other)
        with self.assertRaises(AccessError):self.teacher_records(teacher=self.students[1])
        with self.assertRaises(AccessError):self.teacher_records(learner=row['source_learner_id'])

    def test_teacher_receipt_includes_frozen_question_not_unverified_mapping_or_solution_media(self):
        self.clock.now+=1;self.send('check','frozen-problem',answer='B');self.sync();item=self.records()['items'][0]
        self.share(item)
        row=self.teacher_records()['items'][0];self.assertIn('question',row)
        self.assertEqual(row['question']['stem'],self.rows[0]['stem'])
        self.assertEqual(row['question']['options'],self.rows[0]['options'])
        self.assertEqual(row['question']['source_ref'],self.source())
        self.assertEqual([m['path'] for m in row['question']['media']],[self.public_image])
        self.assertNotIn('skills',row['question']);self.assertEqual(row['course_mapping_state'],'unconfirmed')

    def test_teacher_cannot_sync_as_a_student_or_claim_another_students_observation(self):
        with self.assertRaises(AccessError):self.evidence.sync(self.teacher.token)
        self.send('check','private',answer='A');self.sync();item=self.records()['items'][0]
        self.join(1)
        with self.assertRaises(AccessError):self.evidence.share(self.token(1),self.cl['id'],item['observation_ref'],command_id='steal',include_history=False,reason='假冒他人记录')
        self.assertEqual(self.records(1)['items'],[])

    def test_prebinding_history_requires_separate_explicit_consent(self):
        self.classes.leave(self.token(),self.cl['id'],command_id='leave-for-history')
        self.clock.now+=1;self.send('check','before-join',answer='B');self.sync();item=self.records()['items'][0]
        self.clock.now+=1;self.join()
        with self.assertRaises(AccessError) as e:self.share(item)
        self.assertEqual(e.exception.code,'practice_history_consent_required')
        grant=self.share(item,command='explicit-history',include_history=True,reason='我单独授权这一条入班前的记录用于本次教师复核。')
        self.assertTrue(grant['include_history']);self.assertEqual(len(self.teacher_records()['items']),1)

    def test_leave_rejoin_and_revocation_do_not_resurrect_prior_authorization(self):
        self.clock.now+=1;self.send('check','shared',answer='B');self.sync();row=self.records()['items'][0]
        original=self.share(row)
        self.evidence.revoke(self.token(),original['grant_ref'],command_id='withdraw')
        self.assertEqual(self.teacher_records()['items'],[])
        self.share(row)
        self.assertEqual(self.teacher_records()['items'],[],'Old nonce replay must not reactivate a revoked grant')
        new=self.share(row,command='share-again');self.assertEqual(len(self.teacher_records()['items']),1)
        self.classes.leave(self.token(),self.cl['id'],command_id='leave')
        with self.assertRaises(AccessError):self.teacher_records()
        self.clock.now+=1;self.join()
        self.assertEqual(self.teacher_records()['items'],[])
        self.share(row,command='new-binding-consent',include_history=True)
        self.assertEqual(len(self.teacher_records()['items']),1)

    def test_old_share_ack_identifies_current_revoked_status_without_reactivation(self):
        self.clock.now+=1;self.send('check','status-source',answer='B');self.sync();row=self.records()['items'][0]
        initial=self.share(row)
        revoked=self.evidence.revoke(self.token(),initial['grant_ref'],command_id='status-withdraw')
        replay=self.share(row)
        self.assertEqual(replay['grant_ref'],initial['grant_ref'])
        self.assertEqual(replay.get('current_state'),'revoked')
        self.assertEqual(replay['current_grant_ref'],revoked['grant_ref'])
        self.assertEqual(self.teacher_records()['items'],[])

    def test_old_share_ack_reports_changed_membership_instead_of_current_delivery(self):
        self.send('check','binding-status',answer='A');self.sync();row=self.records()['items'][0];initial=self.share(row)
        self.classes.leave(self.token(),self.cl['id'],command_id='status-leave')
        self.assertEqual(self.share(row).get('current_state'),'binding_inactive')
        self.clock.now+=1;self.join()
        replay=self.share(row)
        self.assertEqual(replay.get('current_state'),'binding_changed');self.assertEqual(replay['grant_ref'],initial['grant_ref'])
        self.assertEqual(self.teacher_records()['items'],[])

    def test_source_event_before_join_is_not_washed_into_a_later_event_first_answer(self):
        self.classes.leave(self.token(),self.cl['id'],command_id='leave-core')
        self.clock.now+=1;s,_=self.core()
        self.clock.now+=1;self.join();self.clock.now+=1
        changed=dict(event_id='core-change',session_id=s['id'],client_seq=2,kind='attempt',payload={'answer':'A'},occurred_at='2000-01-01T00:00:01Z')
        with patch('learning_events.time.time',return_value=self.clock.now):self.service.invoke(self.token(),'event',changed)
        self.sync();rows=self.records()['items'];old=next(r for r in rows if r['source_event_id']=='core-answer');new=next(r for r in rows if r['source_event_id']=='core-change')
        with self.assertRaises(AccessError):self.share(old)
        self.share(new)
        teacher=self.teacher_records()['items'][0]
        self.assertEqual(teacher['input'],{'answer':'A'})
        self.assertFalse(teacher['independent']);self.assertEqual(teacher['source_client_seq'],2)
        self.assertNotIn('first_answer',teacher)

    def test_raw_source_hash_tampering_rolls_back_observation_and_cursor(self):
        _,event=self.core()
        with self.practice.db(True) as c:
            row=c.execute('SELECT payload_json FROM l_events WHERE event_id=?',(event['event_id'],)).fetchone()
            changed=json.loads(row[0]);changed['input']['answer']='A'
            c.execute('UPDATE l_events SET payload_json=? WHERE event_id=?',(json.dumps(changed),event['event_id']))
        with self.assertRaises(AccessError):self.sync()
        self.assertEqual(self.records()['items'],[])
        with self.store._connection() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM ict_revisions WHERE json_extract(payload_json,'$.type')='practice_observation_cursor_v1'").fetchone()[0],0)

    def test_limit_cursor_recovers_all_sources_and_history_pages_without_duplicates(self):
        self.clock.now+=1;self.core()
        for i in range(3):self.send('draft','library-'+str(i),index=1,answer='A')
        page=self.sync(limit=1);self.assertEqual(page['imported'],2);self.assertTrue(page['pending'])
        self.sync(limit=1);last=self.sync(limit=1);self.assertFalse(last['pending'])
        records=self.records(limit=2);next_page=self.records(limit=2,before=records['next_cursor'])
        ids=[r['observation_ref']['id'] for p in (records,next_page) for r in p['items']]
        self.assertEqual(len(ids),4);self.assertEqual(len(set(ids)),4);self.assertIsNone(next_page['next_cursor'])

    def test_student_projection_does_not_leak_a_check_result_through_observation_api(self):
        self.clock.now+=1;self.core();self.sync();row=self.records()['items'][0]
        self.assertNotIn('source_comparison',row);self.assertNotIn('grading',row)
        raw=json.dumps(row,ensure_ascii=False)
        self.assertNotIn('correct',raw);self.assertNotIn('仅用于软件测试的解析',raw)

    def test_import_failure_preserves_primary_answer_and_retries_without_partial_cursor(self):
        self.send('check','committed-answer',answer='B')
        original=self.evidence._insert_once
        def fail(c,kind,oid,payload,refs=()):
            if payload.get('type')=='practice_observation_cursor_v1':raise RuntimeError('isolated projection fault')
            return original(c,kind,oid,payload,refs)
        with patch.object(self.evidence,'_insert_once',side_effect=fail):
            with self.assertRaises(RuntimeError):self.sync()
        self.assertEqual(self.records()['items'],[])
        self.assertEqual(self.lib.question(self.token(),'Q-one')['progress']['first_answer'],'B')
        self.assertEqual(self.sync()['imported'],1);self.assertEqual(self.sync()['imported'],0)

    def test_rejected_source_operation_is_not_a_student_wrong_answer(self):
        session=self.service.invoke(self.token(),'create_session',dict(request_id='rejected-session',core_ref=self.refs[0]))
        event=dict(event_id='rejected-self-report',session_id=session['id'],client_seq=1,kind='self_report',payload={'level':'all_correct'},occurred_at='2026-11-15T00:00:00Z')
        with patch('learning_events.time.time',return_value=self.clock.now):receipt=self.service.invoke(self.token(),'event',event)
        self.assertEqual(receipt['outcome'],'rejected');self.sync();record=self.records()['items'][0]
        self.share(record);row=self.teacher_records()['items'][0]
        self.assertFalse(row['accepted']);self.assertIsNone(row['source_comparison']['correct'])
        self.assertEqual(row['source_comparison']['status'],'rejected')

    def test_cold_reopen_preserves_cursor_observation_and_current_teacher_grant(self):
        from ict_agent.local_store import LocalStore
        from ict_agent.identity import IdentityService
        from ict_agent.practice_store import PracticeStore
        from ict_agent.practice_bridge import AuthenticatedLearningService
        from ict_agent.practice_library import PracticeLibraryService
        self.send('check','cold-observation',answer='B');first=self.sync();record=self.records()['items'][0];self.share(record)
        store=LocalStore.open(self.root,db_path=self.store.path,key_id=self.store._key_id)
        auth=IdentityService(store,server_key=KEY,clock=self.clock);practice=PracticeStore.open(store)
        learning=AuthenticatedLearningService(store,auth,practice,self.config,catalog=self.catalog)
        library=PracticeLibraryService(store,auth,practice,self.reader,clock=self.clock)
        self.evidence=PracticeEvidenceService(store,auth,learning,library,clock=self.clock)
        again=self.sync();self.assertEqual(again['imported'],0);self.assertEqual(again['cursor_ref'],first['cursor_ref'])
        self.assertEqual(self.teacher_records()['items'][0]['observation_ref'],record['observation_ref'])
