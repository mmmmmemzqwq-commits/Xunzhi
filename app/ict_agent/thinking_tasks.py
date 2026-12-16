"""Bounded student-start grant and source authority for canonical related tasks."""
from types import SimpleNamespace
from .identity import AccessError, audit
from .models import ArtifactRef, digest
from .store import StoreError, _embedded_refs, _hash
from .thinking_errors import command_attempt, prior_rejection

MAX_RELATED_DEPTH = 4


def _ref(raw, kind):
    try:
        ref = ArtifactRef.from_dict(raw)
    except (ValueError, TypeError):
        raise AccessError('invalid_thinking_reference') from None
    if ref.kind != kind:
        raise AccessError('invalid_thinking_reference')
    return ref


def _load(service, c, ref):
    try:
        return service.store._load(c, ref)
    except StoreError:
        raise AccessError('not_found', 404) from None


def start_thinking(service, token, task_id, item_id, *, delivery_ref, template_ref,
                   expected_context_digest, command_id):
    delivery = _ref(delivery_ref, 'run')
    template = _ref(template_ref, 'policy')
    try:
        digest(expected_context_digest)
    except ValueError:
        raise AccessError('invalid_thinking_context') from None
    request = dict(task_id=task_id, item_id=item_id, delivery_ref=delivery_ref,
                   template_ref=template_ref, expected_context_digest=expected_context_digest)
    with service.store._connection(True) as c:
        ctx, views, status = service._related_context(c, token, task_id, item_id)
        actor = ctx['actor']
        if actor.role != 'student':
            raise AccessError('student_start_required', 403)
        prior = service._prior(c, actor, command_id, 'start_related_thinking', request)
        if prior:
            prior_rejection(prior)
            return prior  # opaque original receipt, never a current content DTO
        with command_attempt(service, c, actor, 'start', request, command_id) as outcome:
            if status['context_digest'] != expected_context_digest:
                raise AccessError('thinking_context_changed', 409)
            if not status['allowed']:
                raise AccessError('thinking_content_restricted', 403)
            contact = _load(service, c, delivery)
            if (contact.get('type') != 'thinking_candidates_delivery'
                    or contact.get('learner_id') != actor.id
                    or contact.get('owner_id') != ctx['task']['owner_id']
                    or contact.get('class_id') != ctx['task']['class_id']
                    or contact.get('membership_version') != ctx['recipient']['membership_version']
                    or contact.get('task_ref', {}).get('id') != task_id or contact.get('item_id') != item_id
                    or contact.get('question_snapshot') != ctx['snapshot'].to_dict()
                    or contact.get('context_digest') != expected_context_digest
                    or contact.get('source_context_digest') != ctx['public_status']['context_digest']
                    or not any(row.get('template_ref') == template_ref for row in contact.get('candidates', []))):
                raise AccessError('thinking_delivery_not_authorized', 403)
            candidates, _, _, _, source = service._candidates(c, ctx, views)
            selected = next((row for row in candidates if row['template_ref'] == template_ref), None)
            view = next((row for row in views if row['template_ref'] == template_ref), None)
            if selected is None or view is None or not view['ready']:
                raise AccessError('thinking_template_unavailable', 409)
            grant = view['template']
            current, _ = service._current(c, 'policy', template.id)
            if current != template or not grant['active'] or grant.get('allow_student_start') is not True:
                raise AccessError('thinking_template_unavailable', 409)
            enabled = c.execute("SELECT id FROM ict_accounts WHERE id=? AND role='teacher' AND disabled=0",
                                (ctx['task']['owner_id'],)).fetchone()
            if enabled is None:
                raise AccessError('thinking_publisher_unavailable', 409)
            # Ownership-only projection, not a forged login/Principal. The authenticated
            # actor remains the student and is separately recorded as actual initiator.
            owner = SimpleNamespace(id=enabled['id'])
            paper_ref = _ref(grant['paper_ref'], 'paper')
            approval_ref = _ref(grant['approval_ref'], 'approval')
            service.papers._publishable(c, owner, paper_ref, ctx['task']['class_id'])
            approval, _ = service._current(c, 'approval', paper_ref.id+'-approval')
            if approval != approval_ref:
                raise AccessError('thinking_template_approval_changed', 409)
            _, original = service._current(c, 'task', task_id)
            parent_depth = original.get('related_thinking_source', {}).get('depth', 0)
            if type(parent_depth) is not int or not 0 <= parent_depth < MAX_RELATED_DEPTH:
                raise AccessError('related_depth_exceeded', 409)
            basis = dict(learner_id=actor.id, membership_version=ctx['recipient']['membership_version'],
                         source_task_id=task_id, source_item_id=item_id, template_ref=template_ref,
                         source_mapping_ref=source['mapping_ref'])
            root_id = 'thinking-start-'+_hash(basis)
            if c.execute("SELECT 1 FROM ict_objects WHERE kind='run' AND object_id=?", (root_id,)).fetchone():
                _, root = service._current(c, 'run', root_id)
                if root.get('type') != 'thinking_start' or root.get('basis') != basis:
                    raise AccessError('thinking_start_identity_changed', 409)
                task_ref = _ref(root['task_ref'], 'task')
            else:
                now = service._now()
                relation = dict(source_task_ref=ctx['task_ref'].to_dict(), source_item_id=item_id,
                    source_question_snapshot=ctx['snapshot'].to_dict(), source_mapping_ref=source['mapping_ref'],
                    source_delivery_ref=delivery_ref, template_ref=template_ref, initiator_id=actor.id,
                    membership_version=ctx['recipient']['membership_version'], depth=parent_depth+1,
                    thinking_focus=grant['thinking_focus'], target_skill_ids=selected['target_skill_ids'])
                task_ref = service.tasks._create_in_transaction(c, owner, paper_ref=paper_ref,
                    approval_ref=approval_ref, class_id=ctx['task']['class_id'], recipient_ids=[actor.id],
                    deadline=None, extra=dict(assignment_kind='related_thinking', related_thinking_source=relation),
                    now=now, initiator_id=actor.id)
                root = dict(type='thinking_start', owner_id=owner.id, class_id=ctx['task']['class_id'],
                            learner_id=actor.id, basis=basis, task_ref=task_ref.to_dict(),
                            initiated_at=now, relation=relation, method='teacher_authorized_student_start')
                service.store._insert(c, 'run', root_id, root, tuple(_embedded_refs(root)))
                audit(c, actor.id, 'related_thinking_started', now,
                      class_id=ctx['task']['class_id'], target_id=task_ref.id)
            result = dict(task_id=task_ref.id, task_ref=task_ref.to_dict(), context_digest=expected_context_digest,
                          delivery_ref=delivery_ref, template_ref=template_ref,
                          method='teacher_authorized_related_practice')
            service._remember(c, actor, command_id, 'start_related_thinking', request, result)
            return result
    raise outcome.error


