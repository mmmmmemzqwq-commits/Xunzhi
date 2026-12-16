"""Paper draft checks and private/public projections, not a publishing endpoint."""
from copy import deepcopy
from dataclasses import dataclass
import json
import math

from .contracts import _validator, reference_token, IctContractError
from .models import QuestionRef, ArtifactRef, ScopeGrant


@dataclass(frozen=True)
class PaperCheck:
    blockers: tuple[str,...]
    normalized_paper: dict | None


def _number(v): return type(v) in (int,float) and math.isfinite(v) and v>=0
def _same_points(a,b): return _number(a) and _number(b) and math.isclose(a,b,rel_tol=1e-12,abs_tol=1e-9)
def _tokens(values): return {reference_token(v) for v in values}


def check_paper(draft, *, questions, basis_refs, requirements=None, basis_records=None):
    """All questions, requirements and basis records must be fetched by the backend.

    This checks draft quality. It neither authenticates a teacher nor grants release.
    Extra trusted context is mandatory: a model's own blueprint is not the teacher request.
    """
    blockers=[]
    def block(reason): blockers.append(reason)
    if not isinstance(requirements,dict): return PaperCheck(('missing_teacher_requirements',),None)
    required={'paper_type','audience_ref','scope_refs','teaching_goal_refs','source_error_refs',
              'requested_items','total_points','max_minutes','question_types','allow_family_repeat','avoid_recent'}
    if not required<=set(requirements): return PaperCheck(('incomplete_teacher_requirements',),None)
    if (type(requirements['requested_items']) is not int or not 1<=requirements['requested_items']<=256
            or not _number(requirements['total_points'])
            or (requirements['max_minutes'] is not None and not _number(requirements['max_minutes']))
            or type(requirements['allow_family_repeat']) is not bool
            or type(requirements['avoid_recent']) is not bool):
        return PaperCheck(('invalid_teacher_requirements',),None)
    envelope=dict(schema_version='ict-agent-v1',agent_id='A4',task_id=None,status='proposed',summary='',
                  evidence_refs=[],uncertainties=[],missing_inputs=[],human_review_items=[],result=draft)
    try:
        raw=json.dumps(envelope,allow_nan=False)
        if len(raw.encode('utf-8'))>1024*1024 or not _validator('A4').is_valid(envelope):
            return PaperCheck(('invalid_A4_shape',),None)
    except (ValueError,TypeError,RecursionError): return PaperCheck(('invalid_A4_shape',),None)
    for field in ('paper_type','audience_ref','scope_refs','teaching_goal_refs','source_error_refs'):
        if draft[field]!=requirements[field]: block('request_mismatch_'+field)
    if not draft['scope_refs']: block('scope_missing')
    if draft['shortages']: block('unresolved_shortages')
    if any(c['status']=='violated' for c in draft['constraint_checks']): block('model_reported_violation')
    if draft['student_paper'] is None or draft['teacher_key'] is None:
        return PaperCheck(tuple(sorted(set(blockers+['student_paper_or_key_missing']))),None)
    if not isinstance(basis_refs,tuple) or not all(isinstance(r,ArtifactRef) for r in basis_refs):
        return PaperCheck(('invalid_basis_refs',),None)
    declared=set(basis_refs)
    def dependency(raw,kinds):
        try: ref=ArtifactRef.from_dict(raw)
        except (ValueError,TypeError):
            block('canonical_dependency_not_versioned'); return None
        if ref.kind not in kinds or ref not in declared:
            block('canonical_dependency_not_declared'); return None
        return ref
    def resolve(raw):
        token=reference_token(raw)
        matches=[r for r in basis_refs if token==r.token or token==r.id]
        return matches[0] if len(matches)==1 else None
    try:
        for raw in draft['teaching_goal_refs']:
            ref=resolve(raw)
            if ref is None or ref.kind not in {'goal','skill'}: block('teaching_goal_not_registered')
        if draft['paper_type']=='remedial' and not draft['source_error_refs']: block('confirmed_error_missing')
        if not draft['source_error_refs'] and not draft['teaching_goal_refs']: block('teaching_basis_missing')
        for raw in draft['source_error_refs']:
            ref=resolve(raw); record=(basis_records or {}).get(ref,{})
            if (ref is None or ref.kind!='grading' or record.get('confirmed') is not True
                    or record.get('feedback_released') is not True
                    or record.get('grading_state') not in {'incorrect','partial'}
                    or record.get('invalidated',False) is not False):
                block('error_not_confirmed_and_released')
        scope=_tokens(requirements['scope_refs'])
        goals=_tokens(draft['teaching_goal_refs']); errors=_tokens(draft['source_error_refs'])
        keys={}; rationales={}
        for item in draft['teacher_key']['items']:
            token=reference_token(item['question_ref'])
            if token in keys: block('duplicate_teacher_key')
            keys[token]=item
        for item in draft['selection_rationale']:
            token=reference_token(item['question_ref'])
            if token in rationales: block('duplicate_selection_rationale')
            rationales[token]=item
        blueprint={b['section_id']:b for b in draft['blueprint']}
        if len(blueprint)!=len(draft['blueprint']): block('duplicate_blueprint_section')
        normalized=deepcopy(draft); normalized['mode']='fixture'
        normalized['question_snapshots']={}
        student=normalized['student_paper']; teacher=[]
        seen=set(); numbers=set(); families=set(); section_ids=set(); modes=set()
        count=0; total=0; minutes=0; unknown_minutes=False; skill_coverage=set()
        for section in student['sections']:
            sid=section['section_id']
            if sid in section_ids: block('duplicate_section')
            section_ids.add(sid); section_total=0; section_minutes=0; section_unknown=False
            bp=blueprint.get(sid)
            if bp is None: block('missing_blueprint_section')
            elif not _tokens(bp['goal_refs']) <= goals|errors: block('unknown_blueprint_goal')
            for index,item in enumerate(section['items']):
                count+=1; token=reference_token(item['question_ref'])
                ref=QuestionRef.from_dict(item['question_ref']); q=questions.get(ref)
                if token in seen: block('duplicate_question')
                seen.add(token)
                if item['number'] in numbers: block('duplicate_question_number')
                numbers.add(item['number'])
                if q is None: block('candidate_not_available'); continue
                snapshot=dependency(q.get('snapshot_ref'),{'question'})
                if snapshot is not None: normalized['question_snapshots'][token]=snapshot.to_dict()
                if q.get('ref')!=ref.to_dict() or q.get('content_version')!=ref.content_hash:
                    block('candidate_version_mismatch')
                if q.get('review_status')!='approved' or q.get('pool')!='practice' or q.get('evaluation_only') is not False:
                    block('candidate_not_approved')
                if q.get('mapping_status')!='confirmed' or not q.get('skills'): block('knowledge_mapping_unconfirmed')
                if not q.get('scope_refs') or not _tokens(q['scope_refs'])<=scope: block('candidate_outside_scope')
                if q.get('question_type') not in requirements['question_types']: block('question_type_not_requested')
                if bp and q.get('question_type')!=bp['question_type']: block('blueprint_type_mismatch')
                skill_coverage.update(q.get('skills',[])); modes.add(q.get('mode'))
                figures=q.get('figure_refs',[])
                if any(m.get('role') not in {'question','figure'} for m in figures): block('private_media_in_question')
                if figures and q.get('assets_verified') is not True: block('media_not_verified')
                for media in figures: dependency(media.get('image_ref'),{'media'})
                for explanation in q.get('explanation_refs',[]): dependency(explanation,{'answer_key','explanation'})
                if q.get('answer_ref') is not None: dependency(q['answer_ref'],{'answer_key'})
                if any(item.get(k)!=q.get(k,[]) for k in ('stem','options','figure_refs')):
                    block('canonical_question_changed')
                if item['content_version']!=ref.content_hash: block('content_version_mismatch')
                family=q.get('family_id')
                if not requirements['allow_family_repeat'] and (not family or family in families):
                    block('family_duplicate_or_unknown')
                families.add(family)
                if draft['paper_type']=='retest' and q.get('exposure_state')!='unseen': block('retest_not_unseen')
                if requirements['avoid_recent'] and q.get('recently_exposed') is not False:
                    block('recent_exposure_not_excluded')
                duration=q.get('estimated_minutes')
                if not _number(duration): unknown_minutes=True; section_unknown=True
                else: minutes+=duration; section_minutes+=duration
                for name,test in [('min_difficulty',lambda v,limit:v>=limit),('max_difficulty',lambda v,limit:v<=limit)]:
                    if name in requirements and (not _number(q.get('difficulty')) or not test(q['difficulty'],requirements[name])):
                        block('difficulty_unknown_or_outside_request')
                rubric=q.get('rubric')
                if (not isinstance(rubric,dict) or rubric.get('reviewed') is not True
                        or not _number(rubric.get('max_score')) or not rubric.get('criteria')):
                    block('reviewed_rubric_missing'); continue
                criteria=rubric['criteria']
                dependency(rubric.get('ref'),{'rubric'})
                if (any(not _number(c.get('points')) for c in criteria)
                        or not _same_points(math.fsum(c['points'] for c in criteria),rubric['max_score'])
                        or len({c.get('criterion_id') for c in criteria})!=len(criteria)):
                    block('rubric_points_invalid'); continue
                if not q.get('answer'): block('canonical_answer_missing')
                if not _same_points(item['points'],rubric['max_score']): block('item_points_not_rubric')
                section_total+=rubric['max_score'];total+=rubric['max_score']
                key=keys.get(token)
                if (key is None or key['content_version']!=ref.content_hash or key['answer']!=q.get('answer')
                        or key['rubric_ref']!=rubric.get('ref') or key['criteria']!=criteria
                        or key['explanation_refs']!=q.get('explanation_refs',[]) or key['disputes']):
                    block('teacher_key_not_canonical')
                reason=rationales.get(token)
                if (reason is None or not reason['reason'].strip()
                        or not _tokens(reason['goal_refs'])<=goals
                        or not _tokens(reason['source_error_refs'])<=errors
                        or not (_tokens(reason['goal_refs'])|_tokens(reason['source_error_refs']))):
                    block('selection_basis_missing_or_unknown')
                elif any(resolve(v) is None for v in reason['evidence_refs']): block('selection_evidence_not_registered')
                # Hydrate from the backend's canonical source; never publish edited model content.
                item.update(stem=q['stem'],options=deepcopy(q.get('options',[])),figure_refs=deepcopy(figures),
                            content_version=ref.content_hash,points=rubric['max_score'])
                teacher.append(dict(question_ref=ref.to_dict(),content_version=ref.content_hash,
                    answer=deepcopy(q['answer']),explanation_refs=deepcopy(q.get('explanation_refs',[])),
                    rubric_ref=deepcopy(rubric['ref']),criteria=deepcopy(criteria),disputes=[]))
            if bp:
                if bp['item_count']!=len(section['items']) or not _same_points(bp['points'],section_total):
                    block('blueprint_count_or_points')
                normalized['blueprint'][list(blueprint).index(sid)]['estimated_minutes']=None if section_unknown else section_minutes
        if seen!=set(keys) or seen!=set(rationales): block('extra_or_missing_teacher_key_or_rationale')
        if section_ids!=set(blueprint): block('blueprint_sections_mismatch')
        if count!=requirements['requested_items']: block('requested_count_not_met')
        if not _same_points(total,requirements['total_points']): block('requested_points_not_met')
        if modes not in ({'fixture'},{'pilot'},{'production'}): block('mixed_or_unknown_content_mode')
        if 'skill_refs' in requirements and not set(requirements['skill_refs'])<=skill_coverage:
            block('required_skill_coverage_missing')
        limit=requirements['max_minutes']
        if limit is not None and (unknown_minutes or minutes>limit): block('time_limit_unknown_or_exceeded')
        normalized['mode']=next(iter(modes)) if len(modes)==1 else 'unknown'
        normalized['teacher_key']={'items':teacher}
        normalized['basis_refs']=[r.to_dict() for r in sorted(set(basis_refs),key=lambda r:r.token)]
        normalized['estimated_minutes']=None if unknown_minutes else minutes
        normalized['export_generated']=False
    except (KeyError,TypeError,ValueError,AttributeError):
        block('invalid_canonical_context')
    if blockers: return PaperCheck(tuple(sorted(set(blockers))),None)
    return PaperCheck((),normalized)


