"""Practice is possible exposure, not knowledge mapping or independent correctness."""
from copy import deepcopy
import unittest
from ict_agent.exposure import observe_exposure
from ict_agent.models import ArtifactRef,QuestionRef
from ict_agent.questions import REVIEW_CHECKS
from ict_agent.papers import QUALITY_CHECKS
from tests import test_ict_practice_courses as fixtures
from tests.test_ict_questions import reviewed_content


class PracticeExposureTests(unittest.TestCase):
    def candidate(self,key='candidate',*,source=None,stem=None,family=None):
        content=reviewed_content()
        if source is not None:
            content.update(stem=source['stem'],question_type=source['question_type'],options=deepcopy(source['options']),answer=source['answer'],
                grading=dict(kind='choice',value=source['answer']),explanation='合成验收：人工已核对选择项和答案。')
        if stem:content['stem']=stem
        content.update(family_id=family or 'teacher-family-'+key,variant_kind='foundation',estimated_minutes=2)
        q=self.questions.save_manual(self.teacher.token,content=content,command_id='exposure-'+key)
        return self.questions.confirm(self.teacher.token,q['id'],expected_ref=q['artifact_ref'],checks=sorted(REVIEW_CHECKS),
            review_reason='合成验收已核对题面、答案、细则、映射和使用范围。',command_id='exposure-confirm-'+key)

    def expose(self,q,*,student=None):
        with self.store._connection() as c:
            return observe_exposure(c,self.store,self.teacher.account['id'],self.cl['id'],student or self.sid,
                {QuestionRef.from_dict(q['canonical']['ref']):q['canonical']},now=self.clock.now)

    def state(self,q):return next(iter(self.expose(q)[0].values()))

    def personal(self,q,key='practice-personal'):
        return self.papers.create(self.teacher.token,class_id=self.cl['id'],learner_id=self.sid,question_refs=[q['artifact_ref']],
            title='练习曝光控制验收卷',teaching_goal='避免近期重复原题。',requirements=dict(paper_type='unit',requested_items=1,total_points=2,
                max_minutes=5,question_types=[q['content']['question_type']],allow_family_repeat=False,avoid_recent=True,target_skills=['S01']),command_id=key)

    def approve(self,p):
        r=self.papers.review(self.teacher.token,p['id'],expected_ref=p['artifact_ref'],checks=sorted(QUALITY_CHECKS),verdict='pass',
            review_reason='核对当前曝光记录、完整卷、答案及评分细则。',command_id='exposure-quality-'+p['id'])
        self.papers.approve(self.teacher.token,p['id'],expected_ref=p['artifact_ref'],review_ref=r['review_ref'],confirmed=True,command_id='exposure-approve-'+p['id'])

    def test_class_linked_core_delivery_is_seen_before_any_answer_not_independent_mastery(self):
        raw=self.catalog.get(self.course_refs[0]);q=self.candidate(source=raw)
        self.assertEqual(self.state(q)['exposure_state'],'unseen')
        result=self.start();hydrated,obs,refs=self.expose(q);state=next(iter(hydrated.values()))
        self.assertEqual(state['exposure_state'],'seen');self.assertTrue(state['recently_exposed'])
        self.assertIn(ArtifactRef.from_dict(result['context_ref']),refs);self.assertGreater(obs['observed_practice_records'],0)
        self.assertEqual(self.teacher_records(),[],'Delivery is possible exposure, not a fabricated answer')
        self.assertEqual(self.errors(),[])

    def test_collected_current_explicit_share_is_seen_without_inventing_course_mapping(self):
        q=self.candidate(source=self.rows[0]);row,g=self.observed()
        state=self.state(q);self.assertEqual(state['exposure_state'],'seen');self.assertTrue(state['recently_exposed'])
        self.assertEqual(self.records()['items'][0]['course_mapping_state'],'unconfirmed');self.assertEqual(self.errors(),[])
        _,obs,refs=self.expose(q);self.assertIn(ArtifactRef.from_dict(g['grant_ref']),refs)
        self.assertEqual(obs['observed_task_count'],0);self.assertGreater(obs['observed_practice_records'],0)

    def test_unshared_library_and_other_students_private_records_are_not_teacher_exposure(self):
        q=self.candidate(source=self.rows[0]);self.send('check','private-exposure',answer='B');self.sync()
        self.assertEqual(self.state(q)['exposure_state'],'unseen')
        self.join(1);hydrated,_,_=self.expose(q,student=self.students[1].account['id'])
        self.assertEqual(next(iter(hydrated.values()))['exposure_state'],'unseen')

    def test_withdrawn_library_record_is_no_longer_current_authorized_exposure(self):
        q=self.candidate(source=self.rows[0]);row,g=self.observed();self.assertEqual(self.state(q)['exposure_state'],'seen')
        self.evidence.revoke(self.token(),g['grant_ref'],command_id='withdraw-exposure')
        self.assertEqual(self.state(q)['exposure_state'],'unseen')

    def test_equal_skill_label_or_unconfirmed_family_does_not_make_unrelated_candidate_seen(self):
        row,g=self.observed();q=self.candidate(stem='计算：−8＋13＝____。',family='f1')
        state=self.state(q);self.assertEqual(state['exposure_state'],'unseen');self.assertFalse(state['recently_exposed'])

    def test_explicit_teacher_confirmed_family_can_exclude_recent_variants(self):
        row,g=self.observed();d=self.draft(row,g,mapping=dict(skills=['S01'],primary_skill='S01',question_type_id=None,family_id='confirmed-practice-family'))
        self.release(row,g,d);q=self.candidate(stem='计算：−8＋13＝____。',family='confirmed-practice-family')
        state=self.state(q);self.assertEqual(state['exposure_state'],'unseen');self.assertTrue(state['recently_exposed'])

    def test_old_exposure_stays_seen_but_not_recent_and_corrections_do_not_add_grades(self):
        row,g=self.observed();q=self.candidate(source=self.rows[0]);self.clock.now+=15*86400
        state=self.state(q);self.assertEqual(state['exposure_state'],'seen');self.assertFalse(state['recently_exposed'])
        with self.store._connection() as c:self.assertEqual(c.execute("SELECT count(*) FROM ict_objects WHERE kind='grading'").fetchone()[0],0)

    def test_new_practice_after_paper_review_blocks_stale_publication(self):
        q=self.candidate(source=self.rows[0]);p=self.personal(q);self.approve(p)
        self.observed();view=self.papers.get(self.teacher.token,p['id'])
        self.assertEqual(view['status'],'stale');self.assertIn('recent_exposure_not_excluded',view['release_blockers'])

    def test_renewed_share_history_is_valid_current_exposure_not_permanently_stale_lineage(self):
        row,g=self.observed();self.evidence.revoke(self.token(),g['grant_ref'],command_id='revoke-before-reshare')
        self.share(row,command='new-exposure-share')
        q=self.candidate(stem='计算：−8＋13＝____。');p=self.personal(q)
        self.approve(p);self.assertEqual(self.papers.get(self.teacher.token,p['id'])['status'],'ready')

    def test_verified_core_family_exposure_and_rejoin_remain_current_membership_scoped(self):
        self.start();q=self.candidate(stem='计算：−8＋13＝____。',family='f1')
        state=self.state(q);self.assertEqual(state['exposure_state'],'unseen');self.assertTrue(state['recently_exposed'])
        self.classes.leave(self.token(),self.cl['id'],command_id='exposure-leave');self.clock.now+=1;self.join()
        state=self.state(q);self.assertEqual(state['exposure_state'],'unseen');self.assertFalse(state['recently_exposed'])


for _name in ('source','token','send','write_sources','join','sync','records','share','core','observed','draft','release','feedback','errors','setUp','start','answer'):
    setattr(PracticeExposureTests,_name,getattr(fixtures.PracticeCourseTests,_name))
