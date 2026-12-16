"""Actual classroom -> canonical task/answer/submission/feedback boundaries."""
from copy import deepcopy
import json,unittest
from unittest.mock import patch
from tests.ict_task_fixtures import TaskFixtureMixin
from tests.test_ict_classroom_drafts import settings
from ict_agent.classroom import ClassroomService
from ict_agent.identity import AccessError
from ict_agent.grading import GradingService
from ict_agent.models import ArtifactRef
from ict_agent.tasks import TaskService

class ClassroomTaskTests(TaskFixtureMixin,unittest.TestCase):
 def setUp(self):
  self.setup_task_fixture();self.room=ClassroomService(self.store,self.auth,self.tasks,clock=self.clock)
  self.assertTrue(callable(getattr(self.room,'start',None)),'Private classroom drafts must open a real canonical task atomically')
  self.draft=self.room.create(self.t.token,paper_ref=self.paper['artifact_ref'],recipient_ids=[self.s.account['id']],settings=settings(),command_id='classroom-draft')
  self.grades=GradingService(self.store,self.auth,self.tasks,clock=self.clock)

 def opening(self,**changes):
  args=dict(expected_ref=self.draft['session_ref'],command_id='start');args.update(changes);return self.room.start(self.t.token,self.draft['id'],**args)
 def save(self,r,value='5',key='answer',**changes):
  args=dict(client_event_id=key,expected_configuration_ref=r['configuration_ref']);args.update(changes)
  return self.tasks.save_answer(self.s.token,r['task_id'],'1',value,**args)
 def submit_room(self,r,answer='5',key='submit'):
  e=self.save(r,answer);return self.tasks.submit(self.s.token,r['task_id'],last_event_id=e['event_id'],command_id=key,expected_configuration_ref=r['configuration_ref'])
 def change(self,r,action,**changes):
  args=dict(expected_ref=r['session_ref'],reason='教师明确调整本次课堂状态。',command_id=action);args.update(changes)
  return getattr(self.room,action)(self.t.token,r['id'],**args)
 def mark(self,r,sub):
  return self.grades.grade(self.t.token,r['task_id'],self.s.account['id'],expected_submission_ref=sub['submission_ref'],expected_grading_ref=None,items=[dict(number='1',criteria_scores=[dict(criterion_id='final',score=2)],teacher_comment='核对真实课堂作答')],review_reason='教师核对实际作答与当前评分细则。',command_id='grade')
 def release(self,r,g,**changes):
  args=dict(expected_grading_ref=g['grading_ref'],include_answers=False,command_id='release');args.update(changes)
  return self.grades.release_feedback(self.t.token,r['task_id'],self.s.account['id'],**args)

 def test_start_creates_one_canonical_task_with_frozen_recipients_and_server_window(self):
  r=self.opening();self.assertEqual(r['state'],'open');self.assertEqual(r['opened_at'],self.clock.now);self.assertEqual(r['deadline'],self.clock.now+300)
  view=self.tasks.student_task(self.s.token,r['task_id']);self.assertEqual(view['assignment_kind'],'in_class');self.assertTrue(view['can_answer'])
  self.assertEqual(view['classroom']['configuration_ref'],r['configuration_ref']);self.assertNotIn('teacher_key',view['paper']);self.assertNotIn('recipients',view['classroom'])
  with self.store._connection() as c:
   self.assertEqual(c.execute('SELECT COUNT(*) FROM ict_tasks').fetchone()[0],1);self.assertEqual(c.execute('SELECT COUNT(*) FROM ict_task_recipients').fetchone()[0],1)
  self.assertEqual(self.tasks.student_tasks(self.s2.token),[])

 def test_start_replay_after_pause_and_clock_tick_does_not_reopen_or_duplicate(self):
  r=self.opening();paused=self.change(r,'pause');self.clock.now+=20;replay=self.opening()
  self.assertEqual(replay['session_ref'],paused['session_ref']);self.assertEqual(replay['state'],'paused')
  with self.store._connection() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM ict_tasks').fetchone()[0],1)

 def test_start_same_command_changed_expected_ref_is_conflict_not_another_task(self):
  r=self.opening()
  with self.assertRaises(AccessError) as e:self.opening(expected_ref=r['session_ref'])
  self.assertEqual(e.exception.status,409)

 def test_failed_session_publication_rolls_back_task_and_recipient_indexes(self):
  with patch.object(self.room,'_published',side_effect=RuntimeError('synthetic session storage failure')):
   with self.assertRaisesRegex(RuntimeError,'synthetic'):self.opening()
  self.assertEqual(self.room.get_teacher(self.t.token,self.draft['id'])['state'],'draft')
  with self.store._connection() as c:
   self.assertEqual(c.execute('SELECT COUNT(*) FROM ict_tasks').fetchone()[0],0);self.assertEqual(c.execute('SELECT COUNT(*) FROM ict_task_recipients').fetchone()[0],0)
   self.assertEqual(c.execute("SELECT COUNT(*) FROM ict_objects WHERE kind='task'").fetchone()[0],0)
  self.assertEqual(self.opening()['state'],'open')

 def test_draft_changed_binding_or_question_basis_cannot_start(self):
  self.classes.leave(self.s.token,self.cl['id'],command_id='leave')
  with self.assertRaises(AccessError):self.opening()
  with self.store._connection() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM ict_tasks').fetchone()[0],0)

 def test_unreviewed_paper_remains_private_and_not_publishable(self):
  p=self.papers.create(self.t.token,class_id=self.cl['id'],question_refs=[self.q['artifact_ref']],title='待审小卷',teaching_goal='等待实际复核。',requirements=dict(paper_type='unit',requested_items=1,total_points=2,max_minutes=None,question_types=['number'],allow_family_repeat=False,avoid_recent=False,target_skills=['S01']),command_id='unreviewed')
  d=self.room.update_draft(self.t.token,self.draft['id'],expected_ref=self.draft['session_ref'],paper_ref=p['artifact_ref'],recipient_ids=[self.s.account['id']],settings=settings(),reason='先准备再复核。',command_id='update')
  with self.assertRaises(AccessError):self.opening(expected_ref=d['session_ref'])
  self.assertEqual(self.tasks.student_tasks(self.s.token),[])

 def test_student_and_other_teacher_cannot_start_or_mutate_owning_classroom(self):
  for token in (self.s.token,self.accounts['teacher2'].token):
   with self.assertRaises(AccessError):self.room.start(token,self.draft['id'],expected_ref=self.draft['session_ref'],command_id='foreign-start')
  r=self.opening()
  for token in (self.s.token,self.accounts['teacher2'].token):
   with self.assertRaises(AccessError):self.room.close(token,r['id'],expected_ref=r['session_ref'],reason='无权收卷。',command_id='foreign-close')

 def test_student_context_requires_published_actual_recipient_not_private_draft(self):
  with self.assertRaises(AccessError):self.room.student_context(self.s.token,self.draft['id'])
  r=self.opening();v=self.room.student_context(self.s.token,r['id']);self.assertEqual(v['id'],r['task_id'])
  with self.assertRaises(AccessError):self.room.student_context(self.s2.token,r['id'])
  self.assertNotIn('recipients',v['classroom']);self.assertNotIn('change_reason',v['classroom'])

 def test_generic_task_write_requires_current_configuration_for_classroom(self):
  r=self.opening()
  with self.assertRaises(AccessError) as e:self.tasks.save_answer(self.s.token,r['task_id'],'1','5',client_event_id='missing')
  self.assertEqual(e.exception.code,'classroom_configuration_required')
  with self.assertRaises(AccessError):self.tasks.submit(self.s.token,r['task_id'],last_event_id=None,command_id='missing-submit')
  e=self.save(r);self.assertEqual(e['configuration_ref'],r['configuration_ref'])

 def test_canonical_first_answer_and_submission_keep_actual_configuration_and_refs(self):
  r=self.opening();self.save(r,'4',key='first');last=self.save(r,'5',key='last');sub=self.tasks.submit(self.s.token,r['task_id'],last_event_id=last['event_id'],command_id='submit',expected_configuration_ref=r['configuration_ref'])
  frozen=self.store.load_revision(ArtifactRef.from_dict(sub['submission_ref']));a=self.store.load_revision(ArtifactRef.from_dict(frozen['attempt_refs'][0]))
  self.assertEqual((a['first_answer'],a['final_answer']),('4','5'));self.assertEqual(a['configuration_ref'],r['configuration_ref']);self.assertEqual(frozen['configuration_ref'],r['configuration_ref'])
  self.assertTrue(all(e['configuration_ref']==r['configuration_ref'] for e in a['events']));self.assertEqual(a['source'],'teacher_task')

 def test_declared_unknown_is_preserved_not_an_empty_or_independent_correct_answer(self):
  r=self.opening();e=self.save(r,None,response_kind='declared_unknown');sub=self.tasks.submit(self.s.token,r['task_id'],last_event_id=e['event_id'],command_id='unknown-submit',expected_configuration_ref=r['configuration_ref'])
  p=self.store.load_revision(ArtifactRef.from_dict(sub['submission_ref']));a=self.store.load_revision(ArtifactRef.from_dict(p['attempt_refs'][0]));self.assertEqual(a['first_response_kind'],'declared_unknown');self.assertIsNone(a['final_answer'])

 def test_pause_resume_does_not_extend_deadline_and_stale_new_write_is_rejected(self):
  r=self.opening();paused=self.change(r,'pause');self.assertFalse(self.tasks.student_task(self.s.token,r['task_id'])['can_answer']);self.clock.now+=10;resumed=self.change(paused,'resume')
  self.assertEqual(resumed['deadline'],r['deadline'])
  with self.assertRaises(AccessError):self.save(r,'4',key='stale')
  self.save(resumed,'5',key='current');self.assertTrue(self.tasks.student_task(self.s.token,r['task_id'])['can_answer'])

 def test_saved_event_ack_replays_after_close_but_different_configuration_is_a_conflict(self):
  r=self.opening();first=self.save(r);closed=self.change(r,'close');self.assertEqual(self.save(r),first)
  with self.assertRaises(AccessError) as e:self.save(closed)
  self.assertEqual(e.exception.status,409)

 def test_submit_lost_ack_after_close_returns_same_original_submission(self):
  r=self.opening();e=self.save(r);sub=self.tasks.submit(self.s.token,r['task_id'],last_event_id=e['event_id'],command_id='once',expected_configuration_ref=r['configuration_ref']);self.change(r,'close')
  self.assertEqual(self.tasks.submit(self.s.token,r['task_id'],last_event_id=e['event_id'],command_id='once',expected_configuration_ref=r['configuration_ref']),sub)

 def test_default_first_submit_locks_until_an_explicit_future_reopen_path(self):
  r=self.opening();self.submit_room(r);self.assertFalse(self.tasks.student_task(self.s.token,r['task_id'])['can_answer'])
  with self.assertRaises(AccessError):self.save(r,'9',key='after-submit')

 def test_cutoff_and_expired_resume_use_service_clock_not_a_client_timestamp(self):
  r=self.opening();paused=self.change(r,'pause');self.clock.now=r['deadline']
  with self.assertRaises(AccessError):self.change(paused,'resume')
  with self.assertRaises(AccessError):self.save(r,key='late')
  self.assertEqual(self.change(paused,'close')['state'],'closed')

 def test_generic_task_close_cannot_leave_room_open_with_only_sql_closed(self):
  r=self.opening()
  with self.assertRaises(AccessError) as e:self.tasks.close(self.t.token,r['task_id'],reason='普通旧路由不能绕过课堂配置。',command_id='generic-close')
  self.assertEqual(e.exception.code,'classroom_lifecycle_route_required');self.assertEqual(self.room.get_teacher(self.t.token,r['id'])['state'],'open')

 def test_unbound_task_service_refuses_classroom_writes_and_publication_binding_mismatch(self):
  r=self.opening();old=TaskService(self.store,self.auth,self.papers,clock=self.clock)
  self.assertFalse(old.student_task(self.s.token,r['task_id'])['can_answer'])
  with self.assertRaises(AccessError):old.save_answer(self.s.token,r['task_id'],'1','5',client_event_id='old')
  with self.assertRaises(ValueError):old.bind_classroom(type('Different',(),dict(store=object(),auth=self.auth))())

 def test_internal_photo_submit_cannot_bypass_classroom_configuration_gate(self):
  r=self.opening()
  with self.store._connection(True) as c:
   actor=self.auth.require_in_transaction(c,self.s.token);task=self.tasks._task(c,r['task_id']);recipient=self.tasks._recipient(c,actor,task)
   with self.assertRaises(AccessError) as e:self.tasks._submit_in_transaction(c,actor,task,recipient,None,photo=dict(items={}))
   self.assertEqual(e.exception.code,'classroom_configuration_required')

 def test_normal_task_contract_is_unchanged_and_rejects_unexpected_classroom_config(self):
  t=self.publish();self.assertNotIn('assignment_kind',t)
  with self.assertRaises(AccessError):self.tasks.save_answer(self.s.token,t['id'],'1','5',client_event_id='extra',expected_configuration_ref=self.draft['session_ref'])
  sub=self.submit_answers(t,{'1':'5'});p=self.store.load_revision(ArtifactRef.from_dict(sub['submission_ref']));self.assertNotIn('configuration_ref',p)

 def test_stale_lifecycle_ref_cannot_close_resumed_window_and_noop_close_keeps_version(self):
  r=self.opening();paused=self.change(r,'pause');resumed=self.change(paused,'resume')
  with self.assertRaises(AccessError):self.change(r,'close',command_id='stale-close')
  closed=self.change(resumed,'close');again=self.change(closed,'close',command_id='noop-close');self.assertEqual(again['session_ref'],closed['session_ref'])

 def test_unstarted_draft_cannot_be_closed_or_resumed_as_if_published(self):
  for action in ('close','resume','pause'):
   with self.assertRaises(AccessError):self.change(self.draft,action)

 def test_after_close_policy_keeps_manual_grade_private_until_actual_close(self):
  r=self.opening();sub=self.submit_room(r);g=self.mark(r,sub)
  self.assertIsNone(self.tasks.student_task(self.s.token,r['task_id'])['feedback'])
  with self.assertRaises(AccessError):self.release(r,g)
  paused=self.change(r,'pause')
  with self.assertRaises(AccessError):self.release(r,g,command_id='paused-release')
  closed=self.change(paused,'close');released=self.release(r,g)
  self.assertIsNotNone(self.tasks.student_task(self.s.token,r['task_id'])['feedback'])
  p=self.store.load_revision(ArtifactRef.from_dict(released['grading_ref']));self.assertEqual(p['release_configuration_ref'],closed['configuration_ref'])

 def test_after_submission_feedback_is_only_for_the_actual_submitted_recipient(self):
  d=self.room.update_draft(self.t.token,self.draft['id'],expected_ref=self.draft['session_ref'],paper_ref=self.paper['artifact_ref'],recipient_ids=[self.s.account['id'],self.s2.account['id']],settings=settings(feedback_policy='after_submission'),reason='允许各自提交后发布。',command_id='policy')
  r=self.opening(expected_ref=d['session_ref']);sub=self.submit_room(r);g=self.mark(r,sub);self.release(r,g)
  self.assertIsNotNone(self.tasks.student_task(self.s.token,r['task_id'])['feedback']);self.assertIsNone(self.tasks.student_task(self.s2.token,r['task_id'])['feedback'])

 def test_answer_disclosure_preserves_original_public_item_refs_and_config_metadata(self):
  r=self.opening();sub=self.submit_room(r);g=self.mark(r,sub);closed=self.change(r,'close');first=self.release(r,g)
  p=self.store.load_revision(ArtifactRef.from_dict(first['grading_ref']));items=deepcopy(p['items']);later=self.release(r,first,include_answers=True,command_id='show-answers');q=self.store.load_revision(ArtifactRef.from_dict(later['grading_ref']))
  self.assertEqual(q['items'],items);self.assertEqual(q['release_configuration_ref'],closed['configuration_ref']);self.assertEqual(q['answers_release_configuration_ref'],closed['configuration_ref'])

 def test_publication_answer_and_feedback_failure_are_atomic_not_half_committed(self):
  r=self.opening();sub=self.submit_room(r);g=self.mark(r,sub);self.change(r,'close')
  with patch.object(self.grades,'_remember',side_effect=RuntimeError('synthetic release receipt failure')):
   with self.assertRaises(RuntimeError):self.release(r,g)
  self.assertIsNone(self.tasks.student_task(self.s.token,r['task_id'])['feedback']);self.release(r,g)

 def test_leave_and_rejoin_do_not_grant_old_window_write_rights(self):
  r=self.opening();self.classes.leave(self.s.token,self.cl['id'],command_id='leave')
  code=self.classes.get_invite(self.t.token,self.cl['id'])['code'];intent=self.classes.preview_join(self.s.token,code);self.classes.confirm_join(self.s.token,intent['intent_token'],command_id='new-binding')
  self.assertFalse(self.tasks.student_task(self.s.token,r['task_id'])['can_answer'])
  with self.assertRaises(AccessError):self.save(r)

 def test_points_capture_uses_same_canonical_submission_without_new_parallel_outcome(self):
  from ict_agent.points import PointsService
  from tests.ict_points_rule_fixtures import point_rule
  points=PointsService(self.store,self.auth,clock=self.clock);self.tasks.bind_points(points);points.create_rule(self.t.token,self.cl['id'],rule=point_rule(),command_id='unit-rule')
  r=self.opening();self.submit_room(r);self.assertEqual(points.wallet(self.s.token,self.cl['id'],self.s.account['id'])['balance'],4)
  with self.store._connection() as c:
   self.assertEqual(c.execute('SELECT COUNT(*) FROM ict_task_submissions').fetchone()[0],1);self.assertEqual(len(points._entries(c,self.cl['id'])),1)

 def test_rule_suggestions_for_real_classroom_submission_are_private_and_unconfirmed(self):
  r=self.opening();sub=self.submit_room(r);s=self.grades.suggest_rules(self.t.token,r['task_id'],self.s.account['id'],expected_submission_ref=sub['submission_ref'],command_id='rules')
  self.assertFalse(s['confirmed']);self.assertFalse(s['feedback_released']);self.assertEqual(s['items'][0]['status'],'graded')
  self.assertIsNone(self.tasks.student_task(self.s.token,r['task_id'])['feedback'])

 def test_empty_submission_keeps_unanswered_not_a_confirmed_wrong_grade(self):
  r=self.opening();sub=self.tasks.submit(self.s.token,r['task_id'],last_event_id=None,expected_configuration_ref=r['configuration_ref'],command_id='empty')
  s=self.grades.suggest_rules(self.t.token,r['task_id'],self.s.account['id'],expected_submission_ref=sub['submission_ref'],command_id='empty-rules')
  self.assertEqual(s['items'][0]['status'],'unanswered');self.assertIsNone(s['items'][0]['score']);self.assertEqual(self.grades.effective_errors(self.t.token,self.cl['id'],self.s.account['id']),[])

 def test_elapsed_timer_alone_does_not_publish_feedback_without_teacher_close(self):
  r=self.opening();sub=self.submit_room(r);g=self.mark(r,sub);self.clock.now=r['deadline']+1
  with self.assertRaises(AccessError):self.release(r,g)
  self.change(r,'close');self.release(r,g)

 def test_foreign_room_configuration_cannot_authorize_same_student_same_paper(self):
  r=self.opening();d=self.room.create(self.t.token,paper_ref=self.paper['artifact_ref'],recipient_ids=[self.s.account['id']],settings=settings(),command_id='second-room')
  other=self.room.start(self.t.token,d['id'],expected_ref=d['session_ref'],command_id='second-start')
  with self.assertRaises(AccessError):self.save(r,expected_configuration_ref=other['configuration_ref'])
  self.assertEqual(self.tasks.student_task(self.s.token,r['task_id'])['answers'],{})

 def test_unbound_grading_service_cannot_bypass_after_close_gate(self):
  r=self.opening();sub=self.submit_room(r);g=self.mark(r,sub);old=TaskService(self.store,self.auth,self.papers,clock=self.clock);grades=GradingService(self.store,self.auth,old,clock=self.clock)
  with self.assertRaises(AccessError):grades.release_feedback(self.t.token,r['task_id'],self.s.account['id'],expected_grading_ref=g['grading_ref'],include_answers=True,command_id='old-release')
  self.assertIsNone(self.tasks.student_task(self.s.token,r['task_id'])['feedback'])

 def test_normal_submit_rejects_extra_classroom_config_and_retry_without_it_is_valid(self):
  t=self.publish();e=self.tasks.save_answer(self.s.token,t['id'],'1','5',client_event_id='ordinary')
  with self.assertRaises(AccessError):self.tasks.submit(self.s.token,t['id'],last_event_id=e['event_id'],expected_configuration_ref=self.draft['session_ref'],command_id='ordinary-submit')
  self.tasks.submit(self.s.token,t['id'],last_event_id=e['event_id'],command_id='ordinary-submit')

 def test_saved_classroom_event_cannot_be_replayed_as_ordinary_by_omitting_config(self):
  r=self.opening();self.save(r)
  with self.assertRaises(AccessError) as e:self.tasks.save_answer(self.s.token,r['task_id'],'1','5',client_event_id='answer')
  self.assertEqual(e.exception.code,'answer_event_conflict')

 def test_classroom_and_task_clocks_must_share_authority_without_rebinding_on_failure(self):
  with self.assertRaises(ValueError):ClassroomService(self.store,self.auth,self.tasks,clock=lambda:self.clock.now+1000)
  self.assertIs(self.tasks.classroom,self.room)

if __name__=='__main__':unittest.main(verbosity=2)
