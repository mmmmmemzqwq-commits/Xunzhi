"""Breaks caught: fake automatic grades, premature answers, stale correction evidence."""
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
import unittest
from ict_agent.identity import AccessError
from ict_agent.models import ArtifactRef
from tests.ict_task_fixtures import TaskFixtureMixin
from tests.test_ict_questions import reviewed_content
try:
    from ict_agent.grading import GradingService
except ImportError:
    GradingService=None


class TaskGradingTests(TaskFixtureMixin,unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(GradingService,'Rule suggestions and explicit teacher release required')
        self.setup_task_fixture()
        self.grades=GradingService(self.store,self.auth,self.tasks,clock=self.clock)
        self.task=self.publish();self.tid=self.task['id'];self.sid=self.s.account['id']

    def suggest(self,submission,**kw):
        args=dict(expected_submission_ref=submission['submission_ref'],command_id='rules1');args.update(kw)
        return self.grades.suggest_rules(self.t.token,self.tid,self.sid,**args)

    def grade(self,submission,score=0,**kw):
        args=dict(expected_submission_ref=submission['submission_ref'],expected_grading_ref=None,
            items=[dict(number='1',criteria_scores=[dict(criterion_id='final',score=score)],teacher_comment='请检查异号相加。')],
            review_reason='已结合原始作答逐点评分并确认。',command_id='grade1')
        args.update(kw);return self.grades.grade(self.t.token,self.tid,self.sid,**args)

    def release(self,graded,**kw):
        args=dict(expected_grading_ref=graded['grading_ref'],include_answers=False,command_id='release1');args.update(kw)
        return self.grades.release_feedback(self.t.token,self.tid,self.sid,**args)

    def test_rule_suggestions_are_actual_private_unconfirmed_and_not_wrong_basis(self):
        submission=self.submit_answers(self.task,{'1':'4'});suggestion=self.suggest(submission)
        self.assertEqual(suggestion['score'],0);self.assertEqual(suggestion['max_score'],2)
        self.assertEqual(suggestion['items'][0]['correct'],False)
        self.assertFalse(suggestion['confirmed']);self.assertFalse(suggestion['feedback_released'])
        self.assertEqual(self.suggest(submission),suggestion)
        self.assertIsNone(self.tasks.student_task(self.s.token,self.tid)['feedback'])
        self.assertEqual(self.grades.effective_errors(self.t.token,self.cl['id'],self.sid),[])

    def test_invalid_answer_and_manual_process_remain_unknown_not_zero_or_wrong(self):
        written=reviewed_content();written.update(question_type='written',family_id='manual-process',grading={'kind':'manual'},
            rubric=dict(max_score=2,criteria=[dict(criterion_id='method',points=1,description='合理过程'),dict(criterion_id='result',points=1,description='结果正确')]))
        q=self.confirm_question(written,'written');paper=self.make_paper([self.q,q],'mixed')
        task=self.publish(paper_ref=paper['artifact_ref'],command_id='mixed-publish');self.tid=task['id']
        sub=self.submit_answers(task,{'1':'答案看不清','2':'5'})
        suggestion=self.suggest(sub)
        self.assertIsNone(suggestion['score']);self.assertEqual(suggestion['graded_subtotal'],0)
        self.assertEqual(suggestion['ungraded_numbers'],['1','2'])
        self.assertEqual([i['score'] for i in suggestion['items']],[None,None])
        self.assertEqual([i['correct'] for i in suggestion['items']],[None,None])

    def test_teacher_grade_is_hidden_until_release_and_answers_are_separately_controlled(self):
        sub=self.submit_answers(self.task,{'1':'4'});self.suggest(sub)
        graded=self.grade(sub)
        self.assertIsNone(self.tasks.student_task(self.s.token,self.tid)['feedback'])
        self.assertEqual(self.grades.effective_errors(self.t.token,self.cl['id'],self.sid),[])
        released=self.release(graded);self.assertEqual(self.release(graded),released)
        student=self.tasks.student_task(self.s.token,self.tid)
        self.assertEqual(student['state'],'completed');feedback=student['feedback']
        self.assertEqual(feedback['score'],0);self.assertEqual(feedback['items'][0]['state'],'incorrect')
        for name in ('answer','explanation','rubric_ref','private_review_reason','rule_receipt_ref'):
            self.assertNotIn(name,feedback['items'][0])
        errors=self.grades.effective_errors(self.t.token,self.cl['id'],self.sid)
        self.assertEqual(len(errors),1)
        evidence=self.store.load_revision(ArtifactRef.from_dict(errors[0]['grading_ref']))
        self.assertTrue(evidence['confirmed']);self.assertTrue(evidence['feedback_released'])
        self.assertEqual(evidence['skills'],['S01'])

    def test_short_manual_grading_reason_is_trimmed_and_kept_private(self):
        sub=self.submit_answers(self.task,{'1':'4'})
        graded=self.grade(sub,review_reason=' 复核 ')
        item=self.store.load_revision(ArtifactRef.from_dict(graded['items'][0]['grading_ref']))
        self.assertEqual(item['private_review_reason'],'复核')
        self.assertEqual(item['review']['actor_id'],self.t.account['id'])
        self.assertEqual(item['review']['method'],'teacher_manual')
        self.release(graded)
        feedback=self.tasks.student_task(self.s.token,self.tid)['feedback']
        self.assertNotIn('private_review_reason',feedback['items'][0])
        self.assertNotIn('review',feedback['items'][0])

    def test_correction_versions_invalidate_old_errors_and_release_new_knowledge_and_answer(self):
        sub=self.submit_answers(self.task,{'1':'4'});graded=self.grade(sub);released=self.release(graded)
        old_errors=self.grades.effective_errors(self.t.token,self.cl['id'],self.sid);old=old_errors[0]['grading_ref']
        items=[dict(number='1',criteria_scores=[dict(criterion_id='final',score=2)],teacher_comment='此前评分有误，已更正。',
                    knowledge_skills=['S02'],corrected_answer='4')]
        corrected=self.grades.correct_feedback(self.t.token,self.tid,self.sid,expected_submission_ref=sub['submission_ref'],
            expected_grading_ref=released['grading_ref'],items=items,review_reason='',command_id='correction1')
        self.assertTrue(corrected['review']['correction'])
        self.assertEqual(corrected['review']['reason'],'')
        self.assertEqual(corrected['review']['actor_id'],self.t.account['id'])
        self.assertEqual(corrected['review']['supersedes_version'],released['grading_ref']['version'])
        self.assertEqual(self.grades.effective_errors(self.t.token,self.cl['id'],self.sid),[])
        pending=self.tasks.student_task(self.s.token,self.tid)['feedback']
        self.assertEqual(pending['score'],0);self.assertTrue(pending['correction_pending'])
        new_release=self.release(corrected,include_answers=True,command_id='release-corrected')
        new=self.tasks.student_task(self.s.token,self.tid)['feedback']
        self.assertEqual(new['score'],2);self.assertEqual(new['items'][0]['skills'],['S02'])
        self.assertEqual(new['items'][0]['answer'],'4');self.assertFalse(new['correction_pending'])
        historical=self.store.load_revision(ArtifactRef.from_dict(old))
        self.assertEqual(historical['score'],0);self.assertEqual(historical['skills'],['S01'])
        self.assertNotEqual(new_release['grading_ref'],released['grading_ref'])

    def test_unknown_score_partial_feedback_does_not_report_complete_total(self):
        sub=self.submit_answers(self.task,{'1':'5'})
        g=self.grade(sub,items=[dict(number='1',criteria_scores=None,teacher_comment='待复核')])
        self.assertIsNone(g['score']);self.assertEqual(g['graded_subtotal'],0)
        self.release(g);student=self.tasks.student_task(self.s.token,self.tid)
        self.assertEqual(student['state'],'pending_review');self.assertIsNone(student['feedback']['score'])
        self.assertEqual(self.grades.effective_errors(self.t.token,self.cl['id'],self.sid),[])

    def test_rubric_ranges_unknown_fields_stale_versions_and_false_release_flags_rejected(self):
        sub=self.submit_answers(self.task,{'1':'5'})
        for score in (-1,3,True,float('inf')):
            with self.subTest(score=score),self.assertRaises(AccessError):self.grade(sub,score,command_id='bad-score')
        g=self.grade(sub,2)
        with self.assertRaises(AccessError):self.grade(sub,2,command_id='stale-grade')
        with self.assertRaises(AccessError):self.release(g,include_answers='true')
        item=dict(number='1',criteria_scores=[dict(criterion_id='final',score=2)],teacher_comment='',feedback_released=True)
        with self.assertRaises(AccessError):self.grade(sub,items=[item],expected_grading_ref=g['grading_ref'],command_id='fake-flag')

    def test_cross_teacher_student_removed_and_archived_access_rechecked(self):
        sub=self.submit_answers(self.task,{'1':'4'});g=self.grade(sub);self.release(g)
        for token in (self.accounts['teacher2'].token,self.s.token):
            with self.assertRaises(AccessError):self.grades.get(token,self.tid,self.sid)
        self.classes.remove_member(self.t.token,self.cl['id'],self.sid,command_id='remove')
        with self.assertRaises(AccessError):self.grades.get(self.t.token,self.tid,self.sid)
        with self.assertRaises(AccessError):self.grades.effective_errors(self.t.token,self.cl['id'],self.sid)
        self.assertEqual(self.tasks.student_task(self.s.token,self.tid)['feedback']['score'],0)

    def test_concurrent_feedback_retries_produce_one_release(self):
        sub=self.submit_answers(self.task,{'1':'4'});g=self.grade(sub)
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda _:self.release(g),range(2)))
        self.assertEqual(results[0],results[1])
        with self.store._connection() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM ict_feedback_releases').fetchone()[0],1)

    def test_missing_submission_version_is_not_an_implicit_current_version(self):
        sub=self.submit_answers(self.task,{'1':'4'})
        with self.assertRaises(AccessError):self.suggest({'submission_ref':None})
        with self.assertRaises(AccessError):self.grade({'submission_ref':None})

    def test_teacher_override_records_rule_conflict_and_explanation_without_changing_submission(self):
        sub=self.submit_answers(self.task,{'1':'5'});suggestion=self.suggest(sub)
        self.assertEqual(suggestion['score'],2)
        graded=self.grade(sub,0)
        item=self.store.load_revision(ArtifactRef.from_dict(graded['items'][0]['grading_ref']))
        details=self.grades.get(self.t.token,self.tid,self.sid)
        self.assertTrue(details.get('marked_items'),'Teacher workbench needs actual item-level marking data')
        self.assertTrue(item.get('rule_conflict'),'Teacher/rule disagreement must be visible to later reviewers')
        self.assertEqual(item['review']['reason'],'已结合原始作答逐点评分并确认。')
        teacher=self.tasks.teacher_submissions(self.t.token,self.tid)
        self.assertEqual(teacher[0]['attempts'][0]['final_answer'],'5')

    def test_archived_class_denies_teacher_raw_feedback_but_student_keeps_own_release(self):
        sub=self.submit_answers(self.task,{'1':'4'});g=self.grade(sub);self.release(g)
        self.classes.archive(self.t.token,self.cl['id'],command_id='archive')
        with self.assertRaises(AccessError):self.grades.get(self.t.token,self.tid,self.sid)
        with self.assertRaises(AccessError):self.grades.effective_errors(self.t.token,self.cl['id'],self.sid)
        self.assertEqual(self.tasks.student_task(self.s.token,self.tid)['feedback']['score'],0)

    def test_process_points_sum_and_wrong_knowledge_are_confirmed_without_fake_rule_grading(self):
        written=reviewed_content();written.update(question_type='written',family_id='manual-process',grading={'kind':'manual'},
            rubric=dict(max_score=2,criteria=[dict(criterion_id='method',points=1,description='合理过程'),dict(criterion_id='result',points=1,description='结果正确')]))
        q=self.confirm_question(written,'written');paper=self.make_paper([self.q,q],'mixed')
        task=self.publish(paper_ref=paper['artifact_ref'],command_id='mixed-publish');self.tid=task['id']
        sub=self.submit_answers(task,{'1':'5','2':'5'})
        items=[dict(number='1',criteria_scores=[dict(criterion_id='final',score=2)],teacher_comment='结果正确'),
               dict(number='2',criteria_scores=[dict(criterion_id='method',score=0),dict(criterion_id='result',score=1)],teacher_comment='缺少过程，请补充推导。')]
        graded=self.grade(sub,items=items);self.assertEqual(graded['score'],3)
        self.release(graded,include_answers=True)
        errors=self.grades.effective_errors(self.t.token,self.cl['id'],self.sid)
        self.assertEqual(len(errors),1);self.assertEqual(errors[0]['number'],'2')
        self.assertEqual(self.store.load_revision(ArtifactRef.from_dict(errors[0]['grading_ref']))['grading_state'],'partial')

    def test_full_62_item_paper_can_be_graded_and_released_without_truncating_lineage(self):
        # Synthetic stress questions, not a genuine recommended practice paper.
        questions=[self.q]
        for i in range(1,62):
            content=reviewed_content();content['family_id']='synthetic-stress-'+str(i)
            questions.append(self.confirm_question(content,'stress-q'+str(i)))
        paper=self.make_paper(questions,'stress-paper')
        task=self.publish(paper_ref=paper['artifact_ref'],command_id='stress-publish');self.tid=task['id']
        sub=self.submit_answers(task,{str(i):'5' for i in range(1,63)})
        suggestions=self.suggest(sub);self.assertEqual(suggestions['score'],124)
        items=[dict(number=str(i),criteria_scores=[dict(criterion_id='final',score=2)],teacher_comment='合成验收分数') for i in range(1,63)]
        grade=self.grade(sub,items=items);self.release(grade)
        self.assertEqual(self.tasks.student_task(self.s.token,self.tid)['feedback']['score'],124)
        with self.store._connection() as c:
            ref=ArtifactRef.from_dict(self.grades.get(self.t.token,self.tid,self.sid)['grading']['grading_ref'])
            self.assertGreater(len(self.store._closure(c,(ref,))),512)


    def test_decimal_rubric_full_partial_and_real_over_score_have_exact_semantics(self):
        content=reviewed_content();content.update(family_id='decimal-review',grading={'kind':'manual'},
            rubric=dict(max_score=.3,criteria=[dict(criterion_id='method',points=.1,description='过程'),
                dict(criterion_id='result',points=.2,description='结果')]))
        q=self.confirm_question(content,'decimal-review');paper=self.make_paper([q],'decimal-paper')
        task=self.publish(paper_ref=paper['artifact_ref'],command_id='decimal-task');tid=task['id']
        sub=self.submit_answers(task,{'1':'5'})
        def mark(a,b,expected,key):
            return self.grades.grade(self.t.token,tid,self.sid,expected_submission_ref=sub['submission_ref'],
                expected_grading_ref=expected,items=[dict(number='1',criteria_scores=[dict(criterion_id='method',score=a),
                    dict(criterion_id='result',score=b)],teacher_comment='小数分值按评分点核对。')],
                review_reason='合成验收小数评分与真实分值边界。',command_id=key)
        full=mark(.1,.2,None,'decimal-full')
        self.assertEqual(full['score'],.3);self.assertEqual(full['max_score'],.3)
        detail=self.grades.get(self.t.token,tid,self.sid)
        self.assertEqual(detail['marked_items'][0]['grading_state'],'correct')
        partial=mark(.1,.1,full['grading_ref'],'decimal-partial')
        self.assertEqual(partial['score'],.2)
        self.assertEqual(self.grades.get(self.t.token,tid,self.sid)['marked_items'][0]['grading_state'],'partial')
        with self.assertRaises(AccessError):mark(.10000001,.2,partial['grading_ref'],'decimal-over')
        self.assertEqual(self.grades.get(self.t.token,tid,self.sid)['grading']['grading_ref'],partial['grading_ref'])


    def test_decimal_partial_scores_across_items_aggregate_exactly(self):
        c=reviewed_content();c.update(grading={'kind':'manual'},rubric=dict(max_score=.3,
            criteria=[dict(criterion_id='method',points=.1,description='过程'),dict(criterion_id='result',points=.2,description='结果')]))
        c['family_id']='decimal-a';q1=self.confirm_question(c,'decimal-a')
        c=deepcopy(c);c.update(stem='第二道小数评分题。',family_id='decimal-b');q2=self.confirm_question(c,'decimal-b')
        p=self.make_paper([q1,q2],'decimal-aggregate');task=self.publish(paper_ref=p['artifact_ref'],command_id='decimal-aggregate-task')
        sub=self.submit_answers(task,{'1':'5','2':'5'})
        marks=[dict(number=str(i+1),criteria_scores=[dict(criterion_id='method',score=a),dict(criterion_id='result',score=b)],
            teacher_comment='部分分核对。') for i,(a,b) in enumerate([(.1,0),(0,.2)])]
        grade=self.grades.grade(self.t.token,task['id'],self.sid,expected_submission_ref=sub['submission_ref'],expected_grading_ref=None,
            items=marks,review_reason='核对跨题小数分值汇总。',command_id='decimal-aggregate-grade')
        self.assertEqual(grade['score'],.3);self.assertEqual(grade['graded_subtotal'],.3);self.assertEqual(grade['max_score'],.6)


if __name__=='__main__':unittest.main()
