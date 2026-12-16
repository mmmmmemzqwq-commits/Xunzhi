"""Validate role plans and bind registered receipts. This module executes no tools."""
from dataclasses import dataclass
import json
import re
from types import MappingProxyType

from .contracts import validate_output, reference_token, IctContractError
from .models import ArtifactRef


class PlanError(ValueError): pass


def _freeze(value):
    if isinstance(value,dict): return MappingProxyType({k:_freeze(v) for k,v in value.items()})
    if isinstance(value,list): return tuple(_freeze(v) for v in value)
    return value


@dataclass(frozen=True)
class ValidatedPlan:
    steps: tuple
    topological_order: tuple[str, ...]
    max_agent_calls: int
    max_revision_rounds: int
    status: str = 'proposed'


def _planned(value):
    if isinstance(value,str) and value.startswith('planned:'):
        match=re.fullmatch(r'planned:([A-Za-z][A-Za-z0-9_-]{0,63})\.result',value)
        if not match: raise PlanError('invalid_planned_reference')
        return match[1]
    return None


def validate_plan(output, *, registry, input_refs, max_agent_calls, max_revision_rounds):
    if (type(max_agent_calls) is not int or max_agent_calls<1 or
            type(max_revision_rounds) is not int or max_revision_rounds<0):
        raise PlanError('invalid_backend_budget')
    try:
        data=validate_output(json.dumps(output),expected_agent='A0',
                             expected_task_id=output.get('task_id'),allowed_evidence_refs=input_refs)
    except (IctContractError,TypeError,ValueError,AttributeError):
        raise PlanError('invalid_A0_contract_or_references') from None
    result=data['result']; steps=result['plan']
    if len(steps)>max_agent_calls: raise PlanError('call_budget_exceeded')
    by_key={s['step_key']:s for s in steps}
    if len(by_key)!=len(steps): raise PlanError('duplicate_step_key')
    for s in steps:
        if s['agent_id'] not in registry: raise PlanError('unregistered_role')
        deps=s['depends_on']
        if len(set(deps))!=len(deps) or any(d not in by_key for d in deps):
            raise PlanError('invalid_dependency')
        for ref in s['input_refs']:
            dep=_planned(ref)
            if dep is not None and dep not in deps: raise PlanError('unbound_planned_dependency')
    pending=set(by_key); order=[]
    while pending:
        ready=sorted(k for k in pending if set(by_key[k]['depends_on'])<=set(order))
        if not ready: raise PlanError('cyclic_dependencies')
        order.extend(ready); pending.difference_update(ready)
    next_keys=result['next_step_keys']
    if (len(set(next_keys))!=len(next_keys) or
            any(k not in by_key or by_key[k]['depends_on'] for k in next_keys)):
        raise PlanError('next_step_not_ready')
    if data['status']!='proposed' and next_keys: raise PlanError('waiting_plan_cannot_execute')
    if data['status']=='proposed' and steps and data['task_id'] is None: raise PlanError('task_id_required')
    return ValidatedPlan(tuple(_freeze(s) for s in steps),tuple(order),
                         max_agent_calls,max_revision_rounds,data['status'])


def bind_step_inputs(plan, step_key, *, completed_refs):
    if plan.status!='proposed': raise PlanError('waiting_plan_cannot_execute')
    by_key={s['step_key']:s for s in plan.steps}
    if step_key not in by_key: raise PlanError('unknown_step')
    step=by_key[step_key]
    for dep in step['depends_on']:
        if not isinstance(completed_refs.get(dep),ArtifactRef):
            raise PlanError('dependency_not_completed')
    bound=[]
    for raw in step['input_refs']:
        dep=_planned(raw)
        # Frozen structured refs must be converted back to ordinary dicts for identity parsing.
        token=dep if dep is not None else reference_token(dict(raw) if not isinstance(raw,str) else raw)
        value=completed_refs.get(token)
        if not isinstance(value,ArtifactRef): raise PlanError('missing_registered_receipt')
        if dep is None:
            if token.startswith('question:'):
                if value.kind!='question': raise PlanError('question_snapshot_required')
            elif value.token!=token and value.id!=token:
                raise PlanError('receipt_identity_mismatch')
        bound.append(value)
    return tuple(bound)


def validate_daily_assignments(output, *, locked_paper_items, locked_task_refs=frozenset()):
    """Semantic checks after A6 contract validation; locks come from the backend."""
    if output.get('agent_id')!='A6': raise PlanError('not_A6')
    result=output['result']; assignments=result['assignments']
    tasks=set(); papers=set(); questions=set(); unknown=set()
    locked_questions=set().union(*locked_paper_items.values()) if locked_paper_items else set()
    protected=set(locked_task_refs)|set(locked_paper_items)
    for a in assignments:
        task=reference_token(a['source_task_ref'])
        if task in tasks: raise PlanError('duplicate_task')
        tasks.add(task)
        paper=reference_token(a['paper_ref']) if a['paper_ref'] is not None else None
        q=reference_token(a['question_ref']) if a['question_ref'] is not None else None
        if (paper is None)==(q is None): raise PlanError('assignment_requires_exactly_one_target')
        if q in locked_questions: raise PlanError('locked_paper_split')
        if paper is not None:
            if paper in papers: raise PlanError('duplicate_paper')
            papers.add(paper)
            if paper in locked_paper_items: protected.add(task)
        if q is not None:
            if q in questions: raise PlanError('duplicate_question')
            questions.add(q)
        if a['estimated_minutes'] is None: unknown.add(task)
    for change in result['changes_from_existing']:
        if change['action']=='remove' and reference_token(change['task_ref']) in protected:
            raise PlanError('locked_task_removed')
    budget=result['budget_summary']
    if unknown and budget is not None:
        if budget['additional_minutes'] is not None or not unknown <= set(map(reference_token,budget['unknown_items'])):
            raise PlanError('unknown_minutes_counted_as_known')
