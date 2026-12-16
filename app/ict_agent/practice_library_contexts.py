"""Prospective raw-record sharing authorization; mapping is a separate witness."""
from copy import deepcopy
import json
import math
import uuid
from learning_store import StoreError as LearningError
from .identity import AccessError,audit
from .models import ArtifactRef
from .questions import _text
from .store import StoreError,_hash,_embedded_refs

PROTOCOL='ict-library-class-context-v1'


def context_record(c,store,instance,raw,account=None):
    try:
        ref=ArtifactRef.from_dict(raw);p=store._load(c,ref)
        if ref.kind!='run' or ref.version!=1 or p.get('type')!='practice_library_class_context_v1':raise ValueError('wrong_context')
        current=c.execute('SELECT current_version FROM ict_objects WHERE kind=? AND object_id=?',(ref.kind,ref.id)).fetchone()
        if current is None or current[0]!=1:raise ValueError('context_revision_changed')
    except (ValueError,StoreError):raise AccessError('practice_class_context_not_found',404) from None
    if p.get('practice_instance_id')!=instance or account is not None and p.get('learner_id')!=account:
        raise AccessError('practice_class_context_not_found',404)
    return ref,p


def context_state(c,store,ref,p):
    row=c.execute("SELECT current_version FROM ict_objects WHERE kind='run' AND object_id=?",('practice-library-context-revoked-'+ref.id,)).fetchone()
    if row:
        rev=c.execute("SELECT digest FROM ict_revisions WHERE kind='run' AND object_id=? AND version=?",('practice-library-context-revoked-'+ref.id,row[0])).fetchone()
        record=store._load(c,ArtifactRef('run','practice-library-context-revoked-'+ref.id,row[0],rev[0]))
        if record.get('type')!='practice_library_context_revoked_v1' or record.get('class_context_ref')!=ref.to_dict() or record.get('learner_id')!=p['learner_id']:
            raise AccessError('practice_class_context_revocation_invalid',503)
        return 'revoked'
    from .practice_observations import PracticeEvidenceService
    try:member=PracticeEvidenceService._binding(c,p['class_id'],p['learner_id'],p['teacher_id'])
    except AccessError:return 'inactive_binding'
    return 'active' if (member['scope_id']==p['scope_id'] and member['membership_version']==p['membership_version']
        and member['joined_at']==p['joined_at']) else 'inactive_binding'


def _mapping(service,c,ref,snapshot,catalog_ref,course):
    if not service.learning.engine.config['enabled']:return None,None
    library=service.evidence.library
    try:core=service.learning.engine._catalog()
    except LearningError:return None,None
    if (core.catalog!=course or core.release_id!=service.learning.engine.config['release_id']
            or core.mode!=service.learning.engine.config['content_mode']):return None,None
    with service.practice.db() as source:blocked=[json.loads(r[0]) for r in source.execute('SELECT question_ref_json FROM l_content_blocks')]
    mapped=library.catalog.core_mapping(ref.to_dict(),core,blocked)
    if mapped is None:return None,None
    q=core.get(mapped)
    if q['primary_skill'] not in service.learning.engine.config['skill_ids']:return None,None
    cs=service._insert_once(c,'question_source','practice-mapped-core-'+_hash(dict(ref=mapped,manifest=_hash(core.manifest),catalog=catalog_ref.token)),
        dict(type='practice_mapping_core_snapshot_v1',core_ref=mapped,snapshot=q,catalog_ref=catalog_ref.to_dict(),
            source_manifest_digest=_hash(core.manifest),source_catalog_sha256=core.manifest['catalog_sha256']), (catalog_ref,))
    p=dict(type='practice_exact_source_mapping_v1',source_ref=ref.to_dict(),source_snapshot=snapshot.to_dict(),core_ref=mapped,
        core_snapshot=cs.to_dict(),catalog_ref=catalog_ref.to_dict(),scope_id=course['scope_id'],
        source_manifest_digest=_hash(core.manifest),source_mapping_witness=deepcopy(q['source_refs']),source_review_hash=q['review']['source_hash'],
        method='unique_current_provenance_bound_core_mapping',skills=q['skills'],primary_skill=q['primary_skill'])
    mr=service._insert_once(c,'skill_mapping','practice-exact-source-map-'+_hash(p),p,tuple(_embedded_refs(p)))
    return mr,p


def mapping_view(c,store,p):
    if p['mapping_ref'] is None:return dict(state='unconfirmed',reason='no_unique_current_reviewed_source_mapping')
    ref=ArtifactRef.from_dict(p['mapping_ref']);m=store._load(c,ref)
    return dict(state='exact_source_mapping_available',mapping_ref=ref.to_dict(),core_ref=m['core_ref'],skills=m['skills'],
        primary_skill=m['primary_skill'],method=m['method'],interpretation='mapping_suggestion_not_released_assessment',
        version_basis='frozen_source_versions_at_context_preparation')


