"""Internal synchronous durable dispatcher. No cloud driver or public endpoint.

The trusted driver must honor its deadline; this layer uses no orphan timeout
threads and does not claim to forcibly cancel a provider. Expired/uncertain
attempts are quarantined. Fixture execution is explicit, never a fallback.
"""
from dataclasses import dataclass,field
import hashlib
import re
from types import MappingProxyType
from typing import Callable

from .identity import AccessError,audit
from .models import ArtifactRef,QuestionRef
from .planning import ValidatedPlan,bind_step_inputs,PlanError
from .store import _refs


@dataclass(frozen=True)
class RoleRequest:
    run_id:str
    step_key:str
    agent_id:str
    protocol:str
    prompt_sha256:str
    execution_mode:str
    request_ref:ArtifactRef
    deadline:float
    packet:str=field(repr=False)


@dataclass(frozen=True)
class RoleDriver:
    agent_id:str
    protocol:str
    prompt_sha256:str
    execution_mode:str
    invoke:Callable[[RoleRequest],str]=field(repr=False,compare=False)


class RoleDeliveryError(Exception):
    """Trusted transport assertion, not a model/user field. No raw error text."""
    def __init__(self,code,delivery):
        if delivery not in ('not_sent','unknown') or not isinstance(code,str) or not re.fullmatch('[a-z][a-z0-9_]{0,79}',code):
            raise ValueError('invalid_trusted_delivery_error')
        self.code,self.delivery=code,delivery
        super().__init__(code)


