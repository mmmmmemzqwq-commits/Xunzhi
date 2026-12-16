"""Explicit device consent + frozen legacy provenance; new ledger, never the old DB.

Only a trusted local operator may approve a device. Redemption is a separate
authenticated student action. Neither creates old sessions nor grades history.
"""
from dataclasses import dataclass
from datetime import datetime
import hashlib
import hmac
import json
import math
import re
import sqlite3
import time

from learning_events import _validate as validate_legacy_event
from learning_store import StoreError as LegacyLearningError
from storage import dumps as daily_json
from .identity import AccessError
from .models import QuestionRef, digest, identifier
from .practice_retirement import loopback_ict_origin
from .store import StoreError, _hash, _json, _safe_path
from .workflow import WorkflowService


PROOF={'approval_id','device_id','account_id','legacy_learner_id','origin','source_id','source_sha256','expires_at'}
EXPORT={'schema','origin','legacy_learner_id','exported_at','records'}
LANES={'daily_attempts','daily_ratings','learning_events'}
ATTEMPT=('submission_id','task_id','answer','steps','hint_used','occurred_at')
RATING=('task_id','level','occurred_at')
LEVELS={'all_correct','method_correct','partial','cannot'}
GRANT='legacy_recovery_grant_v1';RECEIPT='legacy_recovery_receipt_v1';RECORD='legacy_recovery_record_v1'
RETENTION='legacy_recovery_retention_v1'
RETENTION_REASONS=('device_not_verified','source_not_verified','event_needs_review')
MAX_EVENTS=250;MAX_EXPORT=512*1024;MAX_RETAIN=64*1024*1024;MAX_BACKUP=256*1024*1024


def sha(raw):return hashlib.sha256(raw).hexdigest()


def identity(value):return isinstance(value,str) and re.fullmatch('[0-9a-f]{32}',value) is not None


def timestamp(value,*,zoned=False):
    if not isinstance(value,str) or not 1<=len(value)<=64:raise ValueError('invalid_legacy_time')
    parsed=datetime.fromisoformat(value.replace('Z','+00:00'))
    if zoned and parsed.tzinfo is None:raise ValueError('legacy_timezone_required')


def mac(key,purpose,payload):return hmac.new(key,(purpose+'\x00'+_json(payload)).encode(),hashlib.sha256).hexdigest()


def sign_device_approval(operator_key,approval):
    """Local operator use only, after authenticating the identity/device separately."""
    if not isinstance(operator_key,bytes) or len(operator_key)!=32 or not isinstance(approval,dict) or set(approval)!=PROOF:raise ValueError('invalid_local_approval')
    for k in ('approval_id','device_id','source_id'):identifier(approval[k])
    if not identity(approval['account_id']) or not identity(approval['legacy_learner_id']):raise ValueError('invalid_local_approval')
    loopback_ict_origin(approval['origin']);digest(approval['source_sha256'])
    v=approval['expires_at']
    if type(v) not in (int,float) or not math.isfinite(v):raise ValueError('invalid_local_approval')
    return {**approval,'mac':mac(operator_key,'ict-recovery-operator-v1',approval)}


@dataclass(frozen=True)
class FrozenLegacySnapshot:
    source_id:str
    source_sha256:str
    db:sqlite3.Connection
    def close(self):self.db.close()


def open_frozen_snapshot(directory,name,*,source_id,expected_sha256):
    """Read one separately verified local SQLite *copy*, not a live source or WAL."""
    identifier(source_id);digest(expected_sha256)
    if not isinstance(name,str) or not re.fullmatch(r'[a-zA-Z0-9_.-]+\.(?:sqlite3|db)',name):raise ValueError('invalid_snapshot_name')
    from pathlib import Path
    root,path=_safe_path(directory,Path(directory)/name)
    if path.parent!=root or not path.is_file() or path.stat().st_size>MAX_BACKUP:raise ValueError('invalid_snapshot')
    with path.open('rb') as f:raw=f.read(MAX_BACKUP+1)
    if len(raw)>MAX_BACKUP or not raw.startswith(b'SQLite format 3\x00') or not hmac.compare_digest(sha(raw),expected_sha256):
        raise ValueError('legacy_snapshot_digest_mismatch')
    db=sqlite3.connect(':memory:')
    try:
        db.deserialize(raw);db.row_factory=sqlite3.Row
        db.execute('PRAGMA trusted_schema=OFF');db.execute('PRAGMA query_only=ON')
        if db.execute('PRAGMA quick_check(1)').fetchone()[0]!='ok':raise ValueError('invalid_snapshot_integrity')
        tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {'d_learners','d_groups','d_tasks','d_attempts','d_self_reports'}<=tables:raise ValueError('incompatible_legacy_daily_snapshot')
    except BaseException:db.close();raise
    return FrozenLegacySnapshot(source_id,expected_sha256,db)


