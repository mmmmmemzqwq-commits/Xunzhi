"""Isolated child process opens ONLY synthetic paths provided by its test fixture."""
import json
from pathlib import Path
import subprocess
import sys

APP=Path(__file__).resolve().parents[1]
CHILD=r'''
import json,sys
from pathlib import Path
from tests.ict_local_fixtures import KEY
from content_catalog import ContentCatalog
from ict_agent.local_store import LocalStore
from ict_agent.identity import IdentityService
from ict_agent.practice_store import PracticeStore
from ict_agent.practice_bridge import AuthenticatedLearningService
from ict_agent.practice_catalog import ReadOnlyPracticeCatalog
from ict_agent.practice_library import PracticeLibraryService
from ict_agent.practice_observations import PracticeEvidenceService
from ict_agent.source_catalog import SourceCatalog
from ict_agent.questions import QuestionService
from ict_agent.papers import PaperService
from ict_agent.tasks import TaskService
from ict_agent.knowledge import KnowledgeService
from ict_agent.practice_courses import PracticeCourseService
p=json.loads(sys.stdin.read());clock=lambda:p['now']
store=LocalStore.open(Path(p['workspace']),db_path=Path(p['db']),key_id=p['key_id'])
auth=IdentityService(store,server_key=KEY,clock=clock);practice=PracticeStore.open(store)
core=ContentCatalog(Path(p['core_root']),p['config']['release_id'],content_mode=p['config']['content_mode'])
learning=AuthenticatedLearningService(store,auth,practice,p['config'],catalog=core)
reader=ReadOnlyPracticeCatalog(output=Path(p['output']),index=Path(p['index']))
library=PracticeLibraryService(store,auth,practice,reader,clock=clock)
evidence=PracticeEvidenceService(store,auth,learning,library,clock=clock)
questions=QuestionService(store,auth,SourceCatalog(Path(p['app_root'])),clock=clock)
papers=PaperService(store,auth,questions,clock=clock);tasks=TaskService(store,auth,papers,clock=clock)
knowledge=KnowledgeService(store,auth,tasks,questions.catalog,clock=clock)
courses=PracticeCourseService(store,auth,evidence,knowledge,clock=clock)
if p['action']=='core_start':
 r=courses.start_session(p['student_token'],p['class_id'],core_ref=p['core_ref'],command_id=p['command_id'])
 out=dict(status=r['status'],source_id=r['source']['id'],context_ref=r['context_ref'])
elif p['action']=='library_sync':
 replay=library.respond(p['student_token'],p['body']);sync=evidence.sync(p['student_token'])
 seen=evidence.teacher_records(p['teacher_token'],p['class_id'],p['learner_id'])['items']
 out=dict(event_ref=replay['event_ref'],current_state=replay['current_class_sharing_state'],imported=sync['imported'],
  teacher_event_ids=[r['source_event_id'] for r in seen],teacher_context_refs=[r['class_context_ref'] for r in seen])
else:raise AssertionError('unknown isolated action')
print(json.dumps(out,ensure_ascii=False))
'''


def cold(test,action,**kw):
    core=test.service.engine._catalog()
    params=dict(action=action,workspace=str(test.store.workspace),db=str(test.store.path),key_id=test.store._key_id,
        now=test.clock.now,core_root=str(core.root),config=test.service.engine.config,output=str(test.output),index=str(test.index),
        app_root=str(APP),student_token=test.token(),teacher_token=test.teacher.token,class_id=test.cl['id'],learner_id=test.sid)
    params.update(kw)
    r=subprocess.run([sys.executable,'-B','-X','utf8','-c',CHILD],input=json.dumps(params),capture_output=True,text=True,encoding='utf-8',cwd=APP,timeout=60)
    test.assertEqual(r.returncode,0,r.stderr)
    return json.loads(r.stdout)
