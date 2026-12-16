"""Explicit fixture-only version store. Never opens or migrates an old project DB."""
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import time
import uuid

from .models import ArtifactRef, identifier

KINDS=frozenset({'question','skill','skill_mapping','paper','answer_key','rubric','submission',
                 'attempt','grading','diagnosis','review','policy','scope','run','step',
                 'approval','export','notification','goal','media','explanation','daily_plan','progress','teacher_report',
                 'question_source','grading_rule','task','scan',
                 'point_policy','point_roster','point_adjustment','point_entry',
                 'point_rule','point_source','point_claim','point_evaluation','point_observation',
                 'point_reward','point_redemption','classroom_session'})


class StoreError(ValueError): pass


def _json(value):
    def check(v,depth=0):
        if depth>32: raise StoreError('payload_depth')
        if isinstance(v,dict):
            if not all(isinstance(k,str) for k in v): raise StoreError('payload_keys')
            for c in v.values(): check(c,depth+1)
        elif isinstance(v,list):
            for c in v: check(c,depth+1)
    check(value)
    try: raw=json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
    except (ValueError,TypeError,RecursionError): raise StoreError('invalid_payload') from None
    if len(raw.encode('utf-8'))>1024*1024: raise StoreError('payload_size')
    return raw


def _hash(value): return hashlib.sha256(_json(value).encode('utf-8')).hexdigest()


def _signature(c):
    return tuple(tuple(r) for r in c.execute(
        "SELECT type,name,tbl_name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name"))


def _safe_path(workspace,path):
    workspace=Path(workspace).absolute(); path=Path(path).absolute()
    app=Path(__file__).resolve().parents[1]
    for p in (workspace,path):
        for ancestor in (p,*p.parents):
            if ancestor.is_symlink() or (hasattr(ancestor,'is_junction') and ancestor.is_junction()):
                raise StoreError('linked_workspace_or_database')
    workspace=workspace.resolve(strict=True)
    if workspace==app or workspace.is_relative_to(app): raise StoreError('application_workspace_forbidden')
    resolved=path.resolve(strict=False)
    if not resolved.is_relative_to(workspace) or resolved==workspace:
        raise StoreError('database_outside_workspace')
    return workspace,resolved


def _refs(values):
    if not isinstance(values,tuple) or not all(isinstance(v,ArtifactRef) for v in values):
        raise StoreError('invalid_input_refs')
    return tuple(sorted(set(values),key=lambda v:v.token))


def _embedded_refs(value):
    if isinstance(value,dict):
        if set(value)=={'kind','id','version','digest'}:
            try: return {ArtifactRef.from_dict(value)}
            except ValueError: raise StoreError('invalid_embedded_reference') from None
        result=set()
        for child in value.values(): result.update(_embedded_refs(child))
        return result
    if isinstance(value,list):
        result=set()
        for child in value: result.update(_embedded_refs(child))
        return result
    return set()


def _validate_payload(kind,payload):
    if kind not in KINDS or not isinstance(payload,dict): raise StoreError('invalid_kind_or_payload')
    _json(payload)
    if kind=='grading':
        if not {'score','max_score'}<=set(payload): raise StoreError('grading_fields_missing')
        score,maximum=payload['score'],payload['max_score']
        for value in (score,maximum):
            if value is not None and (type(value) not in (int,float) or not math.isfinite(value) or value<0):
                raise StoreError('invalid_score')
        if score is not None and (maximum is None or score>maximum): raise StoreError('score_range')