def export_lanes(export):
    if not isinstance(export,dict) or set(export)!=EXPORT or export['schema']!='ict-legacy-outbox-export-v1' or not identity(export['legacy_learner_id']):raise ValueError()
    loopback_ict_origin(export['origin']);timestamp(export['exported_at'],zoned=True)
    lanes=export['records']
    if not isinstance(lanes,dict) or set(lanes)!=LANES or any(not isinstance(v,list) for v in lanes.values()) or not any(lanes.values()):raise ValueError()
    return lanes


def retained_digest(export):
    """Metadata identity for a preserved original, independent of batch admission."""
    export_lanes(export)
    h=hashlib.sha256()
    for text in json.JSONEncoder(ensure_ascii=False,sort_keys=True,allow_nan=False,separators=(',',':')).iterencode(export):h.update(text.encode('utf-8'))
    return h.hexdigest()


def export_digest(export):
    try:
        lanes=export_lanes(export)
        count=sum(map(len,lanes.values()))
        if not 1<=count<=MAX_EVENTS:raise ValueError()
        raw=_json(export).encode('utf-8')
        if len(raw)>MAX_EXPORT:raise ValueError()
        return sha(raw)
    except (ValueError,TypeError,StoreError,UnicodeError):raise AccessError('invalid_legacy_export') from None


def _daily_task(db,learner,task_id):
    row=db.execute('''SELECT t.group_id,t.question_id,t.content_hash FROM d_tasks t JOIN d_groups g ON g.id=t.group_id
        WHERE t.id=? AND g.learner=?''',(task_id,learner)).fetchone()
    if row is None:raise AccessError('legacy_object_not_approved',409)
    digest(row['content_hash']);return dict(kind='daily_task',id=task_id,**dict(row))


def _record(kind,event_id,payload,source,known,disposition):
    return dict(event_kind=kind,event_id=event_id,payload=payload,object_ref=source,payload_digest=_hash(payload),
                original_receipt_id=known,status=disposition,time_basis='original_client_time_unverified',eligible_for_grade_or_mastery=False)


def _attempt(db,learner,row):
    if row.get('synced') is True:raise ValueError('not_pending')
    p={k:row[k] for k in ATTEMPT}
    for k,length in (('submission_id',80),('task_id',80),('answer',3000),('steps',5000)):
        if not isinstance(p[k],str) or len(p[k])>length or k in ('submission_id','task_id') and not p[k].strip():raise ValueError('invalid_attempt')
    if type(p['hint_used']) is not bool:raise ValueError('invalid_hint_flag')
    timestamp(p['occurred_at']);task=_daily_task(db,learner,p['task_id'])
    known=db.execute('SELECT id,task_id,payload_hash FROM d_attempts WHERE learner=? AND submission_id=?',(learner,p['submission_id'])).fetchone()
    if known:
        if known['task_id']!=p['task_id'] or known['payload_hash']!=sha(daily_json(p).encode()):raise AccessError('legacy_original_payload_conflict',409)
    elif db.execute('SELECT 1 FROM d_attempts WHERE task_id=?',(p['task_id'],)).fetchone():raise AccessError('existing_first_attempt_must_not_be_overwritten',409)
    return _record('daily_attempt',p['submission_id'],p,task,known['id'] if known else None,'original_already_received' if known else 'recovered_historical_only')


def _rating(db,learner,row,pending_attempts,prior_attempts,witnesses):
    p={k:row[k] for k in RATING};event_id=row['key']
    if row.get('synced') is True or not isinstance(p['task_id'],str) or event_id!=learner+':'+p['task_id'] or p['level'] not in LEVELS:raise ValueError('invalid_rating')
    timestamp(p['occurred_at']);task=_daily_task(db,learner,p['task_id'])
    attempt=db.execute('''SELECT a.id,r.level,r.occurred_at FROM d_attempts a LEFT JOIN d_self_reports r ON r.attempt_id=a.id
        WHERE a.learner=? AND a.task_id=?''',(learner,p['task_id'])).fetchone()
    if attempt is None and p['task_id'] not in pending_attempts:
        prior=prior_attempts.get(_hash(task))
        if prior is None:raise AccessError('legacy_rating_without_original_attempt',409)
        witnesses.add(prior)
    if attempt and attempt['level'] is not None:
        if attempt['level']!=p['level'] or attempt['occurred_at']!=p['occurred_at']:raise AccessError('legacy_original_payload_conflict',409)
        return _record('daily_rating',event_id,p,task,attempt['id'],'original_already_received')
    return _record('daily_rating',event_id,p,task,None,'recovered_historical_only')


