"""Real source POST → canonical record → student grant → teacher HTTP receipt."""
import inspect
import json
import threading
import time
import unittest
from unittest.mock import patch

from tests import test_ict_practice_observations as fixtures
from tests import test_ict_practice_http as http_fixtures
from tests.ict_local_fixtures import PASSWORD
from ict_agent.chromium_pdf import _OwnedBrowser
from ict_agent.practice_http import PracticeHTTP
from ict_agent.scoped_records import ScopedRecords
from ict_agent.web import make_server


class PracticeEvidenceHTTPTests(unittest.TestCase):
    source=fixtures.PracticeObservationTests.source
    token=fixtures.PracticeObservationTests.token
    send=fixtures.PracticeObservationTests.send
    write_sources=fixtures.PracticeObservationTests.write_sources
    join=fixtures.PracticeObservationTests.join
    call=http_fixtures.PracticeHTTPTests.call
    stop=http_fixtures.PracticeHTTPTests.stop

    def setUp(self):
        self.assertIn('evidence',inspect.signature(PracticeHTTP).parameters,'Real primary receipts must feed the authorized evidence HTTP adapter')
        fixtures.PracticeObservationTests.setUp(self)
        self.http=PracticeHTTP(self.service,library=self.lib,evidence=self.evidence,catalog_browsing=True)
        self.server=make_server(self.store,self.auth,self.classes,ScopedRecords(self.store,self.auth),practice=self.http)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start();self.addCleanup(self.stop)
        self.origin='http://127.0.0.1:'+str(self.server.server_address[1]);self.prefix='/api/ict/practice/evidence/'

    def source_body(self):return dict(event_id='actual-http-source',source_ref=self.source(),client_seq=1,action='check',answer='B')
    def teacher_path(self):return self.prefix+'teacher-records?class_id='+self.cl['id']+'&learner_id='+self.students[0].account['id']
    def first_record(self):
        status,_,raw=self.call(self.prefix+'records',login=self.students[0]);self.assertEqual(status,200);return json.loads(raw)['items'][0]
    def share_body(self,record):
        return dict(class_id=self.cl['id'],observation_ref=record['observation_ref'],command_id='http-grant',include_history=False,reason='我明确选择这一条记录给本班教师复核。')

    def test_real_source_post_shared_record_and_revocation_change_teacher_receipt(self):
        self.clock.now+=1
        status,headers,raw=self.call('/api/ict/practice/library/respond',self.source_body(),login=self.students[0]);self.assertEqual(status,200)
        self.assertEqual(headers['X-ICT-Practice-Sync'],'updated')
        record=self.first_record();grant_body=self.share_body(record)
        status,_,raw=self.call(self.prefix+'share',grant_body,login=self.students[0]);self.assertEqual(status,200);grant=json.loads(raw)
        status,_,raw=self.call(self.teacher_path(),login=self.teacher);self.assertEqual(status,200)
        seen=json.loads(raw)['items'];self.assertEqual(seen[0]['input']['answer'],'B');self.assertFalse(seen[0]['source_comparison']['correct'])
        self.assertEqual(seen[0]['assessment_state'],'teacher_review_pending')
        self.assertEqual(self.call(self.teacher_path(),login=self.students[1])[0],403)
        other=json.loads(self.call(self.prefix+'records',login=self.students[1])[2]);self.assertEqual(other['items'],[])
        status,_,_=self.call(self.prefix+'revoke',dict(grant_ref=grant['grant_ref'],command_id='http-withdraw'),login=self.students[0]);self.assertEqual(status,200)
        self.assertEqual(json.loads(self.call(self.teacher_path(),login=self.teacher)[2])['items'],[])

    def test_projection_fault_keeps_original_ack_and_retry_imports_once(self):
        with patch.object(self.evidence,'sync',side_effect=RuntimeError('isolated after-commit fault')):
            status,headers,raw=self.call('/api/ict/practice/library/respond',self.source_body(),login=self.students[0])
        self.assertEqual(status,200);self.assertEqual(headers['X-ICT-Practice-Sync'],'pending')
        original=json.loads(raw);self.assertTrue(original['acknowledged'])
        status,_,raw=self.call(self.prefix+'sync',{'limit':10},login=self.students[0]);self.assertEqual(status,200)
        self.assertEqual(json.loads(raw)['imported'],1)
        repeated=self.call('/api/ict/practice/library/respond',self.source_body(),login=self.students[0])
        self.assertEqual(json.loads(repeated[2]),original)
        self.assertEqual(len(json.loads(self.call(self.prefix+'records',login=self.students[0])[2])['items']),1)
        with self.store._connection() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM ict_audit WHERE event='practice_projection_pending'").fetchone()[0],1)

    def test_core_event_http_also_syncs_actual_input_without_exposing_check_comparison(self):
        status,_,raw=self.call('/api/ict/practice/learning/sessions',dict(request_id='source-session',core_ref=self.refs[0]),login=self.students[0]);self.assertEqual(status,200)
        session=json.loads(raw)
        event=dict(event_id='source-core-http',session_id=session['id'],client_seq=1,kind='attempt',payload={'answer':'B'},occurred_at='2026-11-15T00:00:00Z')
        status,headers,_=self.call('/api/ict/practice/learning/events',event,login=self.students[0]);self.assertEqual(status,200)
        self.assertEqual(headers['X-ICT-Practice-Sync'],'updated');record=self.first_record()
        self.assertEqual(record['source_kind'],'learning_v1');self.assertEqual(record['input'],{'answer':'B'})
        self.assertNotIn('source_comparison',record);self.assertNotIn('grading',record)

    def test_strict_query_and_actor_fields_do_not_open_other_learners_or_generic_writes(self):
        self.assertEqual(self.call(self.prefix+'records')[0],401)
        self.assertEqual(self.call(self.prefix+'sync',{'limit':10,'learner_id':self.students[1].account['id']},login=self.students[0])[0],400)
        path=self.teacher_path()+'&learner_id='+self.students[1].account['id']
        self.assertEqual(self.call(path,login=self.teacher)[0],400)
        self.assertEqual(self.call(self.prefix+'share',dict(class_id=self.cl['id'],owner_id=self.teacher.account['id']),login=self.students[0])[0],400)
        self.assertEqual(self.call(self.prefix+'sync',{},login=self.teacher)[0],403)

    def test_actual_browser_student_to_teacher_record_is_live_data_not_role_switch_mock(self):
        b=_OwnedBrowser();self.addCleanup(b.close);b.deadline=time.monotonic()+150;b.ws.deadline=b.deadline
        b.call('Network.setBlockedURLs',{'urls':[]});b.call('Page.navigate',{'url':self.origin+'/ict'})
        deadline=time.monotonic()+10
        while not b.evaluate('location.origin==='+json.dumps(self.origin)+'&&document.readyState!=="loading"'):
            if time.monotonic()>deadline:self.fail('Owned local portal did not load')
            time.sleep(.05)
        b.evaluate('''window.req=async(path,body)=>{const r=await fetch(path,{method:body===undefined?'GET':'POST',headers:body===undefined?{}:{'Content-Type':'application/json','X-CSRF-Token':window.currentCsrf||''},body:body===undefined?undefined:JSON.stringify(body)});return {status:r.status,data:await r.json()};};true''')
        def login(name):
            out=b.evaluate('''(async()=>{const r=await req('/api/ict/login',%s);currentCsrf=r.data.csrf;return r;})()'''%json.dumps(dict(username=name,password=PASSWORD)))
            self.assertEqual(out['status'],200)
        login('practice_one')
        status=b.evaluate('req('+json.dumps('/api/ict/practice/library/respond')+','+json.dumps(self.source_body())+')')['status'];self.assertEqual(status,200)
        record=b.evaluate('req('+json.dumps(self.prefix+'records')+')')['data']['items'][0]
        grant=b.evaluate('req('+json.dumps(self.prefix+'share')+','+json.dumps(self.share_body(record))+')');self.assertEqual(grant['status'],200)
        login('practice_teacher')
        result=b.evaluate('req('+json.dumps(self.teacher_path())+')');self.assertEqual(result['status'],200)
        self.assertEqual(result['data']['items'][0]['input']['answer'],'B')
        self.assertEqual(result['data']['items'][0]['observation_ref'],record['observation_ref'])
