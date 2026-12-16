"""Deterministic local retrieval, not an A4 model call or automatic publication."""
from collections import Counter
from copy import deepcopy
from fractions import Fraction
import math
import time
import uuid

from .exposure import observe_exposure,_keys
from .identity import AccessError,audit
from .learning_evidence import confirmed_error_basis
from .models import ArtifactRef,QuestionRef
from .questions import _number,_text
from .store import _hash,_refs
from .workflow import WorkflowService

PURPOSES=('foundation','same_type_variant','transfer')
MAX_POOL=256
MAX_SEARCH_NODES=200000


def _settings(raw):
    fields={'requested_items','total_points','max_minutes','question_types','min_difficulty','max_difficulty','mix'}
    optional={'recent_days','avoid_recent','exposure_relaxation_reason','allow_family_repeat','family_repeat_reason','paper_type'}
    if not isinstance(raw,dict) or not fields<=set(raw) or not set(raw)<=fields|optional:raise AccessError('invalid_selection_settings')
    s=deepcopy(raw);s.setdefault('recent_days',14);s.setdefault('avoid_recent',True);s.setdefault('allow_family_repeat',False)
    s.setdefault('paper_type','remedial')
    if s['paper_type'] not in ('remedial','retest'):raise AccessError('invalid_selection_paper_type')
    if (type(s['requested_items']) is not int or not 1<=s['requested_items']<=256 or not _number(s['total_points'],positive=True)
            or s['total_points']>256000 or (s['max_minutes'] is not None and not _number(s['max_minutes'],positive=True))
            or type(s['avoid_recent']) is not bool or type(s['allow_family_repeat']) is not bool
            or type(s['recent_days']) is not int or not 1<=s['recent_days']<=365):raise AccessError('invalid_selection_settings')
    if (not isinstance(s['question_types'],list) or not s['question_types'] or len(s['question_types'])>64
            or not all(isinstance(v,str) for v in s['question_types']) or len(s['question_types'])!=len(set(s['question_types']))):
        raise AccessError('invalid_selection_types')
    mix=s['mix']
    if (not isinstance(mix,dict) or set(mix)!=set(PURPOSES) or any(type(v) is not int or v<0 for v in mix.values())
            or sum(mix.values())!=s['requested_items']):raise AccessError('selection_mix_must_match_count')
    for field in ('min_difficulty','max_difficulty'):
        if s[field] is not None and not _number(s[field]):raise AccessError('invalid_selection_difficulty')
    if s['min_difficulty'] is not None and s['max_difficulty'] is not None and s['min_difficulty']>s['max_difficulty']:
        raise AccessError('invalid_selection_difficulty')
    if not s['avoid_recent'] and not _text(s.get('exposure_relaxation_reason'),2000):raise AccessError('explicit_exposure_relaxation_required')
    if s['allow_family_repeat'] and not _text(s.get('family_repeat_reason'),2000):raise AccessError('explicit_family_relaxation_required')
    return s


class _SearchBudget(Exception):pass