def authorize_related_task(service, c, actor, task, *, receipt, support_depth=0):
    relation = receipt.get('related_thinking_source')
    if (receipt.get('assignment_kind') != 'related_thinking' or not isinstance(relation, dict)
            or type(relation.get('depth')) is not int or not 1 <= relation['depth'] <= MAX_RELATED_DEPTH
            or type(support_depth) is not int or not 0 <= support_depth < MAX_RELATED_DEPTH
            or relation.get('initiator_id') != actor.id):
        raise AccessError('related_context_invalid', 409)
    try:
        source_ref = _ref(relation['source_task_ref'], 'task')
        ctx = service.cards.context_for_actor(c, actor, source_ref.id, relation['source_item_id'],
                                              support_depth=support_depth+1)
    except AccessError as error:
        raise AccessError('related_source_unavailable', error.status) from None
    if (ctx['task']['owner_id'] != task['owner_id'] or ctx['task']['class_id'] != task['class_id']
            or ctx['recipient']['membership_version'] != relation['membership_version']
            or ctx['snapshot'].to_dict() != relation['source_question_snapshot']):
        raise AccessError('related_source_changed', 409)
    if not ctx['public_status']['allowed']:
        raise AccessError('related_source_restricted', 403)
    source = service.cards._card(c, ctx)
    if source['mapping_status'] != 'confirmed' or source['mapping_ref'] != relation['source_mapping_ref']:
        raise AccessError('related_basis_changed', 409)
    _, parent = service._current(c, 'task', source_ref.id)
    if parent.get('related_thinking_source', {}).get('depth', 0)+1 != relation['depth']:
        raise AccessError('related_depth_changed', 409)
    return ctx['public_status']
