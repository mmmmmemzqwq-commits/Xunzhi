"""Private real classroom drafts, never fake delivery, grading or AI."""
from copy import deepcopy
import hashlib,unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from tests.ict_task_fixtures import TaskFixtureMixin
from tests.ict_local_fixtures import KEY,PASSWORD
from tests.test_ict_questions import reviewed_content
from ict_agent.identity import AccessError,IdentityService
from ict_agent.models import ArtifactRef
from ict_agent.local_store import LocalStore
from ict_agent.questions import QuestionService
from ict_agent.papers import PaperService
from ict_agent.tasks import TaskService
try:
 from ict_agent.classroom import ClassroomService
except ModuleNotFoundError as error:
 if error.name!='ict_agent.classroom':raise
 ClassroomService=None


def settings(**changes):
 value=dict(duration_seconds=300,allow_changes=False,knowledge_visibility='after_feedback',feedback_policy='after_close');value.update(changes);return value


class ClassroomDraftTests(TaskFixtureMixin,unittest.TestCase):
 def setUp(self):
  self.assertIsNotNone(ClassroomService,'Real classroom preparation service is missing; a task page renamed classroom is not enough')
  self.setup_task_fixture();self.room=ClassroomService(self.store,self.auth,self.tasks,clock=self.clock)

 def create(self,**changes):
  args=dict(paper_ref=self.paper['artifact_ref'],recipient_ids=[self.s.account['id']],settings=settings(),command_id='room-create');args.update(changes)
  return self.room.create(self.t.token,**args)

 def update(self,draft,**changes):
  args=dict(expected_ref=draft['session_ref'],paper_ref=draft['paper_ref'],recipient_ids=[r['student_id'] for r in draft['recipients']],settings=deepcopy(draft['settings']),reason='教师明确更新课堂准备稿。',command_id='room-update');args.update(changes)
  return self.room.update_draft(self.t.token,draft['id'],**args)

 def test_real_private_draft_has_frozen_paper_binding_and_no_task_or_grade(self):
  r=self.create();self.assertEqual(r['state'],'draft');self.assertIsNone(r['task_id']);self.assertEqual(r['paper_ref'],self.paper['artifact_ref'])
  self.assertEqual(r['session_ref'],r['configuration_ref']);self.assertEqual(r['session_ref']['kind'],'classroom_session')
  self.assertEqual(r['settings'],settings());self.assertEqual(r['recipients'],[dict(student_id=self.s.account['id'],membership_version=1)])
  with self.store._connection() as c:
   for table in ('ict_tasks','ict_task_recipients','ict_answer_events','ict_task_submissions','ict_feedback_releases'):self.assertEqual(c.execute('SELECT COUNT(*) FROM '+table).fetchone()[0],0)
   self.assertEqual(c.execute("SELECT COUNT(*) FROM ict_objects WHERE kind IN ('attempt','submission','grading','progress')").fetchone()[0],0)

 def test_students_other_teacher_and_anonymous_cannot_create_or_read_teacher_draft(self):
  r=self.create()
  for token in (self.s.token,self.accounts['teacher2'].token,None):
   with self.subTest(token_kind='anonymous' if token is None else 'authenticated'):
    with self.assertRaises(AccessError):self.room.get_teacher(token,r['id'])
    with self.assertRaises(AccessError):self.room.create(token,paper_ref=r['paper_ref'],recipient_ids=[self.s.account['id']],settings=settings(),command_id='foreign-create')

 def test_same_create_command_is_once_but_new_equal_intent_is_a_new_draft(self):
  a=self.create();self.assertEqual(self.create(),a);b=self.create(command_id='distinct-room');self.assertNotEqual(a['id'],b['id'])
  self.assertEqual({r['id'] for r in self.room.list_teacher(self.t.token,self.cl['id'])['items']},{a['id'],b['id']})

 def test_same_command_changed_settings_conflicts_without_replacing_original(self):
  a=self.create()
  with self.assertRaises(AccessError) as e:self.create(settings=settings(duration_seconds=600))
  self.assertEqual(e.exception.status,409);self.assertEqual(self.room.get_teacher(self.t.token,a['id']),a)

 def test_draft_update_is_a_new_immutable_version_with_root_and_server_time(self):
  a=self.create();original=self.store.load_revision(ArtifactRef.from_dict(a['session_ref']));self.clock.now+=5
  b=self.update(a,settings=settings(duration_seconds=90,allow_changes=True,knowledge_visibility='on_demand',feedback_policy='after_submission'))
  self.assertEqual(b['session_ref']['version'],2);self.assertEqual(b['created_at'],a['created_at']);self.assertEqual(b['updated_at'],self.clock.now)
  self.assertEqual(self.store.load_revision(ArtifactRef.from_dict(a['session_ref'])),original)
  payload=self.store.load_revision(ArtifactRef.from_dict(b['session_ref']));self.assertEqual(payload['supersedes_version'],1);self.assertEqual(payload['root_session_ref'],a['session_ref'])

 def test_replayed_old_update_does_not_restore_over_a_later_draft(self):
  a=self.create();b=self.update(a);c=self.update(b,settings=settings(duration_seconds=80),command_id='new-update')
  replay=self.update(a);self.assertEqual(replay['session_ref'],c['session_ref']);self.assertEqual(replay['settings']['duration_seconds'],80)

 def test_stale_expected_revision_is_conflict_not_silent_last_writer_wins(self):
  a=self.create();b=self.update(a)
  with self.assertRaises(AccessError) as e:self.update(a,settings=settings(duration_seconds=30),command_id='stale')
  self.assertEqual(e.exception.status,409);self.assertEqual(self.room.get_teacher(self.t.token,a['id'])['session_ref'],b['session_ref'])

 def test_settings_require_exact_fields_types_and_valid_server_time_range(self):
  bad=[settings(duration_seconds=True),settings(duration_seconds=0),settings(duration_seconds=-1),settings(duration_seconds=1.5),settings(duration_seconds='300'),settings(duration_seconds=9007199254740991),settings(allow_changes=1),settings(knowledge_visibility='always'),settings(feedback_policy='ai'),settings(client_time=self.clock.now),dict(duration_seconds=300)]
  for i,value in enumerate(bad):
   with self.subTest(i=i):
    with self.assertRaises(AccessError):self.create(settings=value,command_id='bad-'+str(i))
  self.assertEqual(self.room.list_teacher(self.t.token,self.cl['id'])['items'],[])

 def test_all_four_knowledge_policies_and_long_positive_duration_are_real_settings(self):
  for visibility in ('before_answer','on_demand','after_submission','after_feedback'):
   r=self.create(settings=settings(knowledge_visibility=visibility,duration_seconds=90*86400),command_id=visibility)
   self.assertEqual(r['settings']['knowledge_visibility'],visibility);self.assertEqual(r['settings']['duration_seconds'],90*86400)

 def test_exact_paper_revision_is_required_no_silent_upgrade_or_fabricated_digest(self):
  for key,value in [('digest','a'*64),('version',999)]:
   raw={**self.paper['artifact_ref'],key:value}
   with self.subTest(key=key),self.assertRaises(AccessError):self.create(paper_ref=raw,command_id='bad-'+key)
  with self.assertRaises(AccessError):self.create(paper_ref=self.q['artifact_ref'],command_id='wrong-kind')

 def test_unreviewed_teacher_owned_paper_can_be_prepared_but_not_called_ready(self):
  p=self.papers.create(self.t.token,class_id=self.cl['id'],question_refs=[self.q['artifact_ref']],title='尚未复核的小卷',teaching_goal='等待教师核对完整卷。',requirements=dict(paper_type='unit',requested_items=1,total_points=2,max_minutes=None,question_types=['number'],allow_family_repeat=False,avoid_recent=False,target_skills=['S01']),command_id='unreviewed')
  draft=self.create(paper_ref=p['artifact_ref']);preview=self.room.preview(self.t.token,draft['id'])
  self.assertFalse(preview['ready_to_open']);self.assertTrue(preview['release_blockers']);self.assertFalse(preview['task_created'])

 def test_classroom_can_confirm_normal_draft_at_launch_and_keeps_its_own_duration(self):
  p=self.papers.create(self.t.token,class_id=self.cl['id'],question_refs=[self.q['artifact_ref']],title='随堂投放小卷',teaching_goal='独立完成课堂练习。',requirements=dict(paper_type='unit',requested_items=1,total_points=2,max_minutes=None,question_types=['number'],allow_family_repeat=False,avoid_recent=False,target_skills=['S01']),command_id='classroom-direct-paper',answer_duration_minutes=60)
  draft=self.create(paper_ref=p['artifact_ref']);preview=self.room.preview(self.t.token,draft['id'],confirm_paper=True)
  self.assertTrue(preview['ready_to_open']);self.assertEqual(self.tasks.student_tasks(self.s.token),[])
  opened=self.room.start(self.t.token,draft['id'],expected_ref=draft['session_ref'],command_id='classroom-direct-start',confirm_paper=True)
  result=self.tasks.student_task(self.s.token,opened['task_id'])
  self.assertTrue(result['can_answer']);self.assertNotIn('timing',result);self.assertEqual(result['deadline'],self.clock.now+300)

 def test_ready_preview_is_not_publication_and_never_claims_ai_review(self):
  a=self.create();p=self.room.preview(self.t.token,a['id']);self.assertTrue(p['ready_to_open']);self.assertEqual(p['release_blockers'],[])
  self.assertFalse(p['task_created']);self.assertEqual(p['mode'],'local');self.assertFalse(p['ai_connected']);self.assertEqual(self.tasks.student_tasks(self.s.token),[])
  self.assertEqual(self.room.get_teacher(self.t.token,a['id']),a)

 def test_left_recipient_is_a_draft_blocker_not_a_new_current_binding(self):
  a=self.create();self.classes.leave(self.s.token,self.cl['id'],command_id='leave')
  p=self.room.preview(self.t.token,a['id']);self.assertFalse(p['ready_to_open']);self.assertIn('recipient_binding_changed',p['release_blockers'])
  with self.assertRaises(AccessError):self.create(command_id='after-leave')

 def test_rejoin_does_not_silently_rebind_old_draft_but_explicit_update_can_confirm(self):
  a=self.create();self.classes.leave(self.s.token,self.cl['id'],command_id='leave')
  code=self.classes.get_invite(self.t.token,self.cl['id'])['code'];intent=self.classes.preview_join(self.s.token,code);self.classes.confirm_join(self.s.token,intent['intent_token'],command_id='draft-rejoin')
  self.assertIn('recipient_binding_changed',self.room.preview(self.t.token,a['id'])['release_blockers'])
  b=self.update(a);self.assertNotEqual(b['recipients'],a['recipients']);self.assertTrue(self.room.preview(self.t.token,a['id'])['ready_to_open'])

 def test_duplicate_missing_disabled_and_foreign_class_recipients_are_rejected(self):
  for i,ids in enumerate(([],[self.s.account['id']]*2,['a'*32])):
   with self.subTest(i=i),self.assertRaises(AccessError):self.create(recipient_ids=ids,command_id='bad-list-'+str(i))
  student=self.auth.register('student3',PASSWORD,'student');login=self.auth.login('student3',PASSWORD)
  other=self.classes.create(self.t.token,'另外的班级',command_id='other-class');code=self.classes.get_invite(self.t.token,other['id'])['code'];intent=self.classes.preview_join(login.token,code);self.classes.confirm_join(login.token,intent['intent_token'],command_id='other-join')
  with self.assertRaises(AccessError):self.create(recipient_ids=[student['id']],command_id='foreign-student')
  with self.store._connection(True) as c:c.execute('UPDATE ict_accounts SET disabled=1 WHERE id=?',(self.s.account['id'],))
  with self.assertRaises(AccessError):self.create(command_id='disabled-recipient')

 def test_archived_class_cannot_prepare_or_read_old_teaching_draft(self):
  a=self.create();self.classes.archive(self.t.token,self.cl['id'],command_id='archive')
  for action in (lambda:self.create(command_id='after-archive'),lambda:self.room.get_teacher(self.t.token,a['id']),lambda:self.room.preview(self.t.token,a['id']),lambda:self.room.list_teacher(self.t.token,self.cl['id'])):
   with self.assertRaises(AccessError):action()

 def test_foreign_teacher_cannot_update_or_list_and_blank_reason_is_rejected(self):
  a=self.create()
  with self.assertRaises(AccessError):self.room.list_teacher(self.accounts['teacher2'].token,self.cl['id'])
  with self.assertRaises(AccessError):self.room.update_draft(self.accounts['teacher2'].token,a['id'],expected_ref=a['session_ref'],paper_ref=a['paper_ref'],recipient_ids=[self.s.account['id']],settings=settings(),reason='其他教师不能改稿。',command_id='foreign-update')
  with self.assertRaises(AccessError):self.update(a,reason=' ')

 def test_four_question_paper_is_not_rejected_by_a_three_question_demo_cap(self):
  questions=[]
  for i in range(4):
   content=reviewed_content();content.update(stem='合成第'+str(i+1)+'题：计算2+3。',family_id='classroom-four-'+str(i));questions.append(self.confirm_question(content,'four-q-'+str(i)))
  paper=self.make_paper(questions,'four-paper');r=self.create(paper_ref=paper['artifact_ref']);self.assertTrue(self.room.preview(self.t.token,r['id'])['ready_to_open'])

 def test_complete_configuration_versions_do_not_form_a_recursive_lifetime_chain(self):
  a=self.create();root=a['session_ref']
  for i in range(8):a=self.update(a,settings=settings(duration_seconds=300+i),command_id='version-'+str(i))
  refs=self.store.input_refs(ArtifactRef.from_dict(a['session_ref']));self.assertEqual(set(refs),{ArtifactRef.from_dict(root),ArtifactRef.from_dict(self.paper['artifact_ref'])})
  self.assertEqual(a['session_ref']['version'],9)

 def seed_paper_metadata(self,**changes):
  ref=ArtifactRef.from_dict(self.paper['artifact_ref']);p=deepcopy(self.store.load_revision(ref));p.update(changes)
  with self.store._connection(True) as c:return self.store._insert(c,'paper',ref.id,p,self.store._inputs(c,ref)).to_dict()

 def test_personal_paper_cannot_be_prepared_for_another_student(self):
  ref=self.seed_paper_metadata(learner_id=self.s.account['id'],learner_membership_version=1)
  with self.assertRaises(AccessError) as e:self.create(paper_ref=ref,recipient_ids=[self.s.account['id'],self.s2.account['id']])
  self.assertEqual(e.exception.code,'personal_paper_recipient_mismatch')

 def test_scan_only_external_paper_does_not_bypass_its_special_publication_route(self):
  ref=self.seed_paper_metadata(work_origin='paper_scan_only')
  with self.assertRaises(AccessError) as e:self.create(paper_ref=ref)
  self.assertEqual(e.exception.code,'photo_publish_route_required')

 def test_injected_task_store_and_identity_must_be_the_same_context(self):
  other=IdentityService(self.store,server_key=KEY,clock=self.clock)
  with self.assertRaises(ValueError):ClassroomService(self.store,other,self.tasks,clock=self.clock)

 def test_transaction_failure_after_draft_insert_leaves_no_partial_preparation(self):
  with patch.object(self.room,'_remember',side_effect=RuntimeError('synthetic receipt storage failure')):
   with self.assertRaisesRegex(RuntimeError,'synthetic'):self.create()
  self.assertEqual(self.room.list_teacher(self.t.token,self.cl['id'])['items'],[])
  with self.store._connection() as c:self.assertEqual(c.execute("SELECT COUNT(*) FROM ict_audit WHERE event='classroom_draft_created'").fetchone()[0],0)
  self.create();self.assertEqual(len(self.room.list_teacher(self.t.token,self.cl['id'])['items']),1)

 def test_concurrent_same_create_command_stores_one_draft_and_receipt(self):
  with ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(lambda _:self.create(),range(2)))
  self.assertEqual(rows[0],rows[1]);self.assertEqual(len(self.room.list_teacher(self.t.token,self.cl['id'])['items']),1)

 def test_mutating_returned_settings_or_recipients_does_not_mutate_stored_facts(self):
  a=self.create();a['settings']['duration_seconds']=1;a['recipients'].clear();stored=self.room.get_teacher(self.t.token,a['id'])
  self.assertEqual(stored['settings']['duration_seconds'],300);self.assertEqual(len(stored['recipients']),1)

 def test_new_question_revision_blocks_old_paper_preview_without_replacing_it(self):
  a=self.create();content=deepcopy(self.q['content']);content['stem']+=' 请写出计算依据。'
  self.questions.save_manual(self.t.token,content=content,question_id=self.q['id'],expected_ref=self.q['artifact_ref'],command_id='question-edited')
  p=self.room.preview(self.t.token,a['id']);self.assertFalse(p['ready_to_open']);self.assertIn('input_revision_changed',p['release_blockers']);self.assertEqual(p['paper_ref'],a['paper_ref'])

 def test_draft_class_cannot_be_changed_implicitly_by_swapping_the_paper(self):
  a=self.create();other=self.classes.create(self.t.token,'另一课堂范围',command_id='new-class')
  p=self.papers.create(self.t.token,class_id=other['id'],question_refs=[self.q['artifact_ref']],title='另一课堂准备卷',teaching_goal='在另一个班级使用。',requirements=dict(paper_type='unit',requested_items=1,total_points=2,max_minutes=None,question_types=['number'],allow_family_repeat=False,avoid_recent=False,target_skills=['S01']),command_id='other-paper')
  with self.assertRaises(AccessError) as e:self.update(a,paper_ref=p['artifact_ref'])
  self.assertEqual(e.exception.code,'classroom_class_is_fixed');self.assertEqual(self.room.get_teacher(self.t.token,a['id']),a)

 def test_drafts_do_not_rewrite_populated_canonical_work_grading_progress_or_points(self):
  from ict_agent.points import PointsService
  from ict_agent.grading import GradingService
  from ict_agent.knowledge import KnowledgeService
  from tests.ict_points_rule_fixtures import point_rule
  points=PointsService(self.store,self.auth,clock=self.clock);self.tasks.bind_points(points);self.classes.bind_points(points)
  points.create_rule(self.t.token,self.cl['id'],rule=point_rule(),command_id='unit-rule');task=self.publish();sub=self.submit_answers(task,{'1':'5'})
  grades=GradingService(self.store,self.auth,self.tasks,clock=self.clock)
  g=grades.grade(self.t.token,task['id'],self.s.account['id'],expected_submission_ref=sub['submission_ref'],expected_grading_ref=None,items=[dict(number='1',criteria_scores=[dict(criterion_id='final',score=2)],teacher_comment='合成实际作答的人工核对')],review_reason='依据真实已提交作答与当前评分细则。',command_id='actual-grade')
  grades.release_feedback(self.t.token,task['id'],self.s.account['id'],expected_grading_ref=g['grading_ref'],include_answers=False,command_id='actual-release')
  knowledge=KnowledgeService(self.store,self.auth,self.tasks,self.questions.catalog,clock=self.clock);knowledge.observe_task(self.t.token,task['id'],self.s.account['id'])
  # Capture is atomic with the real submit; normal financial projection is a
  # separate retryable step. Establish the populated ledger BEFORE comparison.
  self.assertEqual(points.wallet(self.s.token,self.cl['id'],self.s.account['id'])['balance'],4)
  def academic():
   with self.store._connection() as c:return [tuple(r) for r in c.execute("SELECT kind,object_id,version,digest FROM ict_revisions WHERE kind IN ('attempt','submission','grading','progress','point_entry') ORDER BY kind,object_id,version")]
  before=academic();self.assertEqual({r[0] for r in before},{'attempt','submission','grading','progress','point_entry'})
  a=self.create();self.update(a);self.room.preview(self.t.token,a['id']);self.assertEqual(academic(),before)
  self.assertEqual(points.wallet(self.s.token,self.cl['id'],self.s.account['id'])['balance'],4)

 def test_cold_reopen_preserves_draft_refs_settings_and_all24_tables(self):
  a=self.create();b=self.update(a);cold=LocalStore.open(self.root,db_path=self.store.path,key_id=hashlib.sha256(KEY).hexdigest());auth=IdentityService(cold,server_key=KEY,clock=self.clock)
  questions=QuestionService(cold,auth,self.questions.catalog,clock=self.clock);papers=PaperService(cold,auth,questions,clock=self.clock);tasks=TaskService(cold,auth,papers,clock=self.clock);room=ClassroomService(cold,auth,tasks,clock=self.clock)
  self.assertEqual(room.get_teacher(self.t.token,a['id']),b)
  with cold._connection() as c:
   self.assertEqual(c.execute('PRAGMA quick_check').fetchone()[0],'ok');self.assertEqual(c.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchone()[0],24)

 def test_generic_record_lookup_does_not_expose_private_classroom_preparation(self):
  from ict_agent.scoped_records import ScopedRecords
  a=self.create();records=ScopedRecords(self.store,self.auth,clock=self.clock)
  for token in (self.t.token,self.s.token,self.accounts['teacher2'].token):
   with self.subTest(role='authenticated'):
    with self.assertRaises(AccessError) as e:records.lookup(token,'classroom_session',a['id'],a['session_ref']['version'])
    self.assertEqual(e.exception.status,404)

 def test_domain_preparation_does_not_advertise_a_half_implemented_classroom_api(self):
  from ict_agent.workflow_web import WorkflowAPI
  self.create();api=WorkflowAPI(self.store,self.auth,clock=self.clock);meta=api.handle('GET','/meta',{},self.t.token).data
  self.assertNotIn('classroom',meta);self.assertEqual(meta['protocol'],'ict-agent-v1');self.assertFalse(meta['ai_connected'])
  with self.assertRaises(AccessError) as e:api.handle('POST','/classrooms',{},self.t.token,{})
  # Task5 adds the closed backend routes. Headless use must still validate
  # fields and must not advertise native availability without an actual client.
  self.assertEqual((e.exception.status,e.exception.code),(400,'invalid_fields'))
  draft=api.handle('POST','/classrooms',{},self.t.token,dict(paper_ref=self.paper['artifact_ref'],recipient_ids=[self.s.account['id']],settings=settings(),command_id='headless-draft')).data
  self.assertEqual(draft['state'],'draft');self.assertIsNone(draft['task_id']);self.assertNotIn('classroom',api.handle('GET','/meta',{},self.t.token).data)

if __name__=='__main__':unittest.main(verbosity=2)
