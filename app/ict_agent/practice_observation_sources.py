"""Read actual verified source records; never accept client-proposed observations."""
import json
import math
from content_catalog import content_hash
from .identity import AccessError
from .models import ArtifactRef,QuestionRef
from .store import _hash


def learning_rows(practice,learner,after,limit):
    with practice.db() as c:
        c.execute('BEGIN')
        return c.execute('''SELECT e.*,s.snapshot_json,s.question_ref_json,s.config_snapshot_json,
            s.release_id,s.scope_id,s.mode,s.source,s.state AS session_state
            FROM l_events e JOIN l_sessions s ON s.id=e.session_id AND s.learner=e.learner
            WHERE e.learner=? AND e.server_seq>? ORDER BY e.server_seq LIMIT ?''',(learner,after,limit+1)).fetchall()


def library_rows(c,account,instance,after,limit):
    return c.execute('''SELECT r.rowid AS source_seq,r.object_id,r.version,r.digest FROM ict_objects o JOIN ict_revisions r
        ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version
        WHERE o.kind='run' AND json_extract(r.payload_json,'$.type')='practice_library_event'
        AND json_extract(r.payload_json,'$.account_id')=? AND json_extract(r.payload_json,'$.practice_instance_id')=?
        AND r.rowid>? ORDER BY r.rowid LIMIT ?''',(account,instance,after,limit+1)).fetchall()


def observe_learning(service,c,actor,learner,row):
    try:
        record=json.loads(row['payload_json']);q=json.loads(row['snapshot_json']);ref=QuestionRef.from_dict(json.loads(row['question_ref_json']))
        original=dict(event_id=row['event_id'],session_id=row['session_id'],client_seq=row['client_seq'],kind=row['kind'],
                      payload=record['input'],occurred_at=row['occurred_at'])
        if _hash(original)!=row['payload_hash'] or ref.namespace!='core' or q['ref']!=ref.to_dict() or content_hash(q)!=ref.content_hash:
            raise AccessError('practice_source_event_changed',409)
        config=json.loads(row['config_snapshot_json'])
        if config['scope_id']!=row['scope_id'] or config['release_id']!=row['release_id']:
            raise AccessError('practice_source_context_changed',409)
    except (KeyError,ValueError,TypeError):raise AccessError('practice_source_event_invalid',409) from None
    snapshot=service._insert_once(c,'question_source','practice-core-source-'+_hash(dict(ref=ref.to_dict(),config=config)),
        dict(type='practice_core_snapshot_v1',question_ref=ref.to_dict(),snapshot=q,config_snapshot=config,
             source_scope_claim=row['scope_id'],release_id=row['release_id']))
    origin=dict(type='practice_core_event_v1',account_id=actor.id,source_learner_id=learner,
        practice_instance_id=service.practice.instance_id,source_seq=row['server_seq'],session_id=row['session_id'],
        event=original,payload_hash=row['payload_hash'],facts=record['facts'],outcome=row['outcome'],
        response_status=row['response_status'],received_at=row['received_at'],question_snapshot=snapshot.to_dict())
    raw=service._insert_once(c,'run','practice-core-event-'+_hash(dict(instance=service.practice.instance_id,event_id=row['event_id'])),origin,(snapshot,))
    accepted=row['outcome']=='accepted'
    comparison=record['facts'].get('grading',dict(status='ungraded',correct=None)) if accepted else dict(status='rejected',correct=None)
    return save_observation(service,c,actor,learner,'learning_v1',row['event_id'],row['client_seq'],ref,snapshot,raw,
        row['received_at'],row['occurred_at'],row['kind'],record['input'],comparison,accepted,
        bool(record['facts'].get('help_before_attempt')),row['scope_id'],row['session_id'])


def observe_library(service,c,actor,learner,row):
    raw=ArtifactRef('run',row['object_id'],row['version'],row['digest']);event=service.store._load(c,raw)
    if (raw.version!=1 or event.get('type')!='practice_library_event' or event.get('account_id')!=actor.id
            or event.get('learner_id')!=learner or event.get('practice_instance_id')!=service.practice.instance_id):
        raise AccessError('practice_source_owner_changed',409)
    ref=QuestionRef.from_dict(event['source_ref']);snapshot=ArtifactRef.from_dict(event['source_snapshot'])
    if ref.namespace!='collected' or snapshot.kind!='question_source' or snapshot not in service.store._inputs(c,raw):
        raise AccessError('practice_source_dependency_changed',409)
    source=service.store._load(c,snapshot)
    if source.get('type')!='practice_collected_snapshot_v1' or source.get('source_ref')!=ref.to_dict():
        raise AccessError('practice_source_dependency_changed',409)
    return save_observation(service,c,actor,learner,'collected_library',event['event_id'],event['client_seq'],ref,snapshot,raw,
        event['received_at'],event.get('client_occurred_at'),event['input']['action'],
        {k:v for k,v in event['input'].items() if k!='action'},event['facts']['grading'],True,
        event['facts']['help_before_action'],None,None)


def save_observation(service,c,actor,learner,kind,event_id,client_seq,ref,snapshot,raw,received,client_time,event_kind,inputs,comparison,accepted,helped,scope_claim,session_id):
    if type(received) not in (int,float) or not math.isfinite(received):raise AccessError('practice_source_time_invalid',409)
    payload=dict(type='practice_observation_v1',learner_id=actor.id,source_learner_id=learner,
        practice_instance_id=service.practice.instance_id,source_kind=kind,source_event_id=event_id,
        source_client_seq=client_seq,source_session_id=session_id,source_event_kind=event_kind,
        question_ref=ref.to_dict(),question_snapshot=snapshot.to_dict(),raw_event_ref=raw.to_dict(),
        source_input=inputs,source_comparison=comparison,accepted=accepted,help_before_action=helped,
        received_at=received,client_occurred_at=client_time,activity_time_basis='server_received',
        source_scope_claim=scope_claim,course_mapping_state='unconfirmed',assessment_state='teacher_review_pending',
        independent=False,independence_reason='not_independent_first_answer' if client_seq>1 else 'practice_context_not_yet_qualified')
    oid='practice-observed-'+_hash(dict(account=actor.id,instance=service.practice.instance_id,kind=kind,event_id=event_id))
    return service._insert_once(c,'run',oid,payload,(snapshot,raw))
