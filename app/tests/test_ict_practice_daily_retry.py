"""Authenticated daily retry facts and suggestion delivery on synthetic stores."""
import json
import unittest

from ict_agent.identity import AccessError
from ict_agent.practice_bridge import AuthenticatedLearningService
from learning_service import LearningService
from tests import test_ict_practice_bridge as fixtures
from tests import test_ict_practice_http as web_fixtures


class DailyRetryTests(unittest.TestCase):
    invoke = fixtures.PracticeBridgeTests.invoke
    home = fixtures.PracticeBridgeTests.home
    event = fixtures.PracticeBridgeTests.event

    def setUp(self):
        fixtures.PracticeBridgeTests.setUp(self)

    def daily(self, *, kind=0, service=None):
        learner = self.home()['learner']
        if service is None:
            round = self.invoke('create_round', dict(request_id='daily-round', stage='daily'))
        else:
            round = service.create_round(learner, dict(request_id='daily-round', stage='daily'))
        item = next(i for i in round['items'] if i['question']['ref'] == self.refs[kind])
        req = dict(request_id='daily-session', item_id=item['id'])
        return service.create_session(learner, req) if service else self.invoke('create_session', req)

    def send(self, s, n, answer='B', kind='attempt', *, extra=None):
        payload = {'answer': answer} if kind == 'attempt' else extra or {}
        event = self.event(s, kind, n, payload)
        event['event_id'] = f'evt-{n}-{kind}'
        return self.invoke('event', event)

    def test_wrong_receipts_are_distinct_retryable_and_never_disclose_answer(self):
        old = LearningService(self.practice, self.config, catalog=self.catalog)
        s = self.daily(service=old)
        self.assertEqual(s['mode'], 'check')
        current = self.invoke('session', {'id': s['id']})
        self.assertEqual((current['mode'], current['planned_mode']), ('practice', 'check'))
        self.assertEqual(current['daily_retry']['consecutive_wrong'], 0)
        one = self.send(s, 1)
        self.assertEqual(one, self.send(s, 1))
        self.assertFalse(one['data']['correct'])
        self.assertEqual(one['data']['daily_retry'], dict(consecutive_wrong=1, familiarity='unfamiliar', assessment_event_id=None))
        two = self.send(s, 2)
        self.assertEqual(two['data']['daily_retry'], dict(consecutive_wrong=2, familiarity='unfamiliar', assessment_event_id=two['event_id']))
        three = self.send(s, 3)
        self.assertEqual(three['data']['daily_retry']['assessment_event_id'], two['event_id'])
        for ack in (one, two, three):
            self.assertNotIn('content', ack['data'])
            self.assertNotIn('answer', ack['data'])
        current = self.invoke('session', {'id': s['id']})
        self.assertFalse(current['progress']['revealed'])
        self.assertFalse(current['feedback']['correct'])
        self.assertEqual(current['daily_retry'], three['data']['daily_retry'])
        self.assertTrue(self.send(s, 4, 'A')['data']['correct'])
        self.send(s, 5, kind='finish')
        evidence = self.service.engine._store().project_session(self.home()['learner'], s['id'])
        self.assertFalse(evidence['independent_pass'])
        self.assertFalse(evidence['objective_result'])
        self.assertEqual(evidence['first_attempt']['event_id'], one['event_id'])
        self.assertEqual(evidence['latest_attempt']['event_id'], 'evt-4-attempt')
        with self.practice.db() as c:
            rows=c.execute("SELECT event_id,payload_json FROM l_events WHERE session_id=? AND kind='attempt' ORDER BY client_seq",
                           (s['id'],)).fetchall()
        self.assertEqual([r[0] for r in rows], [one['event_id'], two['event_id'], three['event_id'], 'evt-4-attempt'])
        self.assertEqual([json.loads(r[1])['facts']['daily_retry']['consecutive_wrong'] for r in rows], [1,2,3,0])
        self.assertEqual(self.send(s, 6, 'A')['outcome'], 'rejected')

    def test_manual_reveal_before_attempt_is_assistance_not_independent_scoring(self):
        s = self.daily()
        reveal = self.send(s, 1, kind='reveal_request')
        self.assertEqual(reveal['data']['content']['answer'], 'A')
        for n in (2, 3):
            r = self.send(s, n)
            self.assertEqual(r['data']['daily_retry'], dict(consecutive_wrong=0, familiarity=None, assessment_event_id=None))
        self.assertTrue(self.send(s, 4, 'A')['data']['correct'])
        self.send(s, 5, kind='finish')
        e = self.service.engine._store().project_session(self.home()['learner'], s['id'])
        self.assertFalse(e['independent_pass'])
        self.assertIsNone(e['objective_result'])
        self.assertEqual(e['help_level'], 'answer')

    def test_hint_breaks_streak_and_reference_is_available_for_paper_first(self):
        s = self.daily()
        self.send(s, 1)
        hint = self.send(s, 2, kind='hint_request', extra={'level': 1})
        self.assertEqual(hint['outcome'], 'accepted')
        self.assertEqual(self.send(s, 3)['data']['daily_retry']['consecutive_wrong'], 0)
        paper = self.invoke('round', {'id': self.home()['round_id']})
        written = next(i for i in paper['items'] if i['question']['ref'] == self.refs[1])
        w = self.invoke('create_session', dict(request_id='daily-paper', item_id=written['id']))
        self.assertTrue(w['daily_practice'])
        request = self.event(w, 'reveal_request', 1, {})
        request['event_id'] = 'paper-reveal'
        self.assertIn('answer', self.invoke('event', request)['data']['content'])

    def test_prior_finished_check_and_free_practice_are_unchanged(self):
        learner = self.home()['learner']
        old = LearningService(self.practice, self.config, catalog=self.catalog)
        s = self.daily(service=old)
        old.submit_event(learner, self.event(s, 'attempt'))
        old.submit_event(learner, self.event(s, 'finish', 2, {}))
        actual = self.invoke('session', {'id': s['id']})
        self.assertEqual(actual['mode'], 'check')
        self.assertNotIn('daily_retry', actual)
        free = self.invoke('create_session', dict(request_id='free', core_ref=self.refs[0]))
        self.assertNotIn('daily_retry', self.send(free, 1)['data'])


