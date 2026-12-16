"""Frozen nonce + account/source-version order, never server arrival as first intent."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import unittest

from tests import test_ict_practice_library as lib_fixtures
from tests import test_ict_practice_library_http as http_fixtures
from ict_agent.identity import AccessError
from ict_agent.store import _hash

try:
    from ict_agent.practice_library import PracticeSequenceError
except ImportError:PracticeSequenceError=None


class OrderedPracticeTests(unittest.TestCase):
    source=lib_fixtures.PracticeLibraryTests.source
    token=lib_fixtures.PracticeLibraryTests.token
    question=lib_fixtures.PracticeLibraryTests.question
    records=lib_fixtures.PracticeLibraryTests.records
    write_sources=lib_fixtures.PracticeLibraryTests.write_sources
    artifact_events=lib_fixtures.PracticeLibraryTests.artifact_events

    def setUp(self):
        self.assertIsNotNone(PracticeSequenceError,'Ordered practice must reject gaps before changing first answer')
        lib_fixtures.PracticeLibraryTests.setUp(self)

    def intent(self,seq,event_id,answer='B',**extra):
        return dict(event_id=event_id,source_ref=self.source(),client_seq=seq,action='check',answer=answer,**extra)

    def test_gap_then_original_sequence_keeps_first_answer_and_replay_identity(self):
        first=self.intent(1,'first');second=self.intent(2,'second','A')
        with self.assertRaises(PracticeSequenceError) as error:self.lib.respond(self.token(),second)
        self.assertEqual(error.exception.expected_client_seq,1);self.assertEqual(self.artifact_events(),0)
        one=self.lib.respond(self.token(),first);self.lib.respond(self.token(),second)
        self.assertEqual(self.lib.respond(self.token(),first),one)
        q=self.question();self.assertEqual(q['progress']['first_answer'],'B');self.assertEqual(q['next_client_seq'],3)
        self.assertEqual([r['client_seq'] for r in reversed(self.records()['items'])],[1,2])
        self.assertEqual(one['client_seq'],1);self.assertEqual(one['source_ref'],self.source())
        self.assertEqual(one['authenticated_identity'],q['authenticated_identity'])

    def test_two_distinct_nonces_cannot_occupy_the_same_source_sequence(self):
        requests=[self.intent(1,'device-a'),self.intent(1,'device-b','A')]
        def run(request):
            try:return self.lib.respond(self.token(),request)
            except PracticeSequenceError as error:return error
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(run,requests))
        self.assertEqual(sum(isinstance(r,dict) for r in results),1)
        self.assertEqual(sum(isinstance(r,PracticeSequenceError) for r in results),1)
        self.assertEqual(self.artifact_events(),1)
        accepted=next(r for r in results if isinstance(r,dict));source=next(r for r in requests if r['event_id']==accepted['event_id'])
        self.assertEqual(self.question()['progress']['first_answer'],source['answer'])

    def test_changed_sequence_is_nonce_conflict_and_invalid_types_never_consume(self):
        first=self.intent(1,'nonce');self.lib.respond(self.token(),first)
        with self.assertRaises(AccessError) as e:self.lib.respond(self.token(),dict(first,client_seq=2))
        self.assertEqual(e.exception.status,409)
        for seq in (True,0,-1,'2',None,2**31):
            with self.assertRaises(AccessError):self.lib.respond(self.token(),self.intent(seq,'invalid-'+str(seq)))
        missing=self.intent(2,'missing');missing.pop('client_seq')
        with self.assertRaises(AccessError):self.lib.respond(self.token(),missing)
        self.assertEqual(self.artifact_events(),1);self.assertEqual(self.question()['next_client_seq'],2)

    def test_new_source_version_resets_sequence_without_rebinding_old_intent(self):
        first=self.intent(1,'v1');old_second=self.intent(2,'old-pending','A');self.lib.respond(self.token(),first)
        self.rows[0]['stem']+=' 新版本';self.rows[0]['content_hash']=_hash(self.rows[0]);self.write_sources()
        self.assertEqual(self.question()['next_client_seq'],1)
        with self.assertRaises(AccessError):self.lib.respond(self.token(),old_second)
        self.lib.respond(self.token(),self.intent(1,'v2','A'))
        self.assertEqual(self.artifact_events(),2)
        rows=self.records()['items'];self.assertEqual([r['client_seq'] for r in rows],[1,1])
        self.assertNotEqual(rows[0]['source_ref'],rows[1]['source_ref'])

    def test_client_clock_is_retained_but_cannot_override_trusted_receipt_time(self):
        stamp='2001-01-01T01:02:03.000Z'
        self.lib.respond(self.token(),self.intent(1,'delayed',occurred_at=stamp))
        record=self.records()['items'][0]
        self.assertEqual(record['client_occurred_at'],stamp);self.assertEqual(record['received_at'],self.clock.now)
        self.assertEqual(record['activity_time_basis'],'server_received')
        self.assertIsNone(record['facts']['independent'])
        for stamp in ('tomorrow','2026-02-31T00:00:00Z','2026-01-01T00:00:00',None):
            with self.assertRaises(AccessError):self.lib.respond(self.token(),self.intent(2,'bad-clock',occurred_at=stamp))

    def test_withdrawn_ack_still_identifies_original_sequence_and_actor(self):
        request=dict(event_id='revealed',source_ref=self.source(),client_seq=1,action='reveal')
        original=self.lib.respond(self.token(),request)
        self.rows[0]['review_status']='pending';self.write_sources()
        replay=self.lib.respond(self.token(),request)
        for field in ('client_seq','event_id','event_ref','source_ref','authenticated_identity'):
            self.assertEqual(replay[field],original[field])
        self.assertEqual(replay['delivery_state'],'unavailable');self.assertNotIn('answer',replay)
        self.assertEqual(self.artifact_events(),1)


class OrderedPracticeHTTPTests(unittest.TestCase):
    source=http_fixtures.PracticeLibraryHTTPTests.source
    write_sources=http_fixtures.PracticeLibraryHTTPTests.write_sources
    token=http_fixtures.PracticeLibraryHTTPTests.token
    artifact_events=http_fixtures.PracticeLibraryHTTPTests.artifact_events
    call=http_fixtures.PracticeLibraryHTTPTests.call
    stop=http_fixtures.PracticeLibraryHTTPTests.stop

    def setUp(self):
        self.assertIsNotNone(PracticeSequenceError,'HTTP must return a typed unconsumed sequence conflict')
        http_fixtures.PracticeLibraryHTTPTests.setUp(self)

    def test_http_gap_is_typed_unconsumed_and_original_order_can_retry(self):
        path=self.prefix+'respond'
        second=dict(event_id='gap',source_ref=self.source(),client_seq=2,action='check',answer='A')
        status,_,raw=self.call(path,second,login=self.students[0]);self.assertEqual(status,409)
        conflict=json.loads(raw);self.assertEqual(conflict['expected_client_seq'],1)
        self.assertFalse(conflict['sequence_consumed']);self.assertFalse(conflict['acknowledged'])
        first=dict(second,event_id='actual-first',client_seq=1,answer='B')
        self.assertEqual(self.call(path,first,login=self.students[0])[0],200)
        self.assertEqual(self.call(path,second,login=self.students[0])[0],200)
        self.assertEqual(self.artifact_events(),2)
