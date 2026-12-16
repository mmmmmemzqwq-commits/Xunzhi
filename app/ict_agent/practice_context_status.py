"""Read-only owned ORIGINAL context status; never source adoption or re-consent."""
from copy import deepcopy
import json
from learning_store import StoreError as LearningError
from .identity import AccessError
from .models import ArtifactRef,QuestionRef
from .practice_course_provenance import source_proof
from .practice_library_contexts import PROTOCOL,context_record,context_state,mapping_view


def _actor(service,c,token):
    actor=service.auth.require_in_transaction(c,token,role='student')
    with service.practice.db() as source:
        row=source.execute('SELECT learner_id FROM p_bindings WHERE account_id=?',(actor.id,)).fetchone()
    # A read must not allocate/claim an internal learner, even for a valid account.
    return actor,row[0] if row else None


def _identity(service,actor,learner):
    return service.evidence.library._identity(actor,learner) if learner else None


def _library_view(service,c,actor,learner,ref,p):
    if learner is None or p['source_learner_id']!=learner:raise AccessError('practice_class_context_not_found',404)
    return dict(schema_version=1,context_protocol=PROTOCOL,class_context_ref=ref.to_dict(),class_id=p['class_id'],
        scope_id=p['scope_id'],membership_version=p['membership_version'],source_ref=deepcopy(p['source_ref']),
        next_client_seq=p['minimum_client_seq'],prepared_at=p['prepared_at'],authenticated_identity=_identity(service,actor,learner),
        mapping=mapping_view(c,service.store,p),current_state=context_state(c,service.store,ref,p),independent=False)


def library_context_status(service,token,class_context_ref):
    with service.store._connection(True) as c:  # Existing auth refresh only; no context/evidence writes.
        actor,learner=_actor(service,c,token)
        ref,p=context_record(c,service.store,service.practice.instance_id,class_context_ref,actor.id)
        return _library_view(service,c,actor,learner,ref,p)


def library_contexts(service,token,source_ref):
    with service.store._connection(True) as c:
        actor,learner=_actor(service,c,token)
        try:
            q=QuestionRef.from_dict(source_ref)
            if q.namespace!='collected':raise ValueError('not_collected')
        except (ValueError,TypeError):raise AccessError('invalid_practice_source_ref') from None
        rows=c.execute('''SELECT r.object_id,r.version,r.digest FROM ict_objects o JOIN ict_revisions r ON
            r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version WHERE o.kind='run'
            AND json_extract(r.payload_json,'$.type')='practice_library_class_context_v1'
            AND json_extract(r.payload_json,'$.learner_id')=? AND json_extract(r.payload_json,'$.practice_instance_id')=?
            AND json_extract(r.payload_json,'$.source_ref.namespace')=? AND json_extract(r.payload_json,'$.source_ref.question_id')=?
            AND json_extract(r.payload_json,'$.source_ref.content_hash')=? ORDER BY r.rowid DESC LIMIT 21''',
            (actor.id,service.practice.instance_id,q.namespace,q.question_id,q.content_hash)).fetchall()
        contexts=[]
        for row in rows[:20]:
            ref,p=context_record(c,service.store,service.practice.instance_id,ArtifactRef('run',*row).to_dict(),actor.id)
            contexts.append(_library_view(service,c,actor,learner,ref,p))
        return dict(schema_version=1,source_ref=q.to_dict(),authenticated_identity=_identity(service,actor,learner),contexts=contexts,has_more=len(rows)>20)


