"""Original prospective class authorization, separate from exact curricular mapping."""
from copy import deepcopy
import hashlib
import json
import unittest
from unittest.mock import patch
from content_catalog import ContentCatalog,content_hash,CHECKS
from ict_agent.identity import AccessError
from ict_agent.models import ArtifactRef
from tests import test_ict_practice_courses as fixtures
from tests import test_content_catalog as content_fixtures


class PracticeLibraryContextTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(hasattr(fixtures.PracticeCourseService,'link_library'),'Library needs prospective class authorization before original intents')
        fixtures.PracticeCourseTests.setUp(self)

    def link(self,key='library-class-link',**kw):
        args=dict(source_ref=self.source(),command_id=key);args.update(kw)
        return self.courses.link_library(self.token(),self.cl['id'],**args)

    def contextual(self,ctx,key='context-answer',answer='B',*,student=0,source=None):
        self.clock.now+=1;ref=source or self.source()
        seq=self.lib.question(self.token(student),ref['question_id'])['next_client_seq']
        body=dict(event_id=key,source_ref=ref,client_seq=seq,action='check',answer=answer,class_context_ref=ctx['class_context_ref'])
        result=self.lib.respond(self.token(student),body);self.sync(student)
        return result,body

    def install_exact_mapping(self,*,ambiguous=False,valid_source_hash=True):
        q=content_fixtures.question('choice');q.update(stem=self.rows[0]['stem'],options=deepcopy(self.rows[0]['options']),answer='A')
        q['source_refs']=[dict(qid=self.rows[0]['id'],content_hash=self.rows[0]['content_hash'],observation='synthetic source only')]
        provenance=hashlib.sha256(json.dumps(q['source_refs'],ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        q['review']=dict(status='approved',reviewer='SYNTHETIC TEST ONLY',reviewed_at='2026-11-15',reason='Synthetic exact source witness test',
            content_hash=content_hash(q),source_hash=provenance if valid_source_hash else '0'*64,usage_scope='isolated tests only',checks=dict.fromkeys(CHECKS,True))
        questions=[q]
        if ambiguous:
            other=deepcopy(q);other['stem']+='（另一个映射候选）';other['instance_id']='another-mapping-candidate';other['review']['content_hash']=content_hash(other);questions.append(other)
        rows=self.course_fixture.write(questions)
        core=ContentCatalog(self.course_fixture.root,'r1',content_mode='preview');self.service.engine.catalog=core
        return rows[0]['ref']

    def test_unknown_mapping_can_authorize_future_raw_record_but_never_claim_course_or_grade(self):
        ctx=self.link();self.assertEqual(ctx,self.link())
        self.assertEqual(ctx['mapping']['state'],'unconfirmed');self.assertNotIn('skills',ctx['mapping'])
        result,body=self.contextual(ctx);seen=self.teacher_records();self.assertEqual(len(seen),1)
        self.assertEqual(seen[0]['input'],{'action':'check','answer':'B'});self.assertFalse(seen[0]['independent'])
        self.assertEqual(seen[0]['class_context_ref'],ctx['class_context_ref']);self.assertEqual(self.errors(),[])
        event=self.store.load_revision(ArtifactRef.from_dict(result['event_ref']))
        self.assertEqual(event['class_context_ref'],ctx['class_context_ref'])
        self.assertIn(ArtifactRef.from_dict(ctx['class_context_ref']),self.store.input_refs(ArtifactRef.from_dict(result['event_ref'])))

    def test_preexisting_queued_and_committed_records_without_original_context_stay_private(self):
        old=dict(event_id='offline-before-context',source_ref=self.source(),client_seq=1,action='check',answer='B')
        ctx=self.link();self.lib.respond(self.token(),old);self.sync();self.assertEqual(self.teacher_records(),[])
        with self.assertRaises(AccessError):self.lib.respond(self.token(),dict(old,class_context_ref=ctx['class_context_ref']))
        self.contextual(ctx,key='after-context');self.assertEqual([r['source_event_id'] for r in self.teacher_records()],['after-context'])

    def test_wrong_actor_source_or_context_shape_never_consumes_sequence(self):
        ctx=self.link();self.join(1)
        with self.assertRaises(AccessError):self.contextual(ctx,student=1)
        with self.assertRaises(AccessError):self.contextual(ctx,source=self.source(1))
        with self.assertRaises(AccessError):self.contextual(dict(class_context_ref={'kind':'run','id':'forged','version':1,'digest':'a'*64}))
        self.assertEqual(self.lib.question(self.token(),'Q-one')['next_client_seq'],1)
        self.assertEqual(self.lib.question(self.token(1),'Q-one')['next_client_seq'],1)

    def test_leave_rejoin_preserves_own_primary_answer_without_reviving_old_teacher_context(self):
        ctx=self.link();self.classes.leave(self.token(),self.cl['id'],command_id='context-leave')
        result,body=self.contextual(ctx);self.assertTrue(result['acknowledged'])
        self.assertEqual(result['current_class_sharing_state'],'inactive_binding')
        self.clock.now+=1;self.join();self.sync();self.assertEqual(self.teacher_records(),[])
        replay=self.lib.respond(self.token(),body);self.assertEqual(replay['event_ref'],result['event_ref'])
        self.assertEqual(replay['current_class_sharing_state'],'inactive_binding')
        fresh=self.link(key='rejoined-context');self.contextual(fresh,key='fresh-membership-context')
        self.assertEqual([r['source_event_id'] for r in self.teacher_records()],['fresh-membership-context'])

    def test_context_revocation_withdraws_teacher_receipt_and_error_but_keeps_student_history_feedback(self):
        ctx=self.link();result,body=self.contextual(ctx);row=self.teacher_records()[0];g=dict(grant_ref=row['grant_ref'])
        d=self.draft(row,g);r=self.release(row,g,d);self.assertEqual(len(self.errors()),1)
        revoked=self.courses.revoke_library_context(self.token(),ctx['class_context_ref'],command_id='revoke-library-context',reason='停止将这个题目后续记录自动共享到本班。')
        self.assertEqual(revoked['current_state'],'revoked');self.assertEqual(self.teacher_records(),[]);self.assertEqual(self.errors(),[])
        self.assertEqual(self.feedback(row)['grading_ref'],r['grading_ref'])
        replay=self.lib.respond(self.token(),body);self.assertEqual(replay['event_ref'],result['event_ref']);self.assertEqual(replay['current_class_sharing_state'],'revoked')
        self.contextual(ctx,key='queued-after-revocation');self.assertEqual(self.teacher_records(),[])

    def test_exact_unique_source_mapping_pins_actual_frozen_parents_without_answer_disclosure(self):
        core_ref=self.install_exact_mapping();ctx=self.link()
        self.assertEqual(ctx['mapping']['state'],'exact_source_mapping_available');self.assertEqual(ctx['mapping']['core_ref'],core_ref)
        self.assertEqual(ctx['mapping']['skills'],['S01']);self.assertNotIn('answer',ctx['mapping']);self.assertNotIn('explanation',ctx['mapping'])
        ref=ArtifactRef.from_dict(ctx['mapping']['mapping_ref']);p=self.store.load_revision(ref)
        parents=self.store.input_refs(ref)
        for field in ('source_snapshot','core_snapshot','catalog_ref'):self.assertIn(ArtifactRef.from_dict(p[field]),parents)
        self.contextual(ctx);self.assertEqual(self.teacher_records()[0]['course_mapping_state'],'unconfirmed')

    def test_ambiguous_or_bad_source_review_hash_never_becomes_a_knowledge_mapping(self):
        for ambiguous,valid in ((True,True),(False,False)):
            self.install_exact_mapping(ambiguous=ambiguous,valid_source_hash=valid)
            ctx=self.link(key='mapping-negative-'+str(ambiguous));self.assertEqual(ctx['mapping']['state'],'unconfirmed')

    def test_projection_failure_keeps_original_contextual_ack_and_sync_recovers_once(self):
        ctx=self.link();self.clock.now+=1
        body=dict(event_id='context-gap',source_ref=self.source(),client_seq=1,action='check',answer='B',class_context_ref=ctx['class_context_ref'])
        result=self.lib.respond(self.token(),body)
        with patch.object(self.evidence,'_insert_once',side_effect=RuntimeError('isolated projection fault')),self.assertRaises(RuntimeError):self.sync()
        self.assertEqual(self.teacher_records(),[]);self.sync();self.assertEqual(len(self.teacher_records()),1)
        self.assertEqual(self.lib.respond(self.token(),body)['event_ref'],result['event_ref']);self.sync();self.assertEqual(len(self.teacher_records()),1)

    def test_disabled_core_mapping_is_not_presented_as_available_but_raw_class_authorization_still_works(self):
        self.install_exact_mapping();self.service.engine.config['enabled']=False
        ctx=self.link();self.assertEqual(ctx['mapping']['state'],'unconfirmed')
        self.contextual(ctx);self.assertEqual(len(self.teacher_records()),1);self.assertEqual(self.errors(),[])

    def test_missing_optional_core_catalog_keeps_raw_authorization_pending_not_false_mapping(self):
        from learning_store import StoreError as LearningError
        with patch.object(self.service.engine,'_catalog',side_effect=LearningError(503,'isolated missing core content')):
            ctx=self.link()
        self.assertEqual(ctx['mapping']['state'],'unconfirmed');self.contextual(ctx);self.assertEqual(len(self.teacher_records()),1)

    def test_fresh_process_recovers_contextual_source_gap_and_persisted_revocation(self):
        from tests.ict_practice_cold_runner import cold
        ctx=self.link();self.clock.now+=1
        body=dict(event_id='cold-context-answer',source_ref=self.source(),client_seq=1,action='check',answer='B',class_context_ref=ctx['class_context_ref'])
        original=self.lib.respond(self.token(),body);self.assertEqual(self.teacher_records(),[])
        reopened=cold(self,'library_sync',body=body)
        self.assertEqual(reopened['event_ref'],original['event_ref']);self.assertEqual(reopened['teacher_event_ids'],['cold-context-answer'])
        self.assertEqual(reopened['teacher_context_refs'],[ctx['class_context_ref']])
        self.courses.revoke_library_context(self.token(),ctx['class_context_ref'],command_id='persist-revoked-context',reason='重新启动前撤回原先的自动班级共享。')
        again=cold(self,'library_sync',body=body);self.assertEqual(again['current_state'],'revoked');self.assertEqual(again['teacher_event_ids'],[])
        self.assertEqual(again['event_ref'],original['event_ref'])

    def test_fresh_process_completes_prepared_core_source_commit_gap_without_another_session(self):
        from tests.ict_practice_cold_runner import cold
        with patch.object(self.courses,'_finalize',side_effect=RuntimeError('isolated main proof gap')),self.assertRaises(RuntimeError):self.start(key='cold-prepared-core')
        with self.practice.db() as c:
            rows=c.execute('SELECT id FROM l_sessions').fetchall();self.assertEqual(len(rows),1);source_id=rows[0][0]
        recovered=cold(self,'core_start',core_ref=self.course_refs[0],command_id='cold-prepared-core')
        self.assertEqual(recovered['source_id'],source_id)
        parent=self.start(key='cold-prepared-core');self.assertEqual(parent['context_ref'],recovered['context_ref'])
        self.answer(parent['source'],'cold-core-answer');self.assertEqual(len(self.teacher_records()),1)
        with self.practice.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM l_sessions').fetchone()[0],1)

    def test_unexpected_context_revision_cannot_leave_old_authorization_usable(self):
        ctx=self.link();ref=ArtifactRef.from_dict(ctx['class_context_ref'])
        with self.store._connection(True) as c:
            p=self.store._load(c,ref);self.store._insert(c,'run',ref.id,p,self.store._inputs(c,ref))
        with self.assertRaises(AccessError):self.contextual(ctx)
        self.assertEqual(self.lib.question(self.token(),'Q-one')['next_client_seq'],1)

    def test_committed_primary_ack_survives_unavailable_context_without_claiming_teacher_visibility(self):
        ctx=self.link();original,body=self.contextual(ctx);ref=ArtifactRef.from_dict(ctx['class_context_ref'])
        with self.store._connection(True) as c:
            p=self.store._load(c,ref);self.store._insert(c,'run',ref.id,p,self.store._inputs(c,ref))
        ack=self.lib.respond(self.token(),body)
        self.assertTrue(ack['acknowledged']);self.assertEqual(ack['event_ref'],original['event_ref'])
        self.assertEqual(ack['current_class_sharing_state'],'unavailable_context');self.assertEqual(self.teacher_records(),[])


for _name in ('source','token','send','write_sources','join','sync','records','share','core','observed','draft','release','feedback','errors','start','answer'):
    setattr(PracticeLibraryContextTests,_name,getattr(fixtures.PracticeCourseTests,_name))
