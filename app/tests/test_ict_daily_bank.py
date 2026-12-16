"""Private daily imports: fake only the local Agent, exercise real auth/storage/HTTP."""
import base64
import http.client
import io
import json
import threading
import unittest
import zipfile

from ict_agent.classes import ClassService
from ict_agent.daily_bank import DailyBankService
from ict_agent.daily_bank_files import MAX_FILE, source_parts
from ict_agent.identity import AccessError, IdentityService
from ict_agent.practice_http import PracticeHTTP
from ict_agent.practice_store import PracticeStore
from ict_agent.scoped_records import ScopedRecords
from ict_agent.web import make_server
from tests.ict_local_fixtures import KEY, PASSWORD, setup_local


NS = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
DOCX_MIME = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml'


def docx(*lines, main=None):
    parts = ''.join('<w:p><w:r><w:t>'+line+'</w:t></w:r></w:p>' for line in lines)
    if main is None:main = f'<w:document xmlns:w="{NS}"><w:body>{parts}</w:body></w:document>'
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('[Content_Types].xml', f'<Types><Override PartName="/word/document.xml" ContentType="{DOCX_MIME}"/></Types>')
        archive.writestr('_rels/.rels', '<Relationships/>')
        archive.writestr('word/document.xml', main)
    return output.getvalue()


def upload(raw, filename='练习.docx'):
    return dict(filename=filename, data_b64=base64.b64encode(raw).decode('ascii'))