class RoleDispatcher:
    def __init__(self,ledger,proposals,*,drivers=None):
        if proposals.ledger is not ledger:raise AccessError('role_service_mismatch')
        self.ledger,self.proposals,self.store=ledger,proposals,ledger.store
        self.drivers=MappingProxyType(dict(drivers or {}))

    def _driver(self,goal,role):
        d=self.drivers.get(role)
        if d is None or goal['execution_mode']=='unbound':return None
        if (not isinstance(d,RoleDriver) or d.agent_id!=role or d.protocol!=goal['protocol']
                or d.prompt_sha256!=goal['prompt_hashes'][role] or d.execution_mode!='fixture'
                or d.execution_mode!=goal['execution_mode'] or not callable(d.invoke)):
            raise AccessError('role_driver_binding_mismatch',409)
        return d

    def _inputs(self,c,p,goal_ref,key):
        if key=='plan':bound=(goal_ref,)
        else:
            plan_ref=ArtifactRef.from_dict(p['plan_ref']);plan=self.store._load(c,plan_ref)
            roots=[goal_ref,*[ArtifactRef.from_dict(s['output_ref']) for s in p['steps'].values() if s.get('output_ref')]]
            _,allowed=self.ledger._allowed(c,roots);registered={}
            def add(alias,ref):
                if alias in registered and registered[alias]!=ref:raise AccessError('role_ambiguous_input_receipt',409)
                registered[alias]=ref
            for ref in allowed:
                add(ref.token,ref);add(ref.id,ref)
                if ref.kind=='question':
                    q=self.store._load(c,ref)
                    if 'ref' in q:add(QuestionRef.from_dict(q['ref']).token,ref)
            for k,s in p['steps'].items():
                if s['status']=='accepted' and s.get('output_ref'):add(k,ArtifactRef.from_dict(s['output_ref']))
            validated=ValidatedPlan(tuple(plan['plan']),tuple(plan['order']),plan['max_calls'],plan['max_revision_rounds'])
            try:bound=bind_step_inputs(validated,key,completed_refs=registered)
            except PlanError:raise AccessError('role_input_not_registered_receipt',409) from None
        # Actual payloads, not just reference labels, reach the driver under the
        # original packet hash. Include root context and full authorized lineage.
        return self.store._closure(c,_refs(tuple([goal_ref,*bound])))

    def _view(self,token,rid,dispatch_status):
        view=self.ledger.get(token,rid);view['dispatch_status']=dispatch_status;return view

    def _reserve(self,token,rid,command_id):
        l=self.ledger;request=dict(run_id=rid)
        with self.store._connection(True) as c:
            actor,ref,p,goal_ref,goal=l._owned_run(c,token,rid,current=True)
            prior=l._prior(c,actor,command_id,'role_dispatch',request)
            if prior:return prior
            action='wait';key=None;reason=p['status'];inputs=[];parameters={}
            blocked=p['status'] in ('cancelled','needs_reconciliation','needs_authorization','stale_input')
            if not blocked:
                key=next((k for k,s in p['steps'].items() if s['status']=='response_ready'),None)
                if key is not None:action='apply'
                elif any(s['status']=='calling' for s in p['steps'].values()):reason='calling'
                else:
                    order=['plan']
                    if p.get('plan_ref'):order+=self.store._load(c,ArtifactRef.from_dict(p['plan_ref']))['order']
                    key=next((k for k in order if p['steps'][k]['status'] in ('queued','retryable')),None)
                    if key is not None:
                        step=p['steps'][key]
                        if self._driver(goal,step['agent_id']) is None:reason='awaiting_binding'
                        else:
                            inputs=[r.to_dict() for r in self._inputs(c,p,goal_ref,key)]
                            parameters=step.get('parameters',{});action='dispatch'
                    elif any(s['status']=='waiting_human' for s in p['steps'].values()):reason='waiting_human'
            reserved=dict(action=action,reason=reason,step_key=key,expected_ref=ref.to_dict(),input_refs=inputs,parameters=parameters,
                          agent_id=p['steps'][key]['agent_id'] if key is not None else None)
            l._remember(c,actor,command_id,'role_dispatch',request,reserved)
            return reserved

    def _apply(self,token,rid,key,command):
        with self.store._connection(True) as c:
            _,ref,p,goal_ref,_=self.ledger._owned_run(c,token,rid)
            if (p['status'] in ('cancelled','needs_reconciliation','needs_authorization','stale_input')
                    or self.ledger._stale_inputs(c,p,goal_ref) or p['steps'][key]['status']!='response_ready'):
                return self.ledger._view(ref,p)
        return self.proposals.apply(token,rid,key,expected_ref=ref.to_dict(),command_id=command)

    def advance(self,token,run_id,*,command_id):
        l=self.ledger
        # Turn a crash with an expired lease into explicit reconciliation; no send.
        with self.store._connection(True) as c:
            _,ref,p,_,_=l._owned_run(c,token,run_id,current=True)
            expired=any(s['status']=='calling' and l._now()>=s['attempts'][-1]['lease_expires'] for s in p['steps'].values())
        prefix='dispatch-'+hashlib.sha256((run_id+'\0'+str(command_id)).encode()).hexdigest()[:40]
        if expired:l.recover(token,run_id,expected_ref=ref.to_dict(),command_id=prefix+'-recover')
        reservation=self._reserve(token,run_id,command_id);key=reservation['step_key']
        if reservation['action']=='wait':return self._view(token,run_id,reservation['reason'])
        if reservation['action']=='apply':
            self._apply(token,run_id,key,prefix+'-apply');return self._view(token,run_id,'stored_response_processed')
        with self.store._connection(True) as c:
            actor,_,p,_,goal=l._owned_run(c,token,run_id,current=True)
            prior=l._prior(c,actor,prefix+'-prepare','role_prepare',dict(run_id=run_id,step_key=key,
                agent_id=reservation['agent_id'],input_refs=reservation['input_refs'],parameters=reservation['parameters'],
                expected_ref=reservation['expected_ref']))
            captured=prior and any(a['request_ref']==prior['request_ref'] and a['response_ref'] for a in p['steps'][key]['attempts'])
            driver=self._driver(goal,reservation['agent_id'])
        if captured:
            self._apply(token,run_id,key,prefix+'-apply');return self._view(token,run_id,'stored_response_processed')
        if driver is None:return self._view(token,run_id,'awaiting_binding')
        prepared=l.prepare(token,run_id,step_key=key,agent_id=reservation['agent_id'],
            input_refs=tuple(ArtifactRef.from_dict(r) for r in reservation['input_refs']),parameters=reservation['parameters'],
            expected_ref=reservation['expected_ref'],command_id=prefix+'-prepare')
        if prepared.is_new:
            with self.store._connection(True) as c:
                l._owned_run(c,token,run_id,current=True)
                current,p,_,_,step,attempt,_=l._prepared(c,prepared)
                deadline=attempt['lease_expires'];expired=l._now()>=deadline
                latest=attempt is step['attempts'][-1]
                calling=p['status']=='calling' and step['status']=='calling' and attempt['status']=='calling'
                can_send=latest and calling and not expired
                needs_recovery=latest and calling and expired
            if not can_send:
                if needs_recovery:l.recover(token,run_id,expected_ref=current.to_dict(),command_id=prefix+'-send-recover')
                return self._view(token,run_id,'not_current_before_send')
            request=RoleRequest(run_id,key,driver.agent_id,driver.protocol,driver.prompt_sha256,driver.execution_mode,
                                prepared.request_ref,deadline,prepared.packet)
            try:raw=driver.invoke(request)
            except RoleDeliveryError as exc:l.record_failure(prepared,code=exc.code,delivery=exc.delivery)
            except Exception:l.record_failure(prepared,code='driver_error',delivery='unknown')
            else:l.record_response(prepared,raw)
        self._apply(token,run_id,key,prefix+'-apply')
        return self._view(token,run_id,'attempt_processed' if prepared.is_new else 'command_replayed_no_send')

    def approve_gate(self,token,run_id,step_key,*,expected_ref,confirmed,reason,command_id):
        if confirmed is not True or not isinstance(reason,str) or not 5<=len(reason.strip())<=2000:
            raise AccessError('role_gate_confirmation_required')
        l=self.ledger;request=dict(run_id=run_id,step_key=step_key,expected_ref=expected_ref,confirmed=confirmed,reason=reason)
        with self.store._connection(True) as c:
            actor,ref,p,_,goal=l._owned_run(c,token,run_id,current=True)
            prior=l._prior(c,actor,command_id,'role_gate',request)
            if prior:return prior
            l._expected(expected_ref,ref);step=p['steps'].get(step_key)
            if (p['status'] in ('cancelled','needs_reconciliation','needs_authorization','stale_input') or step is None
                    or not step.get('human_gate') or step['status']!='waiting_human'
                    or any(p['steps'][k]['status']!='accepted' for k in step['depends_on'])):
                raise AccessError('role_gate_not_ready',409)
            gate=l._save(c,'policy',prefix_id(run_id,step_key),dict(type='ict_role_dispatch_gate',owner_id=actor.id,
                run_id=run_id,step_key=step_key,reason=reason,confirmed_at=l._now(),plan_ref=p['plan_ref'],
                teacher_paper_approval=False),[ArtifactRef.from_dict(p['plan_ref'])])
            step.update(gate_approved=True,gate_ref=gate.to_dict(),status='queued');p['status']='planned'
            new=l._save_run(c,run_id,p);result=l._view(new,p)
            l._remember(c,actor,command_id,'role_gate',request,result)
            audit(c,actor.id,'role_dispatch_gate_confirmed',l._now(),class_id=goal['class_id'],target_id=run_id)
            return result


def prefix_id(rid,key):return rid+'-gate-'+key
