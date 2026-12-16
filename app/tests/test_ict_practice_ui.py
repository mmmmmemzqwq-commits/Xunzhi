"""Actual native student/teacher actions in the opted-in practice preview."""
import json
import threading
import time
import unittest
from unittest.mock import patch
from tests import test_ict_practice_library_contexts as fixtures
from tests import test_ict_classroom_ui as native
from tests.ict_local_fixtures import PASSWORD
from ict_agent.practice_http import PracticeHTTP
from ict_agent.scoped_records import ScopedRecords
from ict_agent.web import make_server
from ict_agent.workflow_web import WorkflowAPI
from ict_agent.chromium_pdf import _OwnedBrowser
from ict_agent.identity import AccessError
from ict_agent.questions import REVIEW_CHECKS
from ict_agent.models import ArtifactRef
from tests.test_ict_questions import reviewed_content

class LiveClock:
    @property
    def now(self):return time.time()
    def __call__(self):return time.time()

class PracticeUITests(unittest.TestCase):
    catalog_browsing=False  # Match the public student workspace.
    recovery_enabled=False
    fill=native.ClassroomUITests.fill
    logout=native.ClassroomUITests.logout
    stop=native.ClassroomUITests.stop

    def setUp(self):
        fixtures.PracticeLibraryContextTests.setUp(self)
        self.clock.__class__=LiveClock
        self.students=[self.auth.login(name,PASSWORD) for name in ('practice_one','practice_two')]
        self.teacher=self.auth.login('practice_teacher',PASSWORD)
        self.api=WorkflowAPI(self.store,self.auth,catalog=self.questions.catalog,clock=self.clock)
        from ict_agent.daily_bank import DailyBankService
        from tests.test_ict_daily_bank import Agent
        self.daily_bank=DailyBankService(self.store,self.auth,self.service.practice,provider=Agent())
        # Some specialized native lab classes reuse setUp, rather than inherit
        # PracticeUITests: carry the fixture default without changing released UI.
        catalog_browsing=getattr(self,'catalog_browsing',PracticeUITests.catalog_browsing)
        self.http=PracticeHTTP(self.service,library=self.lib,evidence=self.evidence,assessments=self.assessments,courses=self.courses,catalog_browsing=catalog_browsing,daily_bank=self.daily_bank)
        recovery=None
        if getattr(self,'recovery_enabled',False):
            from ict_agent.practice_recovery import legacy_recovery_for
            recovery=legacy_recovery_for(self.store,self.auth)
        self.server=make_server(self.store,self.auth,self.classes,ScopedRecords(self.store,self.auth),workflow=self.api,practice=self.http,recovery=recovery)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start();self.addCleanup(self.stop)
        self.b=_OwnedBrowser();self.addCleanup(self.b.close);self.b.deadline=time.monotonic()+240;self.b.ws.deadline=self.b.deadline
        self.b.call('Network.setBlockedURLs',{'urls':['https://*']})
        self.origin='http://127.0.0.1:'+str(self.server.server_address[1])
        self.b.call('Page.navigate',{'url':self.origin+'/ict'})
        self.wait("!!document.getElementById('auth-panel')&&!document.getElementById('auth-panel').hidden")

    def wait(self,expr):
        end=time.monotonic()+15
        while time.monotonic()<end:
            if self.b.evaluate(expr):return
            time.sleep(.06)
        self.fail('Practice UI condition: '+expr+'; '+str(self.b.evaluate("document.getElementById('practice-message')?.textContent+' / '+document.getElementById('notice')?.textContent")))

    def click(self, selector):
        query = 'document.querySelector('+json.dumps(selector)+')'
        self.wait(f"(()=>{{const n={query};return !!n&&!n.disabled;}})()")
        self.b.evaluate(f"(()=>{{const n={query};if(typeof n.click==='function')n.click();else n.dispatchEvent(new MouseEvent('click',{{bubbles:true}}));}})()")

    def login(self,name):
        self.fill('#username',name);self.fill('#password',PASSWORD)
        self.b.evaluate("document.getElementById('auth-form').requestSubmit();void 0")
        if name=='practice_teacher':
            self.wait("!document.getElementById('workspace').hidden && document.getElementById('practice-root')?.dataset.ready==='true'")
        else:
            self.wait("document.getElementById('workspace').hidden && !!document.documentElement.dataset.studentPractice")

    def open_history(self,*,same_document=False):
        path='/ict/student/history'
        if same_document:
            # Activate the bookmarked URL without abandoning a deliberately held network response.
            self.b.evaluate(f"history.pushState(null,'',{json.dumps(path)});dispatchEvent(new PopStateEvent('popstate'));void 0")
        else:
            self.b.call('Page.navigate',{'url':self.origin+path})
        self.wait("document.documentElement.dataset.studentPractice==='history' && !!document.querySelector('#practice-local-recovery[data-ready=true]')")

    def test_complete_profile_serves_practice_assets_without_replacing_existing_workflow(self):
        self.assertTrue(self.b.evaluate("!!document.querySelector('script[src=\"/ict/practice.js\"]')"),'Complete opt-in needs actual practice UI assets')
        self.login('practice_one');self.wait("document.getElementById('practice-root')?.dataset.ready==='true'")
        self.assertTrue(self.b.evaluate("!!document.getElementById('workflow-root')&&!!document.getElementById('knowledge-nav')"))
        self.assertIn('练习',self.b.evaluate("document.getElementById('practice-root').textContent"))

    def test_empty_recovery_has_no_nav_and_old_student_link_redirects_to_history(self):
        self.login('practice_one')
        self.assertFalse(self.b.evaluate("!!document.querySelector('.pr-nav #practice-pending')"))
        self.b.call('Page.navigate',{'url':self.origin+'/ict/student/pending'})
        self.wait("location.pathname==='/ict/student/history'&&!!document.querySelector('#practice-local-recovery[data-ready=true][hidden]')")
        self.assertFalse(self.b.evaluate("!!document.querySelector('#practice-retry,#practice-export-pending')"))

    def test_assignment_detail_uses_single_sheet_in_student_shell(self):
        import base64, os
        from pathlib import Path
        work=reviewed_content()
        work.update(stem=r'圆圆解方程 $\frac{x+1}{2}-\frac{x-3}{3}=1$ 时，把去分母后的右边写成了 1。'+'\n请指出错误，并写出正确的解答过程。',
            question_type='written',answer='等式两边都乘 6，右边应为 6；解得 x=-3。',grading={'kind':'manual'},family_id='answer-sheet-mobile')
        q=self.api.questions.save_manual(self.teacher.token,content=work,command_id='shell-paper-question')
        q=self.api.questions.confirm(self.teacher.token,q['id'],expected_ref=q['artifact_ref'],checks=sorted(REVIEW_CHECKS),
            review_reason='已独立核对题目和细则。',command_id='shell-paper-question-review')
        p=self.api.papers.create(self.teacher.token,class_id=self.cl['id'],question_refs=[q['artifact_ref']],
            title='一元一次方程 · 周末作业',teaching_goal='理解等式的性质。',command_id='shell-paper-create',
            requirements=dict(paper_type='unit',requested_items=1,total_points=2,max_minutes=None,
                question_types=['written'],target_skills=['S01'],allow_family_repeat=False,avoid_recent=False))
        t=self.api.tasks.publish(self.teacher.token,paper_ref=p['artifact_ref'],recipient_ids=[self.sid],
            deadline=self.clock.now+86400,command_id='shell-paper-publish',confirmed=True)
        self.b.call('Emulation.setDeviceMetricsOverride',dict(width=1440,height=950,deviceScaleFactor=1,mobile=False))
        self.login('practice_one');self.click('#practice-assignments');self.click('[data-task-id="'+t['id']+'"]')
        self.wait("!!document.querySelector('.answer-paper .answer-editor') && !!document.querySelector('.answer-paper .katex')")
        self.assertTrue(self.b.evaluate("getComputedStyle(document.querySelector('.answer-paper')).backgroundColor==='rgb(255, 255, 255)'"))
        self.assertTrue(self.b.evaluate("getComputedStyle(document.querySelector('#practice-root > .pr-head')).display==='none'"))
        self.assertTrue(self.b.evaluate("getComputedStyle(document.querySelector('#workflow-root > .wf-heading')).display==='none'"))
        target=os.environ.get('ICT_ANSWER_PAPER_CAPTURE')
        if target:
            dest=Path(target)
            dest.mkdir(parents=True,exist_ok=True)
            shot=self.b.call('Page.captureScreenshot',dict(format='png',captureBeyondViewport=False))
            (dest/'answer-paper-desktop.png').write_bytes(base64.b64decode(shot['data']))
        self.b.call('Emulation.setDeviceMetricsOverride',dict(width=390,height=880,deviceScaleFactor=1,mobile=True))
        self.wait("innerWidth===390")
        self.assertTrue(self.b.evaluate("document.documentElement.scrollWidth<=innerWidth+1"))
        if target:
            shot=self.b.call('Page.captureScreenshot',dict(format='png',captureBeyondViewport=False))
            (dest/'answer-paper-mobile.png').write_bytes(base64.b64decode(shot['data']))
        self.assertFalse(self.b.evaluate("!!document.querySelector('.answer-paper-more,.answer-paper-menu')"))
        self.assertTrue(self.b.evaluate("(()=>{const back=document.getElementById('answer-paper-back').getBoundingClientRect(),header=document.querySelector('.answer-paper-header').getBoundingClientRect();return Math.abs(back.right-header.right)<2&&Math.abs(back.top-header.top)<2;})()"))
        self.click('#answer-paper-back')
        self.wait("!document.querySelector('.answer-paper') && !!document.querySelector('[data-task-id]')")

    def test_teacher_workbench_no_longer_mounts_practice_review_panel(self):
        self.fill('#username','practice_teacher');self.fill('#password',PASSWORD)
        self.b.evaluate("document.getElementById('auth-form').requestSubmit();void 0")
        self.wait("!document.getElementById('workflow-root').hidden && !!document.querySelector('[data-workspace-section=papers]')")
        self.assertTrue(self.b.evaluate("document.getElementById('practice-root')?.hidden"))
        self.assertFalse(self.b.evaluate("document.body.textContent.includes('刷新练习记录')"))

    def test_existing_linked_daily_group_still_preserves_original_teacher_evidence(self):
        self.courses.start_round(self.token(),self.cl['id'],stage='daily',command_id='existing-linked-group')
        self.login('practice_one');self.click('#practice-group');self.click('#practice-start-group')
        self.wait("document.getElementById('practice-question')?.dataset.source==='core'")
        self.click('[data-practice-option="B"]');self.click('#practice-check');self.wait("document.getElementById('practice-sync')?.dataset.pending==='0'&&document.getElementById('practice-verdict')?.dataset.verdict==='incorrect'")
        seen=self.evidence.teacher_records(self.teacher.token,self.cl['id'],self.sid)['items']
        self.assertTrue(any(r['source_kind']=='learning_v1' and r['input'].get('answer')=='B' for r in seen))

    def test_daily_bank_upload_preview_confirmation_and_practice(self):
        from pathlib import Path
        import tempfile
        from tests.test_ict_daily_bank import docx
        self.login('practice_one');self.click('#practice-group');self.click('#daily-bank-open');self.click('#daily-bank-add')
        with tempfile.TemporaryDirectory() as d:
            doc=Path(d)/'今日练习.docx';doc.write_bytes(docx('1. 2 + 2 等于多少？ A. 4 B. 5','参考答案：A','2. 写出你的推理。'))
            root=self.b.call('DOM.getDocument',{})['root']['nodeId']
            node=self.b.call('DOM.querySelector',dict(nodeId=root,selector='#daily-bank-file'))['nodeId']
            self.b.call('DOM.setFileInputFiles',dict(nodeId=node,files=[str(doc)]))
            self.click('#daily-import-extract')
            self.wait("document.querySelectorAll('.pr-intake-question').length===2")
            self.assertFalse(self.daily_bank.items(self.token())['items'])
            self.click('.pr-intake-question:nth-child(2) input[type=checkbox]');self.click('#daily-import-confirm')
            self.wait("document.querySelectorAll('[data-daily-item]').length===1")
        self.click('#daily-bank-return')
        self.wait("document.querySelector('#daily-imported-practice [data-daily-item]')!==null")
        self.click('#daily-imported-practice [data-daily-item]')
        class AnalysisModel:
            def complete_json(self,payload):return {'labels':['整数加法']}
        self.daily_bank.provider=AnalysisModel()
        self.click('[data-daily-option=B]');self.click('#daily-bank-check')
        self.wait("document.querySelector('#daily-bank-verdict').dataset.verdict==='incorrect'")
        self.assertTrue(self.b.evaluate("document.querySelector('.pr-answer').hidden"))
        self.click('#daily-bank-check')
        self.wait("document.querySelector('.pr-daily-diagnosis')?.textContent.includes('整数加法')")
        self.assertTrue(self.b.evaluate("document.querySelector('.pr-answer').hidden"))
        self.b.call('Page.reload',{})
        self.wait("document.querySelector('.pr-imported-question [data-daily-option=B]')!==null")
        self.click('#daily-bank-reveal')
        self.wait("document.querySelector('.pr-answer').textContent.includes('参考答案A')")

for _name in ('source','token','send','write_sources','join','sync','records','share','core','observed','draft','release','feedback','errors','start','answer','link','contextual','install_exact_mapping'):
    setattr(PracticeUITests,_name,getattr(fixtures.PracticeLibraryContextTests,_name))
