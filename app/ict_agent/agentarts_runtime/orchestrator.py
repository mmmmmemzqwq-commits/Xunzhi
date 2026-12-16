"""Fixed A0 dispatcher for execution *inside* a deployed AgentArts runtime.

Only the host can supply the ports, model identities, acceptance time and
knowledge manifest. The ports must be authenticated and budget-aware on the
provider side; this module neither opens a socket nor emits a transport receipt.
An outstanding/cancelled port operation is not proof of a remote terminal.
"""
from __future__ import annotations

import asyncio
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
import json
import math
import time

from ..agentarts_contracts import CloudContractError, CloudResult, _canonical, _is_id, validate_cloud_request
from ..agentarts_tools import (ToolError, open_tool_scope, read_evidence, search_approved_questions,
                              validate_knowledge_hits, validate_paper_constraints)
from ..class_remedial import _select
from ..contracts import IctContractError, _constant, _unique_pairs, validate_output


@dataclass(frozen=True)
class ToolReply:
    """Constructed by the pinned adapter, never parsed from a model response."""
    receipt_ref: str
    data: object


@dataclass(frozen=True)
class RoleReply:
    """Provider identifiers obtained by the bound role adapter, not by prompting."""
    provider_request_ref: str
    model_version: str
    text: str


@dataclass(frozen=True)
class CheckedDraft:
    """Pinned canonical paper program output (private), not an A4/A5 claim."""
    selection_digest: str
    paper: dict | None
    blockers: tuple[str, ...]


class RunUnsettled(RuntimeError):
    """No terminal may be asserted: a previously sent operation is unresolved."""


