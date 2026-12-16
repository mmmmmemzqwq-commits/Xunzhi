"""Real card authority: no content before the actual task policy permits it."""
import json,unittest
from tests.ict_task_fixtures import TaskFixtureMixin
from tests.test_ict_classroom_drafts import settings
from ict_agent.classroom import ClassroomService
from ict_agent.grading import GradingService
from ict_agent.knowledge import KnowledgeService
from ict_agent.identity import AccessError
try:
 from ict_agent.knowledge_cards import KnowledgeCardService
except ImportError:KnowledgeCardService=None


class KnowledgeCardFixtureMixin(TaskFixtureMixin):
 def setup_cards(self):
  self.assertIsNotNone(KnowledgeCardService,'Real task-bound KnowledgeCardService required')
  self.setup_task_fixture();self.grades=GradingService(self.store,self.auth,self.tasks,clock=self.clock)
  self.knowledge=KnowledgeService(self.store,self.auth,self.tasks,self.questions.catalog,clock=self.clock)
  self.room=ClassroomService(self.store,self.auth,self.tasks,clock=self.clock);self.room.bind_grading(self.grades)
  self.cards=KnowledgeCardService(self.store,self.auth,self.tasks,self.knowledge,clock=self.clock)
 def ordinary(self):return self.tasks.publish(self.t.token,paper_ref=self.paper['artifact_ref'],recipient_ids=[self.s.account['id']],deadline=None,command_id='ordinary')
 def classroom(self,policy='after_feedback',**kw):
  d=self.room.create(self.t.token,paper_ref=self.paper['artifact_ref'],recipient_ids=[self.s.account['id']],settings=settings(knowledge_visibility=policy,**kw),command_id='classroom')
  return self.room.start(self.t.token,d['id'],expected_ref=d['configuration_ref'],command_id='start')
 def status(self,r,student=None):return self.cards.status((student or self.s).token,r.get('task_id',r['id']),'1')
 def answer_submit(self,r,key='first'):
  kw=dict(expected_configuration_ref=r['configuration_ref']) if 'configuration_ref' in r else {}
  tid=r.get('task_id',r['id']);e=self.tasks.save_answer(self.s.token,tid,'1','5',client_event_id=key,**kw)
  return self.tasks.submit(self.s.token,tid,last_event_id=e['event_id'],command_id=key+'-submit',**kw)
 def mark(self,r,sub,*,expected=None,key='mark',skills=None):
  item=dict(number='1',criteria_scores=[dict(criterion_id='final',score=2)],teacher_comment='人工核对实际作答。')
  if skills is not None:item['knowledge_skills']=skills
  return self.grades.grade(self.t.token,r.get('task_id',r['id']),self.s.account['id'],expected_submission_ref=sub['submission_ref'],expected_grading_ref=expected,items=[item],review_reason='教师核对本次真实提交和评分细则。',command_id=key)
 def release(self,r,g,key='release'):return self.grades.release_feedback(self.t.token,r.get('task_id',r['id']),self.s.account['id'],expected_grading_ref=g['grading_ref'],include_answers=False,command_id=key)
 def no_help(self):
  with self.store._connection() as c:return c.execute("SELECT COUNT(*) FROM ict_revisions WHERE kind='run' AND json_extract(payload_json,'$.type')='knowledge_help_delivery'").fetchone()[0]


