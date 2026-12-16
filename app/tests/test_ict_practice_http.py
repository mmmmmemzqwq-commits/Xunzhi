"""Actual loopback HTTP and owned Chromium cookie redirects; synthetic stores only."""
import http.client
import json
import threading
import time
import unittest

from tests import test_ict_practice_bridge as fixtures
from tests.ict_local_fixtures import PASSWORD
from ict_agent.classes import ClassService
from ict_agent.scoped_records import ScopedRecords
from ict_agent.chromium_pdf import _OwnedBrowser
from ict_agent.web import make_server

try:
    from ict_agent.practice_http import PracticeHTTP
except ModuleNotFoundError:
    PracticeHTTP=None


class PracticeHTTPTests(unittest.TestCase):
    invoke=fixtures.PracticeBridgeTests.invoke
    home=fixtures.PracticeBridgeTests.home
    session=fixtures.PracticeBridgeTests.session
    event=fixtures.PracticeBridgeTests.event

    def setUp(self):
        self.assertIsNotNone(PracticeHTTP,'Path-scoped authenticated practice HTTP is missing')
        fixtures.PracticeBridgeTests.setUp(self)
        self.http=PracticeHTTP(self.service,catalog_browsing=True)
        self.classes=ClassService(self.store,self.auth,server_key=fixtures.KEY,clock=self.clock)
        self.records=ScopedRecords(self.store,self.auth,clock=self.clock)
        self.server=make_server(self.store,self.auth,self.classes,self.records,practice=self.http)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.addCleanup(self.stop)
        self.origin='http://127.0.0.1:'+str(self.server.server_address[1])

    def stop(self):
        self.server.shutdown();self.server.server_close();self.thread.join(3)

    def call(self,path,data=None,*,login=None,headers=None,raw=None):
        h={}
        if login:h['Cookie']='ict_session='+login.token
        if data is not None or raw is not None:
            h.update({'Content-Type':'application/json','Origin':self.origin,
                      'X-Study-Token':login.csrf if login else ''})
        h.update(headers or {})
        body=json.dumps(data).encode() if raw is None and data is not None else raw
        c=http.client.HTTPConnection('127.0.0.1',self.server.server_address[1],timeout=10)
        c.request('GET' if body is None else 'POST',path,body=body,headers=h)
        r=c.getresponse();content=r.read();out=(r.status,dict(r.getheaders()),content);c.close();return out

    def test_canonical_home_requires_real_student_and_supplies_session_csrf(self):
        path='/api/ict/practice/learning/home'
        self.assertEqual(self.call(path)[0],401)
        self.assertEqual(self.call(path,login=self.teacher)[0],403)
        status,headers,raw=self.call(path,login=self.students[0]);self.assertEqual(status,200)
        body=json.loads(raw);self.assertEqual(body['csrf'],self.students[0].csrf)
        self.assertEqual(body['authenticated_identity']['account_id'],self.students[0].account['id'])
        self.assertNotIn('Set-Cookie',headers)
        self.assertNotIn('Access-Control-Allow-Origin',headers)

    def test_exact_legacy_alias_is_same_origin_307_and_rejects_query_smuggling(self):
        status,h,_=self.call('/api/learning/session?id=known');self.assertEqual(status,307)
        self.assertEqual(h['Location'],'/api/ict/practice/learning/session?id=known')
        for path in ['/api/learning/session?id=a&id=b','/api/learning/session?id=a&learner=b',
                     '/api/learning/home?learner=x','/api/learning/unknown','/api/session/restore']:
            status,h,_=self.call(path)
            self.assertIn(status,(400,404));self.assertNotIn('Location',h)

    def test_canonical_post_checks_own_csrf_then_real_session_ownership(self):
        path='/api/ict/practice/learning/sessions';request=dict(request_id='http-new',core_ref=self.refs[0])
        self.assertEqual(self.call(path,request,login=self.students[0],headers={'X-Study-Token':'old-global-csrf'})[0],403)
        status,_,raw=self.call(path,request,login=self.students[0]);self.assertEqual(status,200)
        session=json.loads(raw)
        self.assertEqual(self.call('/api/ict/practice/learning/session?id='+session['id'],login=self.students[1])[0],403)
        self.assertEqual(self.call('/api/ict/practice/learning/session?id='+session['id'],login=self.students[0])[0],200)
        self.assertEqual(self.call('/api/ict/practice/learning/session?id='+session['id']+'&id=other',login=self.students[0])[0],400)

    def test_get_skills_empty_query_and_history_preserve_original_optional_contract(self):
        for action in ('skills','history'):
            status,_,raw=self.call('/api/ict/practice/learning/'+action,login=self.students[0])
            self.assertEqual(status,200,(action,raw))
            self.assertEqual(json.loads(raw)['schema_version'],1)

    def test_legacy_post_alias_validates_origin_and_bounded_body_without_mutation(self):
        path='/api/learning/sessions';body=dict(request_id='alias-only',core_ref=self.refs[0])
        status,h,_=self.call(path,body);self.assertEqual(status,307)
        self.assertEqual(h['Location'],'/api/ict/practice/learning/sessions')
        self.assertEqual(self.call(path,body,headers={'Origin':'https://wrong.example'})[0],403)
        self.assertEqual(self.call(path,raw=b'x'*18001)[0],413)
        with self.practice.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM l_sessions').fetchone()[0],0)

    def test_old_cookie_admin_token_and_extra_learner_never_restore_identity(self):
        status,_,_=self.call('/api/ict/practice/learning/home',headers={'Cookie':'daily_sid='+'a'*32,'X-Demo-Admin':'old-token'})
        self.assertEqual(status,401)
        status,_,_=self.call('/api/ict/practice/learning/sessions',dict(request_id='fake',core_ref=self.refs[0],learner='a'*32),login=self.students[0])
        self.assertEqual(status,400)
        self.assertEqual(self.call('/api/ict/practice/learning/restore',{'learner':'a'*32},login=self.students[0])[0],404)

    def test_study_header_is_not_general_ict_csrf_and_ambiguous_headers_are_refused(self):
        self.assertEqual(self.call('/api/ict/classes',{'name':'Not created','command_id':'no-legacy-header'},login=self.teacher)[0],403)
        path='/api/ict/practice/learning/sessions';body=dict(request_id='ambiguous',core_ref=self.refs[0])
        self.assertEqual(self.call(path,body,login=self.students[0],headers={'X-CSRF-Token':self.students[0].csrf})[0],403)
        with self.practice.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM l_sessions').fetchone()[0],0)

    def test_real_event_receipts_keep_schema_status_and_immutable_retry(self):
        session=self.session();event=self.event(session);path='/api/ict/practice/learning/events'
        first=self.call(path,event,login=self.students[0]);repeat=self.call(path,event,login=self.students[0])
        self.assertEqual(first[0],200);self.assertEqual(json.loads(first[2]),json.loads(repeat[2]))
        event['payload']['answer']='B';conflict=self.call(path,event,login=self.students[0])
        self.assertEqual(conflict[0],409)
        payload=json.loads(conflict[2]);self.assertEqual(payload['schema_version'],1);self.assertFalse(payload['sequence_consumed'])

    def test_default_existing_server_does_not_implicitly_enable_or_create_practice(self):
        server=make_server(self.store,self.auth,self.classes,self.records)
        try:
            self.assertIsNone(getattr(server,'practice',None))
            self.assertFalse(server.server_address[0] not in ('127.0.0.1',))
        finally:server.server_close()

    def test_real_browser_path_cookie_get_post_alias_and_logout_no_replay_leak(self):
        browser=_OwnedBrowser();self.addCleanup(browser.close)
        browser.deadline=time.monotonic()+120;browser.ws.deadline=browser.deadline
        browser.call('Network.setBlockedURLs',{'urls':[]})
        browser.call('Page.navigate',{'url':self.origin+'/ict'})
        deadline=time.monotonic()+10
        while not browser.evaluate('location.origin==='+json.dumps(self.origin)+'&&document.readyState!=="loading"'):
            if time.monotonic()>deadline:self.fail('Local portal did not load')
            time.sleep(.05)
        login=browser.evaluate('''(async()=>{const r=await fetch('/api/ict/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(%s)});const d=await r.json();window.fixtureCsrf=d.csrf;return {status:r.status,account:d.account};})()'''%json.dumps(dict(username='practice_one',password=PASSWORD)))
        self.assertEqual(login['status'],200)
        cookies=browser.call('Network.getCookies',{'urls':[self.origin+'/api/ict/session']})['cookies']
        cookie=next(c for c in cookies if c['name']=='ict_session')
        self.assertEqual(cookie['path'],'/api/ict');self.assertTrue(cookie['httpOnly'])
        home=browser.evaluate('''(async()=>{const r=await fetch('/api/learning/home');return {status:r.status,url:r.url,redirected:r.redirected,data:await r.json()};})()''')
        self.assertEqual(home['status'],200);self.assertTrue(home['redirected'])
        self.assertEqual(home['url'],self.origin+'/api/ict/practice/learning/home')
        self.assertEqual(home['data']['authenticated_identity']['account_id'],self.students[0].account['id'])
        session=browser.evaluate('''(async()=>{const r=await fetch('/api/learning/sessions',{method:'POST',headers:{'Content-Type':'application/json','X-Study-Token':fixtureCsrf},body:JSON.stringify(%s)});return {status:r.status,data:await r.json()};})()'''%json.dumps(dict(request_id='browser-session',core_ref=self.refs[0])))
        self.assertEqual(session['status'],200)
        event=self.event(session['data'])
        for _ in range(2):
            result=browser.evaluate('''(async()=>{const r=await fetch('/api/learning/events',{method:'POST',headers:{'Content-Type':'application/json','X-Study-Token':fixtureCsrf},body:JSON.stringify(%s)});return {status:r.status,data:await r.json()};})()'''%json.dumps(event))
            self.assertEqual(result['status'],200)
        with self.practice.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM l_events').fetchone()[0],1)
        browser.evaluate("fetch('/api/ict/logout',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':fixtureCsrf},body:'{}'}).then(r=>r.status)")
        self.assertEqual(browser.evaluate("fetch('/api/learning/home').then(r=>r.status)"),401)
