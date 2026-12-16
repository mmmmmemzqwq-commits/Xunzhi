"""Read-only catalog + shared authenticated ledger over actual local HTTP/browser."""
import inspect
import json
import threading
import time
import unittest
from urllib.parse import urlencode

from tests import test_ict_practice_library as library_fixtures
from tests import test_ict_practice_http as http_fixtures
from tests.ict_local_fixtures import PASSWORD,KEY
from ict_agent.classes import ClassService
from ict_agent.scoped_records import ScopedRecords
from ict_agent.chromium_pdf import _OwnedBrowser
from ict_agent.practice_http import PracticeHTTP
from ict_agent.web import make_server


class PracticeLibraryHTTPTests(unittest.TestCase):
    source=library_fixtures.PracticeLibraryTests.source
    write_sources=library_fixtures.PracticeLibraryTests.write_sources
    token=library_fixtures.PracticeLibraryTests.token
    artifact_events=library_fixtures.PracticeLibraryTests.artifact_events
    call=http_fixtures.PracticeHTTPTests.call
    stop=http_fixtures.PracticeHTTPTests.stop

    def setUp(self):
        self.assertIn('library',inspect.signature(PracticeHTTP).parameters,'Library ledger must share the canonical practice HTTP boundary')
        library_fixtures.PracticeLibraryTests.setUp(self)
        self.http=PracticeHTTP(self.service,library=self.lib,catalog_browsing=True)
        classes=ClassService(self.store,self.auth,server_key=KEY,clock=self.clock)
        self.server=make_server(self.store,self.auth,classes,ScopedRecords(self.store,self.auth),practice=self.http)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start();self.addCleanup(self.stop)
        self.origin='http://127.0.0.1:'+str(self.server.server_address[1])
        self.prefix='/api/ict/practice/library/'

    def request(self,action,event_id,**extra):
        sequence=extra.pop('client_seq',1)
        return dict(event_id=event_id,source_ref=self.source(),client_seq=sequence,action=action,**extra)

    def test_bootstrap_uses_same_real_account_learner_and_instance_as_learning_groups(self):
        self.assertEqual(self.call(self.prefix+'bootstrap')[0],401)
        self.assertEqual(self.call(self.prefix+'bootstrap',login=self.teacher)[0],403)
        status,_,raw=self.call(self.prefix+'bootstrap',login=self.students[0]);self.assertEqual(status,200)
        lib=json.loads(raw)
        status,_,raw=self.call('/api/ict/practice/learning/home',login=self.students[0]);self.assertEqual(status,200)
        learn=json.loads(raw)
        self.assertEqual(lib['authenticated_identity'],learn['authenticated_identity'])
        self.assertEqual(lib['learner'],learn['learner']);self.assertEqual(lib['csrf'],self.students[0].csrf)

    def test_exact_library_alias_and_strict_query_never_expose_holdout_or_raw_files(self):
        status,h,_=self.call('/api/library/questions?grade=7');self.assertEqual(status,307)
        self.assertEqual(h['Location'],self.prefix+'questions?grade=7')
        status,_,raw=self.call(self.prefix+'questions?grade=7',login=self.students[0]);self.assertEqual(status,200)
        self.assertNotIn('Q-hold',raw.decode());self.assertNotIn('Q-pending',raw.decode());self.assertNotIn(self.private_image,raw.decode())
        for suffix in ('question?id=Q-one&id=Q-hold','question?id=Q-one&learner=other','bootstrap?learner=other'):
            self.assertEqual(self.call(self.prefix+suffix,login=self.students[0])[0],400)
        for path in ('/resources/questions.jsonl','/'+self.private_image):self.assertEqual(self.call(path,login=self.students[0])[0],404)

    def test_respond_requires_frozen_source_nonce_and_keeps_first_check_on_http_retry(self):
        path=self.prefix+'respond'
        self.assertEqual(self.call(path,dict(id='Q-one',action='check',answer='A'),login=self.students[0])[0],400)
        self.assertEqual(self.call(path,self.request('check','wrong-csrf',answer='A'),login=self.students[0],headers={'X-Study-Token':'old-global'})[0],403)
        first=self.call(path,self.request('check','http-first',answer='B'),login=self.students[0])
        self.assertEqual(first[0],200);self.assertFalse(json.loads(first[2])['correct'])
        again=self.call(path,self.request('check','http-first',answer='B'),login=self.students[0])
        self.assertEqual(json.loads(first[2]),json.loads(again[2]))
        self.assertEqual(self.call(path,self.request('check','http-first',answer='A'),login=self.students[0])[0],409)
        self.assertEqual(self.call(path,self.request('check','http-corrected',client_seq=2,answer='A'),login=self.students[0])[0],200)
        result=json.loads(self.call(self.prefix+'question?id=Q-one',login=self.students[0])[2])
        self.assertEqual(result['progress']['first_answer'],'B');self.assertEqual(result['progress']['answer'],'A')
        self.assertEqual(self.artifact_events(),2)

    def test_private_media_is_owner_and_reveal_bound_not_a_public_static_asset(self):
        def media(path):return self.prefix+'media?'+urlencode(dict(question_id='Q-one',content_hash=self.source()['content_hash'],path=path))
        status,h,raw=self.call(media(self.public_image),login=self.students[0]);self.assertEqual(status,200)
        self.assertEqual(h['Content-Type'],'image/png');self.assertTrue(raw.startswith(b'\x89PNG'))
        self.assertEqual(self.call(media(self.private_image),login=self.students[0])[0],403)
        self.assertEqual(self.call(self.prefix+'respond',self.request('reveal','http-reveal'),login=self.students[0])[0],200)
        self.assertEqual(self.call(media(self.private_image),login=self.students[0])[0],200)
        self.assertEqual(self.call(media(self.private_image),login=self.students[1])[0],403)
        self.assertEqual(self.call(media(self.private_image))[0],401)

    def test_withdrawal_keeps_original_ack_without_answer_and_history_stays_account_scoped(self):
        body=self.request('reveal','withdrawn-reveal')
        original=json.loads(self.call(self.prefix+'respond',body,login=self.students[0])[2])
        self.rows[0]['review_status']='pending';self.write_sources()
        status,_,raw=self.call(self.prefix+'respond',body,login=self.students[0]);self.assertEqual(status,200)
        replay=json.loads(raw);self.assertEqual(replay['event_ref'],original['event_ref'])
        self.assertEqual(replay['delivery_state'],'unavailable');self.assertNotIn('answer',replay)
        status,_,raw=self.call(self.prefix+'history?limit=1',login=self.students[0]);self.assertEqual(status,200)
        self.assertEqual(len(json.loads(raw)['items']),1)
        other=json.loads(self.call(self.prefix+'history?limit=1',login=self.students[1])[2])
        self.assertEqual(other['items'],[])

    def test_actual_browser_cookie_alias_links_group_and_library_without_legacy_uid(self):
        browser=_OwnedBrowser();self.addCleanup(browser.close)
        browser.deadline=time.monotonic()+120;browser.ws.deadline=browser.deadline
        browser.call('Network.setBlockedURLs',{'urls':[]});browser.call('Page.navigate',{'url':self.origin+'/ict'})
        deadline=time.monotonic()+10
        while not browser.evaluate('location.origin==='+json.dumps(self.origin)+'&&document.readyState!=="loading"'):
            if time.monotonic()>deadline:self.fail('Local portal did not load')
            time.sleep(.05)
        login=browser.evaluate('''(async()=>{const r=await fetch('/api/ict/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(%s)});const d=await r.json();window.libraryCsrf=d.csrf;return r.status;})()'''%json.dumps(dict(username='practice_one',password=PASSWORD)))
        self.assertEqual(login,200)
        contexts=browser.evaluate("Promise.all(['/api/learning/home','/api/library/bootstrap'].map(async path=>{const r=await fetch(path);return {status:r.status,redirected:r.redirected,data:await r.json()};}))")
        self.assertTrue(all(r['status']==200 and r['redirected'] for r in contexts))
        self.assertEqual(contexts[0]['data']['authenticated_identity'],contexts[1]['data']['authenticated_identity'])
        payload=self.request('check','browser-library',answer='B')
        for _ in range(2):
            result=browser.evaluate('''(async()=>{const r=await fetch('/api/library/respond',{method:'POST',headers:{'Content-Type':'application/json','X-Study-Token':libraryCsrf},body:JSON.stringify(%s)});return {status:r.status,data:await r.json()};})()'''%json.dumps(payload))
            self.assertEqual(result['status'],200);self.assertFalse(result['data']['correct'])
        self.assertEqual(self.artifact_events(),1)
