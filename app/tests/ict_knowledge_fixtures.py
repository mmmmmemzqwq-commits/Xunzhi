"""Only synthetic local3 accounts and real domain commands; no AI or live DB."""
from ict_agent.grading import GradingService
from ict_agent.papers import QUALITY_CHECKS
from tests.ict_task_fixtures import TaskFixtureMixin
from tests.test_ict_questions import reviewed_content
try:
    from ict_agent.knowledge import KnowledgeService
except ImportError:KnowledgeService=None


class KnowledgeFixtureMixin(TaskFixtureMixin):
    def setup_knowledge(self):
        self.assertIsNotNone(KnowledgeService,'Knowledge states must be derived and persisted by the actual backend')
        self.setup_task_fixture();self.knowledge_example_index=0;self.grading=GradingService(self.store,self.auth,self.tasks,clock=self.clock)
        self.knowledge=KnowledgeService(self.store,self.auth,self.tasks,self.questions.catalog,clock=self.clock)

    def graph(self,who=None,sid=None):
        return self.knowledge.graph((who or self.s).token,self.cl['id'],sid or self.s.account['id'])

    def node(self,graph=None,sid='S01'):
        return next(n for n in (graph or self.graph())['nodes'] if n['kind']=='skill' and n['skill_id']==sid)

    def learning_task(self,key,*,correct=True,edited=False,skills=None,family=None,paper_type='unit',release=True):
        examples=[('−7＋12','异号整数相加，12−7＝5。'),('（−10）÷（−2）','同号相除得正数，10÷2＝5。'),
            ('2×（−3）＋11','先乘后加，−6＋11＝5。'),('3/2＋7/2','同分母分数相加，(3＋7)/2＝5。'),
            ('5−（−2）−2','减去负数即加其相反数，5＋2−2＝5。'),('20×(1/4)','整数与分数相乘，20/4＝5。')]
        stem,explanation=examples[self.knowledge_example_index%len(examples)];self.knowledge_example_index+=1
        if skills and 'S02' in skills:stem,explanation='−（2−7）','括号内为−5，外层取相反数，结果5。'
        c=reviewed_content();c.update(family_id=family or key,stem='计算：'+stem+'（'+key+'）。',explanation=explanation)
        if skills:c.update(skills=skills,primary_skill=skills[0])
        q=self.confirm_question(c,key+'-q')
        if paper_type=='unit':p=self.make_paper([q],key+'-p')
        else:
            errors=self.grading.effective_errors(self.t.token,self.cl['id'],self.s.account['id'])
            p=self.papers.create(self.t.token,class_id=self.cl['id'],learner_id=self.s.account['id'],
                source_error_refs=[e['grading_ref'] for e in errors],question_refs=[q['artifact_ref']],title='真实复测',teaching_goal='确认错误后的复测。',
                requirements=dict(paper_type='retest',requested_items=1,total_points=2,max_minutes=5,question_types=['number'],
                    allow_family_repeat=False,avoid_recent=True,target_skills=['S01']),command_id=key+'-p')
            review=self.papers.review(self.t.token,p['id'],expected_ref=p['artifact_ref'],checks=sorted(QUALITY_CHECKS),verdict='pass',
                review_reason='核对复测完整卷、答案及评分依据。',command_id=key+'-quality')
            self.papers.approve(self.t.token,p['id'],expected_ref=p['artifact_ref'],review_ref=review['review_ref'],confirmed=True,command_id=key+'-approve')
        task=self.publish(paper_ref=p['artifact_ref'],deadline=None,command_id=key+'-task')
        if edited:self.tasks.save_answer(self.s.token,task['id'],'1','4',client_event_id=key+'-first')
        event=self.tasks.save_answer(self.s.token,task['id'],'1','5' if correct else '4',client_event_id=key+'-answer')
        sub=self.tasks.submit(self.s.token,task['id'],last_event_id=event['event_id'],command_id=key+'-submit')
        mark=self.grading.grade(self.t.token,task['id'],self.s.account['id'],expected_submission_ref=sub['submission_ref'],expected_grading_ref=None,
            items=[dict(number='1',criteria_scores=[dict(criterion_id='final',score=2 if correct else 0)],teacher_comment='教师已逐项确认。')],
            review_reason='真实合成验收，确认作答和评分。',command_id=key+'-grade')
        if release:self.grading.release_feedback(self.t.token,task['id'],self.s.account['id'],expected_grading_ref=mark['grading_ref'],
            include_answers=False,command_id=key+'-release')
        return dict(task=task,question=q,paper=p,submission=sub,mark=mark)
