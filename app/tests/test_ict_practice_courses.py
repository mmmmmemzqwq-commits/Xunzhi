"""Prospective exact-course practice reaches a bound teacher without per-event sharing."""
from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from content_catalog import ContentCatalog,content_hash,CHECKS
from ict_agent.identity import AccessError
from ict_agent.models import ArtifactRef
from ict_agent.practice_bridge import AuthenticatedLearningService
from ict_agent.practice_observations import PracticeEvidenceService
from tests import test_ict_practice_assessments as fixtures
from tests import test_content_catalog as content_fixtures
from tests.ict_local_fixtures import PASSWORD

try:
    from ict_agent.practice_courses import PracticeCourseService
except ModuleNotFoundError:PracticeCourseService=None


class PracticeCourseTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(PracticeCourseService,'Class-linked prospective practice needs verified creation provenance, not S01 guessing')
        fixtures.PracticeAssessmentTests.setUp(self)
        self.course_fixture=content_fixtures.CatalogTests();self.course_fixture.root=self.root/'verified-course';self.course_fixture.root.mkdir()
        self.course_fixture.catalog=deepcopy(self.questions.catalog.catalog()['catalog'])
        q=content_fixtures.question('choice')
        q['review']=dict(status='approved',reviewer='SYNTHETIC TEST ONLY',reviewed_at='2026-11-15',
            reason='Synthetic interoperability verification; not teaching approval',content_hash=content_hash(q),
            usage_scope='isolated tests only',checks=dict.fromkeys(CHECKS,True))
        self.course_refs=[r['ref'] for r in self.course_fixture.write([q])]
        self.catalog=ContentCatalog(self.course_fixture.root,'r1',content_mode='preview')
        self.config=dict(self.config,scope_id=self.catalog.catalog['scope_id'])
        self.service=AuthenticatedLearningService(self.store,self.auth,self.practice,self.config,catalog=self.catalog)
        self.evidence=PracticeEvidenceService(self.store,self.auth,self.service,self.lib,clock=self.clock)
        self.courses=PracticeCourseService(self.store,self.auth,self.evidence,self.knowledge,clock=self.clock)
        self.assessments=fixtures.PracticeAssessmentService(self.store,self.auth,self.evidence,self.knowledge,clock=self.clock)
        self.teacher_records=lambda:self.evidence.teacher_records(self.teacher.token,self.cl['id'],self.sid)['items']

    def start(self,key='course-start',**kw):
        args=dict(core_ref=self.course_refs[0],command_id=key);args.update(kw)
        with patch('learning_store.time.time',return_value=self.clock.now):
            return self.courses.start_session(self.token(),self.cl['id'],**args)

    def answer(self,session,key='course-answer',answer='B'):
        self.clock.now+=1
        e=dict(event_id=key,session_id=session['id'],client_seq=1,kind='attempt',payload={'answer':answer},occurred_at='2000-01-01T00:00:00Z')
        with patch('learning_events.time.time',return_value=self.clock.now):self.service.invoke(self.token(),'event',e)
        self.sync()

    def test_matching_full_catalog_new_session_auto_syncs_to_current_teacher_without_share(self):
        result=self.start();self.answer(result['source'])
        seen=self.teacher_records();self.assertEqual(len(seen),1);self.assertEqual(seen[0]['input'],{'answer':'B'})
        self.assertEqual(seen[0]['course_mapping_state'],'unconfirmed');self.assertEqual(seen[0]['assessment_state'],'teacher_review_pending')
        self.assertFalse(seen[0]['independent'])
        grant=ArtifactRef.from_dict(seen[0]['grant_ref']);p=self.store.load_revision(grant)
        self.assertEqual(p['authorization'],'class_linked_prospective_practice')
        self.assertEqual(p['course_context_ref'],result['context_ref']);self.assertIn(ArtifactRef.from_dict(result['context_ref']),self.store.input_refs(grant))
        meta=self.evidence.teacher_records(self.teacher.token,self.cl['id'],self.sid)
        self.assertEqual(meta['source_coverage'],'explicit_and_verified_prospective_class_practice')
        self.assertEqual(seen[0]['course_context_ref'],result['context_ref'])
        self.assertEqual(self.errors(),[],'Automatic receipt is not a released grade')
        self.assertEqual(result,self.start(),'Same creation command must retain its original source/context')

    def test_equal_scope_and_skill_ids_but_different_full_catalog_rejected_before_source_creation(self):
        self.catalog.catalog['skills'][0]['description']='A different course catalog with the same IDs is not verified mapping.'
        with self.assertRaises(AccessError) as e:self.start()
        self.assertEqual(e.exception.code,'practice_course_catalog_unconfirmed')
        with self.practice.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM l_sessions').fetchone()[0],0)

    def test_existing_unqualified_session_is_never_retroactively_adopted(self):
        old=self.service.invoke(self.token(),'create_session',dict(request_id='old-unqualified',core_ref=self.course_refs[0]));self.answer(old,'old-answer')
        fresh=self.start();self.answer(fresh['source'],'fresh-answer')
        self.assertNotEqual(old['id'],fresh['source']['id'])
        seen=self.teacher_records();self.assertEqual([r['source_event_id'] for r in seen],['fresh-answer'])
        self.assertEqual(len(self.records()['items']),2)

    def test_source_commit_then_main_finalization_fault_recovers_same_prepared_nonce_and_late_projection(self):
        original=self.courses._finalize
        with patch.object(self.courses,'_finalize',side_effect=RuntimeError('isolated main finalization fault')):
            with self.assertRaises(RuntimeError):self.start()
        with self.practice.db() as c:
            rows=c.execute('SELECT id FROM l_sessions').fetchall();self.assertEqual(len(rows),1);sid=rows[0][0]
        self.answer({'id':sid},'during-main-gap');self.assertEqual(self.teacher_records(),[])
        recovered=self.start();self.assertEqual(recovered['source']['id'],sid)
        self.assertEqual([r['source_event_id'] for r in self.teacher_records()],['during-main-gap'])
        self.assertEqual(recovered,self.start())
        with self.practice.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM l_sessions').fetchone()[0],1)

    def test_membership_change_between_prepare_and_source_cannot_finalize_or_resurrect_on_rejoin(self):
        invoke=self.service.invoke
        def leave_before_source(token,operation,request=None):
            if operation=='create_session':self.classes.leave(self.token(),self.cl['id'],command_id='course-leave-mid-create')
            return invoke(token,operation,request)
        with patch.object(self.service,'invoke',side_effect=leave_before_source),self.assertRaises(AccessError):self.start()
        self.clock.now+=1;self.join()
        with self.assertRaises(AccessError):self.start()
        self.assertEqual(self.teacher_records(),[])

    def test_group_creation_context_covers_later_item_sessions_and_sync_replay_is_idempotent(self):
        with patch('learning_store.time.time',return_value=self.clock.now):
            result=self.courses.start_round(self.token(),self.cl['id'],stage='daily',command_id='course-group')
        self.assertEqual(result['status'],'class_linked');item=result['source']['items'][0]
        session=self.service.invoke(self.token(),'create_session',dict(request_id='group-child-session',item_id=item['id']))
        self.answer(session,'group-answer');seen=self.teacher_records();self.assertEqual(len(seen),1)
        self.sync();self.assertEqual(self.teacher_records()[0]['grant_ref'],seen[0]['grant_ref'])
        self.assertEqual(self.store.load_revision(ArtifactRef.from_dict(seen[0]['grant_ref']))['course_context_ref'],result['context_ref'])

    def test_preexisting_group_is_not_relabelled_as_prospectively_class_created(self):
        old=self.service.invoke(self.token(),'create_round',dict(request_id='old-group',stage='daily'))
        with self.assertRaises(AccessError) as e:self.courses.start_round(self.token(),self.cl['id'],stage='daily',command_id='adopt-old-group')
        self.assertEqual(e.exception.code,'practice_course_source_preexisting')
        session=self.service.invoke(self.token(),'create_session',dict(request_id='old-group-session',item_id=old['items'][0]['id']))
        self.answer(session,'old-group-answer');self.assertEqual(self.teacher_records(),[])

    def test_record_revoke_is_not_undone_by_sync_or_later_answers(self):
        result=self.start();self.answer(result['source']);g=self.teacher_records()[0]['grant_ref']
        self.evidence.revoke(self.token(),g,command_id='revoke-auto-receipt');self.sync();self.assertEqual(self.teacher_records(),[])
        e=dict(event_id='second-after-revoke',session_id=result['source']['id'],client_seq=2,kind='attempt',payload={'answer':'A'},occurred_at='2000-01-01T00:00:01Z')
        self.clock.now+=1
        with patch('learning_events.time.time',return_value=self.clock.now):self.service.invoke(self.token(),'event',e)
        self.sync();self.assertEqual([r['source_event_id'] for r in self.teacher_records()],['second-after-revoke'])

    def test_teacher_and_unbound_student_cannot_create_context_or_access_others_source(self):
        for token in (self.teacher.token,self.token(1)):
            with self.subTest(token=token[:3]),self.assertRaises(AccessError):
                self.courses.start_session(token,self.cl['id'],core_ref=self.course_refs[0],command_id='wrong-owner')
        with self.assertRaises(AccessError):self.start(core_ref={'namespace':'collected','question_id':'Q-one','content_hash':'a'*64})
        with self.practice.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM l_sessions').fetchone()[0],0)

    def test_rejoin_does_not_reuse_prior_context_but_new_context_has_new_membership(self):
        first=self.start();self.answer(first['source']);self.classes.leave(self.token(),self.cl['id'],command_id='course-leave')
        self.clock.now+=1;self.join();self.sync();self.assertEqual(self.teacher_records(),[])
        second=self.start(key='new-membership-course');self.answer(second['source'],'new-membership-answer')
        seen=self.teacher_records();self.assertEqual(len(seen),1);self.assertEqual(seen[0]['source_event_id'],'new-membership-answer')
        self.assertNotEqual(first['context_ref'],second['context_ref'])

    def test_creation_receipt_tampered_to_older_matching_session_is_not_adopted(self):
        old=self.service.invoke(self.token(),'create_session',dict(request_id='preexisting-same-question',core_ref=self.course_refs[0]))
        invoke=self.service.invoke
        def swapped(token,operation,request=None):
            created=invoke(token,operation,request)
            if operation=='create_session':
                with self.practice.db(True) as c:
                    row=c.execute("SELECT response_json FROM l_commands WHERE operation='create_session' AND request_id=?",(request['request_id'],)).fetchone()
                    payload=json.loads(row[0]);payload['id']=old['id']
                    c.execute("UPDATE l_commands SET response_json=? WHERE operation='create_session' AND request_id=?",(json.dumps(payload),request['request_id']))
                return old
            return created
        with patch.object(self.service,'invoke',side_effect=swapped),self.assertRaises(AccessError):self.start()
        self.assertEqual(self.teacher_records(),[])

    def test_same_creation_command_changed_request_conflicts_without_another_source(self):
        self.start()
        with self.assertRaises(AccessError):self.courses.start_round(self.token(),self.cl['id'],stage='daily',command_id='course-start')
        with self.practice.db() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM l_sessions').fetchone()[0],1)
            self.assertEqual(c.execute('SELECT count(*) FROM l_rounds').fetchone()[0],0)

    def test_automatic_receipt_can_be_reviewed_released_and_explained_on_same_student_graph(self):
        result=self.start();self.answer(result['source']);row=self.teacher_records()[0];g=dict(grant_ref=row['grant_ref'])
        draft=self.draft(row,g);release=self.release(row,g,draft)
        self.assertEqual(self.errors()[0]['grading_ref'],release['grading_ref'])
        graph=self.knowledge.graph(self.token(),self.cl['id'],self.sid)
        node=next(n for n in graph['nodes'] if n.get('skill_id')=='S01' and n['kind']=='skill')
        self.assertEqual(node['confirmed_errors'],1);self.assertEqual(node['independent_families'],0)
        self.assertEqual(node['evidence'][0]['source_observation_ref'],row['observation_ref'])

    def test_already_verified_group_can_resume_with_new_ui_command_without_relabelling_it(self):
        first=self.courses.start_round(self.token(),self.cl['id'],stage='daily',command_id='first-qualified-group')
        second=self.courses.start_round(self.token(),self.cl['id'],stage='daily',command_id='resume-qualified-group')
        self.assertEqual(first['context_ref'],second['context_ref']);self.assertEqual(first['source']['id'],second['source']['id'])


for _name in ('source','token','send','write_sources','join','sync','records','share','core','observed','draft','release','feedback','errors'):
    setattr(PracticeCourseTests,_name,getattr(fixtures.PracticeAssessmentTests,_name))