def _search(candidates,settings,target_skills):
    buckets={p:[q for q in candidates if q['question']['variant_kind']==p] for p in PURPOSES}
    shortages=[dict(code='purpose_shortage',purpose=p,required=settings['mix'][p],available=len(buckets[p]))
               for p in PURPOSES if len(buckets[p])<settings['mix'][p]]
    covered={s for q in candidates for s in q['question']['skills']}
    if not target_skills<=covered:shortages.append(dict(code='skill_coverage',missing_skills=sorted(target_skills-covered)))
    if shortages:return [],shortages,0
    slots=[p for p in sorted(PURPOSES,key=lambda p:(len(buckets[p])-settings['mix'][p],PURPOSES.index(p))) for _ in range(settings['mix'][p])]
    target=Fraction(str(settings['total_points']));limit=Fraction(str(settings['max_minutes'])) if settings['max_minutes'] is not None else None
    nodes=0
    def visit(pos,chosen,points,minutes,skills,keys,families,starts):
        nonlocal nodes
        nodes+=1
        if nodes>MAX_SEARCH_NODES:raise _SearchBudget()
        if pos==len(slots):return chosen if points==target and target_skills<=skills else None
        purpose=slots[pos]
        for i in range(starts.get(purpose,0),len(buckets[purpose])):
            item=buckets[purpose][i];q=item['question'];family=q['family_id']
            if keys&item['keys'] or (not settings['allow_family_repeat'] and family in families):continue
            next_points=points+Fraction(str(q['rubric']['max_score']))
            if next_points>target:continue
            next_minutes=minutes+(Fraction(str(q['estimated_minutes'])) if q['estimated_minutes'] is not None else 0)
            if limit is not None and next_minutes>limit:continue
            found=visit(pos+1,[*chosen,item],next_points,next_minutes,skills|set(q['skills']),keys|item['keys'],families|{family},
                        dict(starts,**{purpose:i+1}))
            if found is not None:return found
        return None
    try:found=visit(0,[],Fraction(0),Fraction(0),set(),set(),set(),{})
    except _SearchBudget:return [],[dict(code='search_budget_exceeded',visited=nodes,limit=MAX_SEARCH_NODES)],nodes
    if found is None:return [],[dict(code='constraint_combination',message='当前候选不能同时满足题量、总分、时间、题族和知识覆盖条件。')],nodes
    found.sort(key=lambda q:(PURPOSES.index(q['question']['variant_kind']),q['ref'].token))
    return found,[],nodes


