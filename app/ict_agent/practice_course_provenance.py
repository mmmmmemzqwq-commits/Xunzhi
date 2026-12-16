"""Read-only prospective source proof and automatic, revocable teacher receipts."""
import json
from .identity import AccessError
from .models import ArtifactRef
from .store import _hash,_embedded_refs


def source_proof(service,learner,intent,result):
    """Use the actual creation receipt/nonce, never a caller-selected existing ID."""
    operation=intent['operation'];oid=result.get('id')
    if not isinstance(oid,str):raise AccessError('practice_course_content_unavailable',409)
    table='l_sessions' if operation=='create_session' else 'l_rounds'
    with service.practice.db() as c:
        row=c.execute('SELECT rowid AS source_rowid,* FROM '+table+' WHERE id=? AND learner=?',(oid,learner)).fetchone()
        command=c.execute('SELECT * FROM l_commands WHERE learner=? AND operation=? AND request_id=?',
            (learner,operation,intent['source_request_id'])).fetchone()
        if (row is None or command is None or json.loads(command['response_json']).get('id')!=oid
                or row['source_rowid']<=intent['source_watermark'] or command['response_status']!=200):
            raise AccessError('practice_course_source_preexisting',409)
        creation=command if operation=='create_session' else c.execute('SELECT * FROM l_commands WHERE learner=? AND operation=? AND request_id=?',
            (learner,'plan_round',intent['source_request_id'])).fetchone()
        expected=dict(intent['request'],request_id=intent['source_request_id'])
        if creation is None or creation['payload_hash']!=_hash(expected) or json.loads(creation['response_json']).get('id')!=oid:
            raise AccessError('practice_course_creation_receipt_changed',409)
        # create_round may return an old daily group despite a fresh plan nonce.
        if operation=='create_round' and row['request_id']!=intent['source_request_id']:
            raise AccessError('practice_course_source_preexisting',409)
        config=json.loads(row['config_snapshot_json'])
        if (config['scope_id']!=intent['scope_id'] or config['release_id']!=intent['source_release_id']
                or config['content_mode']!=intent['source_content_mode']):raise AccessError('practice_course_source_changed',409)
        if operation=='create_session':
            if row['item_id'] is not None or json.loads(row['question_ref_json'])!=intent['request']['core_ref']:
                raise AccessError('practice_course_source_preexisting',409)
            items=[dict(item_id=None,question_ref=json.loads(row['question_ref_json']),snapshot=json.loads(row['snapshot_json']))]
        else:
            items=[dict(item_id=r['id'],question_ref=json.loads(r['question_ref_json']),snapshot=json.loads(r['snapshot_json']))
                for r in c.execute('SELECT * FROM l_items WHERE round_id=? ORDER BY position',(oid,))]
        if not items:raise AccessError('practice_course_content_unavailable',409)
        catalog=service.learning.engine._catalog()
        for item in items:
            q=catalog.get(item['question_ref'])
            if (q!=item.pop('snapshot') or q['review']['status']!='approved' or q['pool']!='practice'
                    or q['evaluation_only'] is not False):raise AccessError('practice_course_source_changed',409)
        return dict(source_id=oid,source_kind='learning_session' if operation=='create_session' else 'learning_round',
            source_created_at=row['created'],source_rowid=row['source_rowid'],source_creation_receipt_hash=creation['payload_hash'],
            source_config_snapshot=config,source_items=items)