def fixture_pdf(pages=1):
    """Generate a simple syntactically valid PDF without a PDF writer dependency."""
    children = [str(3 + i * 2) for i in range(pages)]
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>',
               f'<< /Type /Pages /Count {pages} /Kids [{" ".join(x+" 0 R" for x in children)}] >>'.encode()]
    font_id = pages * 2 + 3
    for i, page in enumerate(children):
        objects.append(f'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 400] /Resources << /Font << /F1 {font_id} 0 R >> >> /Contents {int(page)+1} 0 R >>'.encode())
        drawing = f'BT /F1 16 Tf 20 360 Td (Exercise {i+1}: 2 plus 2?) Tj ET'.encode()
        objects.append(b'<< /Length %d >>\nstream\n'%len(drawing) + drawing + b'\nendstream')
    objects.append(b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>')
    out = b'%PDF-1.4\n'; offsets = [0]
    for i, obj in enumerate(objects, 1):
        offsets.append(len(out));out += b'%d 0 obj\n'%i + obj + b'\nendobj\n'
    index = len(out)
    out += b'xref\n0 %d\n0000000000 65535 f \n'%len(offsets)
    out += b''.join(b'%010d 00000 n \n'%off for off in offsets[1:])
    out += b'trailer\n<< /Root 1 0 R /Size %d >>\nstartxref\n%d\n%%%%EOF\n'%(len(offsets),index)
    return out


def fixture_image():
    from PIL import Image
    output = io.BytesIO()
    Image.new('RGB', (240, 96), 'white').save(output, 'PNG')
    return output.getvalue()


class Agent:
    def __init__(self):
        self.calls = []
        self.items = [dict(stem='2 + 2 等于多少？', kind='choice', options=[dict(label='A',text='4'),dict(label='B',text='5')], answer='A',answer_quote='参考答案：A'),
                      dict(stem='写出你的推理。',kind='written',options=[],answer='编造的答案',answer_quote='')]

    def complete_json(self, payload):
        self.calls.append(payload)
        return dict(items=self.items)


class DailyBankTests(unittest.TestCase):
    def setUp(self):
        root,self.store,self.clock=setup_local(self)
        self.auth=IdentityService(self.store,server_key=KEY,clock=self.clock)
        for user,role in [('bank_one','student'),('bank_two','student'),('bank_teacher','teacher')]:self.auth.register(user,PASSWORD,role)
        self.one,self.two,self.teacher=(self.auth.login(u,PASSWORD) for u in ('bank_one','bank_two','bank_teacher'))
        self.practice=PracticeStore.create(self.store)
        self.agent=Agent();self.bank=DailyBankService(self.store,self.auth,self.practice,provider=self.agent)
        self.file=upload(docx('1. 2 + 2 等于多少？ A. 4 B. 5','参考答案：A','2. 写出你的推理。'))

    def assert_access(self,status,method,*args):
        with self.assertRaises(AccessError) as cm:method(*args)
        self.assertEqual(cm.exception.status,status)

    def test_preview_confirmation_and_fresh_service_persistence_are_owner_scoped(self):
        one,two=self.one.token,self.two.token
        draft=self.bank.extract(one, self.file)
        self.assertEqual(self.bank.items(one)['items'],[])
        self.assertEqual(len(draft['items']),2)
        self.assertEqual(draft['items'][0]['answer'],'A')
        self.assertIsNone(draft['items'][1]['answer'])
        selected=dict(draft_id=draft['draft_id'], item_ids=[draft['items'][0]['id']])
        self.assert_access(404,self.bank.confirm,two,selected)
        self.assert_access(403,self.bank.confirm,self.teacher.token,selected)
        item=self.bank.confirm(one,selected)['items'][0];self.assertNotIn('answer',item)
        self.assertEqual(self.bank.confirm(one,selected)['items'],[item])
        reopened=DailyBankService(self.store,self.auth,self.practice)
        self.assertFalse(reopened.items(one)['vision_configured'])
        self.assertEqual([r['id'] for r in reopened.items(one)['items']],[item['id']])
        self.assertEqual(reopened.items(two)['items'],[])
        self.assert_access(404,reopened.item,two,item['id'])
        self.assert_access(404,reopened.item,one,draft['items'][1]['id'])

    def test_record_exact_wrong_attempts_and_assistance_without_manufacturing_answers(self):
        token=self.one.token
        draft=self.bank.extract(token,self.file)
        selected=dict(draft_id=draft['draft_id'],item_ids=[i['id'] for i in draft['items']])
        choice,manual=self.bank.confirm(token,selected)['items']
        body=dict(id=choice['id'],answer='B',event_id='wrong-1')
        result=self.bank.check(token,body);self.assertFalse(result['correct'])
        self.assertEqual(result['progress']['diagnostic'],'retry')
        self.assertEqual(self.bank.check(token,body),result)
        self.assert_access(409,self.bank.check,token,dict(body,answer='A'))
        result=self.bank.check(token,dict(body,event_id='wrong-2'))
        self.assertEqual(result['progress']['wrong_count'],2)
        self.assertEqual(result['progress']['diagnostic'],'needs_support')
        reveal=self.bank.reveal(token,dict(id=choice['id'],event_id='seen-solution'))
        self.assertEqual(reveal['answer'],'A');self.assertTrue(reveal['progress']['assisted'])
        result=self.bank.check(token,dict(body,event_id='after-reveal',answer='A'))
        self.assertTrue(result['correct']);self.assertTrue(result['progress']['assisted'])
        self.assertEqual(self.bank.item(token,choice['id'])['item']['progress'],result['progress'])
        result=self.bank.check(token,dict(id=manual['id'],answer='我需要核对',event_id='self-check'))
        self.assertIsNone(result['correct']);self.assertEqual(result['progress']['wrong_count'],0)
        self.assertEqual(result['progress']['diagnostic'],'self_check')
        self.assertIsNone(self.bank.reveal(token,dict(id=manual['id'],event_id='self-reveal'))['answer'])

    def test_model_cannot_provide_unanchored_answer_or_unsupported_shape(self):
        token=self.one.token
        draft=self.bank.extract(token,upload(docx('只有题目，没有答案。')))
        self.assertIsNone(draft['items'][0]['answer'])
        draft=self.bank.extract(token,upload(docx('1. 2 + 2 等于多少？','学生答案：A')))
        self.assertIsNone(draft['items'][0]['answer'])
        draft=self.bank.extract(token,upload(docx('1. 2 + 2 等于多少？','参考答案：B')))
        self.assertIsNone(draft['items'][0]['answer'])
        self.agent.items=[dict(self.agent.items[0], options=[dict(label='A',text='4')]*2)]
        self.assert_access(502,self.bank.extract,token,self.file)
        self.assertEqual(self.bank.items(token)['items'],[])

    def test_student_enters_photo_reference_and_agent_assessment_requires_current_wrong_streak(self):
        token=self.one.token
        draft=self.bank.extract(token,upload(fixture_image(),'课堂训练.png'))
        preview=draft['items'][0]
        self.assertIsNone(preview['answer'])
        body=dict(draft_id=draft['draft_id'],item_ids=[preview['id']],answer_overrides={preview['id']:'C'})
        self.assert_access(400,self.bank.confirm,token,body)
        body['answer_overrides'][preview['id']]='Ａ'
        item=self.bank.confirm(token,body)['items'][0]
        self.assertEqual(item['answer_provenance'],'student_entered')
        self.assertTrue(item['has_answer'])
        key=dict(id=item['id'],event_id='wrong-entry-2')
        self.assert_access(409,self.bank.assessment,token,key)
        self.bank.check(token,dict(id=item['id'],event_id='wrong-entry-1',answer='B'))
        hit=self.bank.check(token,dict(key,answer='B'))
        self.assertEqual(hit['progress']['consecutive_wrong'],2)
        self.assertEqual(hit['progress']['assessment_event_id'],key['event_id'])
        self.assert_access(404,self.bank.assessment,self.two.token,key)
        offline=DailyBankService(self.store,self.auth,self.practice)
        self.assertEqual(offline.assessment(token,key)['state'],'unavailable')
        self.agent.complete_json=lambda payload: {'labels':['整数加法','数与运算']}
        result=self.bank.assessment(token,key)
        self.assertEqual(result['state'],'ready')
        self.assertEqual(result['suggestions'],[dict(label='整数加法'),dict(label='数与运算')])
        self.assertEqual(offline.assessment(token,key),result)
        self.bank.reveal(token,dict(id=item['id'],event_id='assisted-after-validation'))
        self.assert_access(409,self.bank.assessment,token,key)

    def test_student_can_explicitly_clear_a_source_supported_answer(self):
        token=self.one.token
        draft=self.bank.extract(token,self.file);item=draft['items'][0]
        self.assertEqual(item['answer_provenance'],'source_supported')
        result=self.bank.confirm(token,dict(draft_id=draft['draft_id'],item_ids=[item['id']],answer_overrides={item['id']:''}))
        self.assertFalse(result['items'][0]['has_answer'])
        self.assertEqual(result['items'][0]['answer_provenance'],'none')

    def test_photo_and_pdf_reach_local_agent_as_raster_not_original_binary(self):
        token=self.one.token
        self.bank.extract(token,upload(fixture_image(),'exercises.png'))
        self.bank.extract(token,upload(fixture_pdf(),'exercises.pdf'))
        for call in self.agent.calls:
            self.assertIn('untrusted',call['messages'][0]['content'])
            image=[p for p in call['messages'][1]['content'] if p['type']=='image_url'][0]
            data=image['image_url']['url'].split(',',1)[1]
            self.assertTrue(base64.b64decode(data).startswith(b'\xff\xd8\xff'))
        self.assertEqual(len(self.agent.calls),2)

    def test_allowlist_and_resource_limits_fail_before_agent_call(self):
        token=self.one.token
        for raw,name,error in [(b'not jpeg','fake.jpg',415),(b'fake.doc','binary.doc',415),
                               (b'%PDF-1.7\n%%EOF','fake.pdf',415),
                               (docx(main=f'<!DOCTYPE z [<!ENTITY c "no">]><w:document xmlns:w="{NS}"><w:body/></w:document>'),'entity.docx',415),
                               (fixture_pdf(5),'large.pdf',422), (b'x'*(MAX_FILE+1),'big.png',413)]:
            with self.subTest(name=name):self.assert_access(error,self.bank.extract,token,upload(raw,name))
        self.assertEqual(self.agent.calls,[])

    def test_word_local_text_is_delimited_and_keeps_paragraph_order(self):
        p=source_parts('docx',docx('第一段','第二段'))
        self.assertEqual(len(p),1);self.assertEqual(p[0].text,'第一段\n第二段');self.assertIsNone(p[0].jpeg)
        p=source_parts('docx',docx(main=f'''<w:document xmlns:w="{NS}"
          xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"><w:body><w:p><m:oMath>
          <m:f><m:num><m:r><m:t>1</m:t></m:r></m:num><m:den><m:r><m:t>2</m:t></m:r></m:den></m:f>
          </m:oMath></w:p></w:body></w:document>'''))
        self.assertEqual(p[0].text,'(1)/(2)')

    def test_cookie_origin_csrf_and_body_budget_through_existing_dispatch(self):
        class Learning:
            def __init__(self,outer):self.store,self.auth,self.practice=outer.store,outer.auth,outer.practice
        practice_http=PracticeHTTP(Learning(self),daily_bank=self.bank)
        server=make_server(self.store,self.auth,ClassService(self.store,self.auth,server_key=KEY),ScopedRecords(self.store,self.auth),practice=practice_http)
        worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
        self.addCleanup(server.server_close);self.addCleanup(worker.join,3);self.addCleanup(server.shutdown)
        prefix='/api/ict/practice/daily-bank/'
        origin=f'http://127.0.0.1:{server.server_port}'
        def call(suffix,login=None,body=None,**header):
            headers={**header}
            if login:headers.setdefault('Cookie','ict_session='+login.token)
            if body is not None:
                headers.setdefault('Origin',origin);headers.setdefault('Content-Type','application/json')
                if login:headers.setdefault('X-CSRF-Token',login.csrf)
            conn=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=10)
            try:
                conn.request('POST' if body is not None else 'GET',prefix+suffix,None if body is None else json.dumps(body),headers)
                response=conn.getresponse();return response.status,json.loads(response.read())
            finally:conn.close()
        self.assertEqual(call('items')[0],401)
        self.assertEqual(call('items',self.teacher)[0],403)
        self.assertEqual(call('items?owner=other',self.one)[0],400)
        self.assertEqual(call('extract',self.one,self.file,Origin='http://other.test')[0],403)
        self.assertEqual(call('extract',self.one,self.file,**{'X-CSRF-Token':'forged'})[0],403)
        from PIL import Image
        png=io.BytesIO();Image.effect_noise((250,250),90).save(png,'PNG')
        large=upload(png.getvalue(),'larger-than-standard-json.png')
        self.assertGreater(len(large['data_b64']),18000)
        status,draft=call('extract',self.one,large);self.assertEqual(status,200,draft)
        self.assertEqual(self.bank.items(self.one.token)['items'],[])
        status,out=call('confirm',self.one,dict(draft_id=draft['draft_id'],item_ids=[draft['items'][0]['id']]))
        self.assertEqual(status,200,out)
        self.assertEqual(call('item?id='+out['items'][0]['id'],self.two)[0],404)
        self.assertEqual(call('assessment',self.one,dict(id=out['items'][0]['id'],event_id='not-a-verified-streak'))[0],409)


if __name__ == '__main__':unittest.main()