class IctStore:
    _lineage_limit=512
    def __init__(self,workspace,path,instance_id,signature):
        self.workspace,self.path,self._instance_id,self._signature=workspace,path,instance_id,signature
        self._expected_metadata=(1,'fixture',instance_id)

    def _metadata_valid(self,c):
        rows=c.execute('SELECT version,mode,instance_id FROM ict_metadata').fetchall()
        return len(rows)==1 and tuple(rows[0])==self._expected_metadata and _signature(c)==self._signature

    @classmethod
    def create_fixture(cls,workspace,*,db_path):
        try: root,path=_safe_path(workspace,db_path)
        except (OSError,ValueError) as exc:
            if isinstance(exc,StoreError): raise
            raise StoreError('invalid_workspace') from None
        # O_EXCL is intentional: no existing database, even our own, is modified here.
        try: fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_RDWR,0o600)
        except OSError: raise StoreError('database_exists_or_unavailable') from None
        os.close(fd)
        nonce=uuid.uuid4().hex
        try:
            with sqlite3.connect(path) as c:
                c.execute('PRAGMA foreign_keys=ON')
                c.executescript((Path(__file__).parent/'schema.sql').read_text('utf-8'))
                c.execute('INSERT INTO ict_metadata VALUES(1,?,?,?)',('fixture',nonce,time.time()))
                signature=_signature(c)
        except (OSError,sqlite3.Error):
            # Leave the newly owned failed fixture for diagnosis, never remove an unknown DB.
            raise StoreError('fixture_initialization_failed') from None
        finally:
            if 'c' in locals(): c.close()
        return cls(root,path,nonce,signature)

    @contextmanager
    def _connection(self,write=False):
        c=None
        try:
            _,path=_safe_path(self.workspace,self.path)
            c=sqlite3.connect(path.as_uri()+'?mode=rw',uri=True,isolation_level=None)
            c.row_factory=sqlite3.Row
            c.execute('PRAGMA foreign_keys=ON')
            if not self._metadata_valid(c):
                raise StoreError('fixture_identity_or_schema_changed')
            if write: c.execute('BEGIN IMMEDIATE')
            else: c.execute('PRAGMA query_only=ON')
            yield c
            if write: c.execute('COMMIT')
        except sqlite3.Error:
            if c is not None and c.in_transaction: c.rollback()
            raise StoreError('database_operation_failed') from None
        except BaseException:
            if c is not None and c.in_transaction: c.rollback()
            raise
        finally:
            if c is not None: c.close()

    def _inputs(self,c,ref):
        return _refs(tuple(ArtifactRef(*tuple(r)) for r in c.execute('''SELECT input_kind,input_id,
            input_version,input_digest FROM ict_inputs WHERE owner_kind=? AND owner_id=? AND owner_version=?
            ORDER BY input_kind,input_id,input_version,input_digest''',(ref.kind,ref.id,ref.version))))

    def _load(self,c,ref):
        if not isinstance(ref,ArtifactRef): raise StoreError('invalid_artifact_ref')
        row=c.execute('SELECT * FROM ict_revisions WHERE kind=? AND object_id=? AND version=?',
                      (ref.kind,ref.id,ref.version)).fetchone()
        if row is None or row['digest']!=ref.digest: raise StoreError('artifact_not_registered')
        try: payload=json.loads(row['payload_json'])
        except ValueError: raise StoreError('artifact_corrupted') from None
        refs=self._inputs(c,ref)
        if not _embedded_refs(payload)<=set(refs): raise StoreError('embedded_dependency_not_declared')
        digest=_hash(dict(kind=ref.kind,id=ref.id,payload=payload,inputs=[v.to_dict() for v in _refs(refs)]))
        if digest!=ref.digest: raise StoreError('artifact_corrupted')
        return payload

    def _closure(self,c,refs):
        found={}; pending=list(refs)
        while pending:
            ref=pending.pop()
            if ref.token in found: continue
            if len(found)>=self._lineage_limit: raise StoreError('lineage_limit')
            self._load(c,ref); found[ref.token]=ref
            pending.extend(self._inputs(c,ref))
        return _refs(tuple(found.values()))

    def _idempotent(self,c,key,operation,request):
        identifier(key)
        row=c.execute('SELECT * FROM ict_idempotency WHERE key=?',(key,)).fetchone()
        if row:
            if row['operation']!=operation or row['request_digest']!=_hash(request):
                raise StoreError('idempotency_conflict')
            ref=ArtifactRef.from_dict(json.loads(row['result_json'])); self._load(c,ref)
            return ref
        return None

    def _remember(self,c,key,operation,request,ref):
        c.execute('INSERT INTO ict_idempotency VALUES(?,?,?,?,?)',
                  (key,operation,_hash(request),_json(ref.to_dict()),time.time()))

    def _check_insert_lineage(self,c,kind,payload,refs):
        self._closure(c,refs)

    def _insert(self,c,kind,object_id,payload,refs):
        refs=_refs(refs)
        if not _embedded_refs(payload)<=set(refs): raise StoreError('embedded_dependency_not_declared')
        self._check_insert_lineage(c,kind,payload,refs)
        c.execute('INSERT OR IGNORE INTO ict_objects VALUES(?,?,0)',(kind,object_id))
        version=c.execute('SELECT current_version FROM ict_objects WHERE kind=? AND object_id=?',
                          (kind,object_id)).fetchone()[0]+1
        digest=_hash(dict(kind=kind,id=object_id,payload=payload,inputs=[v.to_dict() for v in refs]))
        ref=ArtifactRef(kind,object_id,version,digest)
        c.execute('INSERT INTO ict_revisions VALUES(?,?,?,?,?,?)',
                  (kind,object_id,version,digest,_json(payload),time.time()))
        c.executemany('INSERT INTO ict_inputs VALUES(?,?,?,?,?,?,?)',
                      [(kind,object_id,version,v.kind,v.id,v.version,v.digest) for v in refs])
        c.execute('UPDATE ict_objects SET current_version=? WHERE kind=? AND object_id=?',
                  (version,kind,object_id))
        return ref

    def save_revision(self,kind,object_id,*,payload,input_refs,idempotency_key):
        identifier(object_id); _validate_payload(kind,payload); refs=_refs(input_refs)
        request=dict(kind=kind,id=object_id,payload=payload,inputs=[v.to_dict() for v in refs])
        with self._connection(True) as c:
            prior=self._idempotent(c,idempotency_key,'save',request)
            if prior: return prior
            ref=self._insert(c,kind,object_id,payload,refs)
            self._remember(c,idempotency_key,'save',request,ref)
            return ref

    def load_revision(self,ref):
        with self._connection() as c: return self._load(c,ref)

    def input_refs(self,ref):
        with self._connection() as c:
            self._load(c,ref)
            return self._inputs(c,ref)

    def list_versions(self,kind,object_id):
        with self._connection() as c:
            return tuple(ArtifactRef(kind,object_id,r[0],r[1]) for r in c.execute(
                'SELECT version,digest FROM ict_revisions WHERE kind=? AND object_id=? ORDER BY version',
                (kind,object_id)))

    def record_review(self,target,*,input_refs,verdict,idempotency_key):
        if verdict not in {'pass','return_for_revision','needs_human','insufficient_evidence'}:
            raise StoreError('invalid_review_verdict')
        refs=_refs(input_refs)
        request=dict(target=target.to_dict(),inputs=[v.to_dict() for v in refs],verdict=verdict)
        with self._connection(True) as c:
            prior=self._idempotent(c,idempotency_key,'review',request)
            if prior: return prior
            closure=self._closure(c,(target,*refs))
            payload=dict(target=target.to_dict(),basis=[v.to_dict() for v in closure],
                         verdict=verdict,human_approved=False)
            ref=self._insert(c,'review','review-'+uuid.uuid4().hex,payload,closure)
            self._remember(c,idempotency_key,'review',request,ref)
            return ref

    def review_is_current(self,review,*,target,input_refs):
        with self._connection() as c:
            data=self._load(c,review)
            if review.kind!='review' or data.get('verdict')!='pass' or data.get('target')!=target.to_dict():
                return False
            expected=self._closure(c,(target,*_refs(input_refs)))
            if self._inputs(c,review)!=expected: return False
            for ref in expected:
                current=c.execute('SELECT current_version FROM ict_objects WHERE kind=? AND object_id=?',
                                  (ref.kind,ref.id)).fetchone()
                if not current or current[0]!=ref.version: return False
            return True
