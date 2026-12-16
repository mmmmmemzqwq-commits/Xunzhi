"""One general-purpose model role for the independent P6 comparison.

Run inside the same constrained environment and with the same bound tools as
the multi-role candidate. No model output can mark a paper as reviewed/published.
This module opens no connection and accepts no labels, credentials or endpoints.
"""
from collections import defaultdict
from dataclasses import dataclass
import time

from ..agentarts_contracts import CloudContractError, _is_id
from ..agentarts_evaluation import VerifiedChecks
from ..agentarts_tools import (ToolError, open_tool_scope, read_evidence, search_approved_questions,
                              validate_knowledge_hits)
from ..class_remedial import _select
from .orchestrator import CheckedDraft,RunUnsettled,_Run,_Stop,_copy,_digest,_fields,_parse


@dataclass(frozen=True)
class SingleRunResult:
    outcome: str
    paper: dict | None
    diagnosis: dict | None
    checks: VerifiedChecks
    usage: dict
    stage_receipts: tuple[dict,...]
    tool_receipts: tuple[dict,...]


def _text(value):
    return type(value) is str and 0<len(value.strip())<=4000


def _diagnosis(value,observed,skills,knowledge):
    if (not _fields(value,{'facts','hypotheses','goals'}) or
            not all(type(v) is list and len(v)<=40 for v in value.values()) or not value['facts'] or not value['goals']):
        raise ValueError()
    for fact in value['facts']:
        if (not _fields(fact,{'evidence_ref','observation'}) or not _is_id(fact['evidence_ref'])
                or fact['evidence_ref'] not in observed or observed[fact['evidence_ref']]!=fact['observation']):
            raise ValueError()
    for hypothesis in value['hypotheses']:
        if (not _fields(hypothesis,{'description','evidence_refs','uncertainty'}) or not _text(hypothesis['description'])
                or not _text(hypothesis['uncertainty']) or type(hypothesis['evidence_refs']) is not list
                or not hypothesis['evidence_refs'] or len(hypothesis['evidence_refs'])>40
                or any(not _is_id(ref) or ref not in observed for ref in hypothesis['evidence_refs'])):
            raise ValueError()
    count=0
    for goal in value['goals']:
        if (not _fields(goal,{'skill_ref','evidence_ref','knowledge_refs'}) or not _is_id(goal['skill_ref'])
                or not _is_id(goal['evidence_ref']) or goal['evidence_ref'] not in observed or goal['skill_ref'] not in skills
                or type(goal['knowledge_refs']) is not list or len(goal['knowledge_refs'])>12
                or any(not _is_id(ref) or ref not in knowledge or goal['skill_ref'] not in knowledge[ref]['skill_refs']
                       for ref in goal['knowledge_refs']) or len(set(goal['knowledge_refs']))!=len(goal['knowledge_refs'])):
            raise ValueError()
        count+=len(goal['knowledge_refs'])
    return count


