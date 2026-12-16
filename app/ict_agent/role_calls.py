"""Authorized durable call intents/receipts. No transport or domain publication.

Only the internal dispatcher uses prepare/record_*; they are not HTTP commands.
Wire-valid means schema-valid proposal bytes, not a verified AI/business result.
"""
from copy import deepcopy
from dataclasses import dataclass,field
import hashlib
import re
import time
import uuid

from .contracts import MAX_BYTES,IctContractError,validate_output,reference_token
from .identity import AccessError,audit
from .models import ArtifactRef,QuestionRef,identifier
from .store import StoreError,_embedded_refs,_hash,_json,_refs,_validate_payload
from .workflow import WorkflowService
from .learning_evidence import learner_binding


@dataclass(frozen=True)
class PreparedCall:
    run_id:str
    step_key:str
    request_ref:ArtifactRef
    is_new:bool
    packet:str=field(repr=False)
    _lease_id:str=field(repr=False)
    _token:str=field(repr=False,compare=False)


def _parameters(value):
    reserved={'trusted_context','system_prompt','authorization','api_key','token','driver','binding',
              'endpoint','url','publish','approve','role'}
    def visit(v):
        if isinstance(v,dict):
            if reserved.intersection(v):raise AccessError('reserved_role_parameter')
            for child in v.values():visit(child)
        elif isinstance(v,list):
            for child in v:visit(child)
    if not isinstance(value,dict) or len(value)>32:raise AccessError('invalid_role_parameters')
    try:_json(value)
    except (StoreError,ValueError,TypeError,UnicodeError):raise AccessError('invalid_role_parameters') from None
    visit(value);return deepcopy(value)


