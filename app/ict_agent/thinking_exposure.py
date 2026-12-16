"""Immutable related-question contact and associated-practice context.

One verified prior delivery is sufficient; all delivery history remains in the
store. Neither receiving a question nor practicing with its context proves
reading, understanding, assistance actually used, or unseen retest success.
Callers must authorize the actual task/recipient before composing this context.
"""
from copy import deepcopy
import math
from .help_exposure import question_support_key
from .identity import AccessError
from .models import ArtifactRef
from .store import _json


def append_thinking_context(c, store, task, recipient, snapshot, context, *, now):
    if type(now) not in (int, float) or not math.isfinite(now):
        raise AccessError('thinking_contact_clock_invalid', 503)
    question = store._load(c, snapshot)
    key = question_support_key(question)
    row = c.execute("""SELECT o.object_id,r.version,r.digest FROM ict_objects o JOIN ict_revisions r
        ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version
        WHERE o.kind='run' AND json_extract(r.payload_json,'$.type')='thinking_candidates_delivery'
        AND json_extract(r.payload_json,'$.owner_id')=? AND json_extract(r.payload_json,'$.class_id')=?
        AND json_extract(r.payload_json,'$.learner_id')=?
        AND EXISTS(SELECT 1 FROM json_each(r.payload_json,'$.contacts') contact
            WHERE json_extract(contact.value,'$.question_support_key')=?)
        ORDER BY r.rowid LIMIT 1""", (task['owner_id'],task['class_id'],recipient['student_id'],key)).fetchone()
    sources = []
    if row:
        ref = ArtifactRef('run',row['object_id'],row['version'],row['digest'])
        delivered = store._load(c,ref)
        provided = delivered.get('provided_at')
        if type(provided) not in (int,float) or not math.isfinite(provided):
            raise AccessError('thinking_contact_invalid',409)
        if provided > now:
            raise AccessError('thinking_contact_clock_before_delivery',503)
        contact = next((item for item in delivered['contacts'] if item['question_support_key']==key),None)
        if contact is None:
            raise AccessError('thinking_contact_invalid',409)
        contact_ref = ArtifactRef.from_dict(contact['question_snapshot'])
        original = store._load(c,contact_ref)
        if (contact_ref.kind!='question' or original.get('owner_id')!=task['owner_id']
                or original.get('status')!='confirmed' or question_support_key(original)!=key):
            raise AccessError('thinking_contact_invalid',409)
        # Membership is deliberately historical: known contact is not erased by
        # rejoining, but this grants no access to the old source task or content.
        sources.append(dict(thinking_contact_ref=ref.to_dict(),question_snapshot=contact_ref.to_dict(),
            provided_at=provided,membership_version=delivered['membership_version'],
            contact_kind='related_question_provided_not_reading'))
    task_row = c.execute("""SELECT r.version,r.digest FROM ict_objects o JOIN ict_revisions r
        ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version
        WHERE o.kind='task' AND o.object_id=?""",(task['id'],)).fetchone()
    if task_row:
        task_ref = ArtifactRef('task',task['id'],task_row['version'],task_row['digest'])
        receipt = store._load(c,task_ref)
        relation = receipt.get('related_thinking_source')
        if relation is not None:
            if (receipt.get('assignment_kind')!='related_thinking'
                    or relation['initiator_id']!=recipient['student_id']
                    or relation['membership_version']!=recipient['membership_version']):
                raise AccessError('related_context_invalid',409)
            sources.append(dict(related_practice_ref=task_ref.to_dict(),
                source_task_ref=relation['source_task_ref'],source_question_snapshot=relation['source_question_snapshot'],
                source_mapping_ref=relation['source_mapping_ref'],template_ref=relation['template_ref'],
                contact_kind='associated_reasoning_practice'))
    if not sources:
        return context
    result = deepcopy(context)
    seen = {_json(source) for source in result['sources']}
    for source in sources:
        encoded = _json(source)
        if encoded not in seen:
            result['sources'].append(source)
            seen.add(encoded)
    result['version']='thinking-contact-v1'
    return result
