"""Explicit launch of authenticated practice on an approved, locally staged profile."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3

from content_catalog import ContentCatalog
from learning_config import validate_learning_config
from .daily_bank import DailyBankService
from .identity import AccessError
from .models import digest
from .practice_assessments import PracticeAssessmentService
from .practice_bridge import AuthenticatedLearningService
from .practice_catalog import ReadOnlyPracticeCatalog
from .practice_courses import PracticeCourseService
from .practice_http import PracticeHTTP
from .practice_library import PracticeLibraryService
from .practice_observations import PracticeEvidenceService
from .practice_store import PracticeStore
from .store import _safe_path


def local_source(workspace,name):
    if not isinstance(name,str) or not name or len(name)>240:raise ValueError('invalid_practice_profile_path')
    relative=Path(name)
    if relative.is_absolute() or relative.drive or '..' in relative.parts:raise ValueError('invalid_practice_profile_path')
    return _safe_path(workspace,workspace/relative)[1]


def read_profile(path):
    def pairs(rows):
        values={}
        for k,v in rows:
            if k in values:raise ValueError('duplicate_practice_profile_field')
            values[k]=v
        return values
    def no_nonfinite(_):raise ValueError('invalid_practice_profile_number')
    with path.open('rb') as f:raw=f.read(16385)
    if not 1<=len(raw)<=16384:raise ValueError('invalid_practice_profile_size')
    value=json.loads(raw.decode('utf-8-sig'),object_pairs_hook=pairs,parse_constant=no_nonfinite)
    if (not isinstance(value,dict) or set(value)!={'schema_version','learning','core_root','library_root','library_index','library_index_sha256'}
            or type(value['schema_version']) is not int or value['schema_version']!=1):raise ValueError('invalid_practice_profile')
    return value


class ApprovedIndex(ReadOnlyPracticeCatalog):
    """Read an explicit frozen SQLite index, never WAL or a replaced live file."""
    def __init__(self,*,output,index,approved_sha256):
        digest(approved_sha256);self.approved_stat=self.stamp(index)
        with index.open('rb') as source:actual=hashlib.file_digest(source,'sha256').hexdigest()
        if actual!=approved_sha256 or self.stamp(index)!=self.approved_stat:raise ValueError('approved_library_index_hash_changed')
        if any(index.with_name(index.name+tail).exists() for tail in ('-wal','-journal')):raise ValueError('approved_library_index_must_be_frozen')
        super().__init__(output=output,index=index)

    @staticmethod
    def stamp(path):
        info=path.stat();return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)

    def connect(self):
        try:
            if self.stamp(self.index)!=self.approved_stat:raise AccessError('approved_library_index_hash_changed',503)
            conn=sqlite3.connect(self.index.as_uri()+'?mode=ro&immutable=1',uri=True,timeout=15)
            try:
                if self.stamp(self.index)!=self.approved_stat:raise AccessError('approved_library_index_hash_changed',503)
                conn.row_factory=sqlite3.Row;conn.execute('PRAGMA query_only=ON');return conn
            except BaseException:conn.close();raise
        except (OSError,sqlite3.Error):raise AccessError('practice_catalog_unavailable',503) from None

    def has_usable_card(self):
        with closing(self.connect()) as conn:
            for row in conn.execute("SELECT id FROM questions WHERE pool='practice' AND status='approved' AND eligible=1 ORDER BY id"):
                try:question=self.raw(row['id'])
                except AccessError as e:
                    if e.status>=500:raise
                    continue
                if self.allowed(question):return True
        return False


def activate_practice(runtime,profile_name,*,initialize=False):
    """Only initializes the new sidecar under a separate explicit command flag."""
    store,auth,workflow=runtime.store,runtime.identity,runtime.workflow
    if store.schema_version!=3 or workflow is None:raise ValueError('practice_requires_local_v3')
    root=Path(store.workspace)
    profile=read_profile(local_source(root,str(profile_name)))
    config=validate_learning_config(profile['learning'])
    if not config['enabled'] or config['content_mode']!='pilot':raise ValueError('approved_practice_release_required')
    core=ContentCatalog(local_source(root,profile['core_root']),config['release_id'],content_mode='pilot')
    if (core.catalog!=workflow.catalog.catalog()['catalog'] or core.catalog['scope_id']!=config['scope_id']
            or core.catalog['curriculum_id']!=config['curriculum_id'] or core.catalog['grade']!=config['grade']
            or not core.candidates(config['scope_id'],config['skill_ids'])):
        raise ValueError('practice_course_catalog_unconfirmed')
    reader=ApprovedIndex(output=local_source(root,profile['library_root']),index=local_source(root,profile['library_index']),
                         approved_sha256=profile['library_index_sha256'])
    if not reader.has_usable_card():raise ValueError('approved_practice_library_required')
    # Sources have already passed validation. No anonymous d_/l_ database or
    # collected progress path is ever considered by this assembly.
    sidecar=(PracticeStore.create if initialize else PracticeStore.open)(store)
    model=getattr(workflow.personal_papers,'provider',None)
    learning=AuthenticatedLearningService(store,auth,sidecar,config,catalog=core,daily_assessment_model=model)
    daily_bank=DailyBankService(store,auth,sidecar,provider=model,scope_id=config['scope_id'])
    library=PracticeLibraryService(store,auth,sidecar,reader,clock=auth.clock)
    evidence=PracticeEvidenceService(store,auth,learning,library,clock=auth.clock)
    assessments=PracticeAssessmentService(store,auth,evidence,workflow.knowledge,clock=auth.clock)
    courses=PracticeCourseService(store,auth,evidence,workflow.knowledge,clock=auth.clock)
    return PracticeHTTP(learning,library=library,evidence=evidence,assessments=assessments,courses=courses,daily_bank=daily_bank)
