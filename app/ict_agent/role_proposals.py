"""Apply stored wire output to unpublished proposals, never to learning facts.

The current driver profile is fixture-only. A pass-shaped review is not a cloud
receipt, a teacher approval, or an ict_papers/ict_tasks publication record.
"""
from copy import deepcopy
import json
import uuid

from .contracts import IctContractError,validate_output,reference_token
from .identity import AccessError,audit
from .models import ArtifactRef,QuestionRef
from .paper_checks import check_paper
from .papers import DRAFT_FIELDS,QUALITY_CHECKS
from .planning import PlanError,validate_plan
from .role_calls import _parameters
from .store import _embedded_refs,_refs,_hash
from .exposure import observe_exposure


class ProposalRejected(ValueError):
    def __init__(self,*blockers):self.blockers=tuple(blockers)


class RoleProposalService:
    def __init__(self,ledger):self.ledger,self.store=ledger,ledger.store

    def _save(self,c,kind,oid,payload,refs):
        closure=self.store._closure(c,_refs(tuple(refs)))
        if not _embedded_refs(payload)<=set(closure):raise ProposalRejected('proposal_dependency_not_authorized')
        return self.ledger._save(c,kind,oid,payload,closure)

    def _plan(self,c,p,goal_ref,goal,receipt_ref,data):
        remaining=p['max_calls']-p['calls_used']
        tokens,_=self.ledger._allowed(c,(goal_ref,))
        try:
            plan=validate_plan(data,registry=self.ledger.registry,input_refs=tokens,
                max_agent_calls=max(1,remaining),max_revision_rounds=goal['max_revision_rounds'])
        except PlanError as exc:raise ProposalRejected('plan_'+str(exc)) from None
        if data['status']!='proposed':return None,'waiting_input'
        if not plan.steps:raise ProposalRejected('plan_empty')
        if len(plan.steps)>remaining:raise ProposalRejected('plan_call_budget_exceeded')
        if any(s['step_key']=='plan' for s in plan.steps):raise ProposalRejected('plan_reserved_control_step')
        steps=deepcopy(data['result']['plan'])
        for item in steps:
            try:item['parameters']=_parameters(item['parameters'])
            except AccessError as exc:raise ProposalRejected('plan_'+exc.code) from None
        proposal=dict(type='ict_role_plan_proposal',execution_mode=p['execution_mode'],owner_id=goal['owner_id'],
            goal_ref=goal_ref.to_dict(),response_ref=receipt_ref.to_dict(),plan=steps,order=list(plan.topological_order),
            max_calls=p['max_calls'],max_revision_rounds=goal['max_revision_rounds'],proposal=True,publishable=False)
        ref=self._save(c,'policy',data['task_id']+'-plan-proposal',proposal,[goal_ref,receipt_ref])
        p['plan_ref']=ref.to_dict()
        for item in steps:
            status='waiting_dependency' if item['depends_on'] else 'waiting_human' if item['human_gate'] else 'queued'
            p['steps'][item['step_key']]=dict(agent_id=item['agent_id'],status=status,output_ref=None,attempts=[],
                depends_on=item['depends_on'],input_refs=item['input_refs'],parameters=item['parameters'],
                acceptance_checks=item['acceptance_checks'],human_gate=item['human_gate'],gate_approved=False)
        return ref,'accepted'

    def _paper_check(self,c,goal_ref,goal,draft,extra_refs):
        source=self.store._load(c,ArtifactRef.from_dict(goal['source_paper_ref']))
        questions={}
        for raw in goal['candidate_refs']:
            q=self.ledger.papers.questions._view(c,ArtifactRef.from_dict(raw))['canonical']
            if q is None:raise ProposalRejected('proposal_candidate_not_confirmed')
            questions[QuestionRef.from_dict(q['ref'])]=q
        requirements=goal['requirements'];observation=None;history=()
        if requirements['avoid_recent'] or requirements['paper_type']=='retest':
            if goal['learner_id'] is None:raise ProposalRejected('proposal_personal_binding_required')
            questions,observation,history=observe_exposure(c,self.store,goal['owner_id'],goal['class_id'],goal['learner_id'],questions,
                now=self.ledger._now(),recent_days=requirements.get('recent_days',14),expected_version=goal['membership_version'])
        basis=self.store._closure(c,_refs(tuple([goal_ref,*extra_refs,*history])))
        errors=self.ledger.papers._error_basis(c,source)
        checked=check_paper(draft,questions=questions,basis_refs=basis,requirements=requirements,basis_records=errors)
        if checked.blockers:raise ProposalRejected(*checked.blockers)
        if errors:
            skills={s for record in errors.values() for s in record['skills']}
            candidates={ref.token:q for ref,q in questions.items()}
            selected=set(checked.normalized_paper['question_snapshots'])
            if any(not set(candidates[token]['skills'])&skills for token in selected):
                raise ProposalRejected('candidate_not_related_to_confirmed_error')
            for rationale in checked.normalized_paper['selection_rationale']:
                if requirements['paper_type'] in ('remedial','retest') and not rationale['source_error_refs']:
                    raise ProposalRejected('selection_error_mapping_missing')
                qskills=set(candidates[reference_token(rationale['question_ref'])]['skills'])
                for raw in rationale['source_error_refs']:
                    token=reference_token(raw)
                    matches=[record for ref,record in errors.items() if token in (ref.token,ref.id)]
                    if len(matches)!=1 or not qskills&set(matches[0]['skills']):
                        raise ProposalRejected('selection_error_mapping_not_supported')
        return checked.normalized_paper,observation,history,basis

    def _paper(self,c,p,goal_ref,goal,receipt_ref,data):
        if data['status']!='proposed':return None,'waiting_input'
        normalized,observation,history,basis=self._paper_check(c,goal_ref,goal,data['result'],[receipt_ref])
        oid=uuid.uuid4().hex
        if observation is not None:
            observed=self._save(c,'policy',oid+'-proposal-exposure',observation,[goal_ref,*history])
            normalized['exposure_observation_ref']=observed.to_dict();basis=_refs(tuple([*basis,observed]))
            normalized['basis_refs']=[r.to_dict() for r in basis]
        normalized.update(type='ict_role_paper_proposal',proposal=True,publishable=False,mode='fixture_proposal',
            execution_mode=p['execution_mode'],owner_id=goal['owner_id'],run_id=data['task_id'],
            goal_ref=goal_ref.to_dict(),response_ref=receipt_ref.to_dict(),requirements=deepcopy(goal['requirements']),
            actual_agent_a5_called=False,teacher_approved=False)
        return self._save(c,'paper',oid,normalized,basis),'accepted'

    def _review(self,c,p,goal_ref,goal,receipt_ref,request,data):
        result=data['result'];raw_target=result['reviewed_object_ref']
        if data['status']!='proposed' or raw_target is None:return None,'waiting_input'
        try:target=ArtifactRef.from_dict(raw_target)
        except ValueError:raise ProposalRejected('review_target_not_versioned') from None
        direct={ArtifactRef.from_dict(r) for r in request['input_refs']}
        registered={ArtifactRef.from_dict(s['output_ref']) for s in p['steps'].values()
                    if s['agent_id']=='A4' and s['status']=='accepted' and s.get('output_ref')}
        if target not in direct or target not in registered or result['object_type']!='paper' or result['reviewed_version']!=target.version:
            raise ProposalRejected('review_target_not_run_proposal')
        current,paper=self.ledger._current(c,'paper',target.id)
        if current!=target:raise AccessError('stale_role_review_target',409)
        if paper.get('type')!='ict_role_paper_proposal' or paper.get('run_id')!=data['task_id']:
            raise ProposalRejected('review_target_not_run_proposal')
        _,observed,_,_=self._paper_check(c,goal_ref,goal,{k:deepcopy(paper[k]) for k in DRAFT_FIELDS},[target])
        if paper.get('exposure_observation_ref'):
            previous=self.store._load(c,ArtifactRef.from_dict(paper['exposure_observation_ref']))
            without_time=lambda v:{k:x for k,x in v.items() if k!='observed_at'}
            if observed is None or _hash(without_time(previous))!=_hash(without_time(observed)):
                raise ProposalRejected('review_exposure_observation_changed')
        closure=self.store._closure(c,(target,))
        if result['verdict']=='pass':
            checks=result['checks']
            if len({x['check_name'] for x in checks})!=len(checks) or not QUALITY_CHECKS<={x['check_name'] for x in checks}:
                raise ProposalRejected('review_quality_checks_missing')
            evidence=list(data['evidence_refs'])+[r for item in checks for r in item['basis_refs']]
            # Canonical version+digest tokens and structured ArtifactRefs are
            # equivalent identities. Opaque IDs/labels cannot satisfy coverage.
            covered={reference_token(value) for value in evidence}
            if not {ref.token for ref in closure}<=covered:raise ProposalRejected('review_input_coverage_missing')
        proposal=dict(type='ict_role_review_proposal',method='agent_proposal',execution_mode=p['execution_mode'],
            owner_id=goal['owner_id'],goal_ref=goal_ref.to_dict(),response_ref=receipt_ref.to_dict(),target_ref=target.to_dict(),
            verdict=result['verdict'],checks=deepcopy(result['checks']),issues=deepcopy(result['issues']),
            release_blockers=deepcopy(result['release_blockers']),input_refs=[r.to_dict() for r in closure],
            proposal=True,verified_cloud=False,teacher_approved=False,publishable=False)
        ref=self._save(c,'review',uuid.uuid4().hex,proposal,[goal_ref,receipt_ref,*closure])
        return ref,'accepted' if result['verdict']=='pass' else 'needs_human'

    def _advance_status(self,c,p):
        for step in p['steps'].values():
            if step['status']=='waiting_dependency' and all(p['steps'][x]['status']=='accepted' for x in step['depends_on']):
                step['status']='waiting_human' if step['human_gate'] and not step['gate_approved'] else 'queued'
        if all(s['status']=='accepted' for s in p['steps'].values()):
            papers={ArtifactRef.from_dict(s['output_ref']) for s in p['steps'].values() if s['agent_id']=='A4' and s.get('output_ref')}
            reviewed=set()
            for step in p['steps'].values():
                if step['agent_id']=='A5' and step.get('output_ref'):
                    r=self.store._load(c,ArtifactRef.from_dict(step['output_ref']))
                    if r['verdict']=='pass':reviewed.add(ArtifactRef.from_dict(r['target_ref']))
            return 'proposals_ready' if papers and papers<=reviewed else 'needs_human'
        return 'planned'

    def apply(self,token,run_id,step_key,*,expected_ref,command_id):
        ledger=self.ledger;request_data=dict(run_id=run_id,step_key=step_key,expected_ref=expected_ref)
        with self.store._connection(True) as c:
            actor,run_ref,p,goal_ref,goal=ledger._owned_run(c,token,run_id,current=True)
            if p['execution_mode']!=ledger.execution_mode or p['execution_mode']!='fixture':raise AccessError('role_binding_unavailable',409)
            if p['status'] in ('cancelled','needs_reconciliation','needs_authorization','stale_input'):raise AccessError('role_run_not_applicable',409)
            prior=ledger._prior(c,actor,command_id,'role_apply',request_data)
            if prior:return prior
            ledger._expected(expected_ref,run_ref);step=p['steps'].get(step_key)
            if step is None or step['status']!='response_ready' or not step['attempts']:raise AccessError('role_response_not_applicable',409)
            response_ref=ArtifactRef.from_dict(step['attempts'][-1]['response_ref']);receipt=self.store._load(c,response_ref)
            if receipt['disposition']!='received' or not receipt['wire_valid'] or receipt['raw'] is None:raise AccessError('role_response_not_applicable',409)
            request=self.store._load(c,ArtifactRef.from_dict(receipt['request_ref']))
            if request['agent_id']!=step['agent_id']:raise AccessError('role_response_identity_changed',409)
            tokens,allowed=ledger._allowed(c,tuple(ArtifactRef.from_dict(x) for x in request['input_refs']))
            data=validate_output(receipt['raw'],expected_agent=request['agent_id'],expected_task_id=run_id,allowed_evidence_refs=tokens)
            if not _embedded_refs(data)<=allowed:raise AccessError('unauthorized_role_reference',403)
            blockers=[];proposal=None;role=request['agent_id']
            try:
                if role=='A0':proposal,outcome=self._plan(c,p,goal_ref,goal,response_ref,data)
                elif role=='A4':proposal,outcome=self._paper(c,p,goal_ref,goal,response_ref,data)
                elif role=='A5':proposal,outcome=self._review(c,p,goal_ref,goal,response_ref,request,data)
                else:outcome='waiting_adapter';blockers=['role_adapter_unavailable']
            except ProposalRejected as exc:outcome='proposal_rejected';blockers=list(exc.blockers)
            step['status']=outcome;step['output_ref']=proposal.to_dict() if proposal else None;step['proposal_blockers']=blockers
            p['status']=self._advance_status(c,p) if outcome=='accepted' else outcome
            ref=ledger._save_run(c,run_id,p);result=ledger._view(ref,p);result['proposal_blockers']=blockers
            ledger._remember(c,actor,command_id,'role_apply',request_data,result)
            audit(c,actor.id,'role_proposal_applied' if proposal else 'role_proposal_waiting_or_rejected',ledger._now(),class_id=goal['class_id'],target_id=run_id)
            return result