class RoleCallLedger(WorkflowService):
    def __init__(self,store,identity,papers,registry,*,clock=time.time,max_calls=16,lease_seconds=60,execution_mode='unbound'):
        super().__init__(store,identity,clock=clock)
        if (type(max_calls) is not int or not 1<=max_calls<=64 or type(lease_seconds) not in (int,float)
                or not 1<=lease_seconds<=3600 or execution_mode not in ('unbound','fixture')):
            raise AccessError('invalid_role_execution_policy')
        if set(registry)!={f'A{i}' for i in range(9)}:raise AccessError('incomplete_role_registry')
        if papers.store._instance_id!=store._instance_id or identity.store._instance_id!=store._instance_id:
            raise AccessError('role_store_mismatch')
        self.papers,self.registry=papers,registry
        self.max_calls,self.lease_seconds,self.execution_mode=max_calls,lease_seconds,execution_mode

    def _save(self,c,kind,oid,payload,refs):
        _validate_payload(kind,payload)
        return self.store._insert(c,kind,oid,payload,_refs(tuple(refs)))

    def _save_run(self,c,rid,p):
        # p is server-owned execution state, never an unvalidated role response.
        return self._save(c,'run',rid,p,_embedded_refs(p))

    def _raw_run(self,c,rid):
        try:identifier(rid)
        except ValueError:raise AccessError('not_found',404) from None
        ref,p=self._current(c,'run',rid)
        if p.get('type')!='ict_role_run':raise AccessError('not_found',404)
        goal_ref=ArtifactRef.from_dict(p['goal_ref']);goal=self.store._load(c,goal_ref)
        if goal.get('type')!='ict_role_goal' or goal['owner_id']!=p['owner_id']:raise AccessError('role_context_invalid',409)
        return ref,p,goal_ref,goal

    def _scope(self,c,actor,goal):
        if actor.id!=goal['owner_id']:raise AccessError('not_found',404)
        self.papers._owned_class(c,actor,goal['class_id'])
        if goal['learner_id'] is not None:
            learner_binding(c,actor.id,goal['class_id'],goal['learner_id'],expected_version=goal['membership_version'])

    def _owned_run(self,c,token,rid,*,current=False):
        actor=self.auth.require_in_transaction(c,token,role='teacher')
        ref,p,goal_ref,goal=self._raw_run(c,rid);self._scope(c,actor,goal)
        if current and self._stale_inputs(c,p,goal_ref):raise AccessError('stale_role_inputs',409)
        return actor,ref,p,goal_ref,goal

    def _stale_inputs(self,c,p,goal_ref):
        roots=[goal_ref,*[ArtifactRef.from_dict(s['output_ref']) for s in p['steps'].values() if s.get('output_ref')]]
        stale=[]
        for old in self.store._closure(c,_refs(tuple(roots))):
            row=c.execute('SELECT current_version FROM ict_objects WHERE kind=? AND object_id=?',(old.kind,old.id)).fetchone()
            if row is None or row[0]!=old.version:stale.append(dict(ref=old.to_dict(),current_version=row[0] if row else None))
        return stale

    def _view(self,ref,p):
        steps={}
        for key,s in p['steps'].items():
            steps[key]={k:deepcopy(s.get(k)) for k in ('agent_id','status','output_ref')}
            steps[key]['attempts']=[{k:deepcopy(a.get(k)) for k in ('request_ref','response_ref','status','delivery')} for a in s['attempts']]
        return dict(id=ref.id,run_ref=ref.to_dict(),goal_ref=p['goal_ref'],source_paper_ref=p['source_paper_ref'],
            status=p['status'],execution_mode=p['execution_mode'],binding_ready=False,calls_used=p['calls_used'],
            max_calls=p['max_calls'],steps=steps,remote_cancel_verified=False)

    def create(self,token,*,source_paper_id,candidate_refs=None,command_id):
        request=dict(source_paper_id=source_paper_id,candidate_refs=candidate_refs)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            index,paper_ref,paper=self.papers._owned(c,actor,source_paper_id)
            classroom=self.papers._owned_class(c,actor,index['class_id'])
            if not self.papers._basis_current(c,paper_ref) or self.papers._checked(c,paper):raise AccessError('stale_or_incomplete_role_source',409)
            prior=self._prior(c,actor,command_id,'role_run_create',request)
            if prior:return prior
            raw=candidate_refs if candidate_refs is not None else list(paper['question_snapshots'].values())
            if not isinstance(raw,list) or not 1<=len(raw)<=256:raise AccessError('role_candidates_required')
            refs=[]
            for value in raw:
                try:qref=ArtifactRef.from_dict(value)
                except ValueError:raise AccessError('invalid_role_candidate') from None
                if qref.kind!='question':raise AccessError('invalid_role_candidate')
                current,q=self.papers.questions._owned(c,actor,qref.id)
                if current!=qref or q.get('scope_id')!=classroom['scope_id'] or not self.papers._basis_current(c,qref):
                    raise AccessError('role_candidate_revision_changed',409)
                if self.papers.questions._view(c,qref)['canonical'] is None:raise AccessError('role_candidate_not_confirmed',409)
                refs.append(qref)
            if len(refs)!=len(set(refs)):raise AccessError('duplicate_role_candidate')
            rid=uuid.uuid4().hex;goal=dict(type='ict_role_goal',owner_id=actor.id,class_id=index['class_id'],
                learner_id=paper.get('learner_id'),membership_version=paper.get('learner_membership_version'),
                source_paper_ref=paper_ref.to_dict(),candidate_refs=[r.to_dict() for r in refs],requirements=paper['requirements'],
                max_calls=self.max_calls,max_revision_rounds=2,execution_mode=self.execution_mode,
                protocol='ict-agent-v1',prompt_hashes={k:v.prompt_sha256 for k,v in self.registry.items()})
            # Canonical requirements already contain backend scope/goal refs.
            # Declare the verified source closure, never adopt embedded model
            # references just because they happen to exist in the database.
            roots=self.store._closure(c,_refs(tuple([paper_ref,*refs])))
            goal_ref=self._save(c,'goal',rid+'-role-goal',goal,roots)
            p=dict(type='ict_role_run',owner_id=actor.id,goal_ref=goal_ref.to_dict(),source_paper_ref=paper_ref.to_dict(),
                execution_mode=self.execution_mode,max_calls=self.max_calls,calls_used=0,
                status='queued' if self.execution_mode=='fixture' else 'awaiting_binding',
                steps={'plan':dict(agent_id='A0',status='queued',attempts=[],output_ref=None)})
            ref=self._save_run(c,rid,p);result=self._view(ref,p)
            self._remember(c,actor,command_id,'role_run_create',request,result)
            audit(c,actor.id,'role_run_created',self._now(),class_id=index['class_id'],target_id=rid)
            return result

    def get(self,token,run_id):
        with self.store._connection(True) as c:
            _,ref,p,goal_ref,_=self._owned_run(c,token,run_id)
            result=self._view(ref,p);stale=self._stale_inputs(c,p,goal_ref)
            result.update(input_revisions_current=not stale,stale_inputs=stale)
            if stale and p['status'] not in ('cancelled','needs_reconciliation','needs_authorization'):
                result.update(stored_status=p['status'],status='stale_input')
            return result

    def _allowed(self,c,refs):
        closure=self.store._closure(c,_refs(tuple(refs)))
        tokens={r.token for r in closure}
        for r in closure:
            tokens.add(r.id)
            if r.kind=='goal':
                context=self.store._load(c,r)
                if context.get('type')=='ict_role_goal':
                    # Canonical audience_ref is a real class/student identity,
                    # not an artifact token. Only this already-authorized root
                    # supplies these aliases; never accept model-provided IDs.
                    audience=('learner-'+context['learner_id'] if context['learner_id'] is not None else 'class-'+context['class_id'])
                    if context['requirements']['audience_ref']!=audience:raise AccessError('role_audience_context_invalid',409)
                    tokens.add(audience)
            if r.kind=='question':
                q=self.store._load(c,r)
                if 'ref' in q:tokens.add(QuestionRef.from_dict(q['ref']).token)
        return frozenset(tokens),frozenset(closure)

    def _packet(self,c,request_ref):
        q=self.store._load(c,request_ref)
        packet={k:deepcopy(q[k]) for k in ('call_id','step_key','agent_id','task_id','protocol','prompt_sha256','execution_mode','parameters')}
        packet['inputs']=[dict(ref=value,payload=self.store._load(c,ArtifactRef.from_dict(value))) for value in q['input_refs']]
        encoded=_json(packet)
        if _hash(packet)!=q['packet_sha256']:raise AccessError('role_request_corrupted',409)
        return encoded

    def prepare(self,token,run_id,*,step_key,agent_id,input_refs,parameters,expected_ref,command_id):
        try:identifier(step_key);refs=_refs(input_refs)
        except (ValueError,StoreError):raise AccessError('invalid_role_call_inputs') from None
        parameters=_parameters(parameters)
        request=dict(step_key=step_key,agent_id=agent_id,input_refs=[r.to_dict() for r in refs],parameters=parameters,expected_ref=expected_ref)
        with self.store._connection(True) as c:
            actor,ref,p,goal_ref,goal=self._owned_run(c,token,run_id,current=True)
            if p['execution_mode']!=self.execution_mode:raise AccessError('role_execution_mode_changed',409)
            prior=self._prior(c,actor,command_id,'role_prepare',dict(run_id=run_id,**request))
            if prior:
                request_ref=ArtifactRef.from_dict(prior['request_ref'])
                return PreparedCall(run_id,step_key,request_ref,False,self._packet(c,request_ref),prior['lease_id'],token)
            self._expected(expected_ref,ref)
            if p['execution_mode']=='unbound':raise AccessError('role_binding_unavailable',409)
            step=p['steps'].get(step_key)
            if step is None or step['agent_id']!=agent_id or agent_id not in self.registry:raise AccessError('role_step_mismatch',409)
            if (any(p['steps'][k]['status']!='accepted' for k in step.get('depends_on',()))
                    or step.get('human_gate') and not step.get('gate_approved')):
                raise AccessError('role_dependencies_or_gate_pending',409)
            if p['status'] in ('cancelled','needs_reconciliation','stale_input','needs_authorization') or step['status'] not in ('queued','retryable'):
                raise AccessError('role_step_not_ready',409)
            if any(s['status']=='calling' for s in p['steps'].values()):raise AccessError('role_call_inflight',409)
            if p['calls_used']>=p['max_calls']:raise AccessError('call_budget_exhausted',409)
            role=self.registry[agent_id]
            if role.protocol!=goal['protocol'] or role.prompt_sha256!=goal['prompt_hashes'][agent_id]:raise AccessError('role_binding_changed',409)
            allowed_roots=[goal_ref]
            allowed_roots.extend(ArtifactRef.from_dict(s['output_ref']) for s in p['steps'].values() if s.get('output_ref'))
            _,allowed=self._allowed(c,allowed_roots)
            if not set(refs)<=allowed or not _embedded_refs(parameters)<=allowed:raise AccessError('unauthorized_role_input',403)
            call_id=uuid.uuid4().hex;lease_id=uuid.uuid4().hex
            q=dict(type='ict_role_request',owner_id=actor.id,call_id=call_id,step_key=step_key,agent_id=agent_id,task_id=run_id,
                protocol=role.protocol,prompt_sha256=role.prompt_sha256,execution_mode=p['execution_mode'],
                parameters=parameters,input_refs=[r.to_dict() for r in refs])
            packet={k:deepcopy(q[k]) for k in ('call_id','step_key','agent_id','task_id','protocol','prompt_sha256','execution_mode','parameters')}
            packet['inputs']=[dict(ref=r.to_dict(),payload=self.store._load(c,r)) for r in refs]
            encoded=_json(packet);q['packet_sha256']=_hash(packet)
            authorization=[ArtifactRef.from_dict(p['plan_ref'])] if p.get('plan_ref') else []
            if authorization:q['authorization_ref']=authorization[0].to_dict()
            if step.get('gate_ref'):
                gate=ArtifactRef.from_dict(step['gate_ref']);authorization.append(gate);q['gate_authorization_ref']=gate.to_dict()
            input_closure=self.store._closure(c,_refs(tuple([goal_ref,*refs,*authorization,*_embedded_refs(parameters)])))
            request_ref=self._save(c,'step',run_id+'-request-'+call_id,q,input_closure)
            step['attempts'].append(dict(request_ref=request_ref.to_dict(),response_ref=None,lease_id=lease_id,
                lease_expires=self._now()+self.lease_seconds,status='calling',delivery='unknown'))
            step['status']='calling';p['calls_used']+=1;p['status']='calling'
            self._save_run(c,run_id,p)
            self._remember(c,actor,command_id,'role_prepare',dict(run_id=run_id,**request),dict(request_ref=request_ref.to_dict(),lease_id=lease_id))
            audit(c,actor.id,'role_call_prepared',self._now(),class_id=goal['class_id'],target_id=run_id)
            return PreparedCall(run_id,step_key,request_ref,True,encoded,lease_id,token)

    def _prepared(self,c,prepared):
        if not isinstance(prepared,PreparedCall):raise AccessError('internal_role_receipt_required')
        ref,p,goal_ref,goal=self._raw_run(c,prepared.run_id)
        step=p['steps'].get(prepared.step_key)
        if step is None:raise AccessError('role_call_not_registered',409)
        found=next((a for a in step['attempts'] if a['request_ref']==prepared.request_ref.to_dict()),None)
        if found is None or found['lease_id']!=prepared._lease_id:raise AccessError('role_call_not_registered',409)
        q=self.store._load(c,prepared.request_ref)
        if q['task_id']!=prepared.run_id or q['step_key']!=prepared.step_key:raise AccessError('role_request_corrupted',409)
        return ref,p,goal_ref,goal,step,found,q

    def _disposition(self,c,prepared,p,goal_ref,goal,attempt):
        if p['status']=='cancelled':return 'cancelled'
        try:
            actor=self.auth.require_in_transaction(c,prepared._token,role='teacher');self._scope(c,actor,goal)
        except AccessError:return 'authorization_changed'
        if not self.papers._basis_current(c,goal_ref):return 'stale_input'
        if attempt['status']!='calling' or self._now()>=attempt['lease_expires']:return 'lease_expired'
        return 'received'

    def _receipt_result(self,ref,p,attempt,receipt):
        return dict(status=p['status'],run_ref=ref.to_dict(),response_ref=attempt['response_ref'],
                    disposition=receipt['disposition'],wire_valid=receipt['wire_valid'],validation_error=receipt['validation_error'])

    def record_response(self,prepared,raw):
        captured=None;error=None;wire_valid=False
        if isinstance(raw,str):
            try:encoded=raw.encode('utf-8')
            except UnicodeError:encoded=raw.encode('utf-8',errors='surrogatepass');error=dict(code='invalid_unicode',field='')
            if error is None and len(encoded)<=MAX_BYTES:captured=raw
            elif error is None:error=dict(code='max_bytes',field='')
        else:encoded=b'';error=dict(code='invalid_raw_type',field='')
        raw_hash=hashlib.sha256(encoded).hexdigest()
        with self.store._connection(True) as c:
            ref,p,goal_ref,goal,step,attempt,q=self._prepared(c,prepared)
            if attempt['response_ref']:
                receipt=self.store._load(c,ArtifactRef.from_dict(attempt['response_ref']))
                if receipt['raw_sha256']!=raw_hash or receipt['raw_bytes']!=len(encoded):raise AccessError('role_response_conflict',409)
                _,saved=self._current(c,'step',prepared.request_ref.id+'-result')
                return deepcopy(saved['result'])
            disposition=('superseded_attempt' if attempt is not step['attempts'][-1] and p['status']!='cancelled'
                         else self._disposition(c,prepared,p,goal_ref,goal,attempt))
            if error is None:
                inputs=tuple(ArtifactRef.from_dict(x) for x in q['input_refs']);tokens,allowed=self._allowed(c,inputs)
                try:
                    value=validate_output(captured,expected_agent=q['agent_id'],expected_task_id=prepared.run_id,allowed_evidence_refs=tokens)
                    # Escaped JSON can decode to an unpaired surrogate although
                    # raw bytes are valid UTF-8. Reject before a wire-valid
                    # receipt can enter the durable semantic application path.
                    _json(value)
                    if not _embedded_refs(value)<=allowed:raise IctContractError('unauthorized_embedded_reference')
                    wire_valid=True
                except UnicodeError:
                    error=dict(code='invalid_output_encoding',field='')
                except (IctContractError,StoreError,ValueError) as exc:
                    error=dict(code=exc.code if isinstance(exc,IctContractError) else 'invalid_output_reference',field=getattr(exc,'field',''))
                    try:error['field'].encode('utf-8')
                    except UnicodeError:error['field']=''
            status={'cancelled':'cancelled','authorization_changed':'needs_authorization','stale_input':'stale_input',
                    'lease_expired':'needs_reconciliation','superseded_attempt':'superseded'}.get(disposition)
            if status is None:status='response_ready' if wire_valid else 'response_rejected'
            receipt=dict(type='ict_role_response',owner_id=goal['owner_id'],request_ref=prepared.request_ref.to_dict(),
                execution_mode=p['execution_mode'],raw=captured,raw_sha256=raw_hash,raw_bytes=len(encoded),
                wire_valid=wire_valid,validation_error=error,disposition=disposition)
            try:
                # Account for JSON escaping AND the artifact hash envelope, not
                # just wire byte count. Keep a digest if raw capture cannot fit;
                # a technical capture limit is not a successful AI response.
                _json(dict(kind='step',id=prepared.request_ref.id+'-response',payload=receipt,inputs=[prepared.request_ref.to_dict()]))
            except StoreError as exc:
                if str(exc)!='payload_size':raise
                receipt.update(raw=None,wire_valid=False,validation_error=dict(code='receipt_capture_budget',field=''))
                if status=='response_ready':status='response_rejected'
            response_ref=self._save(c,'step',prepared.request_ref.id+'-response',receipt,[prepared.request_ref])
            attempt.update(response_ref=response_ref.to_dict(),status=status,delivery='received')
            if disposition!='superseded_attempt':step['status']=status;p['status']=status
            new=self._save_run(c,prepared.run_id,p)
            # Retry result is stored separately as a stable server receipt. It
            # does not mutate the response artifact or create a circular edge.
            result=self._receipt_result(new,p,attempt,receipt)
            result_ref=self._save(c,'step',prepared.request_ref.id+'-result',dict(type='ict_role_receipt_result',result=result),[new,response_ref])
            # No run edge to result_ref: its historical new-run ref stays stable.
            return result

    def record_failure(self,prepared,*,code,delivery):
        if delivery not in ('not_sent','unknown') or not isinstance(code,str) or not re.fullmatch('[a-z][a-z0-9_]{0,79}',code):
            raise AccessError('invalid_role_failure')
        with self.store._connection(True) as c:
            ref,p,_,goal,step,attempt,_=self._prepared(c,prepared)
            if attempt.get('error_code')==code and attempt['delivery']==delivery:return self._view(ref,p)
            if attempt['response_ref']:raise AccessError('role_response_already_recorded',409)
            if attempt['status']!='calling':raise AccessError('role_call_already_resolved',409)
            attempt.update(delivery=delivery,status='retryable' if delivery=='not_sent' else 'needs_reconciliation',error_code=code)
            if p['status']!='cancelled':step['status']=attempt['status'];p['status']=attempt['status']
            new=self._save_run(c,prepared.run_id,p)
            audit(c,goal['owner_id'],'role_call_transport_failed',self._now(),class_id=goal['class_id'],target_id=prepared.run_id)
            return self._view(new,p)

    def response(self,token,run_id,step_key):
        with self.store._connection(True) as c:
            _,_,p,_,_=self._owned_run(c,token,run_id)
            step=p['steps'].get(step_key)
            if step is None or not step['attempts'] or not step['attempts'][-1]['response_ref']:raise AccessError('role_response_not_available',409)
            ref=ArtifactRef.from_dict(step['attempts'][-1]['response_ref'])
            result=deepcopy(self.store._load(c,ref));result['response_ref']=ref.to_dict();return result

    def recover(self,token,run_id,*,expected_ref,command_id):
        request=dict(run_id=run_id,expected_ref=expected_ref)
        with self.store._connection(True) as c:
            actor,ref,p,_,goal=self._owned_run(c,token,run_id)
            prior=self._prior(c,actor,command_id,'role_recover',request)
            if prior:return prior
            self._expected(expected_ref,ref)
            for step in p['steps'].values():
                if step['status']=='calling' and self._now()>=step['attempts'][-1]['lease_expires']:
                    step['status']='needs_reconciliation';step['attempts'][-1]['status']='needs_reconciliation'
                    if p['status']!='cancelled':p['status']='needs_reconciliation'
            new=self._save_run(c,run_id,p);result=self._view(new,p)
            self._remember(c,actor,command_id,'role_recover',request,result)
            audit(c,actor.id,'role_run_recovered',self._now(),class_id=goal['class_id'],target_id=run_id)
            return result

    def cancel(self,token,run_id,*,reason,command_id):
        if not isinstance(reason,str) or not 5<=len(reason.strip())<=2000:raise AccessError('role_cancel_reason_required')
        request=dict(run_id=run_id,reason=reason)
        with self.store._connection(True) as c:
            actor,_,p,_,goal=self._owned_run(c,token,run_id)
            prior=self._prior(c,actor,command_id,'role_cancel',request)
            if prior:return prior
            p['status']='cancelled';p['cancel_reason']=reason;p['cancelled_at']=self._now()
            new=self._save_run(c,run_id,p);result=self._view(new,p)
            self._remember(c,actor,command_id,'role_cancel',request,result)
            audit(c,actor.id,'role_run_cancelled_locally',self._now(),class_id=goal['class_id'],target_id=run_id)
            return result