def create_context(service,token,class_id,source_ref,command_id):
    service._class_id(class_id);request=dict(class_id=class_id,source_ref=source_ref)
    with service.store._connection(True) as c:
        actor,learner=service.evidence._student(c,token);member=service.evidence._binding(c,class_id,actor.id)
        ref,q=service.evidence.library._source(source_ref);snapshot=service.evidence.library._snapshot(c,ref,q)
        prior=service._prior(c,actor,command_id,'practice_library_context',request)
        if prior:
            ctx,p=context_record(c,service.store,service.practice.instance_id,prior['class_context_ref'],actor.id)
            if member['membership_version']!=p['membership_version'] or context_state(c,service.store,ctx,p)!='active':
                raise AccessError('practice_class_context_changed',409)
            return prior
        catalog_ref,course,_,_,_,_=service.knowledge._configuration(c,member)
        mapped,_=_mapping(service,c,ref,snapshot,catalog_ref,course)
        seq=len(service.evidence.library._events(c,actor.id,ref))+1
        p=dict(type='practice_library_class_context_v1',learner_id=actor.id,source_learner_id=learner,
            practice_instance_id=service.practice.instance_id,class_id=class_id,teacher_id=member['owner_id'],scope_id=member['scope_id'],
            membership_version=member['membership_version'],joined_at=member['joined_at'],source_ref=ref.to_dict(),source_snapshot=snapshot.to_dict(),
            intended_class_catalog_ref=catalog_ref.to_dict(),minimum_client_seq=seq,prepared_at=service._now(),mapping_ref=mapped.to_dict() if mapped else None,
            authorization='student_prospective_class_practice',course_mapping_is_not_authorization=True)
        ctx=service.store._insert(c,'run','practice-library-class-context-'+uuid.uuid4().hex,p,tuple(_embedded_refs(p)))
        result=dict(schema_version=1,context_protocol=PROTOCOL,class_context_ref=ctx.to_dict(),class_id=class_id,
            source_ref=ref.to_dict(),next_client_seq=seq,authenticated_identity=service.evidence.library._identity(actor,learner),
            mapping=mapping_view(c,service.store,p),current_state='active',independent=False)
        service._remember(c,actor,command_id,'practice_library_context',request,result)
        audit(c,actor.id,'practice_library_class_authorized',service._now(),class_id=class_id,target_id=ctx.id)
        return result


def revoke_context(service,token,raw,command_id,reason):
    if not _text(reason,2000) or len(reason.strip())<5:raise AccessError('practice_class_context_reason_required')
    request=dict(class_context_ref=raw,reason=reason.strip())
    with service.store._connection(True) as c:
        actor,_=service.evidence._student(c,token)
        ctx,p=context_record(c,service.store,service.practice.instance_id,raw,actor.id)
        prior=service._prior(c,actor,command_id,'practice_library_context_revoke',request)
        if prior:return prior
        payload=dict(type='practice_library_context_revoked_v1',class_context_ref=ctx.to_dict(),learner_id=actor.id,reason=reason.strip(),revoked_at=service._now())
        oid='practice-library-context-revoked-'+ctx.id;old,_=service.evidence._maybe(c,oid)
        rev=old or service.store._insert(c,'run',oid,payload,(ctx,))
        result=dict(schema_version=1,class_context_ref=ctx.to_dict(),revocation_ref=rev.to_dict(),current_state='revoked')
        service._remember(c,actor,command_id,'practice_library_context_revoke',request,result)
        audit(c,actor.id,'practice_library_class_revoked',service._now(),class_id=p['class_id'],target_id=ctx.id)
        return result


def validate_event_context(service,c,actor,learner,ref,snapshot,request,now):
    if 'class_context_ref' not in request:return None,None
    cr,p=context_record(c,service.store,service.practice.instance_id,request['class_context_ref'],actor.id)
    if p['source_learner_id']!=learner or p['source_ref']!=ref.to_dict() or p['source_snapshot']!=snapshot.to_dict():
        raise AccessError('practice_class_context_source_changed',409)
    if request['client_seq']<p['minimum_client_seq'] or not math.isfinite(now) or now<p['prepared_at']:
        raise AccessError('practice_class_context_sequence_changed',409)
    return cr,context_state(c,service.store,cr,p)


def response_context_status(service,c,result,event):
    if not event.get('class_context_ref'):return result
    try:
        cr,p=context_record(c,service.store,service.practice.instance_id,event['class_context_ref'],event['account_id'])
        state=context_state(c,service.store,cr,p)
    except AccessError:
        # This source event already committed. Invalid class authority withdraws
        # teacher visibility, not the original own answer/nonce acknowledgement.
        return dict(result,class_context_ref=deepcopy(event['class_context_ref']),current_class_sharing_state='unavailable_context')
    return dict(result,class_context_ref=cr.to_dict(),current_class_sharing_state=state)


def context_for_observation(service,c,p):
    raw=ArtifactRef.from_dict(p['raw_event_ref']);event=service.store._load(c,raw)
    if not event.get('class_context_ref') or event.get('class_sharing_state_at_acceptance')!='active':return []
    cr,ctx=context_record(c,service.store,service.practice.instance_id,event['class_context_ref'],p['learner_id'])
    if cr not in service.store._inputs(c,raw):raise AccessError('practice_class_context_lineage_invalid',409)
    if (ctx['source_learner_id']!=p['source_learner_id'] or ctx['source_ref']!=p['question_ref'] or ctx['source_snapshot']!=p['question_snapshot']
            or p['source_client_seq']<ctx['minimum_client_seq'] or p['received_at']<ctx['prepared_at'] or context_state(c,service.store,cr,ctx)!='active'):return []
    return [(cr,ctx)]


def grant_context_valid(c,store,g):
    if not g.get('class_context_ref'):return True
    obs=ArtifactRef.from_dict(g['observation_ref']);p=store._load(c,obs)
    try:cr,ctx=context_record(c,store,p['practice_instance_id'],g['class_context_ref'],g['learner_id'])
    except AccessError:return False
    raw=ArtifactRef.from_dict(p['raw_event_ref']);event=store._load(c,raw)
    return (all(ctx[k]==g[k] for k in ('learner_id','teacher_id','class_id','scope_id','membership_version'))
        and ctx['source_ref']==p['question_ref'] and event.get('class_context_ref')==cr.to_dict()
        and event.get('class_sharing_state_at_acceptance')=='active' and cr in store._inputs(c,raw)
        and context_state(c,store,cr,ctx)=='active')
