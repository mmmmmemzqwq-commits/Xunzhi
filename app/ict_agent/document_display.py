"""Versioned, teacher-selected PDF targets. This is not a mastery estimate.

Student task choices come from the authenticated publication/configuration,
never from student request flags. Canonical knowledge visibility still wins.
"""
from copy import deepcopy
import math
import uuid
from .help_exposure import question_support_key
from .identity import AccessError,audit
from .models import ArtifactRef
from .store import _embedded_refs

DISPLAY_FIELDS=frozenset(('knowledge_points','reasoning_goals','reference_time'))


def display_flags(raw):
    if (not isinstance(raw,dict) or set(raw)!=DISPLAY_FIELDS|{'version'}
            or raw.get('version')!='student-display-v1' or any(type(raw[k]) is not bool for k in DISPLAY_FIELDS)):
        raise AccessError('invalid_student_display')
    return deepcopy(raw)


def _ref(store,c,raw,kind):
    try:r=ArtifactRef.from_dict(raw)
    except (ValueError,TypeError):raise AccessError('document_display_reference_invalid',409) from None
    if r.kind!=kind:raise AccessError('document_display_reference_invalid',409)
    return r,store._load(c,r)


def apply_display(service,c,actor,doc,settings,*,paper=None,task=None):
    """Attach only genuinely chosen/authorized fields; absent settings is inert."""
    if settings is None:return
    settings=display_flags(settings);store=service.store
    doc['student_display']=settings;doc['display_authority']=[]
    basis=list(doc['basis_refs'])
    def parent(r):
        value=r.to_dict()
        if value not in basis:basis.append(value)
    for section in doc['sections']:
        for item in section['items']:
            qr,q=_ref(store,c,item['question_snapshot'],'question')
            if task is not None:
                cards=getattr(service.printing,'knowledge_cards',None)
                if cards is None:raise AccessError('document_display_service_unavailable',503)
                ctx=cards.context_for_actor(c,actor,task['id'],item['number']);status=ctx['public_status']
                doc['display_authority'].append(dict(number=item['number'],status=deepcopy(status)))
                if not status['allowed']:
                    item['learning_support']=dict(state='withheld');continue
                card=cards._card(c,ctx)
                if card['mapping_status']!='confirmed':
                    item['learning_support']=dict(state='mapping_pending');continue
                mapping_ref,mapping=_ref(store,c,card['mapping_ref'],'skill_mapping')
                catalog_ref,catalog=_ref(store,c,card['catalog_ref'],'scope')
                skills=[dict(id=s['id'],title=s['title']) for s in card['skills']]
                parent(ctx['task_ref'])
                if ctx['configuration_ref'] is not None:parent(ctx['configuration_ref'])
            else:
                mapping_ref,mapping=_ref(store,c,q['mapping_ref'],'skill_mapping')
                catalog_ref,catalog=_ref(store,c,q['catalog_ref'],'scope')
                known={s['id']:s for s in catalog['catalog']['skills']};ids=mapping.get('skills',[])
                if (mapping.get('catalog_ref')!=catalog_ref.to_dict() or not ids or not set(ids)<=set(known)):
                    raise AccessError('document_display_mapping_unconfirmed',409)
                skills=[dict(id=sid,title=known[sid]['title']) for sid in ids]
            parent(mapping_ref);parent(catalog_ref)
            for raw in mapping.get('skill_refs',[]):
                r,_=_ref(store,c,raw,'skill');parent(r)
            support=dict(state='shown')
            if settings['knowledge_points']:support['knowledge_points']=skills
            if settings['reasoning_goals']:
                goals=[]
                for raw in (paper or {}).get('teaching_goal_refs',[]):
                    r,g=_ref(store,c,raw,'goal')
                    owner=task['owner_id'] if task is not None else actor.id
                    if (g.get('actor_id')!=owner or not isinstance(g.get('text'),str)
                            or task is not None and g.get('class_id')!=task['class_id']):
                        raise AccessError('document_display_goal_unconfirmed',409)
                    parent(r);goals.append(dict(ref=r.to_dict(),text=g['text'],meaning='teacher_training_goal_not_mastery_evidence'))
                support['reasoning_goals']=goals
            if settings['reference_time']:
                minutes=q.get('estimated_minutes')
                if minutes is not None and (type(minutes) not in (int,float) or not math.isfinite(minutes) or not 0<minutes<=1000):
                    raise AccessError('document_display_time_unconfirmed',409)
                support['reference_minutes']=minutes
            item['learning_support']=support
    doc['basis_refs']=basis


def has_targeted_support(doc):
    return doc['source']['kind']=='task' and any(
        q.get('learning_support',{}).get('knowledge_points') or q.get('learning_support',{}).get('reasoning_goals')
        for s in doc['sections'] for q in s['items'])


def record_display_delivery(service,c,actor,doc,export_ref):
    """Same final authorized transaction as binary delivery; no raw token saved.

Only printed titles/goals are recorded, not a fictional full card, reading,
correct answer, grade, points or knowledge mastery. Export/item is idempotent.
"""
    if actor.role!='student' or not has_targeted_support(doc):return
    task=service.tasks._task(c,doc['source']['task_id']);cards=service.printing.knowledge_cards
    for section in doc['sections']:
        for item in section['items']:
            shown=item.get('learning_support',{})
            if not (shown.get('knowledge_points') or shown.get('reasoning_goals')):continue
            ctx=cards.context_for_actor(c,actor,task['id'],item['number']);status=ctx['public_status']
            if not status['allowed']:raise AccessError('document_delivery_restricted',403)
            command_id='pdf-help-'+export_ref.id+'-'+item['number']
            request=dict(document_ref=export_ref.to_dict(),item_id=item['number'],context_digest=status['context_digest'])
            if service._prior(c,actor,command_id,'deliver_pdf_support',request):continue
            payload=dict(type='knowledge_help_delivery',support_kind='pdf_learning_targets',owner_id=task['owner_id'],class_id=task['class_id'],
                learner_id=actor.id,membership_version=ctx['recipient']['membership_version'],task_ref=ctx['task_ref'].to_dict(),
                question_snapshot=ctx['snapshot'].to_dict(),question_support_key=question_support_key(ctx['question']),item_id=item['number'],
                context_digest=status['context_digest'],policy=status['policy'],configuration_ref=status['configuration_ref'],
                document_ref=export_ref.to_dict(),shown_support=deepcopy(shown),provided_at=service._now(),
                meaning='server_provided_pdf_targets_not_proof_of_reading_or_mastery')
            ref=service.store._insert(c,'run','pdf-help-'+uuid.uuid4().hex,payload,tuple(_embedded_refs(payload)))
            service._remember(c,actor,command_id,'deliver_pdf_support',request,dict(delivery_ref=ref.to_dict()))
            audit(c,actor.id,'pdf_learning_targets_provided',service._now(),class_id=task['class_id'],target_id=task['id'])
