"""Authenticated immutable library events over isolated approved source fixtures."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sqlite3
import struct
import threading
import unittest
import zlib

from library import Library
from ict_agent.identity import AccessError
from ict_agent.models import ArtifactRef
from ict_agent.store import _hash
from tests import test_ict_practice_bridge as fixtures

try:
    from ict_agent.practice_catalog import ReadOnlyPracticeCatalog
    from ict_agent.practice_library import PracticeLibraryService
except ModuleNotFoundError:
    ReadOnlyPracticeCatalog=PracticeLibraryService=None


class PracticeLibraryTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(ReadOnlyPracticeCatalog,'Existing library index needs a truly read-only adapter')
        self.assertIsNotNone(PracticeLibraryService,'Library actions need immutable authenticated receipts')
        fixtures.PracticeBridgeTests.setUp(self)
        self.output=self.root/'collected';self.output.mkdir();(self.output/'assets').mkdir()
        def image(color):
            def chunk(t,b):return struct.pack('!I',len(b))+t+b+struct.pack('!I',zlib.crc32(t+b)&0xffffffff)
            raw=b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('!IIBBBBB',1,1,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(b'\0'+bytes(color)))+chunk(b'IEND',b'')
            sha=hashlib.sha256(raw).hexdigest();(self.output/'assets'/(sha+'.png')).write_bytes(raw)
            return 'assets/'+sha+'.png'
        self.public_image=image((22,100,70));self.private_image=image((190,100,70))
        base=dict(id='Q-one',stage='junior',grade=7,question_type='choice',stem='计算 $1+1$ 的结果',
            options=[dict(id='A',text='$2$'),dict(id='B',text='$3$')],answer='A',explanation='仅揭晓后提供的解析。',
            quality_flags=[],pool='practice',review_status='approved',sources=[dict(source='test',homepage='https://example.org',license='synthetic test')],
            media=[dict(path=self.public_image,role='question'),dict(path=self.private_image,role='solution')],knowledge=['未确认的分数标签'],
            structure_check=dict(version=1,status='verified',issues=[]))
        base['content_hash']=_hash(base)
        multi={**deepcopy(base),'id':'Q-multiple','question_type':'multiple_choice','answer':'AB'};multi['content_hash']=_hash(multi)
        written={**deepcopy(base),'id':'Q-written','question_type':'written','options':[],'answer':'纸面参考解法'};written['content_hash']=_hash(written)
        self.rows=[base,multi,written,{**deepcopy(base),'id':'Q-hold','pool':'holdout'},
                   {**deepcopy(base),'id':'Q-pending','review_status':'pending'}]
        self.index=self.root/'collected.sqlite3';self.legacy_progress=self.root/'old-library-progress.sqlite3'
        self.write_sources()
        self.reader=ReadOnlyPracticeCatalog(output=self.output,index=self.index)
        self.lib=PracticeLibraryService(self.store,self.auth,self.practice,self.reader,clock=self.clock)
        self.intent_sequences={};self.intent_lock=threading.Lock()

    def write_sources(self):
        (self.output/'questions.jsonl').write_text(''.join(json.dumps(q,ensure_ascii=False)+'\n' for q in self.rows),'utf-8')
        self.builder=Library(self.output,self.index,self.legacy_progress,demo_pending=False)

    def token(self,i=0):return self.students[i].token
    def source(self,index=0):return dict(namespace='collected',question_id=self.rows[index]['id'],content_hash=self.rows[index]['content_hash'])
    def send(self,action,event_id,*,index=0,student=0,**payload):
        with self.intent_lock:
            key=(student,event_id)
            if key not in self.intent_sequences:
                self.intent_sequences[key]=self.lib.question(self.token(student),self.rows[index]['id'])['next_client_seq']
            sequence=self.intent_sequences[key]
        return self.lib.respond(self.token(student),dict(event_id=event_id,source_ref=self.source(index),client_seq=sequence,action=action,**payload))
    def question(self,index=0,student=0):return self.lib.question(self.token(student),self.rows[index]['id'])
    def records(self,student=0,**kwargs):return self.lib.history(self.token(student),**kwargs)
    def artifact_events(self):
        with self.store._connection() as c:
            return c.execute("SELECT count(*) FROM ict_revisions WHERE kind='run' AND json_extract(payload_json,'$.type')='practice_library_event'").fetchone()[0]

    def test_reader_never_initializes_syncs_or_writes_old_progress_and_missing_index_stays_missing(self):
        before=(self.index.read_bytes(),self.legacy_progress.read_bytes())
        ReadOnlyPracticeCatalog(output=self.output,index=self.index).stats()
        with self.assertRaises(AccessError):self.reader.sync()
        missing=self.root/'absent.sqlite3'
        with self.assertRaises(AccessError):ReadOnlyPracticeCatalog(output=self.output,index=missing)
        self.assertFalse(missing.exists())
        self.send('check','new-check',answer='A')
        self.assertEqual(before,(self.index.read_bytes(),self.legacy_progress.read_bytes()))

    def test_search_and_question_are_approved_practice_only_without_answer_or_solution_media(self):
        found=self.lib.search(self.token(),{})
        self.assertEqual(found['total'],3)
        raw=json.dumps(found,ensure_ascii=False)
        self.assertNotIn(self.private_image,raw);self.assertNotIn('explanation',raw)
        q=self.question();self.assertNotIn('answer',q);self.assertNotIn('explanation',q)
        self.assertEqual([m['path'] for m in q['media']],[self.public_image])
        for qid in ('Q-hold','Q-pending'):
            with self.assertRaises(AccessError):self.lib.question(self.token(),qid)
        with self.assertRaises(AccessError):self.lib.search(self.token(),{'scope':'all'})
        self.assertEqual(self.artifact_events(),0)
        self.assertEqual(q['knowledge'],['未确认的分数标签'])
        self.assertEqual(q['mapping_state'],'unconfirmed')

    def test_anonymous_teacher_and_other_account_cannot_access_owner_progress(self):
        self.send('check','private-first',answer='B')
        for token in ('a'*32,self.teacher.token):
            with self.assertRaises(AccessError):self.lib.question(token,'Q-one')
        self.assertIsNone(self.question(student=1)['progress'])
        self.assertEqual(self.records(1)['items'],[])
        self.auth.logout(self.token())
        with self.assertRaises(AccessError):self.records()

    def test_first_check_correction_replay_and_nonce_conflict_keep_raw_original(self):
        first=self.send('check','first',answer='B');self.assertFalse(first['correct'])
        self.assertEqual(first,self.send('check','first',answer='B'))
        with self.assertRaises(AccessError) as e:self.send('check','first',answer='A')
        self.assertEqual(e.exception.status,409)
        self.send('check','correction',answer='A')
        progress=self.question()['progress'];self.assertEqual(progress['first_answer'],'B');self.assertEqual(progress['answer'],'A')
        self.assertTrue(progress['correct']);self.assertEqual(self.artifact_events(),2)
        records=self.records()['items'];self.assertEqual(len(records),2)
        original=next(r for r in records if r['event_id']=='first')
        self.assertEqual(original['input'],dict(action='check',answer='B'))
        self.assertFalse(original['facts']['help_before_action'])
        self.assertEqual(original['source_ref'],self.source())
        self.assertEqual(original['practice_instance_id'],self.practice.instance_id)
        self.assertEqual(original['received_at'],self.clock.now)

    def test_draft_is_not_first_answer_and_multi_order_is_preserved(self):
        self.send('draft','draft',index=1,answer='A')
        p=self.question(1)['progress'];self.assertIsNone(p['first_answer']);self.assertIsNone(p['correct'])
        self.assertTrue(self.send('check','multi-check',index=1,answer='BA')['correct'])
        self.assertEqual(self.question(1)['progress']['first_answer'],'BA')
        with self.assertRaises(AccessError):self.send('check','duplicates',index=1,answer='AA')

    def test_reveal_and_self_ratings_are_separate_not_an_independent_grade_or_points(self):
        with self.assertRaises(AccessError):self.send('rate','too-early',index=2,rating='all_correct')
        self.send('paper_attempt','paper',index=2)
        result=self.send('reveal','answer',index=2);self.assertEqual(result['answer'],'纸面参考解法')
        self.send('rate','self-one',index=2,rating='all_correct')
        self.send('rate','self-revise',index=2,rating='partial')
        p=self.question(2)['progress'];self.assertIsNone(p['correct']);self.assertEqual(p['rating'],'partial')
        rows=self.records()['items'];self.assertEqual(len(rows),4)
        rated=next(r for r in rows if r['event_id']=='self-one')
        self.assertTrue(rated['facts']['help_before_action']);self.assertIsNone(rated['facts']['grading']['correct'])
        with self.store._connection() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM ict_revisions WHERE kind IN ('point_entry','progress','grading')").fetchone()[0],0)

    def test_help_before_checked_answer_is_preserved(self):
        self.send('reveal','help')
        self.send('check','after-help',answer='A')
        record=next(r for r in self.records()['items'] if r['event_id']=='after-help')
        self.assertTrue(record['facts']['help_before_action'])
        self.assertTrue(record['facts']['grading']['correct'])
        self.assertFalse(record['facts']['independent'])

    def test_old_version_stale_requests_are_rejected_but_old_answers_are_retained(self):
        old=self.source();self.send('check','v1',answer='B')
        self.rows[0]['stem']+=' 新版';self.rows[0]['content_hash']=_hash(self.rows[0]);self.write_sources()
        self.assertIsNone(self.question()['progress'])
        with self.assertRaises(AccessError):self.lib.respond(self.token(),dict(event_id='stale',source_ref=old,client_seq=2,action='check',answer='A'))
        self.send('check','v2',answer='A')
        rows=self.records()['items'];self.assertEqual({r['source_ref']['content_hash'] for r in rows},{old['content_hash'],self.source()['content_hash']})
        self.assertEqual(next(r for r in rows if r['event_id']=='v1')['input']['answer'],'B')

    def test_same_advertised_version_cannot_silently_change_snapshot_or_regrade(self):
        self.send('check','before',answer='B')
        self.rows[0]['explanation']='相同hash伪装的新正文';self.write_sources()
        with self.assertRaises(AccessError) as e:self.send('check','after',answer='A')
        self.assertEqual(e.exception.status,409);self.assertEqual(self.artifact_events(),1)

    def test_withdrawn_source_replay_acknowledges_original_without_redelivering_answer(self):
        original=self.send('reveal','delivered')
        self.rows[0]['review_status']='pending';self.write_sources()
        replay=self.send('reveal','delivered')
        self.assertTrue(replay['acknowledged']);self.assertEqual(replay['event_ref'],original['event_ref'])
        self.assertEqual(replay['delivery_state'],'unavailable')
        self.assertNotIn('answer',replay);self.assertNotIn('explanation',replay)
        self.assertEqual(self.artifact_events(),1)

    def test_content_warning_records_reference_comparison_not_confirmed_correctness(self):
        warning=dict(schema_version=1,notices=[dict(id='Q-one',content_hash=self.source()['content_hash'],reason='参考答案需要人工确认')])
        (self.output/'content_notices.json').write_text(json.dumps(warning,ensure_ascii=False),'utf-8')
        result=self.send('check','needs-review',answer='A')
        self.assertIsNone(result['correct']);self.assertTrue(result['reference_match'])
        self.assertEqual(result['grading_state'],'needs_review')
        row=self.records()['items'][0];self.assertIsNone(row['facts']['grading']['correct'])
        self.assertEqual(row['facts']['grading']['status'],'needs_review')

    def test_solution_image_requires_actual_reveal_and_exact_current_asset_hash(self):
        raw,mime=self.lib.media(self.token(),self.source(),self.public_image)
        self.assertEqual(mime,'image/png');self.assertTrue(raw.startswith(b'\x89PNG'))
        with self.assertRaises(AccessError):self.lib.media(self.token(),self.source(),self.private_image)
        self.send('reveal','image-help')
        self.assertTrue(self.lib.media(self.token(),self.source(),self.private_image)[0].startswith(b'\x89PNG'))
        with self.assertRaises(AccessError):self.lib.media(self.token(1),self.source(),self.private_image)
        (self.output/self.public_image).write_bytes(b'corrupted')
        with self.assertRaises(AccessError):self.lib.media(self.token(),self.source(),self.public_image)

    def test_concurrent_same_nonce_records_once_and_other_account_has_distinct_namespace(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            results=list(pool.map(lambda _:self.send('check','same',answer='B'),range(4)))
        self.assertTrue(all(r==results[0] for r in results));self.assertEqual(self.artifact_events(),1)
        other=self.send('check','same',student=1,answer='A')
        self.assertNotEqual(other['event_ref'],results[0]['event_ref']);self.assertEqual(self.artifact_events(),2)

    def test_history_is_paginated_without_overwriting_or_cross_account_rows(self):
        for i in range(5):self.send('draft','draft-'+str(i),index=1,answer='A' if i%2 else 'AB')
        page=self.records(limit=2);self.assertEqual(len(page['items']),2);self.assertIsNotNone(page['next_cursor'])
        page2=self.records(limit=2,before=page['next_cursor']);page3=self.records(limit=2,before=page2['next_cursor'])
        ids=[r['event_id'] for p in (page,page2,page3) for r in p['items']]
        self.assertEqual(len(set(ids)),5);self.assertIsNone(page3['next_cursor'])
        self.assertEqual(self.records(1,limit=2,before=page['next_cursor'])['items'],[])

    def test_client_fields_cannot_inject_grade_mastery_or_another_learner(self):
        for extra in [dict(learner='a'*32),dict(correct=True),dict(points=100),dict(skills=['S01'])]:
            with self.assertRaises(AccessError):self.lib.respond(self.token(),dict(event_id='injected',source_ref=self.source(),client_seq=1,action='check',answer='A',**extra))
        self.assertEqual(self.artifact_events(),0)

    def test_invalid_rating_and_cursor_types_are_domain_errors_not_server_exceptions(self):
        self.send('reveal','rating-source')
        for value in ([],{},True,None):
            try:self.send('rate','bad-rating',rating=value)
            except Exception as exc:self.assertIsInstance(exc,AccessError)
            else:self.fail('Invalid rating accepted')
        for value in (True,-1,'2',2**80):
            try:self.records(before=value)
            except Exception as exc:self.assertIsInstance(exc,AccessError)
            else:self.fail('Invalid cursor accepted')

    def test_malformed_source_media_and_forged_holdout_eligibility_do_not_leak_or_crash(self):
        with closing(sqlite3.connect(self.index)) as c,c:
            c.execute("UPDATE questions SET eligible=1 WHERE id='Q-hold'")
        self.assertEqual(self.lib.search(self.token(),{})['total'],3)
        broken=deepcopy(self.rows[0]);broken['media']=['not-a-media-object']
        with closing(sqlite3.connect(self.index)) as c,c:c.execute("UPDATE questions SET payload=? WHERE id='Q-one'",(json.dumps(broken),))
        try:self.question()
        except Exception as exc:self.assertIsInstance(exc,AccessError)
        else:self.fail('Malformed source was presented as usable practice')

    def test_review_notice_change_withholds_old_delivery_until_explicit_new_reveal(self):
        self.send('reveal','old-help')
        warning=dict(schema_version=1,notices=[dict(id='Q-one',content_hash=self.source()['content_hash'],reason='新增人工复核提醒')])
        (self.output/'content_notices.json').write_text(json.dumps(warning,ensure_ascii=False),'utf-8')
        self.assertFalse(self.question()['progress']['revealed'])
        self.assertEqual(self.send('reveal','old-help')['delivery_state'],'unavailable')
        renewed=self.send('reveal','new-help');self.assertIn('content_notice',renewed)
        self.assertTrue(self.question()['progress']['revealed'])
        self.assertEqual(self.artifact_events(),2)

    def test_cold_reopen_keeps_same_account_event_receipt_and_snapshot(self):
        from ict_agent.identity import IdentityService
        from ict_agent.local_store import LocalStore
        from ict_agent.practice_store import PracticeStore
        original=self.send('check','cold-event',answer='B')
        store=LocalStore.open(self.root,db_path=self.store.path,key_id=self.store._key_id)
        auth=IdentityService(store,server_key=fixtures.KEY,clock=self.clock)
        self.lib=PracticeLibraryService(store,auth,PracticeStore.open(store),self.reader,clock=self.clock)
        self.assertEqual(self.send('check','cold-event',answer='B'),original)
        self.assertEqual(self.question()['progress']['first_answer'],'B')
        self.assertEqual(self.artifact_events(),1)