def _learning(db,learner,row,next_seqs,prior_learning,witnesses):
    if row.get('state') not in ('pending','rejected','conflict'):raise ValueError('invalid_legacy_queue_state')
    p=row['event'];validate_legacy_event(p);sid=p['session_id']
    sess=db.execute('SELECT question_ref_json,last_client_seq,state FROM l_sessions WHERE id=? AND learner=?',(sid,learner)).fetchone()
    if sess is None:raise AccessError('legacy_object_not_approved',409)
    q=QuestionRef.from_dict(json.loads(sess['question_ref_json'])).to_dict()
    version=q['content_hash'];scope=[learner,sid,version]
    if (row.get('session_id'),row.get('content_hash'),row.get('event_id'),row.get('scope'),row.get('key'),row.get('body'))!=(
            sid,version,p['event_id'],_json(scope),_json(scope+[p['client_seq']]),_json({'kind':p['kind'],'payload':p['payload']})):
        raise AccessError('legacy_session_version_or_envelope_changed',409)
    task=dict(kind='learning_session',id=sid,question_ref=q)
    known=db.execute('SELECT learner,session_id,client_seq,payload_hash,outcome FROM l_events WHERE event_id=?',(p['event_id'],)).fetchone()
    if known:
        if (known['learner'],known['session_id'],known['client_seq'],known['payload_hash'])!=(learner,sid,p['client_seq'],_hash(p)):
            raise AccessError('legacy_original_payload_conflict',409)
        status='original_already_received' if known['outcome']=='accepted' else 'original_rejected_retained'
    else:
        expected=next_seqs.get(sid,sess['last_client_seq']+1)
        end=None
        while expected<p['client_seq']:
            previous=prior_learning.get((sid,version,expected))
            if previous is None:break
            end=previous;expected+=1
        if end is not None:witnesses.add(end)
        if p['client_seq']!=expected or row['state']=='rejected':raise AccessError('legacy_session_sequence_or_state_conflict',409)
        # This archives evidence, not an event replay. In particular, the old
        # engine could allow some actions after finish. No hypothetical old
        # session outcome (accepted or rejected) is inferred for pending rows.
        next_seqs[sid]=expected+1;status='recovered_historical_only'
    return _record('learning_event',p['event_id'],p,task,p['event_id'] if known else None,status)


def make_manifest(snapshot,export,prior_attempts,prior_learning,witnesses):
    db=snapshot.db;learner=export['legacy_learner_id'];lanes=export['records'];result=[];pending_tasks=set();next_seqs={}
    if db.execute('SELECT 1 FROM d_learners WHERE id=?',(learner,)).fetchone() is None:raise AccessError('legacy_source_learner_not_verified',409)
    try:
        for kind in ('daily_attempts','daily_ratings','learning_events'):
            items=lanes[kind]
            # IndexedDB string keys are lexicographic: 10 can precede 2.
            # The raw export digest is untouched; validate legacy chronology in its own sequence.
            if kind=='learning_events':items=sorted(items,key=lambda row:(row['event']['session_id'],row['event']['client_seq']))
            for row in items:
                if not isinstance(row,dict) or row.get('learner')!=learner:raise ValueError('wrong_export_owner')
                if kind=='daily_attempts':
                    entry=_attempt(db,learner,row);task=entry['object_ref']['id']
                    if task in pending_tasks:raise ValueError('duplicate_original_task')
                    pending_tasks.add(task)
                elif kind=='daily_ratings':entry=_rating(db,learner,row,pending_tasks,prior_attempts,witnesses)
                else:entry=_learning(db,learner,row,next_seqs,prior_learning,witnesses)
                result.append(entry)
    except AccessError:raise
    except (ValueError,TypeError,KeyError,LegacyLearningError,sqlite3.Error):raise AccessError('invalid_or_unverifiable_legacy_events',409) from None
    if len({(x['event_kind'],x['event_id']) for x in result})!=len(result):raise AccessError('duplicate_original_event',409)
    return result


