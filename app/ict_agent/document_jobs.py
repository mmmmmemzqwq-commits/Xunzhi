"""Durable scoped PDF work. No saved bearer tokens, fake sessions or public files."""
from copy import deepcopy
import hashlib
import json
import os
import re
import uuid

from .chromium_pdf import render_pdf,PrintError
from .documents import DocumentService,_source
from .identity import AccessError,Principal,audit
from .models import ArtifactRef
from .store import StoreError,_hash,_refs,_safe_path
from .workflow import WorkflowService
from .document_display import has_targeted_support,record_display_delivery

OPERATION='create_document_job'
STATES=('queued','running','complete','failed','expired')
IMMUTABLE=('type','job_id','created_by','actor_role','session_hash','source','variant',
           'request_digest','context_digest','basis_refs','command_id','created_at','expires_at')


class _CleanupPending(OSError):
    """Only raised after proving this exact allocator-owned file unregistered."""
    def __init__(self,name):self.storage_name=name;super().__init__('document_cleanup_pending')


def _id(value):
    if not isinstance(value,str) or re.fullmatch('[a-f0-9]{32}',value) is None:
        raise AccessError('document_job_not_found',404)
    return value


def _reason(error):
    if isinstance(error,AccessError):return 'document_authorization_or_source_changed'
    if isinstance(error,PrintError) and str(error) in ('print_math_or_media_invalid','print_content_overflow','print_document_budget'):
        return str(error)
    return 'document_render_failed'


