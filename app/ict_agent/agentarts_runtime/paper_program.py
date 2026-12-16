"""Materialize a class draft from a server-bound canonical bundle, never model content.

The bundle is provisioned by the trusted run owner after the data/route gates;
it is not part of the model-visible candidate search or user request body. Only
the same-run A5 private review receives the checked key. Publication is separate.
"""
from copy import deepcopy
from dataclasses import dataclass

from ..agentarts_contracts import _is_id, validate_cloud_request
from ..agentarts_tools import APPROVED_CANDIDATE
from ..models import ArtifactRef, QuestionRef
from ..paper_checks import check_paper
from .orchestrator import CheckedDraft, _copy, _digest, _fields


@dataclass(frozen=True)
class CanonicalCandidate:
    wire_version: str
    question: dict


class ApprovedPaperProgram:
    def __init__(self, request, *, approved_run_id, approved_context_digest, requirements, basis_refs, candidates):
        self._request=validate_cloud_request(request.as_dict())
        if (self._request.run_id!=approved_run_id or self._request.context_digest!=approved_context_digest
                or type(candidates) is not dict or type(basis_refs) is not tuple
                or any(type(r) is not ArtifactRef for r in basis_refs)):
            raise ValueError('paper_program_unbound')
        self._requirements=_copy(requirements)
        self._basis=basis_refs
        self._candidates={}
        for ref,item in candidates.items():
            if not _is_id(ref) or type(item) is not CanonicalCandidate or not _is_id(item.wire_version):
                raise ValueError('paper_program_unbound')
            self._candidates[ref]=CanonicalCandidate(item.wire_version,_copy(item.question))

    def check(self, selection, selection_digest):
        try:
            return self._check(_copy(selection),selection_digest)
        except (KeyError, TypeError, ValueError, AttributeError, UnicodeError):
            return CheckedDraft(selection_digest,None,('invalid_paper_program_input',))

    def _check(self, selection, selection_digest):
        def deny(code):
            return CheckedDraft(selection_digest,None,(code,))
        context=self._request.as_dict()['context']
        slots=context['requirements']['slot_types']
        req=self._requirements
        if (req.get('paper_type')!='unit' or req.get('source_error_refs')!=[] or req.get('requested_items')!=len(slots)
                or type(slots) is not list or not slots or not req.get('teaching_goal_refs')):
            return deny('trusted_paper_requirements_missing')
        if (not _fields(selection,{'items'}) or type(selection['items']) is not list or len(selection['items'])!=len(slots)
                or selection_digest!=_digest(selection)):
            return deny('selection_digest_or_shape')
        sections, blueprint, keys, rationale, canonical = [], [], [], [], {}
        seen=set()
        wire={q['ref']:q for q in context['candidates'] if q.get('admission')==APPROVED_CANDIDATE}
        goals=req['teaching_goal_refs']
        for index,(typ,item) in enumerate(zip(slots,selection['items']),1):
            if not _fields(item,{'ref','version'}) or not _is_id(item['ref']) or item['ref'] in seen:
                return deny('candidate_not_bound')
            seen.add(item['ref'])
            registered,projected=self._candidates.get(item['ref']),wire.get(item['ref'])
            if (registered is None or projected is None or registered.wire_version!=item['version']
                    or projected['version']!=item['version'] or projected['question_type']!=typ):
                return deny('candidate_not_bound')
            q=registered.question
            if (q['question_type']!=typ or q['stem']!=projected['stem'] or q['options']!=projected['options']
                    or not set(projected['skills']) <= set(q['skills']) or q.get('figure_refs')):
                return deny('canonical_projection_mismatch')
            ref=QuestionRef.from_dict(q['ref'])
            if ref in canonical:
                return deny('canonical_question_repeated')
            canonical[ref]=q
            if index==1 or slots[index-2]!=typ:
                sid='section-'+str(len(sections)+1)
                sections.append(dict(section_id=sid,title='第 '+str(len(sections)+1)+' 部分',items=[]))
                blueprint.append(dict(section_id=sid,goal_refs=goals,question_type=typ,item_count=0,points=0,
                                      difficulty_basis=None,estimated_minutes=None,time_basis=None))
            rubric=q['rubric']; points=rubric['max_score']
            # The A4 draft schema uses the display kind, not the catalog kind.
            kind='choice' if typ in ('choice','multiple_choice','judgment') else 'written' if typ=='written' else 'text'
            sections[-1]['items'].append(dict(question_ref=q['ref'],content_version=q['content_version'],number=str(index),
                stem=q['stem'],figure_refs=[],points=points,options=q['options'],
                answer_area=dict(kind=kind,lines=0 if kind=='choice' else 6 if kind=='written' else 2)))
            blueprint[-1]['item_count']+=1
            blueprint[-1]['points']+=points
            keys.append(dict(question_ref=q['ref'],content_version=q['content_version'],answer=q['answer'],
                             explanation_refs=q['explanation_refs'],rubric_ref=rubric['ref'],criteria=rubric['criteria'],disputes=[]))
            rationale.append(dict(question_ref=q['ref'],goal_refs=goals,source_error_refs=[],evidence_refs=goals,
                                  purpose='foundation',reason='按班级巩固模板的授权知识点与题型槽位选取。'))
        draft=dict(paper_type='unit',audience_ref=req['audience_ref'],scope_refs=req['scope_refs'],teaching_goal_refs=goals,
                   source_error_refs=[],blueprint=blueprint,student_paper=dict(title='班级错题巩固',
                       instructions=['请按题目要求作答。'],sections=sections),teacher_key=dict(items=keys),
                   selection_rationale=rationale,constraint_checks=[],shortages=[],
                   export_requirements=dict(formats=['online','print'],paper_size='A4',answer_space_note='按题型留白。'))
        result=check_paper(deepcopy(draft),questions=canonical,basis_refs=self._basis,requirements=req)
        if result.blockers:
            return CheckedDraft(selection_digest,None,result.blockers)
        normalized=result.normalized_paper
        snapshots=normalized.pop('question_snapshots')
        # Artifact-token strings in the legacy mapping may contain characters
        # the closed wire contract disallows as object keys. Keep the exact
        # identities as typed values without relaxing the general key guard.
        normalized['question_snapshots']=[dict(question_ref=ref.to_dict(),snapshot_ref=snapshots[ref.token])
                                           for ref in canonical]
        return CheckedDraft(selection_digest,normalized,())
