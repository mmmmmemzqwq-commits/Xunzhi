"""Explicit deployment path with owned synthetic profile, not an implicit old DB open."""
from contextlib import closing
from copy import deepcopy
import hashlib
import http.client
import json
from pathlib import Path
from queue import Queue
import subprocess
import sys
import sqlite3
import tempfile
import threading
import unittest
from urllib.parse import urlsplit

from content_catalog import CHECKS,content_hash
from learning_config import load_learning_config
from library import Library
from ict_agent.run_ict import build_runtime
from ict_agent.store import _hash
from ict_agent.web import make_server
from tests import test_content_catalog as contents
from tests.ict_local_fixtures import PASSWORD

try:
    from ict_agent.practice_runtime import activate_practice
except ModuleNotFoundError as e:
    if e.name!='ict_agent.practice_runtime':raise
    activate_practice=None


class PracticeRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(activate_practice,'Need a real opt-in runtime assembly, not just test wiring')
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name)
        self.runtime=build_runtime(self.root,initialize=True)
        self.runtime.identity.register('launch_student',PASSWORD,'student');self.student=self.runtime.identity.login('launch_student',PASSWORD)
        f=contents.CatalogTests();f.root=self.root/'owned-core';f.root.mkdir()
        f.catalog=deepcopy(self.runtime.workflow.catalog.catalog()['catalog'])
        q=contents.question();q['review']=dict(status='approved',reviewer='SYNTHETIC TEST ONLY',reviewed_at='2026-11-15',
            reason='Only for locally isolated launch',content_hash=content_hash(q),usage_scope='test',checks=dict.fromkeys(CHECKS,True))
        self.ref=f.write([q],mode='pilot')[0]['ref']
        output=self.root/'approved-collection';output.mkdir()
        row=dict(id='SYNTHETIC-BANK',stage='junior',grade=7,question_type='choice',stem='测试题面',
                 options=[dict(id='A',text='正确'),dict(id='B',text='另一项')],answer='A',explanation='不提前透露',
                 review_status='approved',pool='practice',quality_flags=[],sources=[dict(source='synthetic',license='test only')],
                 media=[],knowledge=[],structure_check=dict(version=1,status='verified',issues=[]))
        row['content_hash']=_hash(row);(output/'questions.jsonl').write_text(json.dumps(row,ensure_ascii=False)+'\n',encoding='utf-8')
        self.index=self.root/'approved-index.sqlite3';self.untouched=self.root/'legacy-index-progress.sqlite3'
        Library(output,self.index,self.untouched,demo_pending=False)
        cfg=load_learning_config();cfg.update(enabled=True,content_mode='pilot',scope_id=f.catalog['scope_id'],curriculum_id=f.catalog['curriculum_id'],release_id='r1')
        self.profile=dict(schema_version=1,core_root=f.root.name,library_root=output.name,library_index=self.index.name,
                          library_index_sha256=hashlib.sha256(self.index.read_bytes()).hexdigest(),learning=cfg)
        self.profile_path=self.root/'practice-profile.json';self.write_profile()

    def write_profile(self):self.profile_path.write_text(json.dumps(self.profile,ensure_ascii=False),encoding='utf-8')

    def test_runtime_explicitly_creates_then_reopens_preserving_parent_and_legacy_progress(self):
        before=self.untouched.read_bytes();index_before=hashlib.sha256(self.index.read_bytes()).hexdigest();sidecar=self.root/'practice-v1.sqlite3'
        with self.assertRaises(ValueError):activate_practice(self.runtime,self.profile_path.name)
        self.assertFalse(sidecar.exists())
        first=activate_practice(self.runtime,self.profile_path.name,initialize=True)
        reopen=activate_practice(self.runtime,self.profile_path.name)
        self.assertEqual(reopen.service.practice.instance_id,first.service.practice.instance_id)
        s=make_server(self.runtime.store,self.runtime.identity,self.runtime.classes,self.runtime.records,workflow=self.runtime.workflow,practice=reopen)
        t=threading.Thread(target=s.serve_forever,daemon=True);t.start()
        self.addCleanup(s.server_close);self.addCleanup(t.join,3);self.addCleanup(s.shutdown)
        def get(path):
            with closing(http.client.HTTPConnection('127.0.0.1',s.server_port,timeout=10)) as c:
                c.request('GET',path,headers={'Cookie':'ict_session='+self.student.token});response=c.getresponse();return response.status,response.read()
        status,html=get('/ict');self.assertEqual(status,200);self.assertIn(b'/ict/practice.js',html)
        status,home=get('/api/ict/practice/learning/home');self.assertEqual(status,200)
        self.assertEqual(json.loads(home)['authenticated_identity']['account_id'],self.student.account['id'])
        self.assertEqual(self.untouched.read_bytes(),before)
        self.assertEqual(hashlib.sha256(self.index.read_bytes()).hexdigest(),index_before)

    def test_bad_or_unapproved_profile_never_initializes_sidecar(self):
        self.profile['learning']['content_mode']='preview';self.write_profile()
        with self.assertRaises(ValueError):activate_practice(self.runtime,self.profile_path.name,initialize=True)
        self.assertFalse((self.root/'practice-v1.sqlite3').exists())
        self.profile['learning']['content_mode']='pilot';self.profile['core_root']='../not-a-local-profile-source';self.write_profile()
        with self.assertRaises(ValueError):activate_practice(self.runtime,self.profile_path.name,initialize=True)
        self.assertFalse((self.root/'practice-v1.sqlite3').exists())

    def test_real_operator_command_wires_both_profiles_and_can_restart_without_sidecar_recreation(self):
        def launch(*flags):
            argv=[sys.executable,'-B','-X','utf8','-m','ict_agent.run_ict','--workspace',str(self.root),'--port','0',*flags]
            p=subprocess.Popen(argv,cwd=Path(__file__).resolve().parents[1],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                   text=True,encoding='utf-8',creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            def close():
                if p.poll() is None:p.terminate()
                p.wait(timeout=10);p.stdout.close()
            self.addCleanup(close)
            line=Queue();reader=threading.Thread(target=lambda:line.put(p.stdout.readline()),daemon=True);reader.start()
            msg=line.get(timeout=15);reader.join(2);self.assertTrue(msg.startswith('ICT_LOCAL '),msg)
            port=urlsplit(json.loads(msg[10:])['url']).port;return port,close
        def get(p,path):
            with closing(http.client.HTTPConnection('127.0.0.1',p,timeout=10)) as c:
                c.request('GET',path,headers={'Cookie':'ict_session='+self.student.token});r=c.getresponse();return r.status,r.read()
        port,close=launch('--practice-profile',self.profile_path.name,'--initialize-practice','--legacy-recovery')
        status,html=get(port,'/ict');self.assertEqual(status,200);self.assertIn(b'/ict/practice.js',html);self.assertIn(b'/ict/legacy-recovery.js',html)
        self.assertEqual(get(port,'/api/ict/practice/recovery/history')[0],200)
        status,body=get(port,'/api/ict/practice/learning/home');self.assertEqual(status,200)
        before=json.loads(body)['authenticated_identity'];close()
        newport,_=launch('--practice-profile',self.profile_path.name,'--legacy-recovery');status,body=get(newport,'/api/ict/practice/learning/home')
        self.assertEqual(status,200);self.assertEqual(json.loads(body)['authenticated_identity'],before)

    def test_approved_index_label_is_not_a_substitute_for_a_real_usable_card(self):
        with closing(sqlite3.connect(self.index)) as c:
            raw=c.execute('SELECT payload FROM questions').fetchone()[0];q=json.loads(raw)
            q['media']=[{'role':'question','path':'assets/'+'f'*64+'.png'}]
            c.execute('UPDATE questions SET payload=?',(json.dumps(q),));c.commit()
        with self.assertRaisesRegex(ValueError,'approved_library_index_hash_changed'):
            activate_practice(self.runtime,self.profile_path.name,initialize=True)
        self.profile['library_index_sha256']=hashlib.sha256(self.index.read_bytes()).hexdigest();self.write_profile()
        with self.assertRaisesRegex(ValueError,'approved_practice_library_required'):
            activate_practice(self.runtime,self.profile_path.name,initialize=True)
        self.assertFalse((self.root/'practice-v1.sqlite3').exists())