class LegacyRecoveryService(WorkflowService):
    def __init__(self,store,identity_service,operator_key,*,clock=time.time):
        super().__init__(store,identity_service,clock=clock)
        if not isinstance(operator_key,bytes) or len(operator_key)!=32:raise ValueError('invalid_operator_key')
        self._operator_key=operator_key

    def record_retention(self,export,*,file_name,file_sha256,file_size,reason):
        """Local operator records a preserved pending export; no claim or grant."""
        ex=retained_digest(export);identifier(file_name);digest(file_sha256)
        if not file_name.endswith('.json') or type(file_size) is not int or not 1<=file_size<=MAX_RETAIN or reason not in RETENTION_REASONS:
            raise ValueError('invalid_legacy_retention')
        row=dict(type=RETENTION,export_digest=ex,file_name=file_name,file_sha256=file_sha256,file_size=file_size,
                 pending_counts={k:len(export['records'][k]) for k in sorted(LANES)},state='retained_unresolved',reason=reason)
        with self.store._connection(True) as c:return self._insert_once(c,'run','legacy-retained-'+ex,row)

    def _archive_basis(self,c,owner,source,learner):
        attempts={};learning={}
        for row in c.execute('''SELECT r.object_id FROM ict_objects o JOIN ict_revisions r
             ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version
             WHERE o.kind='run' AND json_extract(r.payload_json,'$.type')=? AND json_extract(r.payload_json,'$.account_id')=?
             AND json_extract(r.payload_json,'$.source_id')=? AND json_extract(r.payload_json,'$.legacy_learner_id')=?''',(RECORD,owner,source,learner)):
            ref,p=self._current(c,'run',row[0]);obj=p['object_ref']
            if p['event_kind']=='daily_attempt':attempts[_hash(obj)]=ref
            elif p['event_kind']=='learning_event':learning[(obj['id'],obj['question_ref']['content_hash'],p['payload']['client_seq'])]=ref
        return attempts,learning

    def approve_selection(self,snapshot,original,original_file_sha256,selection,operator_proof):
        """Derive a bounded, explicit batch from a journaled immutable original."""
        digest(original_file_sha256);lanes=export_lanes(original)
        if not isinstance(selection,dict) or set(selection)!=LANES:raise ValueError('invalid_legacy_selection')
        chosen={}
        for key in sorted(LANES):
            indices=selection[key]
            if (not isinstance(indices,list) or len(indices)>MAX_EVENTS
                    or any(type(i) is not int or not 0<=i<len(lanes[key]) for i in indices) or sorted(set(indices))!=indices):
                raise ValueError('invalid_legacy_selection')
            chosen[key]=[lanes[key][i] for i in indices]
        exported={**original,'records':chosen}
        result=self.approve(snapshot,exported,operator_proof,_retained=(retained_digest(original),original_file_sha256,selection))
        return result,exported

    def approve(self,snapshot,export,operator_proof,*,_retained=None):
        """Not an HTTP endpoint: invoked only by the verified local approval operation."""
        ex=export_digest(export)
        try:
            if not isinstance(snapshot,FrozenLegacySnapshot) or not isinstance(operator_proof,dict) or set(operator_proof)!=PROOF|{'mac'}:raise ValueError()
            data={k:operator_proof[k] for k in PROOF};signed=sign_device_approval(self._operator_key,data)
            if not isinstance(operator_proof['mac'],str) or not hmac.compare_digest(signed['mac'],operator_proof['mac']):raise ValueError()
            if (data['source_id'],data['source_sha256'],data['legacy_learner_id'],data['origin'])!=(snapshot.source_id,snapshot.source_sha256,export['legacy_learner_id'],export['origin']):raise ValueError()
            now=self._now()
            if not now<data['expires_at']<=now+86400:raise ValueError()
        except (ValueError,TypeError):raise AccessError('legacy_device_approval_required',403) from None
        # Regenerate the same uncontaminated one-use code on a controlled approval retry.
        code=mac(self._operator_key,'ict-legacy-redeem-code-v1',{'store':self.store._instance_id,**data})
        challenge=sha(code.encode('ascii'))
        with self.store._connection(True) as c:
            row=c.execute('SELECT role,disabled FROM ict_accounts WHERE id=?',(data['account_id'],)).fetchone()
            if row is None or row['disabled'] or row['role']!='student':raise AccessError('legacy_recovery_account_not_available',403)
            ledger='legacy-grant-'+challenge;parents=set();metadata={}
            if _retained is not None:
                original,sha256,selection=_retained;retained,row=self._current(c,'run','legacy-retained-'+original)
                if row['type']!=RETENTION or row['file_sha256']!=sha256:raise AccessError('legacy_retained_file_changed',409)
                metadata.update(retained_export_ref=retained.to_dict(),retained_selection=selection);parents.add(retained)
            if c.execute("SELECT 1 FROM ict_objects WHERE kind='run' AND object_id=?",(ledger,)).fetchone():
                ref,old=self._current(c,'run',ledger);exact=dict(type=GRANT,**data,export_digest=ex,**metadata)
                if any(old.get(k)!=v for k,v in exact.items()) or (_retained is None and 'retained_selection' in old):
                    raise AccessError('immutable_legacy_grant_conflict',409)
                manifest=old['entries']
            else:
                if _retained is None and c.execute("SELECT 1 FROM ict_objects WHERE kind='run' AND object_id=?",('legacy-retained-'+ex,)).fetchone():
                    retained,_=self._current(c,'run','legacy-retained-'+ex);parents.add(retained);metadata['retained_export_ref']=retained.to_dict()
                attempts,learning=self._archive_basis(c,data['account_id'],data['source_id'],data['legacy_learner_id'])
                witnesses=set();manifest=make_manifest(snapshot,export,attempts,learning,witnesses);parents.update(witnesses)
                payload=dict(type=GRANT,**data,export_digest=ex,entries=manifest,**metadata)
                if witnesses:payload['historical_prefix_refs']=[x.to_dict() for x in sorted(witnesses,key=lambda x:x.token)]
                ref=self._insert_once(c,'run',ledger,payload,tuple(parents))
        return dict(code=code,approvals_ref=ref.to_dict(),export_digest=ex,entry_count=len(manifest),expires_at=data['expires_at'])

    def redeem(self,token,code,export):
        ex=export_digest(export)
        if not isinstance(code,str) or not re.fullmatch(r'[a-f0-9]{64}',code):raise AccessError('legacy_recovery_not_available',404)
        challenge=sha(code.encode('ascii'))
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='student')
            ref,grant=self._current(c,'run','legacy-grant-'+challenge)
            if grant['type']!=GRANT or grant['account_id']!=actor.id:raise AccessError('legacy_recovery_not_available',404)
            if grant['export_digest']!=ex:raise AccessError('legacy_export_changed',409)
            receipt_id='legacy-recovery-receipt-'+challenge
            if c.execute("SELECT 1 FROM ict_objects WHERE kind='run' AND object_id=?",(receipt_id,)).fetchone():
                _,p=self._current(c,'run',receipt_id);return p['result']
            if self._now()>=grant['expires_at']:raise AccessError('legacy_recovery_expired',409)
            source={k:grant[k] for k in ('source_id','source_sha256','legacy_learner_id')};receipts=[];inputs=[ref]
            for entry in grant['entries']:
                original={k:source[k] for k in ('source_id','legacy_learner_id')}
                original.update(event_kind=entry['event_kind'],event_id=entry['event_id'])
                eid='legacy-record-'+_hash(original)
                if c.execute("SELECT 1 FROM ict_objects WHERE kind='run' AND object_id=?",(eid,)).fetchone():
                    archive,saved=self._current(c,'run',eid)
                    expected={**original,'type':RECORD,'account_id':actor.id,'object_ref':entry['object_ref'],
                              'payload_digest':entry['payload_digest'],'payload':entry['payload']}
                    if any(saved.get(k)!=v for k,v in expected.items()):raise AccessError('legacy_archive_conflict',409)
                else:archive=self._insert_once(c,'run',eid,dict(type=RECORD,account_id=actor.id,approval_ref=ref.to_dict(),**source,**entry),(ref,))
                inputs.append(archive);receipts.append(dict(event_kind=entry['event_kind'],event_id=entry['event_id'],status=entry['status'],archive_ref=archive.to_dict()))
            result=json.loads(_json(dict(schema='ict-legacy-recovery-receipt-v1',receipts=receipts,accepted_historical_only=True)))
            self._insert_once(c,'run',receipt_id,dict(type=RECEIPT,account_id=actor.id,result=result),tuple(inputs))
            return result

    def history(self,token):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='student')
            items=[]
            for row in c.execute('''SELECT r.payload_json FROM ict_objects o JOIN ict_revisions r
                ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version
                WHERE o.kind='run' AND json_extract(r.payload_json,'$.type')=? AND json_extract(r.payload_json,'$.account_id')=?
                ORDER BY r.rowid''',(RECORD,actor.id)):
                p=json.loads(row[0]);items.append({k:v for k,v in p.items() if k not in ('type','account_id','approval_ref')})
            return dict(schema='ict-legacy-recovery-history-v1',items=items)


def legacy_recovery_for(store,identity_service):
    """Derive a store-bound purpose key from the existing private local vault."""
    if identity_service.store is not store:raise ValueError('legacy_recovery_runtime_identity_mismatch')
    key=hmac.digest(identity_service._key,b'ict-legacy-recovery-purpose-key-v1\x00'+store._instance_id.encode('ascii'),'sha256')
    return LegacyRecoveryService(store,identity_service,key,clock=identity_service.clock)
