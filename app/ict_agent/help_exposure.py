"""Known targeted support, captured into new answer/submission facts only."""
from copy import deepcopy
import json,math,unicodedata
from .identity import AccessError
from .models import ArtifactRef
from .store import _hash,_json


def question_support_key(q):
    """Exact trusted namespace/display identity; never a fuzzy knowledge match."""
    def normal(text):return ' '.join(unicodedata.normalize('NFKC',text).split())
    return _hash(dict(namespace=q['ref']['namespace'],scope_id=q['scope_id'],question_type=q['question_type'],
        stem=normal(q['stem']),options=[dict(id=o['id'],text=normal(o['text'])) for o in q['options']]))


def append_help_context(c,store,task,recipient,snapshot,context,*,now):
    if type(now) not in (int,float) or not math.isfinite(now):raise AccessError('help_clock_invalid',503)
    q=store._load(c,snapshot);key=question_support_key(q)
    rows=c.execute("""SELECT r.payload_json,r.version,r.digest,o.object_id FROM ict_objects o JOIN ict_revisions r
        ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version WHERE o.kind='run'
        AND json_extract(r.payload_json,'$.type')='knowledge_help_delivery'
        AND json_extract(r.payload_json,'$.owner_id')=? AND json_extract(r.payload_json,'$.class_id')=?
        AND json_extract(r.payload_json,'$.learner_id')=? AND json_extract(r.payload_json,'$.question_support_key')=?
        ORDER BY r.rowid""",(task['owner_id'],task['class_id'],recipient['student_id'],key)).fetchall()
    result=deepcopy(context) if rows else context;seen={_json(x) for x in result['sources']}
    for row in rows:
        ref=ArtifactRef('run',row['object_id'],row['version'],row['digest']);p=store._load(c,ref)
        if p['provided_at']>now:raise AccessError('help_clock_before_delivery',503)
        source=dict(help_delivery_ref=ref.to_dict(),question_snapshot=p['question_snapshot'],provided_at=p['provided_at'],
            membership_version=p['membership_version'],contact_kind='targeted_knowledge_provided')
        if _json(source) not in seen:result['sources'].append(source);seen.add(_json(source))
    if rows:result['version']='knowledge-support-v1'
    from .thinking_exposure import append_thinking_context
    return append_thinking_context(c,store,task,recipient,snapshot,result,now=now)
