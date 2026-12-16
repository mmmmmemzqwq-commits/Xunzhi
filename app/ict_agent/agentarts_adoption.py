"""Adopt one verified AgentArts response as a local canonical draft, not a task.

The only authority is the server-selected queue, with its immutable request,
transport-authenticated response and still-current local scope. The browser
merely names the run revision. Direct teacher confirmation re-runs this gate.
"""
from dataclasses import dataclass
import json
from math import fsum

from .agentarts_contracts import (CloudContractError, DeploymentBinding, TransportReceipt, _is_id,
                                  validate_cloud_result)
from .agentarts_runtime.orchestrator import _digest
from .class_remedial import DEFAULT_SECTIONS, _sections
from .identity import AccessError
from .models import ArtifactRef, QuestionRef
from .store import StoreError


MAPPING='agentarts-paper-review-mapping-v1'
ADOPTED='agentarts-paper-adopted-v1'


def _ref(raw,kind):
    try:
        ref=ArtifactRef.from_dict(raw)
        if ref.kind==kind:
            return ref
    except (TypeError,ValueError):
        pass
    raise AccessError('invalid_agentarts_reference',409)


def _material(paper):
    """Compare all visible grading/response material, not generated local IDs/headings."""
    student=paper['student_paper']; sections=student['sections']; blueprint=paper['blueprint']
    if (paper['paper_type']!='unit' or paper['source_error_refs']!=[] or not sections or len(blueprint)!=len(sections)
            or any(section['section_id']!=block['section_id'] or len(section['items'])!=block['item_count']
                   for section,block in zip(sections,blueprint))):
        raise ValueError('invalid paper material')
    return dict(paper_type='unit',title=student['title'],instructions=student['instructions'],
                sections=[dict(question_type=block['question_type'],points=block['points'],items=section['items'])
                          for section,block in zip(sections,blueprint)],teacher_key=paper['teacher_key'])


@dataclass(frozen=True)
class _Verified:
    run_ref: ArtifactRef
    response_ref: ArtifactRef
    scope_ref: ArtifactRef
    draft: dict
    digest: str
    check_ref: str
    model_request_ref: str
    class_id: str
    slots: tuple
    skills: tuple
    template_ref: ArtifactRef | None
    grades: tuple
    questions: tuple