def student_paper_view(paper):
    """A projection, not raw Agent JSON with CSS hiding teacher fields."""
    p=paper['student_paper']
    result={k:deepcopy(p[k]) for k in ('title','instructions')}
    result['sections']=[]
    for section in p['sections']:
        public={'section_id':section['section_id'],'title':section['title'],'items':[]}
        for item in section['items']:
            row={k:deepcopy(item[k]) for k in ('question_ref','content_version','number','stem','points')}
            row['options']=[{k:o[k] for k in ('id','text')} for o in item.get('options',[])]
            row['figure_refs']=[{k:deepcopy(m[k]) for k in ('image_ref','role','sha256')}
                                for m in item.get('figure_refs',[]) if m.get('role') in {'question','figure'}]
            row['answer_area']={k:item['answer_area'][k] for k in ('kind','lines')}
            public['items'].append(row)
        result['sections'].append(public)
    return result


def release_blockers(paper, *, audience_learner_ids, review_current, teacher_approved, scope, content_approved):
    """Internal predicate only. Never expose these booleans as client-controlled approval."""
    blocks=[]
    if not isinstance(paper,ArtifactRef) or paper.kind!='paper': blocks.append('invalid_paper_revision')
    if not isinstance(scope,ScopeGrant) or scope.mode=='fixture': blocks.append('fixture_not_publishable')
    if (not isinstance(scope,ScopeGrant) or not isinstance(audience_learner_ids,frozenset)
            or not audience_learner_ids or not audience_learner_ids<=scope.learner_ids):
        blocks.append('audience_unauthorized')
    if review_current is not True: blocks.append('review_missing_or_stale')
    if teacher_approved is not True: blocks.append('teacher_approval_missing')
    if content_approved is not True: blocks.append('content_unapproved')
    return tuple(blocks)