def _core_view(service,c,actor,learner,ref,p):
    if ref.version!=1 or p['learner_id']!=actor.id or p['source_learner_id']!=learner or p['practice_instance_id']!=service.practice.instance_id:
        raise AccessError('practice_course_context_changed',409)
    intent_ref=ArtifactRef.from_dict(p['intent_ref'])
    if intent_ref not in service.store._inputs(c,ref):raise AccessError('practice_course_context_changed',409)
    intent=service.store._load(c,intent_ref)
    if any(p[k]!=intent[k] for k in ('learner_id','source_learner_id','practice_instance_id','class_id','teacher_id','scope_id','membership_version','joined_at','catalog_ref')):
        raise AccessError('practice_course_context_changed',409)
    proof_state='verified'
    try:
        proof=source_proof(service,learner,intent,dict(id=p['source_id']))
        for key in ('source_id','source_kind','source_created_at','source_rowid','source_creation_receipt_hash','source_config_snapshot'):
            if proof[key]!=p[key]:raise AccessError('practice_course_source_changed',409)
        actual=[{k:v for k,v in item.items() if k!='question_snapshot'} for item in p['source_items']]
        if proof['source_items']!=actual:raise AccessError('practice_course_source_changed',409)
    except (AccessError,LearningError):proof_state='unavailable'
    try:
        member=service.evidence._binding(c,p['class_id'],actor.id,p['teacher_id'])
        active=all(member[k]==p[k] for k in ('scope_id','membership_version','joined_at'))
    except AccessError:active=False
    state='inactive_binding' if not active else 'active' if proof_state=='verified' else 'source_unavailable'
    return dict(context_ref=ref.to_dict(),class_id=p['class_id'],scope_id=p['scope_id'],membership_version=p['membership_version'],
        current_state=state,source_proof_state=proof_state,source_kind=p['source_kind'],source_id=p['source_id'],
        course_mapping_state='verified_creation_course_pending_item_review',independent=False)


def source_context(service,token,source_kind,source_id):
    with service.store._connection(True) as c:
        actor,learner=_actor(service,c,token)
        if source_kind not in ('learning_session','learning_round') or not isinstance(source_id,str) or len(source_id)!=32 or any(ch not in '0123456789abcdef' for ch in source_id):
            raise AccessError('invalid_practice_source_context')
        table='l_sessions' if source_kind=='learning_session' else 'l_rounds'
        with service.practice.db() as source:
            row=source.execute('SELECT * FROM '+table+' WHERE id=? AND learner=?',(source_id,learner)).fetchone()
            if row is None:raise AccessError('practice_source_not_found',404)
            child_round=None
            if source_kind=='learning_session' and row['item_id'] is not None:
                item=source.execute('SELECT round_id FROM l_items WHERE id=?',(row['item_id'],)).fetchone()
                child_round=item[0] if item else None
        rows=c.execute('''SELECT r.object_id,r.version,r.digest FROM ict_objects o JOIN ict_revisions r ON
            r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version WHERE o.kind='run'
            AND json_extract(r.payload_json,'$.type')='practice_course_context_v1'
            AND json_extract(r.payload_json,'$.learner_id')=? AND json_extract(r.payload_json,'$.practice_instance_id')=?
            AND json_extract(r.payload_json,'$.source_id') IN (?,?) ORDER BY r.rowid DESC LIMIT 21''',
            (actor.id,service.practice.instance_id,source_id,child_round)).fetchall()
        contexts=[]
        for raw in rows[:20]:
            ref=ArtifactRef('run',*raw);p=service.store._load(c,ref)
            if p['source_kind']!=source_kind and not (source_kind=='learning_session' and p['source_kind']=='learning_round' and p['source_id']==child_round):
                raise AccessError('practice_course_context_changed',409)
            if source_kind=='learning_session':
                if p['source_config_snapshot']!=json.loads(row['config_snapshot_json']) or not any(
                        i['item_id']==row['item_id'] and i['question_ref']==json.loads(row['question_ref_json']) for i in p['source_items']):
                    raise AccessError('practice_course_source_changed',409)
            contexts.append(_core_view(service,c,actor,learner,ref,p))
        return dict(schema_version=1,source_kind=source_kind,source_id=source_id,authenticated_identity=_identity(service,actor,learner),
            contexts=contexts,has_more=len(rows)>20,status='class_linked' if contexts else 'private_unqualified')
