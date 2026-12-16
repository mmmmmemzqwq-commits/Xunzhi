"""Personal photo flow through the real HTTP, upload, and ledger boundaries."""
import base64
import hashlib
import json
import os
import time
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from fractions import Fraction

from ict_agent.personal_papers import LocalPaperVision, _written_check_result, answer_value, arithmetic, equation, evidence, new_question
from tests import test_ict_student_catalog_closed as closed


class VisionFixture:
    calls = 0
    checks = 0
    last_answer = None
    def ready(self):return True
    def extract(self, jpeg):
        assert jpeg.startswith(b'\xff\xd8')
        self.calls += 1
        return {'items':[
            {'number':'1','kind':'equation','expression':'2x+3=11','student_value':'3','readable':True},
            {'number':'2','kind':'equation','expression':'x+7=10','student_value':'3','readable':True},
            {'number':'3','kind':'arithmetic','expression':'(-4)+3*(2-5)','student_value':'-10','readable':True},
            {'number':'4','kind':'other','expression':'','student_value':'','readable':False},
        ]}
    def complete_json(self,payload):
        self.checks+=1
        item=json.loads(payload['messages'][-1]['content'])
        self.last_answer=item['answer_text']
        final=item['reference_value']
        return {'verdict':'correct','final_quote':final,'final_value':final,'feedback':'已核对作答。'}


