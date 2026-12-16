"""Deployed defaults close library access without removing assigned practice."""
import http.client
import json
import unittest

from tests import test_ict_practice_ui as ui


class StudentCatalogClosed(unittest.TestCase):
    recovery_enabled = False

    def setUp(self):
        self.fixture = ui.PracticeUITests()
        self.fixture.catalog_browsing = False
        self.fixture.recovery_enabled = self.recovery_enabled
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()

    def request(self, path, *, session=None, data=None, timeout=8):
        f = self.fixture
        headers = {}
        if session:
            headers['Cookie'] = 'ict_session=' + session.token
        if data is not None:
            headers.update({'Origin':f.origin, 'Content-Type':'application/json', 'X-CSRF-Token':f.auth.csrf_for(session.token)})
        connection = http.client.HTTPConnection('127.0.0.1', f.server.server_address[1], timeout=timeout)
        try:
            connection.request('POST' if data is not None else 'GET', path, json.dumps(data) if data is not None else None, headers)
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def test_closed_pages_aliases_session_creation_and_catalog_metadata(self):
        f = self.fixture
        paths = ['/bank','/ict/student/bank','/ict?practice=bank', '/ict/student/answer?source=library&id=Q-one']
        for prefix in ('/api/library/','/api/ict/practice/library/'):
            paths.extend([prefix+'questions',prefix+'question?id=Q-one',prefix+'media?question_id=Q-one&content_hash='+'a'*64+'&path=assets%2Fa.png'])
        for session in (None, f.students[0], f.teacher):
            for path in paths:
                with self.subTest(path=path, authenticated=session is not None):
                    status, data = self.request(path, session=session)
                    self.assertEqual((status,json.loads(data)), (404,{'error':'student_catalog_closed'}))
        for prefix in ('/api/library/','/api/ict/practice/library/'):
            self.assertEqual(self.request(prefix+'respond', session=f.students[0], data={})[0],404)
        for action in ('sessions','library-contexts','library-contexts/lookup'):
            self.assertEqual(self.request('/api/ict/practice/courses/'+action, session=f.students[0], data={})[0],404)
        status,data=self.request('/api/ict/practice/learning/sessions',session=f.students[0],data={'request_id':'unassigned','core_ref':{}})
        self.assertEqual((status,json.loads(data)['error']),(403,'allocated_practice_item_required'))
        status,data = self.request('/api/ict/practice/library/bootstrap',session=f.students[0])
        self.assertEqual(status,200)
        self.assertIs(json.loads(data)['catalog_browsing'],False)
        self.assertNotIn('stats',json.loads(data))
        self.assertEqual(self.request('/api/ict/practice/library/history',session=f.students[0])[0],200)

    def test_home_cannot_open_bank_but_can_open_assigned_daily_question(self):
        f = self.fixture
        f.login('practice_one')
        f.wait("location.pathname==='/ict/student' && !!document.querySelector('#practice-group')")
        self.assertTrue(f.b.evaluate("!document.getElementById('practice-bank') && !document.getElementById('practice-root').textContent.includes('自由题库')"))
        self.assertIn('每日练习', f.b.evaluate("document.getElementById('practice-root').textContent"))
        f.click('#practice-group')
        f.click('#practice-start-group')
        f.wait("document.getElementById('practice-question')?.dataset.source==='core'")
        self.assertTrue(f.b.evaluate("location.pathname==='/ict/student/answer'"))