class KnowledgeCardAuthorityTests(KnowledgeCardFixtureMixin,unittest.TestCase):
 setUp=KnowledgeCardFixtureMixin.setup_cards
 def test_ordinary_legacy_policy_defaults_after_feedback_and_status_contains_no_targeted_content(self):
  r=self.ordinary();x=self.status(r)
  self.assertEqual(x['policy'],'after_feedback');self.assertFalse(x['allowed']);self.assertEqual(x['reason'],'feedback_required')
  self.assertNotIn('S01',json.dumps(x,ensure_ascii=False));self.assertNotIn('有理数运算',json.dumps(x,ensure_ascii=False));self.assertNotIn('card',x)
  self.assertIsNone(x['course']['curriculum_id']);self.assertIsNone(x['course']['chapter_id']);self.assertEqual(self.no_help(),0)
 def test_before_answer_status_is_available_but_does_not_supply_or_record_help(self):
  x=self.status(self.classroom('before_answer'));self.assertTrue(x['allowed']);self.assertNotIn('card',x);self.assertEqual(self.no_help(),0)
 def test_on_demand_status_is_available_without_pretending_to_read_help(self):
  r=self.classroom('on_demand');self.assertTrue(self.status(r)['allowed']);self.assertEqual(self.no_help(),0)
 def test_after_submission_uses_actual_canonical_submission_not_saved_draft(self):
  r=self.classroom('after_submission');self.assertFalse(self.status(r)['allowed'])
  e=self.tasks.save_answer(self.s.token,r['task_id'],'1','5',client_event_id='draft-only',expected_configuration_ref=r['configuration_ref'])
  self.assertFalse(self.status(r)['allowed'])
  self.tasks.submit(self.s.token,r['task_id'],last_event_id=e['event_id'],command_id='submit',expected_configuration_ref=r['configuration_ref']);self.assertTrue(self.status(r)['allowed'])
 def test_after_feedback_waits_for_real_public_release_not_private_scoring(self):
  r=self.classroom();sub=self.answer_submit(r);g=self.mark(r,sub);self.assertFalse(self.status(r)['allowed'])
  self.room.close(self.t.token,r['id'],expected_ref=r['configuration_ref'],reason='教师明确结束本轮收卷。',command_id='close');self.release(r,g)
  self.assertTrue(self.status(r)['allowed']);self.assertEqual(self.no_help(),0)
 def test_new_submission_makes_old_public_feedback_insufficient_for_new_card(self):
  r=self.classroom(allow_changes=True,feedback_policy='after_submission');sub=self.answer_submit(r);g=self.mark(r,sub);self.release(r,g)
  self.assertTrue(self.status(r)['allowed']);self.answer_submit(r,'second')
  x=self.status(r);self.assertFalse(x['allowed']);self.assertEqual(x['reason'],'feedback_not_current')
 def test_pending_grading_correction_is_not_a_new_public_mapping(self):
  r=self.classroom(feedback_policy='after_submission');sub=self.answer_submit(r);g=self.mark(r,sub);g=self.release(r,g)
  self.grades.correct_feedback(self.t.token,r['task_id'],self.s.account['id'],expected_submission_ref=sub['submission_ref'],expected_grading_ref=g['grading_ref'],items=[dict(number='1',criteria_scores=[dict(criterion_id='final',score=0)],teacher_comment='更正映射与分值。',knowledge_skills=['S02'])],review_reason='教师发现原判断有误，先私有更正待发布。',command_id='correction')
  x=self.status(r);self.assertFalse(x['allowed']);self.assertNotIn('S02',json.dumps(x));self.assertEqual(x['reason'],'feedback_not_current')
 def test_teacher_can_inspect_own_task_policy_without_student_exposure(self):
  r=self.classroom();x=self.cards.status(self.t.token,r['task_id'],'1');self.assertTrue(x['allowed']);self.assertEqual(x['reason'],'teacher_preview');self.assertEqual(self.no_help(),0)
 def test_current_same_class_nonrecipient_does_not_gain_knowledge_access(self):
  r=self.classroom('before_answer')
  with self.assertRaises(AccessError):self.status(r,self.s2)
  with self.assertRaises(AccessError):self.cards.status(self.t.token,r['task_id'],'1',student_id=self.s2.account['id'])
 def test_cross_teacher_and_student_impersonation_are_denied(self):
  r=self.classroom('before_answer')
  with self.assertRaises(AccessError):self.cards.status(self.accounts['teacher2'].token,r['task_id'],'1')
  with self.assertRaises(AccessError):self.cards.status(self.s.token,r['task_id'],'1',student_id=self.s2.account['id'])
 def test_leave_then_rejoin_does_not_restore_new_help_access_on_old_cohort(self):
  r=self.classroom('before_answer');self.classes.leave(self.s.token,self.cl['id'],command_id='leave')
  with self.assertRaises(AccessError):self.status(r)
  code=self.classes.get_invite(self.t.token,self.cl['id'])['code'];intent=self.classes.preview_join(self.s.token,code);self.classes.confirm_join(self.s.token,intent['intent_token'],command_id='rejoin')
  with self.assertRaises(AccessError):self.status(r)
 def test_archived_class_blocks_student_and_teacher_new_knowledge_access(self):
  r=self.classroom('before_answer');self.classes.archive(self.t.token,self.cl['id'],command_id='archive')
  for token in (self.s.token,self.t.token):
   with self.assertRaises(AccessError):self.cards.status(token,r['task_id'],'1')
 def test_unknown_or_nonstring_item_is_not_a_free_question_lookup(self):
  r=self.classroom('before_answer')
  for number in ('999',1,None):
   with self.assertRaises(AccessError):self.cards.status(self.s.token,r['task_id'],number)
 def test_context_digest_tracks_server_configuration_but_status_does_not_reveal_skills(self):
  r=self.classroom('before_answer');old=self.status(r)
  self.room.revise_settings(self.t.token,r['id'],expected_ref=r['configuration_ref'],settings=settings(knowledge_visibility='after_feedback'),reason='教师明确收紧本题后续知识可见策略。',command_id='tighten')
  new=self.status(r);self.assertNotEqual(old['context_digest'],new['context_digest']);self.assertFalse(new['allowed']);self.assertNotIn('S01',json.dumps(new))


if __name__=='__main__':unittest.main(verbosity=2)
