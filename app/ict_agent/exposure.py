"""Scoped exposure derived only from actual frozen published ICT assignments.

Unseen here means unseen in THIS class/current membership, not outside school or
anonymous legacy practice. Assignment itself counts as possible exposure.
"""
from copy import deepcopy
import math
import re
import unicodedata
from .identity import AccessError
from .learning_evidence import learner_binding
from .models import ArtifactRef,QuestionRef
from .store import _hash

MAX_TASKS=2000
MAX_HISTORY_QUESTIONS=32000


def _normal(s):return re.sub(r'\s+',' ',unicodedata.normalize('NFKC',s)).strip()


def _content_key(scope,q):
    return 'content:'+_hash(dict(scope_id=scope,question_type=q['question_type'],stem=_normal(q['stem']),
        options=[dict(id=o['id'],text=_normal(o['text'])) for o in q['options']]))


def _keys(c,store,q):
    keys={_content_key(q['scope_id'],q)}
    source=store._load(c,ArtifactRef.from_dict(q['source_ref']))
    if source.get('origin')=='core_draft':
        snapshot=source['snapshot']
        keys.add('core-source:'+_hash(dict(scope_id=snapshot['catalog']['scope_id'],draft_id=snapshot['question']['draft_id'])))
    # Raw external qids/hashes are not verified cross-library identity mappings.
    family=(q['scope_id'],q.get('family_id')) if q.get('family_id') else None
    return keys,family


def observe_exposure(c,store,owner_id,class_id,learner_id,questions,*,now,recent_days=14,expected_version=None):
    if type(now) not in (int,float) or not math.isfinite(now):raise AccessError('exposure_clock_invalid',503)
    if type(recent_days) is not int or not 1<=recent_days<=365:raise AccessError('invalid_exposure_period')
    member=learner_binding(c,owner_id,class_id,learner_id,expected_version=expected_version)
    if not isinstance(questions,dict) or not questions:raise AccessError('exposure_candidates_required')
    actual={}
    for ref,q in questions.items():
        if not isinstance(ref,QuestionRef) or not isinstance(q,dict):raise AccessError('invalid_exposure_candidate')
        snapshot=ArtifactRef.from_dict(q['snapshot_ref']);p=store._load(c,snapshot)
        owner=c.execute('SELECT owner_id FROM ict_teacher_questions WHERE id=?',(snapshot.id,)).fetchone()
        if (snapshot.kind!='question' or p.get('status')!='confirmed' or p.get('ref')!=ref.to_dict()
                or p.get('scope_id')!=member['scope_id'] or owner is None or owner[0]!=owner_id):
            raise AccessError('exposure_candidate_not_authorized',403)
        actual[ref]=deepcopy(p);actual[ref]['snapshot_ref']=snapshot.to_dict()
    tasks=c.execute('''SELECT t.* FROM ict_tasks t JOIN ict_task_recipients r ON r.task_id=t.id
        WHERE t.owner_id=? AND t.class_id=? AND r.student_id=? AND r.membership_version=?
        ORDER BY t.published,t.id LIMIT ?''',(owner_id,class_id,learner_id,member['version'],MAX_TASKS+1)).fetchall()
    if len(tasks)>MAX_TASKS:raise AccessError('exposure_scan_limit',409)
    history=[];task_refs=[];question_count=0;unknown_recent_family=False
    for task in tasks:
        row=c.execute('''SELECT r.version,r.digest FROM ict_objects o JOIN ict_revisions r
            ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version
            WHERE o.kind='task' AND o.object_id=?''',(task['id'],)).fetchone()
        if row is None:raise AccessError('task_exposure_evidence_missing',409)
        task_ref=ArtifactRef('task',task['id'],row[0],row[1]);receipt=store._load(c,task_ref)
        paper_ref=ArtifactRef(task['paper_kind'],task['paper_id'],task['paper_version'],task['paper_digest'])
        expected_recipient=dict(student_id=learner_id,membership_version=member['version'])
        if (receipt['paper_ref']!=paper_ref.to_dict() or receipt['owner_id']!=owner_id or receipt['class_id']!=class_id
                or expected_recipient not in receipt['recipients'] or receipt['published_at']!=task['published']):
            raise AccessError('task_exposure_evidence_mismatch',409)
        if task['published']>now:raise AccessError('exposure_clock_before_publication',503)
        paper=store._load(c,paper_ref);recent=task['published']>=now-recent_days*86400
        for raw in paper['question_snapshots'].values():
            question_count+=1
            if question_count>MAX_HISTORY_QUESTIONS:raise AccessError('exposure_scan_limit',409)
            q=store._load(c,ArtifactRef.from_dict(raw));keys,family=_keys(c,store,q)
            if recent and family is None:unknown_recent_family=True
            history.append((task['id'],keys,family,recent))
        task_refs.append(task_ref)
    from .practice_exposure import practice_history
    practice,practice_roots,practice_authorities=practice_history(c,store,owner_id,class_id,learner_id,member,
        now=now,recent_days=recent_days,limit=MAX_HISTORY_QUESTIONS-question_count,content_key=_content_key)
    states={}
    for ref,q in actual.items():
        keys,family=_keys(c,store,q)
        exact=[tid for tid,k,f,recent in history if keys&k]
        exact_recent=[tid for tid,k,f,recent in history if recent and keys&k]
        families=[tid for tid,k,f,recent in history if recent and family is not None and family==f]
        pexact={r for r,k,f,recent in practice if keys&k}
        precent={r for r,k,f,recent in practice if recent and (keys&k or family is not None and family==f)}
        recently=True if exact_recent or families or precent else (None if family is None or unknown_recent_family else False)
        state=dict(snapshot_ref=q['snapshot_ref'],exposure_state='seen' if exact or pexact else 'unseen',recently_exposed=recently,
                   exact_task_ids=sorted(set(exact)),recent_family_task_ids=sorted(set(families)))
        if practice:
            state.update(exact_practice_refs=[r.to_dict() for r in sorted(pexact,key=lambda r:r.token)],
                recent_practice_refs=[r.to_dict() for r in sorted(precent,key=lambda r:r.token)])
        states[ref.token]=state
        q.update(exposure_state=state['exposure_state'],recently_exposed=recently,exposure_scope='ict_class_current_binding')
    observation=dict(policy_version='ict-exposure-v2' if practice else 'ict-exposure-v1',scope='ict_class_current_binding',owner_id=owner_id,class_id=class_id,
        learner_id=learner_id,membership_version=member['version'],observed_at=now,recent_days=recent_days,
        observed_task_count=len(tasks),observed_question_count=question_count,task_refs=[r.to_dict() for r in task_refs],
        candidate_states=states,limitations=['legacy_anonymous_history_not_mapped','other_classes_and_outside_activity_not_observed',
            'assignment_means_possible_exposure_not_proof_of_reading','family_identity_is_teacher_curated'])
    if practice:
        observation.update(observed_practice_records=len(practice),practice_refs=[r.to_dict() for r in sorted(practice_authorities,key=lambda r:r.token)])
        observation['limitations'].extend(['practice_exact_content_match_is_exposure_not_knowledge_mapping',
            'unknown_practice_families_not_fuzzily_linked','practice_requires_current_class_context_or_record_authorization'])
    return actual,observation,tuple([*task_refs,*sorted(practice_roots,key=lambda r:r.token)])
