"""Selection audit is neither an original submitted attempt nor a teacher grade."""
from copy import deepcopy
import json
import unittest
from ict_agent.identity import AccessError
from tests import test_ict_practice_courses as fixtures

try:
    from ict_agent.practice_selections import PracticeSelectionService
except ModuleNotFoundError:PracticeSelectionService=None


class PracticeSelectionTests(unittest.TestCase):
    token=fixtures.PracticeCourseTests.token
    errors=fixtures.PracticeCourseTests.errors

    def setUp(self):
        self.assertIsNotNone(PracticeSelectionService,'Core selection/change must have its own real backend audit, not a fabricated legacy attempt')
        fixtures.PracticeCourseTests.setUp(self)
        self.selections=PracticeSelectionService(self.evidence,clock=self.clock)

    def session(self,shared=False):
        if shared:return self.courses.start_session(self.token(),self.cl['id'],core_ref=self.course_refs[0],command_id='selection-shared-source')['source']
        return self.service.invoke(self.token(),'create_session',{'core_ref':self.course_refs[0],'request_id':'selection-private-source'})

    def selection(self,s,seq=1,answer='B',event=None):
        return dict(event_id=event or 'selection-'+str(seq),session_id=s['id'],question_ref=s['question_ref'],client_seq=seq,answer=answer,occurred_at='2026-11-15T00:00:00Z')

    def legacy(self):
        with self.practice.db() as c:return [tuple(r) for r in c.execute('SELECT event_id,client_seq,kind,payload_json FROM l_events ORDER BY server_seq')]

    def teacher_history(self,s):
        return self.selections.teacher_history(self.teacher.token,self.cl['id'],self.sid,s['id'])['items']

    def test_selections_preserve_A_then_B_without_submitting_or_grading_or_changing_legacy_sequence(self):
        s=self.session();first=self.selections.respond(self.token(),self.selection(s,1,'A'));second=self.selections.respond(self.token(),self.selection(s,2,'B'))
        self.assertEqual(first['protocol'],'ict-core-selection-v1');self.assertTrue(first['selection_only']);self.assertEqual(second['next_client_seq'],3)
        history=self.selections.history(self.token(),s['id']);self.assertEqual(history['next_client_seq'],3)
        self.assertEqual([r['input'] for r in history['items']],[{'action':'draft','answer':'A'},{'action':'draft','answer':'B'}])
        self.assertTrue(all(r['legacy_client_seq_at_receipt']==0 for r in history['items']))
        self.assertEqual(self.legacy(),[]);self.assertEqual(self.errors(),[]);self.assertEqual(self.teacher_history(s),[])
        current=self.service.invoke(self.token(),'session',{'id':s['id']});self.assertFalse(current['progress']['has_attempt']);self.assertEqual(current['last_client_seq'],0)
        for name in ('answer','explanation','grading','correct','score'):self.assertNotIn(name,first)

    def test_unknown_ack_replay_and_reopen_reuse_exact_event_without_replacing_first_submission(self):
        s=self.session();request=self.selection(s);ack=self.selections.respond(self.token(),request)
        real=dict(event_id='actual-original-answer',session_id=s['id'],client_seq=1,kind='attempt',payload={'answer':'A'},occurred_at='2026-11-15T00:00:00Z')
        self.service.invoke(self.token(),'event',real);before=self.legacy()
        reopened=PracticeSelectionService(self.evidence,clock=self.clock);self.assertEqual(reopened.respond(self.token(),request),ack)
        self.assertEqual(self.legacy(),before);self.assertEqual(len(reopened.history(self.token(),s['id'])['items']),1)
        changed={**request,'answer':'A'}
        with self.assertRaises(AccessError) as error:reopened.respond(self.token(),changed)
        self.assertEqual(error.exception.status,409)

    def test_own_sequence_gap_conflict_keeps_original_and_does_not_consume_engine_sequence(self):
        s=self.session();self.selections.respond(self.token(),self.selection(s))
        with self.assertRaises(AccessError) as error:self.selections.respond(self.token(),self.selection(s,3))
        self.assertEqual(error.exception.status,409);self.assertEqual(error.exception.expected_client_seq,2)
        self.selections.respond(self.token(),self.selection(s,2,'A'));self.assertEqual(self.legacy(),[])

    def test_wrong_owner_role_and_source_version_never_write_or_disclose_selection(self):
        s=self.session();self.selections.respond(self.token(),self.selection(s))
        for login in (self.students[1],self.teacher):
            with self.subTest(actor=login.account['id']):
                with self.assertRaises(AccessError):self.selections.respond(login.token,self.selection(s,2))
                with self.assertRaises(AccessError):self.selections.history(login.token,s['id'])
        wrong=self.selection(s,2);wrong['question_ref']={**wrong['question_ref'],'content_hash':'0'*64}
        with self.assertRaises(AccessError):self.selections.respond(self.token(),wrong)
        self.assertEqual(len(self.selections.history(self.token(),s['id'])['items']),1);self.assertEqual(self.legacy(),[])

    def test_strict_payload_rejects_forged_actor_grading_type_and_naive_time(self):
        s=self.session()
        bad=[{**self.selection(s),'learner_id':self.sid},{**self.selection(s),'correct':True},
             {**self.selection(s),'client_seq':True},{**self.selection(s),'answer':'Z'},
             {**self.selection(s),'occurred_at':'2026-11-15T00:00:00'},
             {**self.selection(s),'question_ref':{**s['question_ref'],'namespace':'collected'}}]
        for request in bad:
            with self.subTest(request=request):
                with self.assertRaises(AccessError):self.selections.respond(self.token(),request)
        self.assertEqual(self.selections.history(self.token(),s['id'])['items'],[])

    def test_closed_source_rejects_new_selection_but_preserves_original_receipt_and_history(self):
        s=self.session();request=self.selection(s);ack=self.selections.respond(self.token(),request)
        for seq,kind,payload in ((1,'attempt',{'answer':'B'}),(2,'finish',{})):
            self.service.invoke(self.token(),'event',dict(event_id='selection-real-'+kind,session_id=s['id'],client_seq=seq,kind=kind,payload=payload,occurred_at='2026-11-15T00:00:00Z'))
        before=self.legacy();self.assertEqual(self.selections.respond(self.token(),request),ack)
        with self.assertRaises(AccessError):self.selections.respond(self.token(),self.selection(s,2,'A'))
        self.assertEqual(self.legacy(),before);self.assertEqual(len(self.selections.history(self.token(),s['id'])['items']),1)

    def test_disabled_source_keeps_original_content_free_ack_but_blocks_new_selection(self):
        s=self.session();request=self.selection(s);ack=self.selections.respond(self.token(),request)
        self.service.engine.config['enabled']=False
        self.assertEqual(self.selections.respond(self.token(),request),ack)
        with self.assertRaises(AccessError):self.selections.respond(self.token(),self.selection(s,2,'A'))
        self.assertEqual(self.legacy(),[]);self.assertEqual(len(self.selections.history(self.token(),s['id'])['items']),1)

    def test_original_creation_context_shares_only_raw_selection_and_current_binding(self):
        s=self.session(shared=True);self.selections.respond(self.token(),self.selection(s));rows=self.teacher_history(s)
        self.assertEqual([r['input'] for r in rows],[{'action':'draft','answer':'B'}]);self.assertEqual(rows[0]['assessment_state'],'selection_only_not_submitted')
        self.assertEqual(self.errors(),[]);self.assertEqual(self.legacy(),[])
        self.classes.leave(self.token(),self.cl['id'],command_id='selection-leave')
        with self.assertRaises(AccessError):self.teacher_history(s)


for _name,_fn in vars(fixtures.PracticeCourseTests).items():
    if callable(_fn) and not _name.startswith('test_') and not _name.startswith('__') and _name not in PracticeSelectionTests.__dict__:
        setattr(PracticeSelectionTests,_name,_fn)
