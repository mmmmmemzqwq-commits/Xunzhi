"""Actual native classroom teacher→student→confirmation→release, owned Chromium."""
import json,threading,time,unittest
from tests.ict_task_fixtures import TaskFixtureMixin
from tests.ict_local_fixtures import PASSWORD
from ict_agent.chromium_pdf import _OwnedBrowser
from ict_agent.scoped_records import ScopedRecords
from ict_agent.web import make_server
from ict_agent.workflow_web import WorkflowAPI


class ClassroomUITests(TaskFixtureMixin,unittest.TestCase):
 def setUp(self):
  self.setup_task_fixture();self.api=WorkflowAPI(self.store,self.auth,catalog=self.questions.catalog,clock=self.clock)
  self.server=make_server(self.store,self.auth,self.classes,ScopedRecords(self.store,self.auth),workflow=self.api)
  self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start();self.addCleanup(self.stop)
  self.b=_OwnedBrowser();self.addCleanup(self.b.close);self.b.deadline=time.monotonic()+240;self.b.ws.deadline=self.b.deadline
  self.b.call('Network.setBlockedURLs',dict(urls=['https://*']));self.b.call('Page.navigate',dict(url='http://127.0.0.1:'+str(self.server.server_address[1])+'/ict'))
  self.wait("!!document.getElementById('auth-panel')&&!document.getElementById('auth-panel').hidden")
 def stop(self):self.server.shutdown();self.server.server_close();self.thread.join(3)
 def wait(self,expr):
  end=time.monotonic()+18
  while time.monotonic()<end:
   if self.b.evaluate(expr):return
   time.sleep(.08)
  self.fail('Classroom UI condition: '+expr+'; '+str(self.b.evaluate("document.getElementById('classroom-message')?.textContent+' '+document.getElementById('notice')?.textContent")))
 def fill(self,sel,value):
  self.wait('!!document.querySelector('+json.dumps(sel)+')');self.b.evaluate('''(()=>{const n=document.querySelector(%s);n.value=%s;n.dispatchEvent(new Event('input',{bubbles:true}));n.dispatchEvent(new Event('change',{bubbles:true}));})()'''%(json.dumps(sel),json.dumps(value)))
 def click(self,sel):
  self.wait('(()=>{const n=document.querySelector('+json.dumps(sel)+');return !!n&&!n.disabled;})()');self.b.evaluate('document.querySelector('+json.dumps(sel)+').click();void 0')
 def login(self,name):
  self.fill('#username',name);self.fill('#password',PASSWORD);self.b.evaluate("document.getElementById('auth-form').requestSubmit();void 0")
  self.wait("!document.getElementById('workspace').hidden&&!!document.getElementById('workflow-root')")
 def logout(self):self.click('#logout');self.wait("!document.getElementById('auth-panel').hidden")
 def open(self):self.click('#classroom-nav');self.wait("document.getElementById('classroom-app')?.dataset.state==='ready'")
 def seeded(self,**kw):
  from tests.test_ict_classroom_drafts import settings
  d=self.api.classroom.create(self.t.token,paper_ref=self.paper['artifact_ref'],recipient_ids=[self.s.account['id']],settings=settings(**kw),command_id='seed-draft')
  return self.api.classroom.start(self.t.token,d['id'],expected_ref=d['configuration_ref'],command_id='seed-start')
 def enter(self,r):
  self.login('student1');self.open();self.click('[data-classroom-open="'+r['id']+'"]');self.click('#classroom-student-answer');self.wait("!!document.querySelector('[data-answer-number=\"1\"]')")
 def local_rows(self):
  self.b.evaluate("window.__localRows=null;(()=>{const r=indexedDB.open('ict-answer-outbox-v1',1);r.onsuccess=()=>{const q=r.result.transaction('events','readonly').objectStore('events').getAll();q.onsuccess=()=>{window.__localRows=q.result;r.result.close();};};})();void 0")
  self.wait('window.__localRows!==null');return self.b.evaluate('window.__localRows')

 def test_same_classroom_task_is_reachable_from_assignments_and_live_classroom(self):
  room=self.seeded();tid=room['task_id'];assignment='[data-task-id="'+tid+'"]';title=self.api.tasks.teacher_task(self.t.token,tid)['title']
  self.login('teacher1')
  self.click(assignment);self.wait("document.querySelector('.wf-body h2')?.textContent==="+json.dumps(title))
  self.open();self.click('[data-classroom-open="'+room['id']+'"]')
  self.wait("!!document.getElementById('classroom-statistics')")
  self.logout()
  self.login('student1');self.click(assignment)
  self.wait("!!document.getElementById('task-state')")
  self.fill('[data-answer-number="1"]','5')
  self.wait("document.getElementById('sync-status')?.dataset.pending==='0'")
  self.open();self.click('[data-classroom-open="'+room['id']+'"]');self.click('#classroom-student-answer')
  self.wait("document.querySelector('[data-answer-number]')?.value==='5'")

 def test_teacher_previews_student_math_and_exact_recipients_before_any_delivery(self):
  from tests.test_ict_questions import reviewed_content
  question=self.confirm_question(dict(reviewed_content(),stem=r'计算：$\frac{10}{2}$。'),'preview-math')
  choice=self.confirm_question(dict(reviewed_content(),stem='选择与 10 ÷ 2 相等的数。',question_type='choice',family_id='preview-choice',answer='B',options=[dict(id='A',text='4'),dict(id='B',text='5')],grading=dict(kind='choice',value='B')),'preview-choice')
  paper=self.make_paper([question,choice],'preview-paper')
  self.login('teacher1');self.open()
  self.assertEqual(self.b.evaluate("document.getElementById('classroom-new').textContent"),'发布随堂课题')
  self.assertFalse(self.b.evaluate("!!document.getElementById('classroom-paper') || !!document.getElementById('classroom-start')"))
  self.click('#classroom-new');self.fill('#classroom-paper',paper['id'])
  self.assertEqual(self.b.evaluate("[...document.querySelectorAll('.classroom-release-form summary')].map(n=>n.textContent)"),['调整接收学生'])
  self.assertEqual(self.b.evaluate("[...document.querySelectorAll('.classroom-release-form button')].map(n=>n.textContent)"),['保存与预览'])
  self.assertFalse(self.b.evaluate("!!document.querySelector('.classroom-release-form textarea, #classroom-allow-changes, #classroom-knowledge, #classroom-feedback')"))
  self.assertEqual(self.b.evaluate("document.getElementById('classroom-recipient-count').textContent"),'全班接收 · 2 人')
  self.assertFalse(self.b.evaluate("document.getElementById('classroom-recipient-details').open"))
  self.click('#classroom-recipient-details summary');self.click('[data-classroom-recipient="'+self.s2.account['id']+'"]')
  self.click('#classroom-preview');self.wait("document.querySelector('#classroom-preview-result .katex') !== null")
  preview=self.b.evaluate("document.getElementById('classroom-preview-result').textContent")
  self.assertIn('运算小卷',preview);self.assertIn('student1',preview);self.assertNotIn('student2',preview);self.assertNotIn('异号相加',preview)
  self.assertEqual(self.b.evaluate("Array.from(document.querySelectorAll('.classroom-paper-section'),n=>n.firstElementChild.textContent)"),['计算题 · 1 题','选择题 · 1 题'])
  self.assertEqual(self.b.evaluate("Array.from(document.querySelectorAll('.classroom-paper-options li'),n=>n.textContent)"),['A. 4','B. 5'])
  self.assertEqual(self.api.tasks.student_tasks(self.s.token),[])
  self.auth.register('student3',PASSWORD,'student');late=self.auth.login('student3',PASSWORD);self.join(late)
  self.click('#classroom-start');self.wait("document.getElementById('classroom-app')?.dataset.sessionState==='open'")
  actual=self.api.tasks.student_tasks(self.s.token)
  self.assertEqual(len(actual),1);student=self.api.tasks.student_task(self.s.token,actual[0]['id'])
  self.assertEqual(student['paper']['sections'][0]['items'][0]['stem'],r'计算：$\frac{10}{2}$。')
  self.assertEqual(student['deadline'],self.clock.now+300);self.assertTrue(student['can_answer']);self.assertNotIn('timing',student)
  self.assertEqual(self.api.tasks.student_tasks(self.s2.token),[]);self.assertEqual(self.api.tasks.student_tasks(late.token),[])

 def test_return_to_settings_requires_new_preview_and_revises_existing_draft(self):
  self.login('teacher1');self.open();self.click('#classroom-new');self.fill('#classroom-paper',self.paper['id']);self.click('#classroom-preview')
  self.wait("document.getElementById('classroom-preview-result')?.dataset.ready==='true'")
  records=self.api.classroom.list_teacher(self.t.token,self.cl['id'])['items'];self.assertEqual(len(records),1);expect=records[0]
  self.click('#classroom-preview-back');self.fill('#classroom-duration','45')
  self.assertFalse(self.b.evaluate("!!document.getElementById('classroom-start')"));self.assertEqual(self.api.tasks.student_tasks(self.s.token),[])
  self.click('#classroom-preview');self.wait("document.getElementById('classroom-preview-result')?.dataset.ready==='true'")
  actual=self.api.classroom.list_teacher(self.t.token,self.cl['id'])['items'];self.assertEqual(len(actual),1)
  self.assertEqual(actual[0]['id'],expect['id']);self.assertEqual(actual[0]['settings']['duration_seconds'],45)
  self.assertGreater(actual[0]['configuration_ref']['version'],expect['configuration_ref']['version'])
  self.assertEqual(self.api.tasks.student_tasks(self.s.token),[])

 def test_other_teacher_window_revision_invalidates_a_previously_ready_preview(self):
  from tests.test_ict_classroom_drafts import settings
  self.login('teacher1');self.open();self.click('#classroom-new');self.fill('#classroom-paper',self.paper['id']);self.click('#classroom-preview')
  self.wait("document.getElementById('classroom-preview-result')?.dataset.ready==='true'")
  draft=self.api.classroom.list_teacher(self.t.token,self.cl['id'])['items'][0]
  self.api.classroom.update_draft(self.t.token,draft['id'],expected_ref=draft['configuration_ref'],paper_ref=draft['paper_ref'],recipient_ids=[self.s.account['id']],settings=settings(),reason='通过另一窗口改为仅向一位学生投放。',command_id='remote-draft-change')
  self.click('#classroom-start');self.wait("document.getElementById('classroom-preview-result')?.dataset.ready==='false'")
  self.assertFalse(self.b.evaluate("!!document.getElementById('classroom-start')"))
  self.assertIn('重新打开',self.b.evaluate("document.getElementById('classroom-message').textContent"))
  self.assertEqual(self.api.tasks.student_tasks(self.s.token),[]);self.assertEqual(self.api.tasks.student_tasks(self.s2.token),[])

 def test_editing_duration_preserves_hidden_settings_on_a_legacy_draft(self):
  from tests.test_ict_classroom_drafts import settings
  original=settings(allow_changes=True,knowledge_visibility='on_demand',feedback_policy='after_submission',
                    student_display=dict(version='student-display-v1',knowledge_points=False,reasoning_goals=False,reference_time=False))
  draft=self.api.classroom.create(self.t.token,paper_ref=self.paper['artifact_ref'],recipient_ids=[self.s.account['id']],settings=original,command_id='legacy-draft')
  self.login('teacher1');self.open();self.click('[data-classroom-open="'+draft['id']+'"]');self.click('#classroom-edit-draft')
  self.fill('#classroom-duration','45');self.click('#classroom-preview')
  self.wait("document.getElementById('classroom-preview-result')?.dataset.ready==='true'")
  current=self.api.classroom.get_teacher(self.t.token,draft['id'])
  self.assertEqual(current['settings'],dict(original,duration_seconds=45));self.assertIsNone(current['task_id'])

 def test_activity_list_identifies_saved_records_by_their_bound_paper_title(self):
  from tests.test_ict_classroom_drafts import settings
  draft=self.api.classroom.create(self.t.token,paper_ref=self.paper['artifact_ref'],recipient_ids=[self.s.account['id']],settings=settings(),command_id='named-draft')
  self.login('teacher1');self.open()
  selector='[data-classroom-open="'+draft['id']+'"]'
  self.assertIn('运算小卷',self.b.evaluate('document.querySelector('+json.dumps(selector)+').parentElement.textContent'))
  self.click(selector);self.wait("document.getElementById('classroom-app')?.dataset.sessionState==='draft'")
  self.assertIn('运算小卷',self.b.evaluate("document.querySelector('.classroom-page h3').textContent"))

 def test_teacher_publish_student_submit_teacher_confirm_and_release_are_real_ui_actions(self):
  self.login('teacher1');self.open();self.click('#classroom-new');self.fill('#classroom-paper',self.paper['id'])
  self.click('#classroom-recipient-details summary')
  self.click('[data-classroom-recipient="'+self.s2.account['id']+'"]');self.fill('#classroom-duration','300');self.click('#classroom-preview')
  self.wait("document.getElementById('classroom-preview-result')?.dataset.ready==='true'");self.click('#classroom-start')
  self.wait("document.getElementById('classroom-app')?.dataset.sessionId&&!!document.getElementById('classroom-close')")
  rid=self.b.evaluate("document.getElementById('classroom-app').dataset.sessionId");r=self.api.classroom.get_teacher(self.t.token,rid)
  self.assertEqual([m['student_id'] for m in r['recipients']],[self.s.account['id']])
  self.assertIsNotNone(r['task_id']);self.logout();self.login('student1');self.open();self.click('[data-classroom-open="'+rid+'"]');self.click('#classroom-student-answer')
  self.fill('[data-answer-number="1"]','5');self.wait("document.getElementById('sync-status')?.dataset.pending==='0'");self.click('#submit-confirm');self.click('#task-submit')
  self.wait("document.getElementById('task-state')?.textContent==='已提交'");self.assertIsNotNone(self.api.tasks.student_task(self.s.token,r['task_id'])['submission_ref'])
  self.logout();self.login('teacher1');self.open();self.click('[data-classroom-open="'+rid+'"]');self.click('[data-classroom-rules="'+self.s.account['id']+'"]')
  self.wait("!!document.getElementById('classroom-rule-confirm')");self.fill('#classroom-rule-reason','教师通过页面核对真实规则回执并确认。');self.click('#classroom-rule-confirm')
  self.wait("!!document.getElementById('classroom-release')");self.fill('#classroom-close-reason','教师明确结束本次随堂活动。');self.click('#classroom-close')
  self.wait("document.getElementById('classroom-app')?.dataset.sessionState==='closed'");self.click('#classroom-release')
  self.wait("document.getElementById('classroom-statistics')?.textContent.includes('已发布反馈：1')")
  actual=self.api.tasks.student_task(self.s.token,r['task_id']);self.assertEqual(actual['feedback']['score'],2);self.assertNotIn('answer',actual['feedback']['items'][0])
  self.logout();self.login('student1');self.open();self.click('[data-classroom-open="'+rid+'"]');self.click('#classroom-student-answer');self.wait("document.getElementById('workflow-root').textContent.includes('教师反馈')")
  self.assertTrue(self.b.evaluate("document.getElementById('workflow-root').textContent.includes('教师反馈')"))

 def test_offline_original_configuration_has_explicit_late_path_and_no_forged_submission(self):
  r=self.seeded();self.enter(r);self.b.call('Network.emulateNetworkConditions',dict(offline=True,latency=0,downloadThroughput=-1,uploadThroughput=-1))
  self.fill('[data-answer-number="1"]','4');self.wait("Number(document.getElementById('sync-status')?.dataset.pending)>0")
  rows=self.local_rows();self.assertEqual(len(rows),1);original=rows[0];self.assertEqual(original['configuration_ref'],r['configuration_ref'])
  paused=self.api.classroom.pause(self.t.token,r['id'],expected_ref=r['configuration_ref'],reason='教师在学生断线期间暂停课堂。',command_id='pause')
  self.b.call('Network.emulateNetworkConditions',dict(offline=False,latency=0,downloadThroughput=-1,uploadThroughput=-1));self.click('#retry-sync')
  self.wait("!!document.querySelector('[data-classroom-send-late]')");self.assertEqual(self.local_rows()[0]['configuration_ref'],r['configuration_ref'])
  self.click('[data-classroom-send-late]');self.wait("!!document.querySelector('[data-classroom-late-status=\"pending\"]')")
  late=self.api.classroom.list_late(self.t.token,r['id']);self.assertEqual(len(late),1);self.assertEqual(late[0]['configuration_ref'],r['configuration_ref'])
  self.assertEqual(self.local_rows(),[]);self.assertIsNone(self.api.tasks.student_task(self.s.token,r['task_id'])['submission_ref'])
  accepted=self.api.classroom.accept_late(self.t.token,r['id'],late[0]['late_ref'],expected_ref=paused['configuration_ref'],expected_last_event_id=None,reason='教师查看原始晚到记录后明确接纳。',command_id='accept')
  self.wait("document.getElementById('task-state')?.textContent==='已提交'")
  self.assertEqual(self.api.tasks.student_task(self.s.token,r['task_id'])['submission_ref'],accepted['submission_ref'])

 def test_unknown_ack_retries_original_event_after_pause_without_duplicate_or_late(self):
  r=self.seeded();self.enter(r)
  self.b.evaluate("window.__realFetch=window.fetch;window.__lost=true;window.fetch=async(...a)=>{const out=await __realFetch(...a);if(String(a[0]).endsWith('/answers/1')&&__lost){__lost=false;throw new TypeError('synthetic lost classroom ACK');}return out;};void 0")
  self.fill('[data-answer-number="1"]','5');self.wait("window.__lost===false&&Number(document.getElementById('sync-status')?.dataset.pending)>0")
  with self.store._connection() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM ict_answer_events WHERE task_id=?',(r['task_id'],)).fetchone()[0],1)
  self.api.classroom.pause(self.t.token,r['id'],expected_ref=r['configuration_ref'],reason='原答案已保存后教师暂停。',command_id='pause')
  self.click('#retry-sync');self.wait("document.getElementById('sync-status')?.dataset.pending==='0'")
  with self.store._connection() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM ict_answer_events WHERE task_id=?',(r['task_id'],)).fetchone()[0],1)
  self.assertEqual(self.api.classroom.list_late(self.t.token,r['id']),[])
  self.wait("document.getElementById('classroom-task-status')?.textContent.includes('已暂停')")

 def test_authority_poll_preserves_input_focus_and_mobile_task_navigation(self):
  r=self.seeded();self.b.call('Emulation.setDeviceMetricsOverride',dict(width=390,height=844,deviceScaleFactor=1,mobile=True));self.enter(r)
  self.b.evaluate("const n=document.querySelector('[data-answer-number=\"1\"]');n.focus();n.value='尚在输入的纸上过程';n.dispatchEvent(new Event('input',{bubbles:true}));void 0")
  self.wait("!!document.getElementById('classroom-task-last-sync')")
  before=self.b.evaluate("document.getElementById('classroom-task-last-sync').textContent");self.wait("document.getElementById('classroom-task-last-sync').textContent!=="+json.dumps(before))
  self.assertEqual(self.b.evaluate('document.activeElement?.dataset.answerNumber'),'1');self.assertEqual(self.b.evaluate("document.querySelector('[data-answer-number=\"1\"]').value"),'尚在输入的纸上过程')
  self.assertTrue(self.b.evaluate('document.documentElement.scrollWidth<=innerWidth+1'))
  self.api.classroom.pause(self.t.token,r['id'],expected_ref=r['configuration_ref'],reason='教师通过真实后端暂停当前课堂。',command_id='pause')
  self.wait("document.querySelector('[data-answer-number=\"1\"]').disabled");self.assertEqual(self.b.evaluate("document.querySelector('[data-answer-number=\"1\"]').value"),'尚在输入的纸上过程')


if __name__=='__main__':unittest.main(verbosity=2)
