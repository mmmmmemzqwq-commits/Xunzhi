"""Authorized exact-content practice exposure; never infer skills from matching text."""
import math
from .identity import AccessError
from .models import ArtifactRef
from .practice_observations import PracticeEvidenceService
from .practice_assessment_basis import current_ref,active_grant,current_practice_grades


def _context_current(c,store,ref,p=None):
    p=p or store._load(c,ref)
    if ref.kind!='run' or ref.version!=1 or p.get('type')!='practice_course_context_v1' or current_ref(c,ref.kind,ref.id)!=ref:
        return False
    try:member=PracticeEvidenceService._binding(c,p['class_id'],p['learner_id'],p['teacher_id'])
    except AccessError:return False
    return (member['scope_id']==p['scope_id'] and member['membership_version']==p['membership_version']
        and member['joined_at']==p['joined_at'])


def authority_current(c,store,ref):
    p=store._load(c,ref)
    if p.get('type')=='practice_course_context_v1':return _context_current(c,store,ref,p)
    if p.get('type')!='practice_record_share_v1':return False
    try:active_grant(c,store,p['teacher_id'],p['class_id'],p['learner_id'],ArtifactRef.from_dict(p['observation_ref']),expected=ref)
    except AccessError:return False
    return True


def practice_history(c,store,owner,cid,sid,member,*,now,recent_days,limit,content_key):
    history=[];roots=set();authorities=set();qualified=set()
    def recent(at):
        if type(at) not in (int,float) or not math.isfinite(at) or at>now:raise AccessError('practice_exposure_clock_invalid',503)
        return at>=now-recent_days*86400
    contexts=c.execute('''SELECT r.object_id,r.version,r.digest FROM ict_objects o JOIN ict_revisions r ON
        r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version WHERE o.kind='run'
        AND json_extract(r.payload_json,'$.type')='practice_course_context_v1'
        AND json_extract(r.payload_json,'$.teacher_id')=? AND json_extract(r.payload_json,'$.class_id')=?
        AND json_extract(r.payload_json,'$.learner_id')=? AND json_extract(r.payload_json,'$.membership_version')=? LIMIT ?''',
        (owner,cid,sid,member['version'],limit+1)).fetchall()
    if len(contexts)>limit:raise AccessError('exposure_scan_limit',409)
    for row in contexts:
        ref=ArtifactRef('run',*row);p=store._load(c,ref)
        if not _context_current(c,store,ref,p):continue
        roots.add(ref);authorities.add(ref);qualified.add(ref)
        for item in p['source_items']:
            snapshot=ArtifactRef.from_dict(item['question_snapshot']);source=store._load(c,snapshot);q=source['snapshot']
            if source.get('type')!='practice_core_snapshot_v1' or source['question_ref']!=item['question_ref'] or source['config_snapshot']!=p['source_config_snapshot']:
                raise AccessError('practice_exposure_source_changed',409)
            roots.add(snapshot);family=(member['scope_id'],q['family_id']) if q.get('family_id') else None
            history.append((ref,{content_key(member['scope_id'],q)},family,recent(p['source_created_at'])))
            if len(history)>limit:raise AccessError('exposure_scan_limit',409)
    grants=c.execute('''SELECT r.object_id,r.version,r.digest FROM ict_objects o JOIN ict_revisions r ON
        r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version WHERE o.kind='run'
        AND json_extract(r.payload_json,'$.type')='practice_record_share_v1' AND json_extract(r.payload_json,'$.state')='active'
        AND json_extract(r.payload_json,'$.teacher_id')=? AND json_extract(r.payload_json,'$.class_id')=?
        AND json_extract(r.payload_json,'$.learner_id')=? AND json_extract(r.payload_json,'$.membership_version')=? LIMIT ?''',
        (owner,cid,sid,member['version'],limit+1)).fetchall()
    if len(grants)+len(history)>limit:raise AccessError('exposure_scan_limit',409)
    grades=current_practice_grades(c,store,owner,cid,sid,member)
    families={p['question_snapshot']['digest']:(ref,p['family_id']) for ref,p in grades.items() if p.get('family_id')}
    for row in grants:
        ref=ArtifactRef('run',*row);g=store._load(c,ref);obs=ArtifactRef.from_dict(g['observation_ref'])
        try:_,p,_,_=active_grant(c,store,owner,cid,sid,obs,expected=ref)
        except AccessError:continue
        if not p['accepted']:continue
        snapshot=ArtifactRef.from_dict(p['question_snapshot']);source=store._load(c,snapshot);q=source['snapshot']
        if source.get('type') not in ('practice_core_snapshot_v1','practice_collected_snapshot_v1'):
            raise AccessError('practice_exposure_source_changed',409)
        family=None
        if snapshot.digest in families:
            grade,value=families[snapshot.digest];roots.add(grade);family=(member['scope_id'],value)
        elif g.get('course_context_ref') and ArtifactRef.from_dict(g['course_context_ref']) in qualified and q.get('family_id'):
            family=(member['scope_id'],q['family_id'])
        roots.update((ref,obs,snapshot));authorities.add(ref)
        history.append((ref,{content_key(member['scope_id'],q)},family,recent(p['received_at'])))
    return history,roots,authorities
