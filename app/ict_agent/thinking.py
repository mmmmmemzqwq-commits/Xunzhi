"""Teacher-reviewed reasoning templates; no generated content or paper approval.

The template is a specific class-bound grant to start an already complete,
actually reviewed/approved paper. It is not a replacement question bank.
"""
from copy import deepcopy
import time
import uuid
from types import SimpleNamespace
from .identity import AccessError, audit
from .models import ArtifactRef, digest
from .help_exposure import question_support_key
from .questions import _text
from .store import _embedded_refs, _hash
from .workflow import WorkflowService
from .thinking_errors import command_attempt, prior_rejection


THINKING_FOCUS = {
    'explain_basis': '解释依据', 'find_error': '错误辨析',
    'complete_reasoning': '补全推理', 'change_condition': '条件变化',
    'counterexample': '反例构造', 'compare_methods': '比较解法',
}
OPEN_EXPLANATION = frozenset({'explain_basis', 'counterexample', 'compare_methods'})


class RelatedThinkingService(WorkflowService):
    TEMPLATE_LIMIT = 256
    CANDIDATE_LIMIT = 12

    def __init__(self, store, identity, cards, *, clock=time.time):
        super().__init__(store, identity, clock=clock)
        if (cards.store is not store or cards.auth is not identity or cards.clock is not clock
                or cards.tasks.store is not store):
            raise ValueError('thinking_context_mismatch')
        self.cards, self.tasks, self.papers = cards, cards.tasks, cards.tasks.papers
        self.tasks.bind_thinking(self)

    def _teacher(self, c, token, class_id):
        actor = self.auth.require_in_transaction(c, token, role='teacher')
        return actor, self.papers._owned_class(c, actor, class_id)

    def _template(self, c, actor, template_id, class_id):
        if not isinstance(template_id, str):
            raise AccessError('invalid_thinking_template')
        ref, payload = self._current(c, 'policy', template_id)
        if (payload.get('type') != 'ict_thinking_template' or payload.get('owner_id') != actor.id
                or payload.get('class_id') != class_id):
            raise AccessError('not_found', 404)
        return ref, payload

    def _paper_facts(self, c, actor, class_id, ref, *, require_ready):
        index, current, paper = self.papers._owned(c, actor, ref.id)
        if index['class_id'] != class_id or current != ref:
            raise AccessError('paper_revision_or_class_changed', 409)
        if require_ready:
            self.papers._publishable(c, actor, ref, class_id)
        if (paper.get('learner_id') is not None or paper.get('work_origin') == 'paper_scan_only'
                or len(paper['question_snapshots']) != 1):
            raise AccessError('single_general_reasoning_paper_required')
        snapshot = ArtifactRef.from_dict(next(iter(paper['question_snapshots'].values())))
        question = self.store._load(c, snapshot)
        if (snapshot.kind != 'question' or question.get('status') != 'confirmed'
                or question.get('owner_id') != actor.id):
            raise AccessError('thinking_question_not_confirmed', 409)
        mapping = self.store._load(c, ArtifactRef.from_dict(question['mapping_ref']))
        if mapping.get('catalog_ref') != question['catalog_ref'] or not mapping.get('skills'):
            raise AccessError('thinking_mapping_unconfirmed', 409)
        return paper, snapshot, question, mapping

    def _view(self, c, actor, ref, payload):
        current, _ = self._template(c, actor, ref.id, payload['class_id'])
        blockers = []
        if current != ref:
            blockers.append('template_superseded')
        if not payload['active']:
            blockers.append('template_inactive')
        try:
            self.papers._publishable(c, actor, ArtifactRef.from_dict(payload['paper_ref']), payload['class_id'])
            approval, _ = self._current(c, 'approval', payload['paper_ref']['id']+'-approval')
            if approval.to_dict() != payload['approval_ref']:
                blockers.append('template_approval_changed')
        except AccessError as error:
            blockers.append(error.code)
        question = self.store._load(c, ArtifactRef.from_dict(payload['question_snapshot']))
        scope = self.store._load(c, ArtifactRef.from_dict(question['catalog_ref']))
        skills = [dict(id=s['id'], title=s['title']) for s in scope['catalog']['skills'] if s['id'] in question['skills']]
        return dict(id=ref.id, template_ref=ref.to_dict(), template=deepcopy(payload),
                    skill_catalog=skills,
                    question=deepcopy(question), ready=not blockers, blockers=sorted(set(blockers)),
                    method='teacher_reviewed_local_content', ai_called=False)

    def save_template(self, token, *, class_id, paper_ref, thinking_focus, skill_ids,
                      link_reason, review_reason, active, command_id,
                      template_id=None, expected_ref=None):
        if (not isinstance(thinking_focus, str) or thinking_focus not in THINKING_FOCUS
                or type(active) is not bool
                or not isinstance(skill_ids, list) or not 1 <= len(skill_ids) <= 64
                or not all(isinstance(skill, str) for skill in skill_ids)
                or len(set(skill_ids)) != len(skill_ids)
                or not _text(link_reason, 2000) or len(link_reason.strip()) < 5
                or not _text(review_reason, 2000) or len(review_reason.strip()) < 5):
            raise AccessError('explicit_thinking_targets_and_review_required')
        try:
            ref = ArtifactRef.from_dict(paper_ref)
        except (ValueError, TypeError):
            raise AccessError('invalid_paper_revision') from None
        if ref.kind != 'paper':
            raise AccessError('invalid_paper_revision')
        request = dict(class_id=class_id, paper_ref=paper_ref, thinking_focus=thinking_focus,
                       skill_ids=skill_ids, link_reason=link_reason.strip(), review_reason=review_reason.strip(),
                       active=active, template_id=template_id, expected_ref=expected_ref)
        with self.store._connection(True) as c:
            actor, classroom = self._teacher(c, token, class_id)
            old = None
            if template_id is not None:
                current, old = self._template(c, actor, template_id, class_id)
            elif expected_ref is not None:
                raise AccessError('unexpected_revision')
            prior = self._prior(c, actor, command_id, 'save_thinking_template', request)
            if prior:
                saved = ArtifactRef.from_dict(prior['template_ref'])
                return self._view(c, actor, saved, self.store._load(c, saved))
            if old is not None:
                self._expected(expected_ref, current)
                if not active and old['paper_ref'] != paper_ref:
                    raise AccessError('retirement_paper_changed', 409)
            else:
                count = c.execute("""SELECT COUNT(*) FROM ict_objects o JOIN ict_revisions r
                    ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version
                    WHERE o.kind='policy' AND json_extract(r.payload_json,'$.type')='ict_thinking_template'
                    AND json_extract(r.payload_json,'$.owner_id')=?
                    AND json_extract(r.payload_json,'$.class_id')=?""", (actor.id, class_id)).fetchone()[0]
                if count >= self.TEMPLATE_LIMIT:
                    raise AccessError('thinking_template_capacity_exceeded', 409)
            _, snapshot, question, mapping = self._paper_facts(
                c, actor, class_id, ref, require_ready=active or old is None)
            if question['scope_id'] != classroom['scope_id'] or not set(skill_ids) <= set(mapping['skills']):
                raise AccessError('thinking_targets_not_in_question')
            if (thinking_focus in OPEN_EXPLANATION and
                    (question['question_type'] != 'written' or question['grading'] != {'kind': 'manual'})):
                raise AccessError('thinking_explanation_requires_manual_process_rubric')
            # Retiring a formerly approved template remains possible after its
            # question/paper became stale; it never synthesizes a new approval.
            approval = (ArtifactRef.from_dict(old['approval_ref']) if old and not active
                        else self._current(c, 'approval', ref.id+'-approval')[0])
            payload = dict(type='ict_thinking_template', owner_id=actor.id, class_id=class_id,
                           scope_id=question['scope_id'], paper_ref=ref.to_dict(), approval_ref=approval.to_dict(),
                           question_snapshot=snapshot.to_dict(), mapping_ref=question['mapping_ref'],
                           thinking_focus=thinking_focus, skill_ids=list(skill_ids),
                           link_reason=link_reason.strip(), review_reason=review_reason.strip(),
                           active=active, allow_student_start=True, configured_at=self._now(),
                           method='teacher_reviewed_local_content')
            saved = self.store._insert(c, 'policy', template_id or 'thinking-template-'+uuid.uuid4().hex,
                                       payload, tuple(_embedded_refs(payload)))
            audit(c, actor.id, 'thinking_template_configured', self._now(), class_id=class_id, target_id=saved.id)
            self._remember(c, actor, command_id, 'save_thinking_template', request,
                           dict(template_ref=saved.to_dict()))
            return self._view(c, actor, saved, payload)

    def templates(self, token, class_id):
        with self.store._connection(True) as c:
            actor, _ = self._teacher(c, token, class_id)
            rows = c.execute("""SELECT o.object_id FROM ict_objects o JOIN ict_revisions r
                ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version
                WHERE o.kind='policy' AND json_extract(r.payload_json,'$.type')='ict_thinking_template'
                AND json_extract(r.payload_json,'$.owner_id')=? AND json_extract(r.payload_json,'$.class_id')=?
                ORDER BY o.object_id LIMIT ?""", (actor.id, class_id, self.TEMPLATE_LIMIT+1)).fetchall()
            if len(rows) > self.TEMPLATE_LIMIT:
                raise AccessError('thinking_template_capacity_exceeded', 409)
            return [self._view(c, actor, *self._template(c, actor, row['object_id'], class_id)) for row in rows]

    def _related_context(self, c, token, task_id, item_id, *, student_id=None):
        ctx = self.cards.context(c, token, task_id, item_id, student_id=student_id)
        owner_id, class_id = ctx['task']['owner_id'], ctx['task']['class_id']
        owner = c.execute("SELECT id FROM ict_accounts WHERE id=? AND role='teacher' AND disabled=0",
                          (owner_id,)).fetchone()
        # An internal ownership projection for readiness checks, NOT a Principal,
        # teacher session or authentication assertion supplied by the requester.
        publisher = SimpleNamespace(id=owner_id) if owner else None
        rows = c.execute("""SELECT o.object_id FROM ict_objects o JOIN ict_revisions r
            ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version
            WHERE o.kind='policy' AND json_extract(r.payload_json,'$.type')='ict_thinking_template'
            AND json_extract(r.payload_json,'$.owner_id')=? AND json_extract(r.payload_json,'$.class_id')=?
            ORDER BY o.object_id LIMIT ?""", (owner_id, class_id, self.TEMPLATE_LIMIT+1)).fetchall()
        if len(rows) > self.TEMPLATE_LIMIT:
            raise AccessError('thinking_template_capacity_exceeded', 409)
        templates = []
        for row in rows:
            ref, payload = self._current(c, 'policy', row['object_id'])
            templates.append(self._view(c, publisher, ref, payload) if publisher else
                             dict(template_ref=ref.to_dict(), template=payload, ready=False,
                                  blockers=['publisher_unavailable']))
        status = deepcopy(ctx['public_status'])
        status['context_digest'] = _hash(dict(source_context_digest=status['context_digest'],
            publisher_available=publisher is not None,
            templates=[dict(ref=t['template_ref'],ready=t['ready'],blockers=t['blockers']) for t in templates]))
        status['related_thinking'] = 'teacher_reviewed_local_v1'
        return ctx, templates, status

    def status(self, token, task_id, item_id, *, student_id=None):
        with self.store._connection(True) as c:
            return self._related_context(c, token, task_id, item_id, student_id=student_id)[2]

    def _candidates(self, c, ctx, templates):
        source = self.cards._card(c, ctx)
        if source['mapping_status'] != 'confirmed' or not source['skills']:
            return [], [], ['source_mapping_pending'], False, source
        known = {s['id'] for s in source['skills']}
        candidates, contacts = [], []
        for view in templates:
            template = view['template']
            if not view['ready'] or not template['active'] or not template.get('allow_student_start'):
                continue
            question = view['question']
            targets = [skill for skill in template['skill_ids'] if skill in known]
            if not targets or question['catalog_ref'] != source['catalog_ref']:
                continue
            candidates.append(dict(template_ref=view['template_ref'], question_snapshot=template['question_snapshot'],
                thinking_focus=template['thinking_focus'], target_skill_ids=targets,
                target_skills=[dict(id=s['id'], title=s['title'], node_id=s['node_id']) for s in source['skills'] if s['id'] in targets],
                source_mapping_ref=source['mapping_ref'], stem=question['stem'], options=deepcopy(question['options']),
                question_type=question['question_type'], family_id=question['family_id'],
                difficulty=question['difficulty'], estimated_minutes=question['estimated_minutes'],
                link_reason=template['link_reason'], assessment='teacher_manual' if question['grading']['kind']=='manual' else 'verified_rule'))
            contacts.append(dict(question_snapshot=template['question_snapshot'],
                                 question_support_key=question_support_key(question)))
        more = len(candidates) > self.CANDIDATE_LIMIT
        return (candidates[:self.CANDIDATE_LIMIT], contacts[:self.CANDIDATE_LIMIT],
                [] if candidates else ['no_reviewed_related_candidates'], more, source)

    def open(self, token, task_id, item_id, *, expected_context_digest, command_id, student_id=None):
        try:
            digest(expected_context_digest)
        except ValueError:
            raise AccessError('invalid_thinking_context') from None
        request = dict(task_id=task_id, item_id=item_id, expected_context_digest=expected_context_digest)
        if student_id is not None:
            request['student_id'] = student_id
        with self.store._connection(True) as c:
            ctx, templates, status = self._related_context(c, token, task_id, item_id, student_id=student_id)
            actor = ctx['actor']
            prior = self._prior(c, actor, command_id, 'open_related_thinking', request)
            if prior:
                prior_rejection(prior)
                if (status['allowed'] and status['context_digest'] == prior['context_digest']
                        and status['question_snapshot'] == prior['question_snapshot']):
                    return prior
                # Confirm the immutable operation, not a permanent right to its
                # targeted body. Never rewrite the stored delivery/command fact.
                return dict(context_digest=prior['context_digest'], question_snapshot=prior['question_snapshot'],
                    candidates=[], shortages=['original_result_content_not_current'], more_available=False,
                    delivery_ref=prior['delivery_ref'], provided_at=prior['provided_at'],
                    method='related_thinking_receipt_only', ai_called=False)
            with command_attempt(self, c, actor, 'open', request, command_id) as outcome:
                if expected_context_digest != status['context_digest']:
                    raise AccessError('thinking_context_changed', 409)
                if not status['allowed']:
                    raise AccessError('thinking_content_restricted', 403)
                candidates, contacts, shortages, more, source = self._candidates(c, ctx, templates)
                now, delivery, help_ref = self._now(), None, None
                if candidates and actor.role == 'student':
                    common = dict(owner_id=ctx['task']['owner_id'], class_id=ctx['task']['class_id'],
                        learner_id=actor.id, membership_version=ctx['recipient']['membership_version'],
                        task_ref=ctx['task_ref'].to_dict(), question_snapshot=ctx['snapshot'].to_dict(),
                        item_id=item_id, context_digest=expected_context_digest, provided_at=now)
                    support = dict(**common, type='knowledge_help_delivery', support_kind='related_thinking_candidates',
                        question_support_key=question_support_key(ctx['question']), policy=status['policy'],
                        configuration_ref=status['configuration_ref'], mapping_ref=source['mapping_ref'],
                        meaning='server_provided_related_questions_not_proof_of_reading_or_understanding',
                        candidates=candidates)
                    help_ref = self.store._insert(c, 'run', 'thinking-help-'+uuid.uuid4().hex,
                                                  support, tuple(_embedded_refs(support)))
                    payload = dict(**common, type='thinking_candidates_delivery',
                        source_context_digest=ctx['public_status']['context_digest'],
                        source_mapping_ref=source['mapping_ref'], source_help_delivery_ref=help_ref.to_dict(),
                        contacts=contacts, candidates=candidates, more_available=more)
                    delivery = self.store._insert(c, 'run', 'thinking-candidates-'+uuid.uuid4().hex,
                                                  payload, tuple(_embedded_refs(payload)))
                result = dict(context_digest=expected_context_digest,
                    question_snapshot=ctx['snapshot'].to_dict(), candidates=candidates, shortages=shortages,
                    more_available=more, delivery_ref=delivery.to_dict() if delivery else None,
                    provided_at=now if candidates else None,
                    method='teacher_preview' if actor.role=='teacher' else
                           'targeted_related_candidates_provided' if delivery else 'related_thinking_pending',
                    ai_called=False)
                self._remember(c, actor, command_id, 'open_related_thinking', request, result)
                audit(c, actor.id, 'related_thinking_previewed' if actor.role=='teacher' else
                      'related_thinking_provided' if delivery else 'related_thinking_missing', now,
                      class_id=ctx['task']['class_id'], target_id=task_id)
                return result
        raise outcome.error

    def start(self, token, task_id, item_id, *, delivery_ref, template_ref, expected_context_digest, command_id):
        from .thinking_tasks import start_thinking
        return start_thinking(self, token, task_id, item_id, delivery_ref=delivery_ref,
            template_ref=template_ref, expected_context_digest=expected_context_digest, command_id=command_id)

    def authorize_task(self, c, actor, task, *, receipt, support_depth=0):
        from .thinking_tasks import authorize_related_task
        return authorize_related_task(self, c, actor, task, receipt=receipt, support_depth=support_depth)
