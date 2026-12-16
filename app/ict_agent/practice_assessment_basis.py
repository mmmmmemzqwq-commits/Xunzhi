"""Current authorization/publication checks shared by practice evidence consumers."""
from .identity import AccessError
from .models import ArtifactRef
from .store import _hash
from .practice_observations import PracticeEvidenceService


def current_ref(c,kind,oid):
    row=c.execute('''SELECT r.version,r.digest FROM ict_objects o JOIN ict_revisions r ON
        r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version
        WHERE o.kind=? AND o.object_id=?''',(kind,oid)).fetchone()
    return ArtifactRef(kind,oid,*row) if row else None


def grant_id(account,class_id,observation,membership):
    return 'practice-share-'+_hash(dict(account=account,class_id=class_id,observation=observation.token,membership=membership))


def activity_key(p,class_id,membership):
    activity=p['source_session_id'] if p['source_kind']=='learning_v1' else p['question_ref']
    return _hash(dict(account=p['learner_id'],instance=p['practice_instance_id'],source=p['source_kind'],
        activity=activity,class_id=class_id,membership=membership))


def active_grant(c,store,owner,class_id,learner,observation,*,expected=None):
    member=PracticeEvidenceService._binding(c,class_id,learner,owner)
    p=store._load(c,observation)
    if observation.kind!='run' or p.get('type')!='practice_observation_v1' or p.get('learner_id')!=learner:
        raise AccessError('practice_observation_not_found',404)
    grant=current_ref(c,'run',grant_id(learner,class_id,observation,member['membership_version']))
    if grant is None or expected is not None and grant!=expected:raise AccessError('practice_grant_changed',409)
    g=store._load(c,grant)
    from .practice_library_contexts import grant_context_valid
    if not grant_context_valid(c,store,g):raise AccessError('practice_grant_changed',409)
    if (g.get('type')!='practice_record_share_v1' or g.get('state')!='active' or g.get('teacher_id')!=owner
            or g.get('learner_id')!=learner or g.get('class_id')!=class_id or g.get('scope_id')!=member['scope_id']
            or g.get('membership_version')!=member['membership_version'] or g.get('observation_ref')!=observation.to_dict()
            or p['received_at']<member['joined_at'] and g.get('include_history') is not True):
        raise AccessError('practice_grant_changed',409)
    return member,p,grant,g


def current_practice_grades(c,store,owner,class_id,learner,member):
    """Only latest explicitly published grades, with current consent and mappings."""
    rows=c.execute('''SELECT r.object_id,r.version,r.digest FROM ict_objects o JOIN ict_revisions r ON
        r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version
        WHERE o.kind='run' AND json_extract(r.payload_json,'$.type')='practice_feedback_release_v1'
        AND json_extract(r.payload_json,'$.class_id')=? AND json_extract(r.payload_json,'$.teacher_id')=?
        AND json_extract(r.payload_json,'$.learner_id')=? AND json_extract(r.payload_json,'$.membership_version')=?''',
        (class_id,owner,learner,member['version'])).fetchall()
    result={}
    for row in rows:
        pointer=ArtifactRef('run',*row);published=store._load(c,pointer)
        ref=ArtifactRef.from_dict(published['grading_ref']);p=store._load(c,ref)
        if (p.get('type')!='practice_item_grade' or p.get('feedback_released') is not True or p.get('invalidated') is not False
                or p.get('learner_id')!=learner or p.get('scope_id')!=member['scope_id'] or p.get('teacher_id')!=owner
                or p.get('review_key')!=published.get('review_key') or current_ref(c,ref.kind,ref.id)!=ref):continue
        try:
            active_grant(c,store,owner,class_id,learner,ArtifactRef.from_dict(p['observation_ref']),
                expected=ArtifactRef.from_dict(p['grant_ref']))
        except AccessError:continue
        roots=[ArtifactRef.from_dict(p[k]) for k in ('catalog_ref','mapping_ref','rubric_ref')]
        if p.get('taxonomy_ref'):roots.append(ArtifactRef.from_dict(p['taxonomy_ref']))
        if any(current_ref(c,r.kind,r.id)!=r for r in roots):continue
        result[ref]=p
    return result


def practice_grade_is_current(c,store,ref):
    p=store._load(c,ref)
    if p.get('type')!='practice_item_grade':return False
    try:
        member=PracticeEvidenceService._binding(c,p['class_id'],p['learner_id'],p['teacher_id'])
        member=dict(version=member['membership_version'],scope_id=member['scope_id'])
        return ref in current_practice_grades(c,store,p['teacher_id'],p['class_id'],p['learner_id'],member)
    except AccessError:return False
