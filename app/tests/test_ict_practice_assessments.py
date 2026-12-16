"""Real source -> manual review -> explicit release, not inferred AI grading."""
from copy import deepcopy
from pathlib import Path
import unittest
from unittest.mock import patch

from tests import test_ict_practice_observations as fixtures
from ict_agent.identity import AccessError
from ict_agent.models import ArtifactRef
from ict_agent.source_catalog import SourceCatalog
from ict_agent.questions import QuestionService
from ict_agent.papers import PaperService
from ict_agent.tasks import TaskService
from ict_agent.knowledge import KnowledgeService
from ict_agent.grading import GradingService

try:
    from ict_agent.practice_assessments import PracticeAssessmentService
except ModuleNotFoundError:PracticeAssessmentService=None


class PracticeAssessmentTests(unittest.TestCase):
    source=fixtures.PracticeObservationTests.source
    token=fixtures.PracticeObservationTests.token
    send=fixtures.PracticeObservationTests.send
    write_sources=fixtures.PracticeObservationTests.write_sources
    join=fixtures.PracticeObservationTests.join
    sync=fixtures.PracticeObservationTests.sync
    records=fixtures.PracticeObservationTests.records
    share=fixtures.PracticeObservationTests.share
    core=fixtures.PracticeObservationTests.core

    def setUp(self):
        self.assertIsNotNone(PracticeAssessmentService,'Practice needs explicit teacher draft/release and real downstream feedback')
        fixtures.PracticeObservationTests.setUp(self)
        self.questions=QuestionService(self.store,self.auth,SourceCatalog(Path(__file__).resolve().parents[1]),clock=self.clock)
        self.papers=PaperService(self.store,self.auth,self.questions,clock=self.clock)
        self.tasks=TaskService(self.store,self.auth,self.papers,clock=self.clock)
        self.knowledge=KnowledgeService(self.store,self.auth,self.tasks,self.questions.catalog,clock=self.clock)
        self.assessments=PracticeAssessmentService(self.store,self.auth,self.evidence,self.knowledge,clock=self.clock)
        self.grading=GradingService(self.store,self.auth,self.tasks,clock=self.clock)
        self.sid=self.students[0].account['id'];self.serial=0

    def observed(self,answer='B',*,action='check',index=0):
        self.serial+=1;self.clock.now+=1
        kw=dict(answer=answer) if action=='check' else {}
        self.send(action,'assessment-source-'+str(self.serial),index=index,**kw);self.sync()
        row=self.records()['items'][0];grant=self.share(row,command='assessment-share-'+str(self.serial))
        return row,grant

    def draft(self,row,grant,*,score=0,key='draft-1',**kw):
        args=dict(expected_grant_ref=grant['grant_ref'],expected_draft_ref=None,expected_release_ref=None,
            mapping=dict(skills=['S01'],primary_skill='S01',question_type_id=None,family_id=None),
            rubric=dict(max_score=2,criteria=[dict(criterion_id='final',points=2,description='核对该题实际作答与最终答案。')]),
            criteria_scores=None if score is None else [dict(criterion_id='final',score=score)],
            teacher_comment='教师已核对该题作答。',review_reason='人工核对原始题面、作答与评分依据。',command_id=key)
        args.update(kw)
        return self.assessments.draft(self.teacher.token,self.cl['id'],self.sid,row['observation_ref'],**args)

    def release(self,row,grant,draft,*,key='release-1',**kw):
        args=dict(expected_grant_ref=grant['grant_ref'],expected_draft_ref=draft['draft_ref'],
            expected_release_ref=None,confirmed=True,command_id=key);args.update(kw)
        return self.assessments.release(self.teacher.token,self.cl['id'],self.sid,row['observation_ref'],**args)

    def feedback(self,row,**kw):
        return self.assessments.feedback(self.token(),self.cl['id'],row['observation_ref'],**kw)

    def errors(self):return self.grading.effective_errors(self.teacher.token,self.cl['id'],self.sid)

    def test_draft_is_private_and_release_exposes_score_comment_and_confirmed_error(self):
        row,g=self.observed();d=self.draft(row,g)
        self.assertEqual(d,self.draft(row,g))
        self.assertEqual(self.feedback(row)['state'],'unpublished');self.assertEqual(self.errors(),[])
        r=self.release(row,g,d);self.assertEqual(r,self.release(row,g,d))
        feedback=self.feedback(row);self.assertEqual(feedback['grading_ref'],r['grading_ref'])
        self.assertEqual(feedback['assessment']['score'],0);self.assertEqual(feedback['assessment']['grading_state'],'incorrect')
        self.assertNotIn('review_reason',str(feedback));self.assertNotIn('draft_ref',feedback)
        self.assertEqual([v['grading_ref'] for v in self.errors()],[r['grading_ref']])
        with self.store._connection() as c:self.assertEqual(c.execute('SELECT count(*) FROM ict_tasks').fetchone()[0],0)

    def test_unpublished_correction_preserves_published_error_then_release_replaces_it(self):
        row,g=self.observed();d=self.draft(row,g);r=self.release(row,g,d)
        revised=self.draft(row,g,score=2,key='correct-draft',expected_draft_ref=d['draft_ref'],expected_release_ref=r['grading_ref'])
        self.assertEqual(self.feedback(row)['grading_ref'],r['grading_ref']);self.assertEqual(len(self.errors()),1)
        corrected=self.release(row,g,revised,key='correct-release',expected_release_ref=r['grading_ref'])
        self.assertEqual(self.errors(),[]);self.assertEqual(self.feedback(row)['assessment']['score'],2)
        self.assertEqual(self.store.load_revision(ArtifactRef.from_dict(r['grading_ref']))['score'],0)
        self.assertNotEqual(corrected['grading_ref'],r['grading_ref'])

    def test_current_authorization_required_for_review_and_release_but_own_feedback_is_retained(self):
        row,g=self.observed();d=self.draft(row,g);r=self.release(row,g,d)
        self.evidence.revoke(self.token(),g['grant_ref'],command_id='revoke-before-review')
        with self.assertRaises(AccessError):self.draft(row,g,key='after-revoke')
        with self.assertRaises(AccessError):self.release(row,g,d,key='after-revoke-release',expected_release_ref=r['grading_ref'])
        self.assertEqual(self.errors(),[]);self.assertEqual(self.feedback(row)['grading_ref'],r['grading_ref'])
        self.assertFalse(self.feedback(row)['current_evidence_eligible'])
        self.assertEqual(self.release(row,g,d)['grading_ref'],r['grading_ref'],'Old ACK does not authorize a new publication')

    def test_stale_draft_release_and_mapping_rejected_without_mutating_published_feedback(self):
        row,g=self.observed();d=self.draft(row,g)
        with self.assertRaises(AccessError):self.draft(row,g,key='parallel-edit')
        new=self.draft(row,g,key='latest-draft',expected_draft_ref=d['draft_ref'])
        with self.assertRaises(AccessError):self.release(row,g,d)
        r=self.release(row,g,new)
        with self.assertRaises(AccessError):self.draft(row,g,key='stale-release-edit',expected_draft_ref=new['draft_ref'])
        self.assertEqual(self.feedback(row)['grading_ref'],r['grading_ref'])

    def test_invalid_mapping_rubric_scores_and_unconfirmed_publish_are_rejected(self):
        row,g=self.observed()
        invalid=[dict(mapping=dict(skills=['MISSING'],primary_skill='MISSING',question_type_id=None,family_id=None)),
            dict(mapping=dict(skills=['S01'],primary_skill='S01',question_type_id='unknown-type',family_id=None)),
            dict(rubric=dict(max_score=2,criteria=[dict(criterion_id='final',points=1,description='不匹配总分')])),
            dict(criteria_scores=[dict(criterion_id='final',score=True)]),dict(criteria_scores=[dict(criterion_id='final',score=3)]),
            dict(criteria_scores=[dict(criterion_id='final',score=float('nan'))])]
        for i,kw in enumerate(invalid):
            with self.subTest(i=i),self.assertRaises(AccessError):self.draft(row,g,key='invalid-'+str(i),**kw)
        d=self.draft(row,g)
        with self.assertRaises(AccessError):self.release(row,g,d,confirmed=False)
        self.assertEqual(self.feedback(row)['state'],'unpublished')

    def test_paper_declaration_without_work_cannot_be_graded_or_become_wrong(self):
        row,g=self.observed(action='paper_attempt',index=2)
        with self.assertRaises(AccessError):self.draft(row,g)
        d=self.draft(row,g,score=None);self.release(row,g,d)
        self.assertEqual(self.feedback(row)['assessment']['grading_state'],'pending');self.assertEqual(self.errors(),[])

    def test_reveal_self_rating_and_rejected_actions_are_not_gradeable_answers(self):
        row,g=self.observed(action='reveal')
        with self.assertRaises(AccessError):self.draft(row,g)
        self.assertEqual(self.errors(),[])

    def test_same_source_activity_keeps_one_result_original_time_and_unknown_independence(self):
        first,g=self.observed();d=self.draft(first,g);r=self.release(first,g,d);at=self.feedback(first)['assessment']['activity_at']
        self.clock.now+=100
        second,g2=self.observed(answer='A')
        d2=self.draft(second,g2,score=2,key='new-answer-review',expected_draft_ref=d['draft_ref'],expected_release_ref=r['grading_ref'])
        r2=self.release(second,g2,d2,key='new-answer-release',expected_release_ref=r['grading_ref'])
        f=self.feedback(first)
        self.assertEqual(f['grading_ref'],r2['grading_ref']);self.assertEqual(f['assessment']['observation_ref'],second['observation_ref'])
        self.assertEqual(f['assessment']['activity_at'],at);self.assertFalse(f['assessment']['independent']);self.assertEqual(self.errors(),[])

    def test_multi_tags_are_related_not_duplicate_primary_error_evidence(self):
        row,g=self.observed();d=self.draft(row,g,mapping=dict(skills=['S01','S02'],primary_skill='S01',question_type_id=None,family_id=None))
        self.release(row,g,d);p=self.store.load_revision(ArtifactRef.from_dict(self.errors()[0]['grading_ref']))
        self.assertEqual(p['skills'],['S01']);self.assertEqual(p['related_skills'],['S01','S02'])

    def test_wrong_role_and_other_student_cannot_read_review_or_feedback(self):
        row,g=self.observed();d=self.draft(row,g);self.release(row,g,d)
        with self.assertRaises(AccessError):self.assessments.review(self.token(),self.cl['id'],self.sid,row['observation_ref'])
        with self.assertRaises(AccessError):self.assessments.feedback(self.token(1),self.cl['id'],row['observation_ref'])
        with self.assertRaises(AccessError):self.assessments.feedback(self.teacher.token,self.cl['id'],row['observation_ref'])

    def test_teacher_gets_frozen_reference_but_student_feedback_only_reviewed_rubric(self):
        row,g=self.observed();d=self.draft(row,g);self.release(row,g,d)
        self.rows[0]['answer']='B';self.write_sources()
        detail=self.assessments.review(self.teacher.token,self.cl['id'],self.sid,row['observation_ref'])
        self.assertEqual(detail['reference']['answer'],'A');self.assertEqual(detail['reference']['status'],'frozen_reference_requires_teacher_verification')
        feedback=self.feedback(row)
        self.assertEqual(feedback['assessment']['rubric']['criteria'][0]['criterion_id'],'final')
        self.assertNotIn('reference',feedback);self.assertNotIn('explanation',feedback['assessment'])

    def test_teacher_media_requires_exact_current_share_and_frozen_image_membership(self):
        row,g=self.observed()
        args=(self.teacher.token,self.cl['id'],self.sid,row['observation_ref'])
        raw,mime=self.assessments.media(*args,path=self.private_image)
        self.assertEqual(mime,'image/png');self.assertTrue(raw.startswith(b'\x89PNG'))
        with self.assertRaises(AccessError):self.assessments.media(*args,path='assets/'+'a'*64+'.png')
        with self.assertRaises(AccessError):self.assessments.media(self.token(),*args[1:],path=self.private_image)
        self.evidence.revoke(self.token(),g['grant_ref'],command_id='revoke-media')
        with self.assertRaises(AccessError):self.assessments.media(*args,path=self.public_image)

    def test_open_check_does_not_leak_feedback_before_original_finish(self):
        from learning_store import LearningStore
        from storage import today
        self.service.invoke(self.token(),'home')
        with self.practice.db() as c:learner=c.execute('SELECT learner_id FROM p_bindings WHERE account_id=?',(self.sid,)).fetchone()[0]
        q=self.catalog.get(self.refs[0]);engine=LearningStore(self.practice,catalog=self.catalog,config=self.config)
        round=engine.create_round(learner,today(),'daily','r1','scope',self.config,
            [dict(question_ref=self.refs[0],snapshot=q,mode='check',reason=dict(text='合成验收的真实检查任务',evidence_event_ids=[]))],'assessment-check')
        session=self.service.invoke(self.token(),'create_session',dict(request_id='assessment-check-session',item_id=round['items'][0]['id']))
        event=dict(event_id='check-attempt',session_id=session['id'],client_seq=1,kind='attempt',payload={'answer':'B'},occurred_at='2026-11-15T00:00:00Z')
        self.service.invoke(self.token(),'event',event);self.sync();row=self.records()['items'][0];g=self.share(row)
        d=self.draft(row,g)
        with self.assertRaises(AccessError) as error:self.release(row,g,d)
        self.assertEqual(error.exception.code,'practice_check_feedback_not_releasable');self.assertEqual(self.feedback(row)['state'],'unpublished')
        self.service.invoke(self.token(),'event',dict(event,event_id='check-finish',client_seq=2,kind='finish',payload={}))
        self.release(row,g,d,key='release-after-check-finish');self.assertEqual(self.feedback(row)['state'],'released')

    def test_release_fault_is_atomic_and_same_command_can_retry_once(self):
        row,g=self.observed();d=self.draft(row,g);original=self.store._insert
        def injected(c,kind,oid,payload,refs):
            if payload.get('type')=='practice_feedback_release_v1':raise RuntimeError('isolated release-pointer fault')
            return original(c,kind,oid,payload,refs)
        with patch.object(self.store,'_insert',side_effect=injected),self.assertRaises(RuntimeError):self.release(row,g,d)
        self.assertEqual(self.feedback(row)['state'],'unpublished');self.assertEqual(self.errors(),[])
        r=self.release(row,g,d);self.assertEqual(r,self.release(row,g,d))
        with self.store._connection() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM ict_revisions WHERE json_extract(payload_json,'$.type')='practice_item_grade'").fetchone()[0],1)

    def test_cold_reopen_preserves_draft_release_feedback_and_exact_command_receipt(self):
        from ict_agent.local_store import LocalStore
        from ict_agent.identity import IdentityService
        from ict_agent.practice_store import PracticeStore
        from ict_agent.practice_bridge import AuthenticatedLearningService
        from ict_agent.practice_library import PracticeLibraryService
        from ict_agent.practice_observations import PracticeEvidenceService
        from tests.ict_local_fixtures import KEY
        row,g=self.observed();d=self.draft(row,g);r=self.release(row,g,d);before=self.feedback(row)
        store=LocalStore.open(self.root,db_path=self.store.path,key_id=self.store._key_id)
        auth=IdentityService(store,server_key=KEY,clock=self.clock);practice=PracticeStore.open(store)
        learning=AuthenticatedLearningService(store,auth,practice,self.config,catalog=self.catalog)
        library=PracticeLibraryService(store,auth,practice,self.reader,clock=self.clock)
        evidence=PracticeEvidenceService(store,auth,learning,library,clock=self.clock)
        questions=QuestionService(store,auth,self.questions.catalog,clock=self.clock)
        tasks=TaskService(store,auth,PaperService(store,auth,questions,clock=self.clock),clock=self.clock)
        knowledge=KnowledgeService(store,auth,tasks,questions.catalog,clock=self.clock)
        self.assessments=PracticeAssessmentService(store,auth,evidence,knowledge,clock=self.clock)
        self.assertEqual(self.feedback(row),before);self.assertEqual(self.release(row,g,d),r)

    def test_new_shared_answer_does_not_reopen_withdrawn_old_review_body(self):
        first,g=self.observed();d=self.draft(first,g);r=self.release(first,g,d)
        self.evidence.revoke(self.token(),g['grant_ref'],command_id='withdraw-earlier-answer')
        later,g2=self.observed(answer='A')
        view=self.assessments.review(self.teacher.token,self.cl['id'],self.sid,later['observation_ref'])
        self.assertEqual(view['draft_ref'],d['draft_ref']);self.assertEqual(view['published_ref'],r['grading_ref'])
        self.assertIsNone(view['draft'],'Sharing a new answer must not reveal the withdrawn older record through review history')
        self.assertIsNone(view['published'])
        revised=self.draft(later,g2,score=2,key='review-new-authorized-answer',expected_draft_ref=d['draft_ref'],expected_release_ref=r['grading_ref'])
        self.release(later,g2,revised,key='release-new-authorized-answer',expected_release_ref=r['grading_ref'])

    def test_activity_time_names_authorized_anchor_not_review_or_untrusted_client_clock(self):
        row,g=self.observed();self.clock.now+=1000;d=self.draft(row,g);self.release(row,g,d)
        p=self.feedback(row)['assessment']
        self.assertEqual(p['activity_at'],row['received_at'])
        self.assertEqual(p['activity_time_basis'],'first_reviewed_authorized_observation_server_received')

