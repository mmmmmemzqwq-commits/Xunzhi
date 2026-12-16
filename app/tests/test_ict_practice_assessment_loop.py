"""Published practice evidence reaches real papers/tasks and the existing graph."""
from copy import deepcopy
import unittest
from tests import test_ict_practice_assessments as fixtures
from tests.ict_task_fixtures import TaskFixtureMixin
from tests.test_ict_questions import reviewed_content
from ict_agent.identity import AccessError
from ict_agent.models import ArtifactRef
from ict_agent.papers import QUALITY_CHECKS
from ict_agent.questions import REVIEW_CHECKS
from ict_agent.remedial import RemedialService


class PracticeAssessmentLoopTests(unittest.TestCase):
    def graph(self):return self.knowledge.graph(self.token(),self.cl['id'],self.sid)
    @staticmethod
    def node(graph,sid='S01'):return next(n for n in graph['nodes'] if n.get('skill_id')==sid and n['kind']=='skill')

    def pool(self):
        for i,(purpose,stem) in enumerate([('foundation','计算：−8＋13＝____。'),
            ('same_type_variant','气温为−3℃，升高8℃后为多少℃？'),('transfer','某数加上−4等于1，求这个数。')]):
            content=reviewed_content();content.update(stem=stem,family_id='practice-loop-family-'+str(i),variant_kind=purpose,estimated_minutes=2)
            q=self.questions.save_manual(self.teacher.token,content=content,command_id='loop-pool-'+str(i))
            self.questions.confirm(self.teacher.token,q['id'],expected_ref=q['artifact_ref'],checks=sorted(REVIEW_CHECKS),
                review_reason='合成验收独立核对题面、知识点、答案、细则与题目用途。',command_id='loop-confirm-'+str(i))

    def assemble(self,key='loop-assemble'):
        return RemedialService(self.store,self.auth,self.papers,clock=self.clock).assemble(self.teacher.token,
            class_id=self.cl['id'],learner_id=self.sid,source_error_refs=[self.errors()[0]['grading_ref']],title='根据确认练习错题生成的巩固卷',
            settings=dict(requested_items=3,total_points=6,max_minutes=10,question_types=['number'],min_difficulty=1,max_difficulty=3,
                mix=dict(foundation=1,same_type_variant=1,transfer=1)),command_id=key)

    def test_published_error_updates_both_graphs_with_traceable_evidence_not_mastery(self):
        row,g=self.observed();d=self.draft(row,g)
        self.assertEqual(self.node(self.graph())['state'],'unexplored')
        r=self.release(row,g,d);graph=self.graph();node=self.node(graph)
        self.assertEqual(node['state'],'needs_practice');self.assertEqual(node['confirmed_errors'],1)
        self.assertEqual(graph['summary']['unique_attempts'],1);self.assertEqual(node['independent_families'],0)
        self.assertEqual(node['evidence'][0]['grading_ref'],r['grading_ref'])
        teacher=self.knowledge.graph(self.teacher.token,self.cl['id'],self.sid)
        self.assertEqual(graph['snapshot_ref'],teacher['snapshot_ref'])
        self.assertEqual(node['evidence'][0]['source_observation_ref'],row['observation_ref'])

    def test_correction_draft_does_not_change_graph_then_release_replaces_one_physical_attempt(self):
        row,g=self.observed();d=self.draft(row,g);r=self.release(row,g,d);before=self.graph()
        d2=self.draft(row,g,score=2,key='loop-correction',expected_draft_ref=d['draft_ref'],expected_release_ref=r['grading_ref'])
        self.assertEqual(self.graph()['snapshot_ref'],before['snapshot_ref'])
        self.clock.now+=1000;self.release(row,g,d2,key='loop-release-correction',expected_release_ref=r['grading_ref'])
        after=self.graph();self.assertEqual(after['summary']['unique_attempts'],1)
        self.assertEqual(self.node(after)['confirmed_errors'],0);self.assertEqual(self.node(after)['independent_families'],0)
        self.assertEqual(self.node(after)['state'],'practicing')
        self.assertEqual(self.node(after)['evidence'][0]['occurred_at'],self.node(before)['evidence'][0]['occurred_at'])

    def test_real_remedial_paper_has_student_teacher_rubric_then_retest_submission(self):
        row,g=self.observed();d=self.draft(row,g);r=self.release(row,g,d);self.pool();result=self.assemble()
        self.assertEqual(result['status'],'draft_created');p=result['paper']
        self.assertEqual(len(p['paper']['teacher_key']['items']),3)
        self.assertEqual({v['purpose'] for v in p['paper']['selection_rationale']},{'foundation','same_type_variant','transfer'})
        rev=self.papers.review(self.teacher.token,p['id'],expected_ref=p['artifact_ref'],checks=sorted(QUALITY_CHECKS),verdict='pass',
            review_reason='人工核对练习错题、三类巩固题、完整学生卷、答案与评分细则。',command_id='loop-paper-review')
        self.papers.approve(self.teacher.token,p['id'],expected_ref=p['artifact_ref'],review_ref=rev['review_ref'],confirmed=True,command_id='loop-paper-approve')
        task=self.tasks.publish(self.teacher.token,paper_ref=p['artifact_ref'],recipient_ids=[self.sid],deadline=None,command_id='loop-publish')
        last=None
        for n in ('1','2','3'):last=self.tasks.save_answer(self.token(),task['id'],n,'5',client_event_id='loop-answer-'+n)
        sub=self.tasks.submit(self.token(),task['id'],last_event_id=last['event_id'],command_id='loop-submit')
        mark=self.grading.grade(self.teacher.token,task['id'],self.sid,expected_submission_ref=sub['submission_ref'],expected_grading_ref=None,
            items=[dict(number=n,criteria_scores=[dict(criterion_id='final',score=2)],teacher_comment='人工核对结果。') for n in ('1','2','3')],
            review_reason='真实巩固任务提交后逐项核对答案与细则。',command_id='loop-task-grade')
        self.grading.release_feedback(self.teacher.token,task['id'],self.sid,expected_grading_ref=mark['grading_ref'],include_answers=False,command_id='loop-task-release')
        graph=self.graph();self.assertEqual(graph['summary']['unique_attempts'],4)
        self.assertIn(r['grading_ref'],[e['grading_ref'] for e in self.node(graph)['evidence']])

    def test_revoke_reshare_new_review_can_form_paper_but_old_release_cannot(self):
        row,g=self.observed();d=self.draft(row,g);r=self.release(row,g,d);self.pool()
        self.evidence.revoke(self.token(),g['grant_ref'],command_id='loop-revoke')
        self.assertEqual(self.errors(),[]);self.assertEqual(self.graph()['summary']['unique_attempts'],0)
        g2=self.share(row,command='loop-reshare')
        self.assertEqual(self.errors(),[],'A new grant must not silently re-authorize an old assessment')
        d2=self.draft(row,g2,key='loop-renewed-review',expected_draft_ref=d['draft_ref'],expected_release_ref=r['grading_ref'])
        self.release(row,g2,d2,key='loop-renewed-release',expected_release_ref=r['grading_ref'])
        result=self.assemble();self.assertEqual(result['status'],'draft_created')

    def test_published_correction_invalidates_old_remedial_basis_not_draft(self):
        row,g=self.observed();d=self.draft(row,g);r=self.release(row,g,d);self.pool();paper=self.assemble()['paper']
        d2=self.draft(row,g,score=2,key='basis-correction',expected_draft_ref=d['draft_ref'],expected_release_ref=r['grading_ref'])
        self.assertNotEqual(self.papers.get(self.teacher.token,paper['id'])['status'],'stale')
        self.release(row,g,d2,key='basis-correction-release',expected_release_ref=r['grading_ref'])
        self.assertEqual(self.papers.get(self.teacher.token,paper['id'])['status'],'stale')

    def test_teacher_confirmed_type_mapping_reaches_specific_type_node_and_revision_withdraws_it(self):
        q=self.questions.save_manual(self.teacher.token,content=reviewed_content(),command_id='taxonomy-example')
        q=self.questions.confirm(self.teacher.token,q['id'],expected_ref=q['artifact_ref'],checks=sorted(REVIEW_CHECKS),
            review_reason='核对题型示例、知识点和评分依据。',command_id='taxonomy-example-confirm')
        old=self.knowledge.types(self.teacher.token,self.cl['id'])
        typ=dict(id='practice-calc-type',title='基础运算型',description='教师确认的题型关联。',skill_ids=['S01'],question_refs=[q['artifact_ref']])
        tax=self.knowledge.configure_types(self.teacher.token,self.cl['id'],expected_ref=old['taxonomy_ref'],types=[typ],
            reason='教师依据实际题面确认题型与知识点对应。',command_id='practice-configure-type')
        row,g=self.observed();d=self.draft(row,g,mapping=dict(skills=['S01'],primary_skill='S01',question_type_id=typ['id'],family_id=None))
        self.release(row,g,d);graph=self.graph();node=next(n for n in graph['nodes'] if n.get('problem_type_id')==typ['id'])
        self.assertEqual(node['confirmed_errors'],1);self.assertEqual(len(node['evidence']),1)
        self.assertIn('reviewed_practice',graph['source_coverage']['included'])
        self.knowledge.configure_types(self.teacher.token,self.cl['id'],expected_ref=tax['taxonomy_ref'],types=[],
            reason='教师撤销待重新确认的原题型映射。',command_id='practice-remove-type')
        self.assertEqual(self.errors(),[]);self.assertEqual(self.graph()['summary']['unique_attempts'],0)


for _name in ('source','token','send','write_sources','join','sync','records','share','core','setUp','observed','draft','release','feedback','errors'):
    setattr(PracticeAssessmentLoopTests,_name,getattr(fixtures.PracticeAssessmentTests,_name))
