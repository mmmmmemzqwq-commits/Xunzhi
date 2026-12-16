"""Task-bound knowledge support, separate from answers and mastery assessment.

Status is deliberately content-free: seeing that help is available is not
evidence that targeted help has been provided. Explicit delivery is transactional.
"""
from copy import deepcopy
import time,uuid
from .classroom_common import KNOWLEDGE_VISIBILITY
from .grading import student_feedback_view
from .identity import AccessError,audit
from .models import ArtifactRef,QuestionRef,digest
from .help_exposure import question_support_key
from .scan_context import current_ref
from .store import _hash,_embedded_refs
from .workflow import WorkflowService


class KnowledgeCardService(WorkflowService):
    def __init__(self,store,identity,tasks,knowledge,*,clock=time.time):
        super().__init__(store,identity,clock=clock)
        if (tasks.store is not store or tasks.auth is not identity or knowledge.store is not store
                or knowledge.tasks is not tasks or tasks.clock is not clock):
            raise ValueError('knowledge_card_context_mismatch')
        self.tasks,self.knowledge=tasks,knowledge

    def context(self,c,token,task_id,item_id,*,student_id=None):
        """Internal shared authorization for support/related-content consumers.

        Consumers may return only public_status without an explicit authorized
        delivery. No arbitrary question ref or client-owned role is accepted.
        """
        actor=self.auth.require_in_transaction(c,token)
        return self.context_for_actor(c,actor,task_id,item_id,student_id=student_id)

    def context_for_actor(self,c,actor,task_id,item_id,*,student_id=None,support_depth=0):
        """Internal composition only; caller already authenticated this Principal.

        No HTTP route accepts an actor or support_depth from a client.
        """
        task=self.tasks._task(c,task_id)
        sid=student_id;recipient=None
        if actor.role=='teacher':
            self.tasks._teacher(c,actor,task)
            if sid is not None:
                recipient=c.execute('SELECT * FROM ict_task_recipients WHERE task_id=? AND student_id=?',(task_id,sid)).fetchone()
        else:
            if sid is not None:raise AccessError('permission_denied',403)
            sid=actor.id;recipient=self.tasks._recipient(c,actor,task,support_depth=support_depth)
            self.tasks._require_timed_started(c,task,recipient)
        if sid is not None and (recipient is None or not self.tasks._active_recipient(c,task,recipient)):
            raise AccessError('student_binding_inactive',404)
        _,paper=self.tasks._paper(c,task);items=self.tasks._items(paper)
        if not isinstance(item_id,str) or item_id not in items:raise AccessError('item_not_in_task')
        item=items[item_id];snapshot=ArtifactRef.from_dict(paper['question_snapshots'][QuestionRef.from_dict(item['question_ref']).token])
        q=self.store._load(c,snapshot)
        if (snapshot.kind!='question' or q.get('status')!='confirmed' or q.get('owner_id')!=task['owner_id']
                or q.get('ref')!=item['question_ref']):raise AccessError('knowledge_question_context_changed',409)
        task_ref,receipt=self.tasks._current(c,'task',task_id);configuration=None
        if self.tasks._classroom_receipt(c,task) is not None:
            if self.tasks.classroom is None:raise AccessError('classroom_service_unavailable',503)
            configuration,session=self.tasks.classroom._session_for_task(c,task)
            policy=session['settings']['knowledge_visibility']
        else:policy=receipt.get('knowledge_visibility','after_feedback')
        if not isinstance(policy,str) or policy not in KNOWLEDGE_VISIBILITY:raise AccessError('knowledge_policy_unavailable',409)
        feedback=student_feedback_view(c,self.store,task_id,sid) if sid is not None else None
        if actor.role=='teacher':allowed,reason=True,'teacher_preview'
        elif policy in ('before_answer','on_demand'):allowed,reason=True,'available'
        elif policy=='after_submission':
            allowed=self.tasks._submission(c,task_id,sid) is not None;reason='available' if allowed else 'submission_required'
        else:
            allowed=feedback is not None and feedback['correction_pending'] is False
            reason='available' if allowed else 'feedback_not_current' if feedback else 'feedback_required'
        taxonomy=current_ref(c,'policy','knowledge-types-'+task['class_id'])
        basis=dict(task_ref=task_ref.to_dict(),question_snapshot=snapshot.to_dict(),policy=policy,
            configuration_ref=configuration.to_dict() if configuration else None,
            feedback=dict(grading_ref=feedback['grading_ref'],correction_pending=feedback['correction_pending']) if feedback else None,
            taxonomy_ref=taxonomy.to_dict() if taxonomy else None,actor_id=actor.id,student_id=sid,allowed=allowed)
        public=dict(task_id=task_id,item_id=item_id,question_snapshot=snapshot.to_dict(),policy=policy,
            configuration_ref=basis['configuration_ref'],allowed=allowed,reason=reason,context_digest=_hash(basis),requires_explicit_open=True,
            course=dict(title='数学',grade=q['grade'],scope_id=q['scope_id'],curriculum_id=q.get('curriculum_id'),chapter_id=None))
        return dict(actor=actor,task=task,task_ref=task_ref,recipient=recipient,student_id=sid,question=q,snapshot=snapshot,
            feedback=feedback,taxonomy_ref=taxonomy,configuration_ref=configuration,public_status=public)

    def status(self,token,task_id,item_id,*,student_id=None):
        with self.store._connection(True) as c:
            return deepcopy(self.context(c,token,task_id,item_id,student_id=student_id)['public_status'])

    def _card(self,c,ctx):
        q=ctx['question'];snapshot=ctx['snapshot'];feedback=ctx['feedback'];mapping_ref=ArtifactRef.from_dict(q['mapping_ref'])
        pending=bool(feedback and feedback['correction_pending'])
        if feedback and not pending:
            grade=self.store._load(c,ArtifactRef.from_dict(feedback['grading_ref']))
            for row in grade['items']:
                item=self.store._load(c,ArtifactRef.from_dict(row['grading_ref']))
                if item['number']==ctx['public_status']['item_id'] and item['question_snapshot']==snapshot.to_dict():
                    mapping_ref=ArtifactRef.from_dict(item['mapping_ref']);pending=item.get('invalidated') is True;break
        mapping=self.store._load(c,mapping_ref);catalog_ref=ArtifactRef.from_dict(q['catalog_ref']);scope=self.store._load(c,catalog_ref)
        known={s['id']:s for s in scope['catalog']['skills']};ids=mapping.get('skills',[])
        if mapping.get('catalog_ref')!=catalog_ref.to_dict() or not ids or not set(ids)<=set(known):pending=True
        skills=[] if pending else [dict(id=sid,title=known[sid]['title'],description=known[sid]['description'],
            node_id='skill:'+q['scope_id']+':'+sid) for sid in ids]
        primary=mapping.get('primary_skill') if not pending else None
        if primary not in ids:primary=None
        types=[];taxonomy=ctx['taxonomy_ref']
        if taxonomy and not pending:
            tax=self.store._load(c,taxonomy)
            if tax.get('type')=='ict_knowledge_taxonomy' and tax.get('class_id')==ctx['task']['class_id'] and tax.get('scope_id')==q['scope_id']:
                for row in tax['types']:
                    if snapshot.to_dict() in row['question_refs'] and set(row['skill_ids'])&set(ids):
                        types.append(dict(id=row['id'],title=row['title'],description=row['description'],
                            skill_ids=[s for s in row['skill_ids'] if s in ids],confirmation='teacher_configured'))
        return dict(question_snapshot=snapshot.to_dict(),mapping_ref=mapping_ref.to_dict(),catalog_ref=catalog_ref.to_dict(),
            taxonomy_ref=taxonomy.to_dict() if taxonomy else None,mapping_status='review_pending' if pending else 'confirmed',
            primary_skill_id=primary,primary_status='confirmed' if primary else 'unconfirmed',skills=skills,problem_types=types,
            course=deepcopy(ctx['public_status']['course']),rule_description_source='reviewed_catalog',method='reviewed_local_content')

    def open(self,token,task_id,item_id,*,expected_context_digest,command_id,student_id=None):
        try:digest(expected_context_digest)
        except ValueError:raise AccessError('invalid_knowledge_context') from None
        request=dict(task_id=task_id,item_id=item_id,expected_context_digest=expected_context_digest)
        if student_id is not None:request['student_id']=student_id
        with self.store._connection(True) as c:
            ctx=self.context(c,token,task_id,item_id,student_id=student_id);actor=ctx['actor'];status=ctx['public_status']
            prior=self._prior(c,actor,command_id,'open_knowledge_card',request)
            if prior:
                if status['allowed'] and status['context_digest']==prior['context_digest'] and status['question_snapshot']==prior['card']['question_snapshot']:return prior
                return dict(context_digest=prior['context_digest'],provided_at=prior['provided_at'],delivery_ref=prior['delivery_ref'],
                    method='knowledge_receipt_only',question_snapshot=prior['card']['question_snapshot'])
            if expected_context_digest!=status['context_digest']:raise AccessError('knowledge_context_changed',409)
            if not status['allowed']:raise AccessError('knowledge_content_restricted',403)
            card=self._card(c,ctx);ref=None;now=self._now();pending=card['mapping_status']!='confirmed' or not card['skills']
            if actor.role=='student' and not pending:
                payload=dict(type='knowledge_help_delivery',owner_id=ctx['task']['owner_id'],class_id=ctx['task']['class_id'],
                    learner_id=actor.id,membership_version=ctx['recipient']['membership_version'],task_ref=ctx['task_ref'].to_dict(),
                    question_snapshot=ctx['snapshot'].to_dict(),question_support_key=question_support_key(ctx['question']),
                    item_id=item_id,context_digest=expected_context_digest,policy=status['policy'],configuration_ref=status['configuration_ref'],
                    provided_at=now,meaning='server_provided_targeted_support_not_proof_of_reading_or_understanding',card=card)
                ref=self.store._insert(c,'run','knowledge-help-'+uuid.uuid4().hex,payload,tuple(_embedded_refs(payload)))
            result=dict(context_digest=expected_context_digest,provided_at=None if pending else now,delivery_ref=ref.to_dict() if ref else None,
                method='knowledge_mapping_pending' if pending else 'targeted_support_provided' if ref else 'teacher_preview',card=card)
            self._remember(c,actor,command_id,'open_knowledge_card',request,result)
            audit(c,actor.id,'knowledge_mapping_pending' if pending else 'knowledge_help_provided' if ref else 'knowledge_card_previewed',now,class_id=ctx['task']['class_id'],target_id=task_id)
            return result