class MockLocalModel:
    def __init__(self):
        self.calls = []
        self.output = {'skill_ids': ['S01']}

    def complete_json(self, payload):
        self.calls.append(payload)
        if isinstance(self.output, Exception):
            raise self.output
        return self.output


class DailyAssessmentHTTPTests(unittest.TestCase):
    invoke = fixtures.PracticeBridgeTests.invoke
    home = fixtures.PracticeBridgeTests.home
    event = fixtures.PracticeBridgeTests.event
    daily = DailyRetryTests.daily
    send = DailyRetryTests.send
    call = web_fixtures.PracticeHTTPTests.call
    stop = web_fixtures.PracticeHTTPTests.stop

    def setUp(self):
        web_fixtures.PracticeHTTPTests.setUp(self)
        self.model = MockLocalModel()
        self.service = AuthenticatedLearningService(self.store, self.auth, self.practice, self.config, catalog=self.catalog,
                                                     daily_assessment_model=self.model)
        self.http.service = self.service

    def assess(self, event_id, student=0, **extra):
        return self.call('/api/ict/practice/learning/daily-assessment', {'event_id':event_id, **extra}, login=self.students[student])

    def test_model_called_only_for_owned_eligible_receipt_with_no_private_fields(self):
        s = self.daily()
        one = self.send(s, 1)
        self.assertEqual(self.assess(one['event_id'])[0], 409)
        self.assertEqual(self.model.calls, [])
        two = self.send(s, 2)
        self.assertEqual(self.assess(two['event_id'], student=1)[0], 403)
        self.assertEqual(self.assess(two['event_id'], learner='someone')[0], 400)
        route='/api/ict/practice/learning/daily-assessment'
        self.assertEqual(self.call(route, {'event_id':two['event_id']}, login=self.teacher)[0], 403)
        self.assertEqual(self.call(route, {'event_id':two['event_id']}, login=self.students[0],
                                   headers={'X-Study-Token':'old-token'})[0], 403)
        status, _, raw = self.assess(two['event_id'])
        self.assertEqual(status, 200)
        result = json.loads(raw)
        self.assertEqual(result['state'], 'ready')
        self.assertEqual(result['suggestions'], [dict(skill_id='S01', label='测试知识点')])
        self.assertEqual(json.loads(self.assess(two['event_id'])[2]), result)
        self.assertEqual(len(self.model.calls), 1)
        payload = json.dumps(self.model.calls[0], ensure_ascii=False)
        for private in (self.students[0].account['id'], s['id'], two['event_id'], self.home()['learner'], '相同昵称', 'image_url'):
            self.assertNotIn(private, payload)

    def test_unavailable_model_is_explicit_retriable_and_does_not_change_ack(self):
        s = self.daily()
        self.send(s, 1)
        two = self.send(s, 2)
        self.model.output = AccessError('local_vision_unavailable', 503)
        status, _, raw = self.assess(two['event_id'])
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)['state'], 'unavailable')
        self.assertEqual(self.send(s, 2), two)
        self.service.daily_assessment.model=None
        self.assertEqual(json.loads(self.assess(two['event_id'])[2])['state'], 'unavailable')
        self.service.daily_assessment.model=self.model
        self.model.output = {'skill_ids': ['invented']}
        self.assertEqual(json.loads(self.assess(two['event_id'])[2])['state'], 'unavailable')
        self.model.output = {'skill_ids': ['S01']}
        self.assertEqual(json.loads(self.assess(two['event_id'])[2])['state'], 'ready')
        self.send(s, 3, kind='reveal_request')
        self.assertEqual(self.assess(two['event_id'])[0], 409)