class AgentArtsAdoption:
    def __init__(self,papers,runs):
        if papers.store is not runs.store or papers.auth is not runs.auth or papers._agentarts_adoption is not None:
            raise ValueError('agentarts_adoption_authority_mismatch')
        self.papers,self.runs,self.store=papers,runs,papers.store
        papers._agentarts_adoption=self

    def _verify(self,c,actor,expected):
        current,row=self.runs._owned_run(c,actor,expected.id)
        self.runs._expected(expected.to_dict(),current)
        if (row['status']!='response_ready' or row.get('cancel_requested') or not row.get('response_ref')
                or row['policy'].get('execution_source')!='agentarts_live'
                or row['policy'].get('deployment_cutoff_verified') is not True
                or row['policy']!=self.runs._policy_document()):
            raise AccessError('verified_cloud_review_not_available',409)
        if not self.runs._authority_current(c,row):
            raise AccessError('stale_input',409)
        response_ref=_ref(row['response_ref'],'step'); scope_ref=_ref(row['context_ref'],'scope')
        try:
            saved=self.store._load(c,response_ref)
            original=self.runs._request(c,row)
            if (saved['purpose']!='agentarts-private-provider-response'
                    or _ref(row['request_ref'],'step') not in self.store._inputs(c,response_ref)):
                raise ValueError()
            receipt=TransportReceipt(**saved['receipt'])
            data=validate_cloud_result(json.loads(saved['result_json']),request=original,binding=DeploymentBinding(**row['policy']['binding']),
                                       receipt=receipt).as_private_dict()
            if data['status']!='completed' or receipt.execution_source!='agentarts_live':
                raise ValueError()
        except (CloudContractError,KeyError,TypeError,ValueError,StoreError):
            raise AccessError('verified_cloud_review_not_available',409) from None
        try:
            paper,review=data['paper'],data['review']
            selection=paper['selection']; draft=paper['canonical_draft']; digest=paper['draft_digest']; check=paper['check_ref']
            revision=paper['revision']; items=selection['items']
            expected_digest=_digest(dict(run_id=current.id,context_digest=original.context_digest,selection=selection,canonical_draft=draft))
            ids={item['ref'] for item in items}
            tool=[item for item in data['tool_receipts'] if item.get('tool')=='check_paper' and
                  item.get('stage')=='paper_check' and item.get('request_ref')==check]
            reviews=[item for item in data['stage_receipts'] if item.get('stage')=='A5' and
                     item.get('event')=='stage_completed' and item.get('attempt')==revision and item.get('run_id')==current.id]
            if (digest!=expected_digest or not _is_id(check) or type(revision) is not int or revision not in (1,2)
                    or review.get('draft_digest')!=digest or review.get('check_ref')!=check or review.get('verdict')!='pass'
                    or review.get('blockers')!=[] or not ids or len(ids)!=len(items)
                    or type(review.get('math_checks')) is not list or len(review['math_checks'])!=len(ids)
                    or {item['ref'] for item in review['math_checks']}!=ids
                    or any(item['outcome']!='pass' or not item['basis'].strip() for item in review['math_checks'])
                    or len(tool)!=1 or len(reviews)!=1 or not _is_id(reviews[0].get('provider_request_ref'))
                    or not _is_id(reviews[0].get('model_version'))):
                raise ValueError()
        except (CloudContractError,KeyError,TypeError,ValueError,AttributeError):
            raise AccessError('cloud_review_target_mismatch',409) from None
        try:
            scope=self.store._load(c,scope_ref); ctx=scope['context']; origins=scope['origins']
            req=ctx['requirements']; slots=tuple(req['slot_types']); skills=tuple(req['target_skills'])
            approved={q['ref']:q for q in ctx['candidates'] if q['admission']=='cloud_remedial_approved'}
            refs=[]; families=set()
            if len(slots)!=len(items) or not skills or len(set(skills))!=len(skills):
                raise ValueError()
            for item,typ in zip(items,slots):
                q=approved[item['ref']]
                if item.keys()!={'ref','version'} or q['version']!=item['version'] or q['question_type']!=typ or q['family'] in families:
                    raise ValueError()
                families.add(q['family']); refs.append(_ref(origins[item['ref']],'question'))
            flat=[current_item for section in _material(draft)['sections'] for current_item in section['items']]
            canonical=[self.papers.questions._view(c,ref)['canonical'] for ref in refs]
            if (len(flat)!=len(refs) or any(q is None for q in canonical)
                    or [QuestionRef.from_dict(item['question_ref']) for item in flat]!=[QuestionRef.from_dict(q['ref']) for q in canonical]):
                raise ValueError()
            grades=tuple(_ref(origins[ref],'grading') for ref in ctx['source_refs'])
            template=_ref(scope['template_ref'],'policy') if scope['template_ref'] else None
            if not grades or len(set(refs))!=len(refs):
                raise ValueError()
        except (AccessError,KeyError,TypeError,ValueError,AttributeError,StoreError):
            raise AccessError('cloud_selection_not_current',409) from None
        return _Verified(current,response_ref,scope_ref,draft,digest,check,reviews[0]['provider_request_ref'],
                         row['class_id'],slots,skills,template,grades,tuple(refs))

    def adopt_cloud_paper(self,token,run_id,*,expected_run_ref,command_id):
        wanted=_ref(expected_run_ref,'run')
        if wanted.id!=run_id:
            raise AccessError('invalid_agentarts_reference',409)
        return self.papers.create_from_agentarts(token,verified_run_ref=wanted,command_id=command_id)

    def create_verified(self,token,*,verified_run_ref,command_id):
        ref=verified_run_ref if type(verified_run_ref) is ArtifactRef and verified_run_ref.kind=='run' else _ref(verified_run_ref,'run')
        papers=self.papers
        with self.store._connection(True) as c:
            actor=papers.auth.require_in_transaction(c,token,role='teacher')
            verified=self._verify(c,actor,ref)
            request={'run_ref':ref.to_dict()}
            previous=papers._prior(c,actor,command_id,'agentarts_paper_adopt',request)
            index_id=ref.id+'-adopted-paper'
            _,adopted=papers._optional_current(c,'policy',index_id)
            known=previous or (adopted['paper_ref'] if adopted and adopted.get('type')==ADOPTED
                               and adopted.get('run_ref')==ref.to_dict() else None)
            if known:
                pid=_ref(known,'paper').id
                index,pref,p=papers._owned(c,actor,pid)
                if index['class_id']!=verified.class_id or p.get('origin')!='agentarts_cloud':
                    raise AccessError('cloud_paper_material_mismatch',409)
                if previous is None:
                    papers._remember(c,actor,command_id,'agentarts_paper_adopt',request,known)
                return papers._view(c,actor,index,pref,p)
            template=verified.template_ref
            sections=(_sections(self.store._load(c,template)['sections']) if template else
                      [dict(start=a,end=b,question_type=t) for a,b,t in DEFAULT_SECTIONS])
            if tuple(s['question_type'] for s in sections for _ in range(s['start'],s['end']+1))!=verified.slots:
                raise AccessError('stale_input',409)
            refs=[r.to_dict() for r in verified.questions]
            plan=self.store._insert(c,'policy',ref.id+'-class-source',dict(type='class_remedial_plan',
                class_id=verified.class_id,owner_id=actor.id,question_refs=refs,
                error_refs=[r.to_dict() for r in verified.grades],sections=sections,
                template_ref=template.to_dict() if template else None,agentarts_scope_ref=verified.scope_ref.to_dict()),
                (*verified.questions,*verified.grades,verified.scope_ref,*((template,) if template else ())))
            total=fsum(papers.questions._view(c,r)['canonical']['rubric']['max_score'] for r in verified.questions)
            req=dict(paper_type='unit',requested_items=len(refs),total_points=total,max_minutes=None,
                     question_types=list(dict.fromkeys(verified.slots)),allow_family_repeat=False,avoid_recent=False,
                     target_skills=list(verified.skills))
            result=papers.create(token,class_id=verified.class_id,question_refs=refs,title='班级错题巩固',
                teaching_goal='巩固本班教师已确认并反馈的错题所涉及的知识点。',requirements=req,
                command_id='adopt-compose-'+ref.id,_class_remedial=(c,plan),_agentarts_run=ref)
            paper_ref=_ref(result['artifact_ref'],'paper')
            self.store._insert(c,'policy',index_id,dict(type=ADOPTED,run_ref=ref.to_dict(),paper_ref=paper_ref.to_dict()),
                               (ref,paper_ref))
            papers._remember(c,actor,command_id,'agentarts_paper_adopt',request,paper_ref.to_dict())
            return result

    def record_mapping(self,c,actor,classroom,run_ref,pid,paper):
        verified=self._verify(c,actor,run_ref)
        if classroom['id']!=verified.class_id:
            raise AccessError('cloud_paper_material_mismatch',409)
        try:
            if _material(paper)!=_material(verified.draft):
                raise ValueError()
            material=_digest(_material(paper))
        except (CloudContractError,KeyError,TypeError,ValueError):
            raise AccessError('cloud_paper_material_mismatch',409) from None
        return self.store._insert(c,'policy',pid+'-cloud-review',dict(type=MAPPING,paper_id=pid,owner_id=actor.id,
            class_id=verified.class_id,run_ref=verified.run_ref.to_dict(),response_ref=verified.response_ref.to_dict(),
            scope_ref=verified.scope_ref.to_dict(),cloud_draft_digest=verified.digest,local_material_digest=material,
            check_ref=verified.check_ref,model_request_ref=verified.model_request_ref),
            (verified.run_ref,verified.response_ref,verified.scope_ref))

    def paper_current(self,c,actor,classroom,paper_ref,paper):
        try:
            if paper.get('origin')!='agentarts_cloud' or paper.get('execution_mode')!='agentarts_live':
                return False
            ref=_ref(paper['agentarts_review_ref'],'policy')
            current,m=self.papers._current(c,'policy',ref.id)
            if (current!=ref or m['type']!=MAPPING or m['paper_id']!=paper_ref.id or m['class_id']!=classroom['id']
                    or m['owner_id']!=actor.id or m['local_material_digest']!=_digest(_material(paper))):
                return False
            v=self._verify(c,actor,_ref(m['run_ref'],'run'))
            return (m['response_ref']==v.response_ref.to_dict() and m['scope_ref']==v.scope_ref.to_dict()
                    and m['cloud_draft_digest']==v.digest and m['check_ref']==v.check_ref
                    and m['model_request_ref']==v.model_request_ref and _material(paper)==_material(v.draft))
        except (AccessError,CloudContractError,StoreError,KeyError,TypeError,ValueError,AttributeError):
            return False
