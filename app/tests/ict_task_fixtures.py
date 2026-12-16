"""Shared synthetic teacher/student/task setup; no test cases or production accounts."""
from pathlib import Path
from ict_agent.classes import ClassService
from ict_agent.identity import IdentityService
from ict_agent.questions import QuestionService,REVIEW_CHECKS
from ict_agent.papers import PaperService,QUALITY_CHECKS
from ict_agent.source_catalog import SourceCatalog
from ict_agent.tasks import TaskService
from tests.ict_local_fixtures import setup_local,KEY,PASSWORD
from tests.test_ict_questions import reviewed_content

APP=Path(__file__).resolve().parents[1]


class TaskFixtureMixin:
    def setup_task_fixture(self):
        self.root,self.store,self.clock=setup_local(self)
        self.auth=IdentityService(self.store,server_key=KEY,clock=self.clock)
        self.accounts={}
        for name,role in [('teacher1','teacher'),('teacher2','teacher'),('student1','student'),('student2','student')]:
            self.auth.register(name,PASSWORD,role);self.accounts[name]=self.auth.login(name,PASSWORD)
        self.t=self.accounts['teacher1'];self.s=self.accounts['student1'];self.s2=self.accounts['student2']
        self.classes=ClassService(self.store,self.auth,server_key=KEY,clock=self.clock)
        self.cl=self.classes.create(self.t.token,'任务验收班',command_id='class1')
        self.join(self.s);self.join(self.s2)
        self.questions=QuestionService(self.store,self.auth,SourceCatalog(APP),clock=self.clock)
        self.q=self.confirm_question(reviewed_content(),'q1')
        self.papers=PaperService(self.store,self.auth,self.questions,clock=self.clock)
        self.paper=self.make_paper([self.q],'p1')
        self.tasks=TaskService(self.store,self.auth,self.papers,clock=self.clock)

    def join(self,student):
        code=self.classes.get_invite(self.t.token,self.cl['id'])['code']
        preview=self.classes.preview_join(student.token,code)
        self.classes.confirm_join(student.token,preview['intent_token'],command_id='join1')

    def confirm_question(self,content,key):
        q=self.questions.save_manual(self.t.token,content=content,command_id=key)
        return self.questions.confirm(self.t.token,q['id'],expected_ref=q['artifact_ref'],checks=sorted(REVIEW_CHECKS),
            review_reason='已独立核对题目和细则。',command_id=key+'-confirm')

    def make_paper(self,questions,key):
        points=sum(q['canonical']['rubric']['max_score'] for q in questions)
        paper=self.papers.create(self.t.token,class_id=self.cl['id'],question_refs=[q['artifact_ref'] for q in questions],title='运算小卷',teaching_goal='检查运算。',
            requirements=dict(paper_type='unit',requested_items=len(questions),total_points=points,max_minutes=None,
                question_types=list(dict.fromkeys(q['content']['question_type'] for q in questions)),
                allow_family_repeat=False,avoid_recent=False,target_skills=['S01']),command_id=key)
        quality=self.papers.review(self.t.token,paper['id'],expected_ref=paper['artifact_ref'],checks=sorted(QUALITY_CHECKS),verdict='pass',
            review_reason='已检查完整卷与答案和细则。',command_id=key+'-review')
        self.papers.approve(self.t.token,paper['id'],expected_ref=paper['artifact_ref'],review_ref=quality['review_ref'],confirmed=True,command_id=key+'-approve')
        return paper

    def publish(self,**kw):
        args=dict(paper_ref=self.paper['artifact_ref'],recipient_ids=[self.s.account['id']],deadline=self.clock.now+500,command_id='publish1')
        args.update(kw);return self.tasks.publish(self.t.token,**args)

    def submit_answers(self,task,answers):
        last=None
        for number,value in answers.items():
            last=self.tasks.save_answer(self.s.token,task['id'],number,value,client_event_id='answer-'+number)['event_id']
        return self.tasks.submit(self.s.token,task['id'],last_event_id=last,command_id='submit-'+task['id'])