class _Stop(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status, self.code = status, code


def _copy(value):
    return json.loads(_canonical(value))


def _digest(value):
    return sha256(_canonical(value)).hexdigest()


def _parse(raw):
    if type(raw) is not str or len(raw.encode('utf-8')) > 1024*1024:
        raise ValueError('invalid_role_output')
    return _copy(json.loads(raw, object_pairs_hook=_unique_pairs, parse_constant=_constant))


def _fields(value, fields):
    return type(value) is dict and value.keys()==fields


def _bounded_clock(clock):
    now=clock()
    if type(now) not in (int,float) or not math.isfinite(now) or now<0:
        raise RunUnsettled('runtime_clock_invalid')
    return now


def _drain(task):
    if not task.cancelled():
        task.exception()


class _Run:
    def __init__(self, request, *, tools, role_client, emit, accepted_at, approved_run_id, approved_context_digest,
                 clock, event_clock, knowledge_manifest):
        self.request=validate_cloud_request(request.as_dict())
        if self.request.run_id!=approved_run_id or self.request.context_digest!=approved_context_digest:
            raise RunUnsettled('runtime_scope_not_authorized')
        self.approved_run_id,self.approved_context_digest=approved_run_id,approved_context_digest
        self.doc=self.request.as_dict()
        self.context, self.policy=self.doc['context'], self.doc['policy']
        if type(accepted_at) not in (int,float) or not math.isfinite(accepted_at) or not 0 <= accepted_at <= _bounded_clock(clock):
            raise RunUnsettled('runtime_acceptance_not_verified')
        self.clock, self.event_clock, self.emit=clock,event_clock,emit
        self.deadline=accepted_at+self.policy['flow_seconds']
        self.phase_deadline=self.deadline
        self.tools,self.role_client=tools,role_client
        self.manifest=_copy(knowledge_manifest)
        self.usage={'model_calls':0,'tool_calls':0}
        self.stage_log,self.tool_log,self.knowledge=[],[],[]
        self.receipts=set()
        self.model_receipts=set()
        self.stage_model=None
        self.stage,self.epoch='A0',0
        self.proposed_diagnosis=None

    def check_clock(self):
        now=_bounded_clock(self.clock)
        if now>=self.deadline:
            raise _Stop('blocked','flow_deadline')
        if now>=self.phase_deadline:
            raise _Stop('blocked','role_deadline')
        return now

    def event(self, state, code=None):
        timestamp=_bounded_clock(self.event_clock)
        payload=dict(event=state,run_id=self.request.run_id,stage=self.stage,attempt=self.epoch,timestamp=timestamp)
        if code is not None:
            payload['code']=code
        if state=='stage_completed' and self.stage_model is not None:
            payload.update(self.stage_model)
        payload['artifact_ref']='phase-'+_digest(payload)
        self.stage_log.append(_copy(payload))
        self.emit(_copy(payload))

    def begin(self, name, epoch=0):
        self.phase_deadline=self.deadline
        now=self.check_clock()
        self.stage,self.epoch=name,epoch
        self.stage_model=None
        self.phase_deadline=min(now+self.policy['role_seconds'],self.deadline)
        self.event('stage_started')

    def finish(self):
        self.check_clock()
        self.event('stage_completed')

    async def dispatch(self, fn, name, payload, counter):
        now=self.check_clock()
        if self.usage[counter]>=self.policy['max_'+counter]:
            raise _Stop('blocked','model_budget' if counter=='model_calls' else 'tool_budget')
        prepared=_copy(payload)
        now=self.check_clock()
        self.usage[counter]+=1
        try:
            op=asyncio.create_task(fn(name,prepared,deadline_at=self.phase_deadline))
            try:
                done,_=await asyncio.wait({op},timeout=self.phase_deadline-now)
            except asyncio.CancelledError:
                op.add_done_callback(_drain)
                op.cancel()
                raise
            if not done:
                op.add_done_callback(_drain)
                op.cancel()
                raise RunUnsettled('port_deadline_without_remote_terminal')
            response=op.result()
        except (ToolError, IctContractError):
            # These errors are emitted only for known-terminal validation
            # failures within the pinned server adapter, never ambiguous I/O.
            raise _Stop('needs_input','port_validation_failed') from None
        except RunUnsettled:
            raise
        except Exception:
            raise RunUnsettled('sent_result_unknown') from None
        self.check_clock()
        return response

    async def tool(self, name, **payload):
        reply=await self.dispatch(self.tools.invoke,name,payload,'tool_calls')
        if type(reply) is not ToolReply or not _is_id(reply.receipt_ref) or reply.receipt_ref in self.receipts:
            raise _Stop('needs_input','tool_receipt_unverified')
        self.receipts.add(reply.receipt_ref)
        self.tool_log.append(dict(tool=name,request_ref=reply.receipt_ref,stage=self.stage))
        return reply

    async def role(self, name, **payload):
        reply=await self.dispatch(self.role_client.call,name,payload,'model_calls')
        if (type(reply) is not RoleReply or not _is_id(reply.provider_request_ref) or not _is_id(reply.model_version)
                or reply.provider_request_ref in self.model_receipts or type(reply.text) is not str):
            raise _Stop('needs_human','model_receipt_unverified')
        self.model_receipts.add(reply.provider_request_ref)
        self.stage_model=dict(provider_request_ref=reply.provider_request_ref,model_version=reply.model_version)
        return reply.text

    def selection(self, raw, candidates):
        try:
            value=_parse(raw)
            allowed={q['ref']:q for q in candidates}
            if validate_paper_constraints(self.scope,value)['status']!='valid' or not all(
                item['ref'] in allowed and item['version']==allowed[item['ref']]['version'] for item in value['items']):
                raise ValueError()
            return value
        except (CloudContractError, ToolError, ValueError, TypeError, KeyError, UnicodeError):
            raise _Stop('needs_human','a4_selection_invalid') from None

    def review(self, raw, digest, check_ref, selection):
        try:
            out=_parse(raw)
            if (not _fields(out,{'draft_digest','check_ref','verdict','math_checks','blockers'})
                    or out['draft_digest']!=digest or out['check_ref']!=check_ref
                    or out['verdict'] not in ('pass','revise','needs_human') or type(out['blockers']) is not list
                    or len(out['blockers'])>40 or not all(type(b) is str and 0<len(b.strip())<=1000 for b in out['blockers'])
                    or type(out['math_checks']) is not list):
                raise ValueError()
            expected={q['ref'] for q in selection['items']}
            seen=set()
            for row in out['math_checks']:
                if (not _fields(row,{'ref','outcome','basis'}) or not _is_id(row['ref']) or row['ref'] in seen
                        or row['outcome'] not in ('pass','needs_revision','unknown')
                        or type(row['basis']) is not str or not 0<len(row['basis'].strip())<=1000):
                    raise ValueError()
                seen.add(row['ref'])
            if seen!=expected or (out['verdict']=='pass' and (out['blockers'] or any(r['outcome']!='pass' for r in out['math_checks']))) \
                    or (out['verdict']=='revise' and not out['blockers']):
                raise ValueError()
            return out
        except (CloudContractError, ValueError, TypeError, KeyError, UnicodeError):
            raise _Stop('needs_human','a5_unbound_or_incomplete') from None

    def result(self, status, paper=None, review=None):
        return CloudResult(_canonical(dict(run_id=self.request.run_id,context_digest=self.request.context_digest,status=status,
            stage_receipts=self.stage_log,diagnosis=self.proposed_diagnosis,paper=paper,review=review,
            tool_receipts=self.tool_log,knowledge_hits=self.knowledge,usage=self.usage)))

    async def run(self):
        self.event('stage_started')
        try:
            self.check_clock()
            self.scope=open_tool_scope(self.request,approved_run_id=self.approved_run_id,
                approved_context_digest=self.approved_context_digest,expires_at=self.deadline,clock=self.clock)
            requirements=self.context['requirements']
            self.begin('A3')
            refs=self.context['source_refs']
            if not refs:
                raise _Stop('needs_input','confirmed_answer_required')
            expected=read_evidence(self.scope,refs)
            ev=(await self.tool('read_evidence',evidence_refs=refs)).data
            if ev!=expected:
                raise _Stop('needs_input','confirmed_answer_required')
            skills=requirements['target_skills']
            kb=(await self.tool('retrieve_knowledge',skill_refs=skills,knowledge_version=self.context['knowledge_version'])).data
            if not _fields(kb,{'hits'}) or self.manifest.get('knowledge_version')!=self.context['knowledge_version']:
                raise _Stop('needs_input','knowledge_binding_required')
            hits=validate_knowledge_hits(kb['hits'],self.manifest)
            if not hits or any(not set(hit['skill_refs'])&set(skills) for hit in hits):
                raise _Stop('needs_input','approved_knowledge_hit_required')
            self.knowledge=hits
            knowledge_map={'kb-hit-'+str(i+1):hit for i,hit in enumerate(hits)}
            raw=await self.role('A3',task_id=self.request.run_id,evidence=ev['evidence'],target_skills=skills,
                                knowledge=knowledge_map)
            a3=validate_output(raw,expected_agent='A3',expected_task_id=self.request.run_id,
                               allowed_evidence_refs=set(refs)|set(skills)|knowledge_map.keys())
            facts=a3['result']['facts']; goals=a3['result']['remediation_goals']
            observed={row['ref']:row['observation'] for row in ev['evidence']}
            if (a3['status']!='proposed' or not facts or not goals or a3['missing_inputs']
                    or any(len(r['evidence_refs'])!=1 or type(r['evidence_refs'][0]) is not str
                           or r['observation']!=observed.get(r['evidence_refs'][0]) for r in facts)
                    or any(not g['skill_refs'] or not g['evidence_refs'] or g['pending_conditions']
                           or any(type(s) is not str or s not in skills for s in g['skill_refs'])
                           or not any(type(x) is str and x in refs for x in g['evidence_refs']) for g in goals)):
                raise _Stop('needs_input','diagnosis_requires_evidence')
            self.proposed_diagnosis=dict(role_output=a3,knowledge_evidence={key:{k:v for k,v in hit.items() if k!='excerpt'}
                                                                            for key,hit in knowledge_map.items()})
            self.finish()
            slots=requirements['slot_types']
            args=dict(skill_refs=skills,question_types=list(dict.fromkeys(slots)),limit=requirements['max_candidates'])
            self.begin('A4',1)
            expected=search_approved_questions(self.scope,**args)['candidates']
            search=(await self.tool('search_approved_questions',**args)).data
            if not _fields(search,{'candidates'}) or type(search['candidates']) is not list:
                raise _Stop('needs_input','candidate_tool_response_invalid')
            candidates=search['candidates']; known={r['ref']:r for r in expected}; groups=defaultdict(list); seen=set()
            for row in candidates:
                if type(row) is not dict or not _is_id(row.get('ref')) or row['ref'] in seen or known.get(row['ref'])!=row:
                    raise _Stop('needs_input','candidate_tool_response_invalid')
                seen.add(row['ref'])
                groups[row['question_type']].append((row['family'],row))
            if _select(slots,groups)[1]:
                raise _Stop('needs_input','approved_candidate_shortage')
            feedback,previous=[],None
            for epoch in range(1,self.policy['max_revisions']+2):
                if epoch>1:
                    self.begin('A4',epoch)
                a4=await self.role('A4',task_id=self.request.run_id,requirements=requirements,diagnosis=a3,
                                   candidates=candidates,revision_feedback=feedback,prior_selection=previous)
                selection=self.selection(a4,candidates)
                if selection==previous:
                    raise _Stop('needs_human','a4_revision_did_not_change_selection')
                self.finish()
                self.begin('paper_check',epoch)
                sd=_digest(selection)
                reply=await self.tool('check_paper',selection=selection,selection_digest=sd, requirements=requirements)
                verified=reply.data
                if (type(verified) is not CheckedDraft or verified.selection_digest!=sd or verified.blockers
                        or type(verified.paper) is not dict or verified.paper.get('paper_type')!='unit'
                        or bool(verified.paper.get('source_error_refs'))
                        or type(verified.paper.get('student_paper')) is not dict or type(verified.paper.get('teacher_key')) is not dict):
                    raise _Stop('needs_human','paper_program_check_failed')
                draft=_copy(verified.paper)
                digest=_digest(dict(run_id=self.request.run_id,context_digest=self.request.context_digest,
                                    selection=selection,canonical_draft=draft))
                self.finish()
                self.begin('A5',epoch)
                raw=await self.role('A5',task_id=self.request.run_id,draft_digest=digest,check_ref=reply.receipt_ref,
                                    selection=selection,canonical_draft=draft,program_status='passed')
                review=self.review(raw,digest,reply.receipt_ref,selection)
                self.finish()
                if review['verdict']=='pass':
                    self.stage,self.epoch='A0',0
                    self.stage_model=None
                    self.finish()
                    return self.result('completed',dict(draft_digest=digest,check_ref=reply.receipt_ref,
                        selection=selection,canonical_draft=draft,revision=epoch),review)
                if review['verdict']=='needs_human' or epoch>self.policy['max_revisions']:
                    raise _Stop('needs_human','paper_review_unresolved')
                feedback,previous=review['blockers'],selection
        except (ToolError, IctContractError):
            return self.stop('needs_input','evidence_contract_failed')
        except RunUnsettled:
            self.event('stage_stopped','awaiting_provider_terminal')
            raise
        except _Stop as stop:
            return self.stop(stop.status,stop.code)

    def stop(self,status,code):
        self.event('stage_stopped',code)
        if self.stage!='A0':
            self.stage,self.epoch='A0',0
            self.event('stage_stopped',code)
        return self.result(status)


async def run_remedial(request, *, tools, role_client, emit, accepted_at, approved_run_id, approved_context_digest, knowledge_manifest,
                       clock=time.monotonic, event_clock=time.time):
    """Run fixed remedial stages after a trusted host accepts one authorized request."""
    return await _Run(request,tools=tools,role_client=role_client,emit=emit,accepted_at=accepted_at,
                      approved_run_id=approved_run_id,approved_context_digest=approved_context_digest,
                      knowledge_manifest=knowledge_manifest,clock=clock,event_clock=event_clock).run()
