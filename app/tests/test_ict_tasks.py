"""Breaks caught: wrong recipients, overwritten first answers, duplicate final submissions."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import unittest
from ict_agent.classes import ClassService
from ict_agent.identity import IdentityService,AccessError
from ict_agent.models import ArtifactRef
from ict_agent.questions import QuestionService,REVIEW_CHECKS
from ict_agent.papers import PaperService,QUALITY_CHECKS
from ict_agent.source_catalog import SourceCatalog
from tests.ict_local_fixtures import setup_local,KEY,PASSWORD
from tests.test_ict_questions import reviewed_content
try:
    from ict_agent.tasks import TaskService
except ImportError:
    TaskService=None

APP=Path(__file__).resolve().parents[1]


class TaskTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(TaskService,'Actual class assignment and append-only submissions required')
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
        q=self.questions.save_manual(self.t.token,content=reviewed_content(),command_id='q1')
        self.q=self.questions.confirm(self.t.token,q['id'],expected_ref=q['artifact_ref'],checks=sorted(REVIEW_CHECKS),review_reason='已独立核对题目和细则。',command_id='qc1')
        self.papers=PaperService(self.store,self.auth,self.questions,clock=self.clock)
        self.paper=self.papers.create(self.t.token,class_id=self.cl['id'],question_refs=[self.q['artifact_ref']],title='运算小卷',teaching_goal='检查运算。',
            requirements=dict(paper_type='unit',requested_items=1,total_points=2,max_minutes=5,question_types=['number'],
                allow_family_repeat=False,avoid_recent=False,target_skills=['S01']),command_id='p1')
        quality=self.papers.review(self.t.token,self.paper['id'],expected_ref=self.paper['artifact_ref'],checks=sorted(QUALITY_CHECKS),verdict='pass',review_reason='已检查完整卷与答案和细则。',command_id='pr1')
        self.papers.approve(self.t.token,self.paper['id'],expected_ref=self.paper['artifact_ref'],review_ref=quality['review_ref'],confirmed=True,command_id='pa1')
        self.tasks=TaskService(self.store,self.auth,self.papers,clock=self.clock)

    def join(self,student):
        code=self.classes.get_invite(self.t.token,self.cl['id'])['code']
        preview=self.classes.preview_join(student.token,code)
        self.classes.confirm_join(student.token,preview['intent_token'],command_id='join1')

    def publish(self,**kw):
        args=dict(paper_ref=self.paper['artifact_ref'],recipient_ids=[self.s.account['id']],deadline=self.clock.now+500,command_id='publish1')
        args.update(kw);return self.tasks.publish(self.t.token,**args)

    def test_publish_only_selected_member_and_no_private_answer_in_student_dto(self):
        task=self.publish();student=self.tasks.student_task(self.s.token,task['id'])
        self.assertEqual(student['state'],'assigned');self.assertTrue(student['can_answer'])
        self.assertEqual(student['paper']['sections'][0]['items'][0]['stem'],'计算：−7＋12＝____。')
        for key in ('teacher_key','rubric_ref','explanation_refs','source_refs'):self.assertNotIn(key,str(student))
        self.assertEqual(len(self.tasks.student_tasks(self.s.token)),1)
        self.assertEqual(self.tasks.student_tasks(self.s2.token),[])
        with self.assertRaises(AccessError):self.tasks.student_task(self.s2.token,task['id'])
        self.assertEqual(self.publish(),task)

    def test_first_edits_final_snapshot_and_lost_receipt_retry_are_distinct(self):
        task=self.publish();tid=task['id']
        first=self.tasks.save_answer(self.s.token,tid,'1','4',client_event_id='event1')
        self.assertEqual(self.tasks.save_answer(self.s.token,tid,'1','4',client_event_id='event1'),first)
        last=self.tasks.save_answer(self.s.token,tid,'1','5',client_event_id='event2')
        submitted=self.tasks.submit(self.s.token,tid,last_event_id=last['event_id'],command_id='submit1')
        self.assertEqual(self.tasks.submit(self.s.token,tid,last_event_id=last['event_id'],command_id='submit1'),submitted)
        with self.assertRaises(AccessError):self.tasks.save_answer(self.s.token,tid,'1','6',client_event_id='event3')
        payload=self.store.load_revision(ArtifactRef.from_dict(submitted['submission_ref']))
        attempt=self.store.load_revision(ArtifactRef.from_dict(payload['attempt_refs'][0]))
        self.assertEqual(attempt['first_answer'],'4');self.assertEqual(attempt['final_answer'],'5')
        self.assertEqual([x['answer'] for x in attempt['events']],['4','5'])
        self.assertEqual(len(self.store.list_versions('submission',submitted['submission_ref']['id'])),1)
        teacher=self.tasks.teacher_submissions(self.t.token,tid)
        self.assertEqual(teacher[0]['attempts'][0]['first_answer'],'4')
        self.assertEqual(self.tasks.student_task(self.s.token,tid)['state'],'submitted')

    def test_stale_offline_cutoff_and_conflicting_event_are_rejected_without_submitting(self):
        task=self.publish();tid=task['id']
        first=self.tasks.save_answer(self.s.token,tid,'1','4',client_event_id='event1')
        last=self.tasks.save_answer(self.s.token,tid,'1','5',client_event_id='event2')
        with self.assertRaises(AccessError):self.tasks.save_answer(self.s.token,tid,'1','6',client_event_id='event1')
        with self.assertRaises(AccessError):self.tasks.submit(self.s.token,tid,last_event_id=first['event_id'],command_id='stale-submit')
        self.assertEqual(self.tasks.student_task(self.s.token,tid)['state'],'in_progress')
        self.tasks.submit(self.s.token,tid,last_event_id=last['event_id'],command_id='fresh-submit')

    def test_removed_student_keeps_own_submitted_history_but_teacher_raw_access_is_revoked(self):
        task=self.publish();tid=task['id']
        event=self.tasks.save_answer(self.s.token,tid,'1','5',client_event_id='event1')
        self.tasks.submit(self.s.token,tid,last_event_id=event['event_id'],command_id='submit1')
        self.classes.remove_member(self.t.token,self.cl['id'],self.s.account['id'],command_id='remove1')
        own=self.tasks.student_task(self.s.token,tid)
        self.assertEqual(own['state'],'submitted');self.assertFalse(own['can_answer'])
        self.assertEqual(self.tasks.teacher_submissions(self.t.token,tid),[])
        code=self.classes.get_invite(self.t.token,self.cl['id'])['code']
        preview=self.classes.preview_join(self.s.token,code)
        self.classes.confirm_join(self.s.token,preview['intent_token'],command_id='rejoin')
        self.assertEqual(self.tasks.teacher_submissions(self.t.token,tid),[])

    def test_foreign_teacher_deadline_and_unknown_item_cannot_modify_task(self):
        task=self.publish();tid=task['id']
        with self.assertRaises(AccessError):self.tasks.teacher_submissions(self.accounts['teacher2'].token,tid)
        with self.assertRaises(AccessError):self.tasks.save_answer(self.s.token,tid,'unknown','5',client_event_id='x')
        self.clock.now+=501
        with self.assertRaises(AccessError):self.tasks.save_answer(self.s.token,tid,'1','5',client_event_id='late')
        with self.assertRaises(AccessError):self.tasks.submit(self.s.token,tid,last_event_id=None,command_id='late-submit')
        self.assertFalse(self.tasks.student_task(self.s.token,tid)['can_answer'])

    def test_concurrent_retries_share_one_assignment_event_and_final_submission(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            published=list(pool.map(lambda _:self.publish(),range(2)))
        self.assertEqual(published[0],published[1]);tid=published[0]['id']
        with ThreadPoolExecutor(max_workers=2) as pool:
            saved=list(pool.map(lambda _:self.tasks.save_answer(self.s.token,tid,'1','5',client_event_id='same-event'),range(2)))
        self.assertEqual(saved[0],saved[1])
        with ThreadPoolExecutor(max_workers=2) as pool:
            submitted=list(pool.map(lambda _:self.tasks.submit(self.s.token,tid,last_event_id=saved[0]['event_id'],command_id='same-submit'),range(2)))
        self.assertEqual(submitted[0],submitted[1])
        with self.store._connection() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM ict_tasks').fetchone()[0],1)
            self.assertEqual(c.execute('SELECT count(*) FROM ict_answer_events').fetchone()[0],1)
            self.assertEqual(c.execute('SELECT count(*) FROM ict_task_submissions').fetchone()[0],1)

    def test_new_publish_rechecks_upstream_but_existing_task_keeps_frozen_paper(self):
        task=self.publish();content=reviewed_content();content['answer']='6';content['grading']['value']='6'
        self.questions.save_manual(self.t.token,content=content,question_id=self.q['id'],expected_ref=self.q['artifact_ref'],command_id='correct-q')
        with self.assertRaises(AccessError):self.publish(command_id='new-publish')
        own=self.tasks.student_task(self.s.token,task['id'])
        self.assertTrue(own['can_answer'])
        self.assertEqual(own['paper']['sections'][0]['items'][0]['content_version'],self.q['canonical']['content_version'])

    def test_teacher_close_blocks_new_answers_but_preserves_submitted_history(self):
        self.assertTrue(hasattr(self.tasks,'close'),'Teacher lifecycle close action required')
        task=self.publish();tid=task['id']
        saved=self.tasks.save_answer(self.s.token,tid,'1','5',client_event_id='answer-before-close')
        submitted=self.tasks.submit(self.s.token,tid,last_event_id=saved['event_id'],command_id='submit-before-close')
        closed=self.tasks.close(self.t.token,tid,reason='本次任务已结束。',command_id='close1')
        self.assertEqual(closed['status'],'closed')
        self.assertEqual(self.tasks.close(self.t.token,tid,reason='本次任务已结束。',command_id='close1'),closed)
        self.assertEqual(self.tasks.submit(self.s.token,tid,last_event_id=saved['event_id'],command_id='submit-before-close'),submitted)
        own=self.tasks.student_task(self.s.token,tid);self.assertEqual(own['state'],'submitted');self.assertFalse(own['can_answer'])
        with self.assertRaises(AccessError):self.tasks.save_answer(self.s.token,tid,'1','6',client_event_id='after-close')

    def test_unsubmitted_closed_task_is_not_an_automatic_zero_grade(self):
        self.assertTrue(hasattr(self.tasks,'close'),'Teacher lifecycle close action required')
        task=self.publish();tid=task['id']
        with self.assertRaises(AccessError):self.tasks.close(self.accounts['teacher2'].token,tid,reason='外部教师结束。',command_id='deny')
        self.tasks.close(self.t.token,tid,reason='本次任务已结束。',command_id='close1')
        with self.assertRaises(AccessError):self.tasks.submit(self.s.token,tid,last_event_id=None,command_id='late')
        self.assertEqual(self.tasks.teacher_submissions(self.t.token,tid)[0]['state'],'not_submitted')
        self.assertIsNone(self.tasks.student_task(self.s.token,tid)['feedback'])


if __name__=='__main__':unittest.main()