class PersonalPaperTests(unittest.TestCase):
    def test_ai_feedback_keeps_partial_steps_and_does_not_trust_an_invented_result(self):
        question={'stem':'2x+3=11','kind':'equation','answer':'4'}
        partial={'verdict':'partial','final_quote':'x=4','final_value':'4','feedback':'结论正确，但移项过程有误。'}
        self.assertEqual(_written_check_result(question,'移项得 2x=14。\nx=4',partial)['status'],'partial')
        invented={**partial,'verdict':'correct'}
        self.assertEqual(_written_check_result(question,'移项得 2x=8。',invented)['status'],'uncertain')
        verified=_written_check_result(question,'x=4。',{**invented,'feedback':''})
        self.assertEqual(verified['status'],'correct')
        self.assertTrue(verified['feedback'])

    @staticmethod
    def synthetic_page(b,kind='png',blank=False):
        b.call('Emulation.setDeviceMetricsOverride',dict(width=1120,height=920,deviceScaleFactor=1,mobile=False))
        b.call('Page.navigate',{'url':'about:blank'})
        frame=b.call('Page.getFrameTree')['frameTree']['frame']['id']
        b.call('Page.setDocumentContent',dict(frameId=frame,html='<!doctype html><meta charset=utf-8><p>数学练习卷</p>' if blank else '''<!doctype html><meta charset=utf-8><title>synthetic test only</title>
          <style>body{background:white;color:#111;font:34px "Microsoft YaHei UI";padding:45px} p{margin:32px 0}</style>
          <h1>七年级数学　方程练习</h1><p>1. 解方程：2x + 3 = 11</p><p>学生最终作答：x = 3</p>
          <p>2. 解方程：x + 7 = 10</p><p>学生最终作答：x = 3</p>
          <p>3. 计算：(-4) + 3 × (2 - 5)</p><p>学生最终作答：-10</p>'''))
        b.evaluate('document.fonts.ready.then(()=>true)')
        return base64.b64decode(b.call('Page.captureScreenshot',dict(format=kind))['data'])

    def test_exact_algebra_and_fresh_checked_variants(self):
        for expression, expected, skill in [('2x+3=11',4,'isolate'),('3(x-1)=9',4,'parentheses'),('x/2+3=5',4,'fraction'),('4x+2=x+11',3,'both_sides')]:
            self.assertEqual(equation(expression)[1:], (expected,skill))
            for seed in range(30):
                q=new_question(skill,seed,expression)
                self.assertNotEqual(q['stem'],expression)
                self.assertEqual(equation(q['stem'])[1],answer_value(q['answer']))
        self.assertEqual(answer_value('x=−1/2'),Fraction(-1,2))
        for expr in ('x*x=4','x/x=2','x//2=2','x=3=4','x+1=x+1','x=__import__(xyz)','x**2=4'):
            with self.subTest(expr=expr), self.assertRaises((ValueError,SyntaxError)):
                equation(expr)

    def test_rational_arithmetic_and_related_questions(self):
        for expr, value, skill in [('(-4)+3×(2-5)',-13,'arithmetic_signed'),('0.2+1/10',Fraction(3,10),'arithmetic_rational'),
                                  ('4+2×(3+1)',12,'arithmetic_order'),('3+7',10,'arithmetic_sum')]:
            self.assertEqual(arithmetic(expr)[1:],(value,skill))
            for k in range(12):
                q=new_question(skill,k,expr)
                self.assertEqual((q['kind'],q['answer']),('arithmetic',str(arithmetic(q['stem'])[1])))
        for expr in ('x+1','3+2=9','1/0','7','x**2','3.__class__'):
            with self.subTest(expr=expr),self.assertRaises((ValueError,SyntaxError,ZeroDivisionError)):
                arithmetic(expr)

    def test_http_upload_analysis_automatic_worksheet_and_private_pdf(self):
        h=closed.StudentCatalogClosed(); self.addCleanup(h.doCleanups); h.setUp()
        f=h.fixture; alice,bob=f.students
        port=os.environ.get('ICT_TEST_LOCAL_VISION_PORT')
        provider=LocalPaperVision(int(port)) if port else VisionFixture()
        f.api.personal_papers.provider=provider

        def api(path,*,session=alice,data=None,status=200):
            actual,raw=h.request('/api/ict/workflow'+path,session=session,data=data,timeout=115 if port else 12)
            self.assertEqual(actual,status,raw)
            return json.loads(raw)

        scan=api('/personal-papers/scans',data={'title':'个人数学卷','command_id':'personal-create'},status=201)
        self.assertIsNone(scan['class_id']); self.assertEqual(scan['purpose'],'personal_repractice')
        sid=scan['id']; prefix='/scans/'+sid
        self.assertEqual(api('/scans')['items'],[])
        self.assertEqual(api('/personal-papers/scans',session=bob)['items'],[])
        self.assertTrue(api('/personal-papers/scans')['vision_ready'])
        api(prefix,session=bob,status=404); api(prefix,session=f.teacher,status=404)
        self.assertEqual(api('/personal-papers/scans',session=None,status=401)['error'],'authentication_required')

        photo=self.synthetic_page(f.b,'jpeg')
        upload=api(prefix+'/uploads',data={'expected_ref':scan['scan_ref'],'size':len(photo),'sha256':hashlib.sha256(photo).hexdigest(),'mime':'image/jpeg','command_id':'personal-start'},status=201)
        up='/scan-uploads/'+upload['id']
        for offset in range(0,len(photo),32768):
            api(up+'/chunks',data={'offset':offset,'data_b64':base64.b64encode(photo[offset:offset+32768]).decode(),'command_id':f'personal-part-{offset}'})
        scan=api(up+'/finish',data={'expected_ref':scan['scan_ref'],'command_id':'personal-finish'})
        api(prefix+'/request-review',data={'expected_ref':scan['scan_ref'],'command_id':'deny-sharing'},status=403)
        analyze='/personal-papers/scans/'+sid+'/analyze'; body={'expected_ref':scan['scan_ref'],'command_id':'personal-analyze'}
        api(analyze,session=bob,data=body,status=404)
        result=api(analyze,data=body)
        self.assertEqual(result['status'],'analysis_ready')
        self.assertEqual(api(analyze,data=body),result)
        self.assertEqual(api(analyze,data={**body,'command_id':'personal-analyze-again'}),result)
        if not port:self.assertEqual(provider.calls,1)
        aid=result['analysis_ref']['id']
        api('/personal-papers/analyses/'+aid,session=bob,status=404)
        statuses=[r['status'] for r in result['items']]
        self.assertIn('possible_error',statuses,result)
        self.assertIn('appears_correct',statuses,result)
        unique=lambda tag:statuses.index(tag)
        api('/personal-papers',data={'analysis_ref':result['analysis_ref'],'confirmed':[unique('appears_correct')],'command_id':'deny-correct'},status=400)
        confirmed=[i for i,row in enumerate(result['items']) if row['status']=='possible_error']
        self.assertEqual({result['items'][i]['kind'] for i in confirmed},{'equation','arithmetic'},result)
        paper_body={'analysis_ref':result['analysis_ref'],'command_id':'personal-generate'}
        paper=api('/personal-papers',data=paper_body,status=201)
        self.assertEqual(api('/personal-papers',data=paper_body,status=201),paper)
        path='/personal-papers/'+paper['paper_ref']['id']
        api(path,session=bob,status=404); api(path,session=f.teacher,status=403)
        pdf='/api/ict/workflow'+path+'/pdf'
        for session,denied in ((bob,404),(f.teacher,403),(None,401)):
            self.assertEqual(h.request(pdf,session=session)[0],denied)
        status,raw=h.request(pdf,session=alice,timeout=65)
        self.assertEqual(status,200,raw[:200])
        self.assertTrue(raw.startswith(b'%PDF-') and b'%%EOF' in raw[-1024:])
        self.assertEqual(api('/personal-papers',session=bob)['items'],[])
        self.assertEqual(api('/personal-papers')['items'][0]['paper_ref'],paper['paper_ref'])
        self.assertEqual(api(path),paper)
        for item in paper['questions']:
            self.assertNotIn('answer',item)
            self.assertNotIn(item['stem'],{r.get('expression') for r in result['items']})
            answer=str((arithmetic if item['kind']=='arithmetic' else equation)(item['stem'])[1])
            whole='我的最终结果是 '+answer+'。\n已写完。'
            request={'number':item['number'],'answer':whole}
            api(path+'/check',session=bob,data=request,status=404)
            api(path+'/check',session=f.teacher,data=request,status=403)
            verdict=api(path+'/check',data=request)
            self.assertEqual((verdict['status'],verdict['method']),('correct','local_ai'))
            self.assertTrue(verdict['feedback'])
            self.assertNotIn('correct_answer',verdict)
            if not port:self.assertEqual(provider.last_answer,whole)
        self.assertEqual(api(path+'/check',data={'number':1,'answer':' \n '},status=400)['error'],'invalid_practice_answer')
        if not port:
            self.assertEqual(provider.checks,2)
            # A model claiming a plain wrong number is correct must not override exact arithmetic.
            one=paper['questions'][0]
            answer=(arithmetic if one['kind']=='arithmetic' else equation)(one['stem'])[1]
            ruled=api(path+'/check',data={'number':1,'answer':str(answer+1)})
            self.assertEqual(ruled['status'],'incorrect')
            f.api.personal_papers.provider=None
            self.assertEqual(api(path+'/check',data=request,status=503)['error'],'local_vision_not_configured')
        updated=api(prefix+'/layout',data={'expected_ref':scan['scan_ref'],'pages':[{'id':scan['pages'][0]['id'],'rotation':90}],'annotations':[],'command_id':'revised-photo-layout'})
        self.assertNotEqual(updated['scan_ref'],scan['scan_ref'])
        api('/personal-papers',data={**paper_body,'command_id':'deny-stale-analysis'},status=409)
        self.assertEqual(api(path),paper)
        if port:print('LOCAL_VISION_E2E: actual model photo, correct/wrong extraction, private checked worksheet')

    def test_browser_photo_home_and_reopen_worksheet(self):
        h=closed.StudentCatalogClosed(); self.addCleanup(h.doCleanups); h.setUp(); f=h.fixture
        port=os.environ.get('ICT_TEST_LOCAL_VISION_PORT')
        f.api.personal_papers.provider=LocalPaperVision(int(port)) if port else VisionFixture()
        png=self.synthetic_page(f.b)
        with TemporaryDirectory() as workspace:
            photo=Path(workspace)/'synthetic.png';photo.write_bytes(png)
            f.b.call('Emulation.setDeviceMetricsOverride',dict(width=390,height=844,deviceScaleFactor=1,mobile=True))
            f.b.call('Page.navigate',{'url':f.origin+'/ict'})
            f.wait("document.querySelector('#auth-panel') && !document.querySelector('#auth-panel').hidden")
            f.login('practice_one')
            f.wait("document.querySelector('#practice-photo') && location.pathname==='/ict/student'")
            f.click('#practice-photo')
            f.wait("location.pathname==='/ict/student/photo' && !!document.querySelector('#photo-album')")
            self.assertTrue(f.b.evaluate("document.querySelector('#photo-album-open').classList.contains('primary')"))
            self.assertFalse(f.b.evaluate("!!document.querySelector('#photo-camera,#photo-camera-open,input[capture]')"))
            node=f.b.call('DOM.querySelector',{'nodeId':f.b.call('DOM.getDocument')['root']['nodeId'],'selector':'#photo-album'})['nodeId']
            f.b.call('DOM.setFileInputFiles',dict(nodeId=node,files=[str(photo)]))
            f.wait("document.querySelector('#photo-analyze')?.disabled===false")
            f.click('#photo-analyze')
            end=time.monotonic()+(115 if port else 15)
            while time.monotonic()<end and not f.b.evaluate("!!document.querySelector('.pr-photo-observations')"):time.sleep(.15)
            self.assertEqual(f.b.evaluate("document.querySelectorAll('.pr-photo-observations input').length"),0)
            self.assertTrue(f.b.evaluate("!document.querySelector('#photo-analysis-details').open"))
            f.click('#photo-analysis-details summary')
            self.assertIn('计算值',f.b.evaluate("document.querySelector('.pr-photo-observations').textContent"))
            f.click('#photo-analysis-details summary')
            f.click('#photo-generate')
            f.wait("!!document.querySelector('.pr-photo-question')")
            self.assertEqual(f.b.evaluate("document.querySelectorAll('.answer-paper .pr-photo-question textarea').length"),2)
            self.assertTrue(f.b.evaluate("document.querySelector('#photo-pdf').getAttribute('href').endsWith('/pdf')"))
            self.assertTrue(f.b.evaluate("document.querySelector('.pr-photo').hidden"))
            self.assertTrue(f.b.evaluate('document.documentElement.scrollWidth<=innerWidth+1'))
            paper_id=f.b.evaluate("document.querySelector('#photo-pdf').pathname.split('/').at(-2)")
            question=f.api.personal_papers.paper(f.students[0].token,paper_id)['questions'][0]
            answer=(arithmetic if question['kind']=='arithmetic' else equation)(question['stem'])[1]
            f.fill('.pr-photo-question textarea',f'我得到结果 {answer}。\n作答完毕。')
            f.click('.pr-photo-question button[type=submit]')
            f.wait("document.querySelector('.photo-worksheet-check [role=status]')?.dataset.verdict==='correct'")
            f.b.call('Browser.setDownloadBehavior',dict(behavior='allow',downloadPath=workspace))
            f.click('#photo-pdf')
            downloaded=Path(workspace)/'个人巩固卷.pdf'
            until=time.monotonic()+20
            while not downloaded.is_file() and time.monotonic()<until:time.sleep(.15)
            self.assertTrue(downloaded.is_file(),f.b.evaluate("document.querySelector('.photo-pdf-notice').textContent"))
            self.assertTrue(downloaded.read_bytes().startswith(b'%PDF-'))
            f.click('#photo-paper-back')
            self.assertFalse(f.b.evaluate("document.querySelector('.pr-photo').hidden"))
            f.b.call('Page.reload')
            f.wait("[...document.querySelectorAll('.pr-photo-result h4')].some(n=>n.textContent==='我的巩固卷')")
            f.click('#photo-recent button')
            f.wait("!!document.querySelector('.pr-photo-question')")
            f.click('#photo-paper-back')
            f.click('#photo-intakes button')
            f.wait("document.querySelector('#photo-analyze')?.textContent==='分析已上传照片'")
            f.click('#photo-analyze')
            f.wait("!!document.querySelector('#photo-generate')")

    @unittest.skipUnless(os.environ.get('ICT_TEST_LOCAL_VISION_PORT'),'requires the real local vision worker')
    def test_model_blank_sheet_is_not_a_wrong_answer(self):
        h=closed.StudentCatalogClosed();self.addCleanup(h.doCleanups);h.setUp()
        photo=self.synthetic_page(h.fixture.b,'jpeg',blank=True)
        provider=LocalPaperVision(int(os.environ['ICT_TEST_LOCAL_VISION_PORT']))
        self.assertTrue(provider.ready())
        rows=evidence(provider.extract(photo),1)
        self.assertTrue(rows and all(row['status']=='needs_confirmation' for row in rows), rows)