class RemedialService(WorkflowService):
    def __init__(self,store,identity,papers,*,clock=time.time):
        super().__init__(store,identity,clock=clock);self.papers=papers

    def _plan(self,c,actor,class_id,learner_id,error_records,member,settings,title):
        targets={s for p in error_records.values() for s in p['skills']};counts=Counter();scanned=[];static=[]
        rows=c.execute('SELECT id FROM ict_teacher_questions WHERE owner_id=? AND scope_id=? ORDER BY created,id LIMIT ?',
                       (actor.id,member['scope_id'],MAX_POOL+1)).fetchall()
        budget=len(rows)>MAX_POOL
        if not budget:
            for row in rows:
                ref,p=self._current(c,'question',row['id']);scanned.append(ref)
                if p['status']!='confirmed':counts['pending_question']+=1;continue
                q=self.papers.questions._view(c,ref)['canonical']
                reason=None
                if not self.papers._basis_current(c,ref):reason='candidate_inputs_changed'
                elif q['review_scope']!='teacher_local' or q['pool']!='practice' or q['evaluation_only'] is not False:reason='not_approved_practice'
                elif not set(q['skills'])&targets:reason='unrelated_knowledge'
                elif q['question_type'] not in settings['question_types']:reason='question_type'
                elif q['variant_kind'] not in PURPOSES or not settings['mix'][q['variant_kind']]:reason='unrequested_purpose'
                elif ((settings['min_difficulty'] is not None or settings['max_difficulty'] is not None) and q['difficulty'] is None):reason='unknown_difficulty'
                elif settings['min_difficulty'] is not None and q['difficulty']<settings['min_difficulty']:reason='difficulty'
                elif settings['max_difficulty'] is not None and q['difficulty']>settings['max_difficulty']:reason='difficulty'
                elif settings['max_minutes'] is not None and q['estimated_minutes'] is None:reason='unknown_duration'
                if reason:counts[reason]+=1;continue
                static.append((ref,q))
        candidates=[];observation_ref=None;observation_inputs=[]
        if static:
            pool={QuestionRef.from_dict(q['ref']):q for ref,q in static}
            hydrated,observed,history=observe_exposure(c,self.store,actor.id,class_id,learner_id,pool,now=self._now(),
                recent_days=settings['recent_days'],expected_version=member['version'])
            observation_inputs=[*[r for r,q in static],*history]
            observation_ref=self.store._insert(c,'policy','selection-exposure-'+uuid.uuid4().hex,observed,tuple(observation_inputs))
            for ref,original in static:
                q=hydrated[QuestionRef.from_dict(original['ref'])]
                if settings['paper_type']=='retest' and q['exposure_state']!='unseen':counts['already_seen_for_retest']+=1;continue
                if settings['avoid_recent'] and q['recently_exposed'] is not False:counts['recently_exposed']+=1;continue
                keys,_=_keys(c,self.store,q)
                candidates.append(dict(ref=ref,question=q,keys=keys))
        if budget:selected=[];shortages=[dict(code='candidate_scan_budget',limit=MAX_POOL)];nodes=0
        else:selected,shortages,nodes=_search(candidates,settings,targets)
        requirements=dict(paper_type=settings['paper_type'],requested_items=settings['requested_items'],total_points=settings['total_points'],
            max_minutes=settings['max_minutes'],question_types=settings['question_types'],target_skills=sorted(targets),
            allow_family_repeat=settings['allow_family_repeat'],avoid_recent=settings['avoid_recent'],recent_days=settings['recent_days'])
        for k in ('min_difficulty','max_difficulty','exposure_relaxation_reason','family_repeat_reason'):
            if settings.get(k) is not None:requirements[k]=settings[k]
        payload=dict(type='remedial_selection',method='rule_retrieval',actor_id=actor.id,class_id=class_id,learner_id=learner_id,
            membership_version=member['version'],status='selected' if not shortages else 'needs_input',title=title,
            teaching_goal='针对已确认错题涉及的知识点巩固：'+', '.join(sorted(targets)),settings=settings,paper_requirements=requirements,
            source_error_refs=[r.to_dict() for r in error_records],selected_question_refs=[q['ref'].to_dict() for q in selected],
            selected_purposes=[q['question']['variant_kind'] for q in selected],candidate_scope='teacher_confirmed_local',
            scanned_count=len(rows) if not budget else None,viable_count=len(candidates) if not budget else None,
            exclusion_counts=dict(counts),shortages=shortages,search_nodes=nodes,created=self._now(),
            limitations=['purpose_is_teacher_curated_not_semantically_proved_by_ai','no_generated_questions',
                        'unapproved_global_drafts_are_not_candidates','exposure_is_current_class_binding_only'])
        if observation_ref:payload['exposure_observation_ref']=observation_ref.to_dict()
        refs=_refs(tuple([*error_records,*scanned]+([observation_ref] if observation_ref else [])))
        return self.store._insert(c,'policy','remedial-selection-'+uuid.uuid4().hex,payload,refs)

    def assemble(self,token,*,class_id,learner_id,source_error_refs,title,settings,command_id):
        settings=_settings(settings)
        if not _text(title,200):raise AccessError('paper_title_required')
        request=dict(class_id=class_id,learner_id=learner_id,source_error_refs=source_error_refs,title=title.strip(),settings=settings)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');self.papers._owned_class(c,actor,class_id)
            member,errors=confirmed_error_basis(c,self.store,actor.id,class_id,learner_id,source_error_refs)
            if any(not self.papers._basis_current(c,r) for r in errors):raise AccessError('confirmed_error_inputs_changed',409)
            prior=self._prior(c,actor,command_id,'assemble_remedial',request)
            selection=ArtifactRef.from_dict(prior) if prior else self._plan(c,actor,class_id,learner_id,errors,member,settings,title.strip())
            if not prior:
                self._remember(c,actor,command_id,'assemble_remedial',request,selection.to_dict())
                audit(c,actor.id,'remedial_retrieval_planned',self._now(),class_id=class_id,target_id=selection.id)
            plan=self.store._load(c,selection);actor_id=actor.id
        if plan['status']!='selected':return dict(status='needs_input',selection_ref=selection.to_dict(),paper=None,
            shortages=deepcopy(plan['shortages']),ai_connected=False)
        # A second transaction deliberately rechecks current binding, errors,
        # candidate versions and exposure. No recursive write-lock or blind publish.
        try:
            paper=self.papers.create(token,class_id=class_id,learner_id=learner_id,source_error_refs=plan['source_error_refs'],
                question_refs=plan['selected_question_refs'],title=plan['title'],teaching_goal=plan['teaching_goal'],requirements=plan['paper_requirements'],
                selection_plan_ref=selection.to_dict(),command_id='assembly-'+_hash([actor_id,command_id]))
        except AccessError as error:
            if error.status in (401,403,404):raise
            return dict(status='needs_replan',selection_ref=selection.to_dict(),paper=None,shortages=[dict(code=error.code)],ai_connected=False)
        return dict(status='needs_replan' if paper['status']=='stale' else 'draft_created',selection_ref=selection.to_dict(),paper=paper,
                    shortages=[],ai_connected=False)