def _contexts(service,c,p):
    if p['source_kind']=='collected_library' and p['accepted']:
        from .practice_library_contexts import context_for_observation
        return context_for_observation(service,c,p)
    if p['source_kind']!='learning_v1' or not p['accepted']:return []
    with service.practice.db() as source:
        row=source.execute('''SELECT s.item_id,s.question_ref_json,s.config_snapshot_json,i.round_id
            FROM l_sessions s LEFT JOIN l_items i ON i.id=s.item_id WHERE s.id=? AND s.learner=?''',
            (p['source_session_id'],p['source_learner_id'])).fetchone()
    if row is None:return []
    rows=c.execute('''SELECT r.object_id,r.version,r.digest FROM ict_objects o JOIN ict_revisions r ON
        r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version WHERE o.kind='run'
        AND json_extract(r.payload_json,'$.type')='practice_course_context_v1'
        AND json_extract(r.payload_json,'$.learner_id')=? AND json_extract(r.payload_json,'$.practice_instance_id')=?
        AND json_extract(r.payload_json,'$.source_id') IN (?,?)''',
        (p['learner_id'],p['practice_instance_id'],p['source_session_id'],row['round_id'])).fetchall()
    contexts=[]
    for raw in rows:
        ref=ArtifactRef('run',*raw);context=service.store._load(c,ref)
        if (context['source_learner_id']!=p['source_learner_id'] or context['source_config_snapshot']!=json.loads(row['config_snapshot_json'])
                or json.loads(row['question_ref_json'])!=p['question_ref'] or p['received_at']<context['prepared_at']):continue
        if not any(item['item_id']==row['item_id'] and item['question_ref']==p['question_ref'] for item in context['source_items']):continue
        try:member=service._binding(c,context['class_id'],p['learner_id'],context['teacher_id'])
        except AccessError:continue
        if (member['membership_version']!=context['membership_version'] or member['scope_id']!=context['scope_id']
                or member['joined_at']!=context['joined_at']):continue
        contexts.append((ref,context))
    return contexts


def share_observations(service,c,refs):
    """Only verified new contexts can generate grants. Never overwrite a revocation."""
    count=0
    for obs in refs:
        p=service.store._load(c,obs)
        for context_ref,ctx in _contexts(service,c,p):
            oid='practice-share-'+_hash(dict(account=p['learner_id'],class_id=ctx['class_id'],observation=obs.token,membership=ctx['membership_version']))
            if service._maybe(c,oid)[0] is not None:continue
            g=dict(type='practice_record_share_v1',learner_id=p['learner_id'],teacher_id=ctx['teacher_id'],class_id=ctx['class_id'],
                scope_id=ctx['scope_id'],membership_version=ctx['membership_version'],state='active',observation_ref=obs.to_dict(),
                include_history=False,reason='学生选择班级后创建的、课程指纹已验证的新练习；批改与知识点仍待教师复核。',
                authorized_at=service._now(),authorization='class_linked_prospective_practice',previous_grant_ref=None)
            if ctx['type']=='practice_library_class_context_v1':
                g.update(class_context_ref=context_ref.to_dict(),authorization='student_prospective_class_practice',
                    reason='学生在原始题库练习意图形成前选择将后续记录共享到本班；知识映射和批改仍待复核。')
            else:g['course_context_ref']=context_ref.to_dict()
            service.store._insert(c,'run',oid,g,tuple(_embedded_refs(g)));count+=1
    return count


def reconcile_context(service,c,context):
    """Repair a source->main gap without scanning/adopting unrelated history."""
    p=service.store._load(c,context)
    if p['source_kind']=='learning_session':sessions=[p['source_id']]
    else:
        with service.practice.db() as source:
            sessions=[r[0] for r in source.execute('''SELECT s.id FROM l_sessions s JOIN l_items i ON i.id=s.item_id
                WHERE i.round_id=? AND s.learner=?''',(p['source_id'],p['source_learner_id']))]
    if not sessions:return
    placeholders=','.join('?' for _ in sessions)
    rows=c.execute('''SELECT r.object_id,r.version,r.digest FROM ict_objects o JOIN ict_revisions r ON
        r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version WHERE o.kind='run'
        AND json_extract(r.payload_json,'$.type')='practice_observation_v1'
        AND json_extract(r.payload_json,'$.learner_id')=? AND json_extract(r.payload_json,'$.practice_instance_id')=?
        AND json_extract(r.payload_json,'$.source_session_id') IN ('''+placeholders+')',
        (p['learner_id'],p['practice_instance_id'],*sessions)).fetchall()
    share_observations(service,c,[ArtifactRef('run',*r) for r in rows])