class _Single(_Run):
    def _out(self,outcome,*,paper=None,diagnosis=None,checks=None):
        return SingleRunResult(outcome,paper,diagnosis,checks or VerifiedChecks(),_copy(self.usage),
                               tuple(_copy(self.stage_log)),tuple(_copy(self.tool_log)))

    def _stop_with(self,outcome,code,*,verified_stop=False):
        self.event('stage_stopped',code)
        return self._out(outcome,checks=VerifiedChecks(stop_reason=code if verified_stop else None))

    async def run(self):
        try:
            self.begin('evaluation_context')
            req=self.context['requirements']; skills=req['target_skills']; slots=req['slot_types']
            refs=self.context['source_refs']
            if not refs:
                return self._stop_with('correct_stop','no_confirmed_errors',verified_stop=True)
            self.scope=open_tool_scope(self.request,approved_run_id=self.approved_run_id,
                approved_context_digest=self.approved_context_digest,expires_at=self.deadline,clock=self.clock)
            actual=read_evidence(self.scope,refs)
            evidence=(await self.tool('read_evidence',evidence_refs=refs)).data
            if evidence!=actual:
                return self._stop_with('infra_error','evidence_receipt_mismatch')
            kb=(await self.tool('retrieve_knowledge',skill_refs=skills,knowledge_version=self.context['knowledge_version'])).data
            if not _fields(kb,{'hits'}) or self.manifest.get('knowledge_version')!=self.context['knowledge_version']:
                return self._stop_with('infra_error','knowledge_receipt_mismatch')
            matches=validate_knowledge_hits(kb['hits'],self.manifest)
            if not matches:
                return self._stop_with('correct_stop','approved_knowledge_hit_required',verified_stop=True)
            if any(not set(k['skill_refs'])&set(skills) for k in matches):
                return self._stop_with('infra_error','knowledge_receipt_mismatch')
            knowledge={'kb-hit-'+str(i):k for i,k in enumerate(matches,1)}
            args=dict(skill_refs=skills,question_types=list(dict.fromkeys(slots)),limit=req['max_candidates'])
            admitted={row['ref']:row for row in search_approved_questions(self.scope,**args)['candidates']}
            search=(await self.tool('search_approved_questions',**args)).data
            if not _fields(search,{'candidates'}) or type(search['candidates']) is not list:
                return self._stop_with('infra_error','candidate_receipt_mismatch')
            rows=search['candidates']; seen=set();by_type=defaultdict(list)
            for row in rows:
                if type(row) is not dict or not _is_id(row.get('ref')) or row['ref'] in seen or admitted.get(row['ref'])!=row:
                    return self._stop_with('infra_error','candidate_receipt_mismatch')
                seen.add(row['ref']);by_type[row['question_type']].append((row['family'],row))
            # Missing data in the adapter response, not lack of reviewed stock.
            if seen!=admitted.keys():
                return self._stop_with('infra_error','candidate_receipt_incomplete')
            _,shortage=_select(slots,by_type)
            if shortage:
                return self._stop_with('correct_stop',shortage[0]['code'],verified_stop=True)
            self.finish()
            self.begin('single_agent')
            raw=await self.role('single_agent',task_id=self.request.run_id,evidence=evidence['evidence'],
                                knowledge=knowledge,candidates=rows,requirements=req)
            try:
                body=_parse(raw)
                if not _fields(body,{'status','selection','diagnosis'}) or body['status']!='proposed':
                    raise ValueError()
                observed={row['ref']:row['observation'] for row in evidence['evidence']}
                citing=_diagnosis(body['diagnosis'],observed,skills,knowledge)
                from ..agentarts_tools import validate_paper_constraints
                selection=body['selection']
                if (validate_paper_constraints(self.scope,selection)['status']!='valid' or
                        not all(i['ref'] in admitted and i['version']==admitted[i['ref']]['version'] for i in selection['items'])):
                    raise ValueError()
            except (CloudContractError,ToolError,TypeError,ValueError,KeyError,UnicodeError):
                return self._stop_with('invalid','single_model_output_not_verified')
            self.finish()
            self.begin('paper_check')
            digest=_digest(selection)
            checked=(await self.tool('check_paper',selection=selection,selection_digest=digest,requirements=req)).data
            if (type(checked) is not CheckedDraft or checked.selection_digest!=digest or checked.blockers
                    or type(checked.paper) is not dict or checked.paper.get('paper_type')!='unit'
                    or bool(checked.paper.get('source_error_refs')) or type(checked.paper.get('student_paper')) is not dict
                    or type(checked.paper.get('teacher_key')) is not dict):
                return self._stop_with('invalid','paper_program_check_failed')
            self.finish()
            return self._out('valid_paper',paper=_copy(checked.paper),diagnosis=_copy(body['diagnosis']),
                             checks=VerifiedChecks(hard_constraints=True,citation_total=citing,citation_valid=citing))
        except (ToolError,_Stop):
            return self._stop_with('infra_error','evaluation_input_or_execution_limit')
        except RunUnsettled:
            self.event('stage_stopped','awaiting_provider_terminal')
            raise


async def run_single(request,*,tools,role_client,emit,accepted_at,approved_run_id,approved_context_digest,
                     knowledge_manifest,clock=time.monotonic,event_clock=time.time):
    return await _Single(request,tools=tools,role_client=role_client,emit=emit,accepted_at=accepted_at,
                         approved_run_id=approved_run_id,approved_context_digest=approved_context_digest,
                         knowledge_manifest=knowledge_manifest,clock=clock,event_clock=event_clock).run()