class DocumentJobService(WorkflowService):
    TTL=3600
    LEASE=120
    MAX_ATTEMPTS=3

    def __init__(self,documents):
        if not isinstance(documents,DocumentService):raise ValueError('document_job_context_mismatch')
        super().__init__(documents.store,documents.auth,clock=documents.clock)
        self.documents=documents

    def _job(self,c,job_id):
        _id(job_id)
        current,p=self._current(c,'run',job_id)
        row=c.execute("SELECT digest FROM ict_revisions WHERE kind='run' AND object_id=? AND version=1",(job_id,)).fetchone()
        if row is None:raise AccessError('document_job_not_found',404)
        first=ArtifactRef('run',job_id,1,row[0]);origin=self.store._load(c,first)
        if (origin.get('type')!='pdf_export_job' or origin.get('job_id')!=job_id
                or origin.get('state')!='queued' or origin.get('attempts')!=0
                or any(p.get(k)!=origin.get(k) for k in IMMUTABLE)
                or p.get('state') not in STATES or type(p.get('attempts')) is not int
                or not 0<=p['attempts']<=self.MAX_ATTEMPTS):
            raise AccessError('document_job_integrity_failed',409)
        try:
            request=dict(source=_source(origin['source']),variant=origin['variant'])
            command=c.execute('SELECT * FROM ict_workflow_commands WHERE actor_id=? AND command_id=?',
                              (origin['created_by'],origin['command_id'])).fetchone()
            expected=dict(job_id=job_id,creation_ref=first.to_dict())
            valid=(command is not None and command['operation']==OPERATION
                   and command['request_digest']==origin['request_digest']==_hash(request)
                   and json.loads(command['result_json'])==expected)
        except (KeyError,TypeError,ValueError):valid=False
        if not valid:raise AccessError('document_job_integrity_failed',409)
        return first,current,p,origin

    def _transition(self,c,first,ref,p,state,*,event=None,**changes):
        value=deepcopy(p);value.update(changes,state=state,updated_at=self._now())
        parents=[first,ref,*[ArtifactRef.from_dict(r) for r in p['basis_refs']]]
        if value.get('export_ref'):parents.append(ArtifactRef.from_dict(value['export_ref']))
        new=self.store._insert(c,'run',ref.id,value,_refs(tuple(parents)))
        audit(c,None,'document_job_'+(event or state),self._now(),target_id=ref.id)
        return new,value

    def _expire(self,c,first,ref,p):
        if p['state']!='expired' and self._now()>=p['expires_at']:
            return self._transition(c,first,ref,p,'expired',claim=None,lease_until=None)
        return ref,p

    def _delegate(self,c,origin):
        # This is NOT a generic "login as account" capability. _job first proves
        # the exact immutable origin + authenticated creation command/result.
        row=c.execute('''SELECT a.*,s.expires,s.last_seen,s.revoked FROM ict_accounts a
            JOIN ict_sessions s ON s.account_id=a.id WHERE s.token_hash=? AND a.id=?''',
            (origin['session_hash'],origin['created_by'])).fetchone()
        now=self._now()
        if (row is None or row['role']!=origin['actor_role'] or row['disabled'] or row['revoked']
                or now>=row['expires'] or now>=row['last_seen']+1800):
            raise AccessError('document_job_session_unavailable',403)
        return Principal(row['id'],row['username'],row['display_name'],row['role'],origin['session_hash'],row['expires'])

    def _context(self,c,actor,origin):
        doc=self.documents._context(c,actor,origin['source'],origin['variant'])
        if _hash(doc)!=origin['context_digest']:raise AccessError('document_source_changed',409)
        return doc

    def create(self,token,*,source,variant,command_id):
        source=_source(source)
        if not isinstance(variant,str) or variant not in ('student','teacher','feedback'):
            raise AccessError('invalid_document_variant')
        request=dict(source=source,variant=variant)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token)
            prior=self._prior(c,actor,command_id,OPERATION,request)
            if prior:job_id=prior['job_id']
            else:
                doc=self.documents._context(c,actor,source,variant)
                counts=c.execute('''SELECT count(*),sum(json_extract(r.payload_json,'$.created_by')=?)
                    FROM ict_objects o JOIN ict_revisions r ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version
                    WHERE o.kind='run' AND json_extract(r.payload_json,'$.type')='pdf_export_job'
                    AND json_extract(r.payload_json,'$.state') IN ('queued','running')
                    AND json_extract(r.payload_json,'$.expires_at')>?''',(actor.id,self._now())).fetchone()
                if counts[0]>=64 or (counts[1] or 0)>=8:raise AccessError('document_queue_busy',429)
                job_id=uuid.uuid4().hex;now=self._now()
                p=dict(type='pdf_export_job',job_id=job_id,created_by=actor.id,actor_role=actor.role,
                    session_hash=actor.session_hash,source=source,variant=variant,request_digest=_hash(request),
                    context_digest=_hash(doc),basis_refs=doc['basis_refs'],command_id=command_id,
                    created_at=now,expires_at=now+self.TTL,updated_at=now,state='queued',attempts=0,
                    claim=None,lease_until=None,error_code=None,export_ref=None)
                ref=self.store._insert(c,'run',job_id,p,_refs(tuple(ArtifactRef.from_dict(r) for r in doc['basis_refs'])))
                self._remember(c,actor,command_id,OPERATION,request,dict(job_id=job_id,creation_ref=ref.to_dict()))
                audit(c,actor.id,'document_job_queued',now,target_id=job_id)
        return self.get(token,job_id)

    def recoverable(self):
        with self.store._connection() as c:
            return [r[0] for r in c.execute('''SELECT o.object_id FROM ict_objects o JOIN ict_revisions r
                ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version
                WHERE o.kind='run' AND json_extract(r.payload_json,'$.type')='pdf_export_job'
                AND (json_extract(r.payload_json,'$.state')='queued' OR
                    (json_extract(r.payload_json,'$.state')='running' AND json_extract(r.payload_json,'$.lease_until')<=?))
                ORDER BY json_extract(r.payload_json,'$.created_at'),o.object_id LIMIT 64''',(self._now(),))]

    def _summary(self,p):
        return dict(job_id=p['job_id'],state=p['state'],error_code=p.get('error_code'))

    def _failure(self,job_id,claim,reason,*,cleanup_name=None):
        with self.store._connection(True) as c:
            first,ref,p,origin=self._job(c,job_id);ref,p=self._expire(c,first,ref,p)
            pending=list(p.get('cleanup_pending_files',[]))
            if cleanup_name and cleanup_name not in pending:pending.append(cleanup_name)
            if p['state']=='running' and p['claim']==claim:
                ref,p=self._transition(c,first,ref,p,'failed',claim=None,lease_until=None,
                    error_code=reason+'_cleanup_pending' if cleanup_name else reason,cleanup_pending_files=pending)
            elif cleanup_name:
                ref,p=self._transition(c,first,ref,p,p['state'],event='cleanup_pending',cleanup_pending_files=pending)
            return self._summary(p)

    def _cleanup_unregistered(self,path,*,connection=None):
        # A COMMIT error may mean a lost acknowledgement, not a rollback. If the
        # database is unavailable, do not guess and destroy a possibly valid file.
        def query(c):
            return c.execute("SELECT 1 FROM ict_revisions WHERE kind='export' AND json_extract(payload_json,'$.storage_name')=? LIMIT 1",(path.name,)).fetchone()
        if connection is None:
            with self.store._connection() as c:registered=query(c)
        else:registered=query(connection)
        if registered:return
        _,owned=_safe_path(self.store.workspace,path)
        if owned.parent!=(self.store.workspace/'exports').resolve() or re.fullmatch('[a-f0-9]{32}\\.pdf',owned.name) is None:
            raise StoreError('document_cleanup_scope_changed')
        if owned.is_file():
            try:owned.unlink()
            except OSError:raise _CleanupPending(owned.name) from None

    def reconcile_cleanup(self,job_id):
        """Trusted maintenance of this job's proven unregistered staged files only."""
        with self.store._connection(True) as c:
            first,ref,p,origin=self._job(c,job_id)
            names=p.get('cleanup_pending_files',[])
            if (not isinstance(names,list) or len(names)>self.MAX_ATTEMPTS or len(set(names))!=len(names)
                    or any(not isinstance(n,str) or re.fullmatch('[a-f0-9]{32}\\.pdf',n) is None for n in names)):
                raise AccessError('document_job_integrity_failed',409)
            pending=[]
            for name in names:
                try:self._cleanup_unregistered(self.store.workspace/'exports'/name,connection=c)
                except _CleanupPending:pending.append(name)
            if pending!=names:
                reason=p.get('error_code')
                if not pending and reason=='document_storage_failed_cleanup_pending':reason='document_storage_failed'
                _,p=self._transition(c,first,ref,p,p['state'],event='cleanup_finished',cleanup_pending_files=pending,error_code=reason)
            return dict(job_id=job_id,state=p['state'],cleanup_pending=bool(pending))

    def reconcile_pending(self):
        with self.store._connection() as c:
            ids=[r[0] for r in c.execute('''SELECT o.object_id FROM ict_objects o JOIN ict_revisions r
                ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version
                WHERE o.kind='run' AND json_extract(r.payload_json,'$.type')='pdf_export_job'
                AND json_array_length(json_extract(r.payload_json,'$.cleanup_pending_files'))>0 LIMIT 8''')]
        return [self.reconcile_cleanup(job_id) for job_id in ids]

    def process(self,job_id):
        with self.store._connection(True) as c:
            first,ref,p,origin=self._job(c,job_id);ref,p=self._expire(c,first,ref,p)
            if p['state'] in ('complete','failed','expired'):return self._summary(p)
            if p['state']=='running' and p['lease_until']>self._now():return self._summary(p)
            if p['attempts']>=self.MAX_ATTEMPTS:
                _,p=self._transition(c,first,ref,p,'failed',claim=None,lease_until=None,error_code='document_retry_limit')
                return self._summary(p)
            try:
                actor=self._delegate(c,origin);doc=self._context(c,actor,origin)
            except AccessError as error:
                _,p=self._transition(c,first,ref,p,'failed',claim=None,lease_until=None,error_code=_reason(error))
                return self._summary(p)
            claim=uuid.uuid4().hex
            ref,p=self._transition(c,first,ref,p,'running',claim=claim,lease_until=self._now()+self.LEASE,attempts=p['attempts']+1)
            try:html=self.documents._html(c,doc,generated_at=origin['created_at'])
            except (PrintError,OSError,ValueError) as error:
                _,p=self._transition(c,first,ref,p,'failed',claim=None,lease_until=None,error_code=_reason(error))
                return self._summary(p)
        try:rendered=render_pdf(html,page_numbers=True)
        except Exception as error:return self._failure(job_id,claim,_reason(error))
        created=None
        try:
            with self.store._connection(True) as c:
                first,ref,p,origin=self._job(c,job_id);ref,p=self._expire(c,first,ref,p)
                if p['state']!='running' or p['claim']!=claim:return self._summary(p)
                try:actor=self._delegate(c,origin);self._context(c,actor,origin)
                except AccessError as error:
                    _,p=self._transition(c,first,ref,p,'failed',claim=None,lease_until=None,error_code=_reason(error))
                    return self._summary(p)
                export_id=uuid.uuid4().hex;folder=self.store.workspace/'exports'
                _,path=_safe_path(self.store.workspace,folder/(export_id+'.pdf'));folder.mkdir(exist_ok=True)
                fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600);created=path
                with os.fdopen(fd,'wb') as f:f.write(rendered.data);f.flush();os.fsync(f.fileno())
                export=dict(type='pdf_document_export',created_by=origin['created_by'],job_id=job_id,
                    creation_ref=first.to_dict(),context_digest=origin['context_digest'],variant=origin['variant'],
                    storage_name=path.name,sha256=hashlib.sha256(rendered.data).hexdigest(),size=len(rendered.data),
                    created_at=self._now(),expires_at=origin['expires_at'],renderer=rendered.diagnostics)
                if has_targeted_support(doc):export['targeted_display']=True
                er=self.store._insert(c,'export',export_id,export,_refs(tuple([first,ref,*[ArtifactRef.from_dict(r) for r in origin['basis_refs']]])))
                _,p=self._transition(c,first,ref,p,'complete',claim=None,lease_until=None,export_ref=er.to_dict(),error_code=None)
                result=self._summary(p)
            return result
        except BaseException as error:
            pending=None
            if created is not None:
                try:self._cleanup_unregistered(created)
                except _CleanupPending as cleanup:pending=cleanup.storage_name
            if not isinstance(error,Exception):raise
            return self._failure(job_id,claim,'document_storage_failed',cleanup_name=pending)

    def _for_actor(self,c,actor,job_id):
        first,ref,p,origin=self._job(c,job_id)
        if actor.id!=origin['created_by'] or actor.role!=origin['actor_role']:
            raise AccessError('document_job_not_found',404)
        ref,p=self._expire(c,first,ref,p)
        view=dict(job_id=job_id,job_ref=ref.to_dict(),creation_ref=first.to_dict(),actor_id=origin['created_by'],
                  command_id=origin['command_id'],
                  source=deepcopy(origin['source']),variant=origin['variant'],request_digest=origin['request_digest'],
                  context_digest=origin['context_digest'],state=p['state'],created_at=origin['created_at'],
                  expires_at=origin['expires_at'],attempts=p['attempts'],error_code=p.get('error_code'),
                  cleanup_pending=bool(p.get('cleanup_pending_files')),
                  delivery_state='expired' if p['state']=='expired' else 'failed' if p['state']=='failed' else 'pending')
        if p['state']=='expired':return view,None
        try:self._context(c,actor,origin)
        except AccessError:
            view['delivery_state']='restricted';return view,None
        if p['state']!='complete':return view,None
        er=ArtifactRef.from_dict(p['export_ref']);export=self.store._load(c,er)
        if (er.kind!='export' or export.get('type')!='pdf_document_export' or export.get('job_id')!=job_id
                or export.get('creation_ref')!=first.to_dict() or export.get('created_by')!=actor.id
                or export.get('context_digest')!=origin['context_digest']):
            raise AccessError('document_export_integrity_failed',409)
        view['delivery_state']='candidate'
        return view,(er,export)

    def get(self,token,job_id):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token);view,item=self._for_actor(c,actor,job_id)
        if item is None:return view
        error=None
        try:self.documents.printing._read_export(item[1])
        except AccessError as e:error=e
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token);fresh,current=self._for_actor(c,actor,job_id)
        if current is None:return fresh
        if error is not None or current[0]!=item[0]:
            fresh['delivery_state']='unavailable';return fresh
        er,p=current
        prefix={'student':'循知-选题-','teacher':'循知-教师答案-','feedback':'循知-反馈-'}[p['variant']]
        fresh.update(delivery_state='ready',export_ref=er.to_dict(),sha256=p['sha256'],size=p['size'],filename=prefix+job_id[:8]+'.pdf')
        return fresh

    def download(self,token,export_ref):
        try:er=ArtifactRef.from_dict(export_ref)
        except (TypeError,ValueError):raise AccessError('invalid_export_reference') from None
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token)
            if er.kind!='export':raise AccessError('document_export_not_found',404)
            p=self.store._load(c,er)
            if p.get('type')!='pdf_document_export':raise AccessError('document_export_not_found',404)
            _,item=self._for_actor(c,actor,p['job_id'])
            allowed=item is not None and item[0]==er
        if not allowed:raise AccessError('document_delivery_restricted',403)
        raw=self.documents.printing._read_export(item[1])
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token);_,fresh=self._for_actor(c,actor,p['job_id'])
            allowed=fresh is not None and fresh[0]==er
            if allowed and p.get('targeted_display') is True:
                origin=self._job(c,p['job_id'])[3];doc=self._context(c,actor,origin)
                record_display_delivery(self.documents,c,actor,doc,er)
        if not allowed:raise AccessError('document_delivery_restricted',403)
        return raw
