"""Frozen recipients and paper; append-only answer events and final submissions.

This module records learning facts. It does not reveal answers, assign mastery,
or treat submission as grading. Teacher raw access is rechecked on every call.
"""
from copy import deepcopy
import json
import time
import uuid
from .identity import AccessError,audit
from .models import ArtifactRef,QuestionRef,identifier
from .paper_checks import student_paper_view
from .questions import _text,_number
from .store import _json,_embedded_refs
from .workflow import WorkflowService
from .answer_attachments import AnswerAttachments,attachment_ids,metadata


def _answer(value):
    if _text(value,10000,empty=True):return value
    if isinstance(value,list) and len(value)<=8 and all(_text(x,240) for x in value) and len(value)==len(set(value)):
        return deepcopy(value)
    raise AccessError('invalid_answer')


def _answer_event_input(item_id,answer,response_kind,client_event_id):
    if not isinstance(response_kind,str) or response_kind not in ('answer','declared_unknown'):raise AccessError('invalid_response_kind')
    if response_kind=='declared_unknown':
        if answer is not None:raise AccessError('invalid_declared_unknown')
    else:answer=_answer(answer)
    try:identifier(client_event_id);identifier(item_id)
    except ValueError:raise AccessError('invalid_answer_event') from None
    return answer


class TaskService(WorkflowService):
    RECIPIENT_LIMIT=256

    def __init__(self,store,identity,papers,*,clock=time.time,points=None):
        super().__init__(store,identity,clock=clock);self.papers=papers;self.points=None;self.classroom=None;self.thinking=None
        self.attachments=AnswerAttachments(self)
        if points is not None:self.bind_points(points)

    def bind_points(self,points):
        if points.store is not self.store or points.auth is not self.auth:raise ValueError('points_context_mismatch')
        self.points=points

    def bind_classroom(self,classroom):
        if (classroom.store is not self.store or classroom.auth is not self.auth
                or getattr(classroom,'clock',None) is not self.clock):
            raise ValueError('classroom_context_mismatch')
        self.classroom=classroom

    def bind_thinking(self,thinking):
        if (thinking.store is not self.store or thinking.auth is not self.auth
                or thinking.tasks is not self or thinking.clock is not self.clock):
            raise ValueError('thinking_context_mismatch')
        self.thinking=thinking

    def _classroom_receipt(self,c,task):
        _,p=self._current(c,'task',task['id'])
        return p if p.get('assignment_kind')=='in_class' or 'classroom_session_id' in p else None

    def _configuration_for_write(self,c,task,recipient,expected):
        if self._classroom_receipt(c,task) is None:
            if expected is not None:raise AccessError('unexpected_classroom_configuration')
            return None
        if self.classroom is None:raise AccessError('classroom_service_unavailable',503)
        return self.classroom.authorize_write(c,task,recipient,expected)

    def _feedback_configuration(self,c,task,student_id):
        if self._classroom_receipt(c,task) is None:return None
        if self.classroom is None:raise AccessError('classroom_service_unavailable',503)
        return self.classroom.authorize_feedback(c,task,student_id)

    def _task(self,c,tid):
        if not isinstance(tid,str):raise AccessError('invalid_task_id')
        row=c.execute('SELECT * FROM ict_tasks WHERE id=?',(tid,)).fetchone()
        if row is None:raise AccessError('not_found',404)
        return row

    def _paper(self,c,task):
        ref=ArtifactRef(task['paper_kind'],task['paper_id'],task['paper_version'],task['paper_digest'])
        return ref,self.store._load(c,ref)

    def _items(self,paper):
        return {q['number']:q for s in paper['student_paper']['sections'] for q in s['items']}

    def _recipient(self,c,actor,task,*,support_depth=0):
        r=c.execute('SELECT * FROM ict_task_recipients WHERE task_id=? AND student_id=?',(task['id'],actor.id)).fetchone()
        if r is None:raise AccessError('not_found',404)
        _,receipt=self._current(c,'task',task['id'])
        if receipt.get('assignment_kind')=='related_thinking' or 'related_thinking_source' in receipt:
            if self.thinking is None:raise AccessError('related_service_unavailable',503)
            self.thinking.authorize_task(c,actor,task,receipt=receipt,support_depth=support_depth)
        return r

    def _active_recipient(self,c,task,recipient):
        row=c.execute('''SELECT m.state,m.version,x.status FROM ict_memberships m JOIN ict_classes x ON x.id=m.class_id
            WHERE m.class_id=? AND m.student_id=?''',(task['class_id'],recipient['student_id'])).fetchone()
        return bool(row and row['state']=='active' and row['status']=='active' and row['version']==recipient['membership_version'])

    def _ordinary_open(self,c,task,recipient,now=None):
        if now is None:now=self._now()
        return (task['status']=='open' and self._active_recipient(c,task,recipient)
                and (task['deadline'] is None or now<task['deadline'])
                and self._submission(c,task['id'],recipient['student_id']) is None)

    def _timing(self,c,task,recipient,*,now=None):
        _,receipt=self._current(c,'task',task['id'])
        duration=receipt.get('answer_duration_minutes')
        if duration is None:return None
        if now is None:now=self._now()
        oid='task-timer-'+task['id']+'-'+recipient['student_id']
        _,time=self.papers._optional_current(c,'policy',oid)
        started=time['started_at'] if time else None
        ends=time['ends_at'] if time else None
        state='not_started' if started is None else 'expired' if now>=ends else 'running'
        return dict(duration_minutes=duration,started_at=started,ends_at=ends,server_time=now,state=state,
                    can_start=state=='not_started' and self._ordinary_open(c,task,recipient,now))

    def _can_answer(self,c,task,recipient):
        if self._classroom_receipt(c,task) is not None:
            return False if self.classroom is None else self.classroom.can_answer(c,task,recipient)
        now=self._now()
        if not self._ordinary_open(c,task,recipient,now):return False
        timing=self._timing(c,task,recipient,now=now)
        return timing is None or timing['state']=='running'

    def _can_submit(self,c,task,recipient):
        if self._classroom_receipt(c,task) is not None:return self._can_answer(c,task,recipient)
        if not self._ordinary_open(c,task,recipient):return False
        timing=self._timing(c,task,recipient)
        return timing is None or timing['started_at'] is not None

    def _require_timed_started(self,c,task,recipient):
        timing=self._timing(c,task,recipient)
        if timing and timing['state']=='not_started':raise AccessError('timed_task_not_started',409)

    def start(self,token,task_id):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='student');task=self._task(c,task_id)
            recipient=self._recipient(c,actor,task)
            if not self._active_recipient(c,task,recipient):raise AccessError('task_not_accepting_answers',409)
            now=self._now()
            timing=self._timing(c,task,recipient,now=now)
            if timing is None:raise AccessError('task_has_no_timer',409)
            if timing['started_at'] is not None:return timing
            if not timing['can_start']:raise AccessError('task_not_accepting_answers',409)
            end=now+60*timing['duration_minutes']
            if task['deadline'] is not None:end=min(end,task['deadline'])
            task_ref,_=self._current(c,'task',task_id)
            self.store._insert(c,'policy','task-timer-'+task_id+'-'+actor.id,
                dict(type='assignment_timer',task_ref=task_ref.to_dict(),learner_id=actor.id,
                     started_at=now,ends_at=end,duration_minutes=timing['duration_minutes']),(task_ref,))
            return self._timing(c,task,recipient,now=now)

    def _submission(self,c,tid,sid):
        row=c.execute('''SELECT submission_kind,submission_id,submission_version,submission_digest FROM ict_task_submissions
            WHERE task_id=? AND student_id=? ORDER BY submission_version DESC LIMIT 1''',(tid,sid)).fetchone()
        return ArtifactRef(*tuple(row)) if row else None

    def _events(self,c,tid,sid):
        events=[]
        for r in c.execute(
            "SELECT rowid AS sequence,* FROM ict_answer_events WHERE task_id=? AND student_id=? AND action='save' ORDER BY rowid",
            (tid,sid)):
            p=json.loads(r['payload_json'])
            events.append(dict(event_id=r['id'],sequence=r['sequence'],item_id=r['item_id'],answer=p['answer'],
                response_kind=p.get('response_kind','answer'),recorded_at=r['created']))
            if 'configuration_ref' in p:events[-1]['configuration_ref']=deepcopy(p['configuration_ref'])
            for key in ('client_configuration_ref','late_arrival_ref','late_acceptance_ref','late_received_at'):
                if key in p:events[-1][key]=deepcopy(p[key])
        return events

    def _last_event(self,c,tid,sid):
        row=c.execute('SELECT id FROM ict_answer_events WHERE task_id=? AND student_id=? ORDER BY rowid DESC LIMIT 1',(tid,sid)).fetchone()
        return row[0] if row else None

    def _task_card(self,c,task):
        _,paper=self._paper(c,task)
        out=dict(id=task['id'],class_id=task['class_id'],paper_ref=ArtifactRef(task['paper_kind'],task['paper_id'],
            task['paper_version'],task['paper_digest']).to_dict(),title=paper['student_paper']['title'],
            status=task['status'],deadline=task['deadline'],published_at=task['published'])
        _,stored=self._current(c,'task',task['id'])
        if 'answer_duration_minutes' in stored:out['answer_duration_minutes']=stored['answer_duration_minutes']
        if 'student_display' in stored:out['student_display']=deepcopy(stored['student_display'])
        if stored.get('photo_only'):out.update(work_mode='paper_scan_only',source_scan_id=stored['source_scan_id'])
        if stored.get('assignment_kind')=='in_class' or 'classroom_session_id' in stored:
            out.update(assignment_kind='in_class',classroom=(self.classroom.public_context(c,task) if self.classroom else
                dict(id=stored.get('classroom_session_id'),state='unavailable',available=False,upgrade_required=True)))
        elif stored.get('assignment_kind')=='related_thinking':out['assignment_kind']='related_thinking'
        return out

    def publish(self,token,*,paper_ref,recipient_ids,deadline,command_id,knowledge_visibility=None,student_display=None,confirmed=None):
        return self._publish(token,paper_ref=paper_ref,recipient_ids=recipient_ids,deadline=deadline,command_id=command_id,knowledge_visibility=knowledge_visibility,student_display=student_display,confirmed=confirmed)

    def _publish(self,token,*,paper_ref,recipient_ids,deadline,command_id,photo_source=None,classroom_source=None,knowledge_visibility=None,student_display=None,confirmed=None):
        if photo_source and classroom_source:raise AccessError('incompatible_task_origin')
        if confirmed is not None and confirmed is not True:raise AccessError('explicit_teacher_confirmation_required')
        if classroom_source and self.classroom is not classroom_source[0]:raise AccessError('classroom_service_context_changed',409)
        try:ref=ArtifactRef.from_dict(paper_ref)
        except ValueError:raise AccessError('invalid_paper_revision') from None
        if ref.kind!='paper':raise AccessError('invalid_paper_revision')
        if (not isinstance(recipient_ids,list) or not 1<=len(recipient_ids)<=self.RECIPIENT_LIMIT
                or not all(isinstance(x,str) for x in recipient_ids) or len(recipient_ids)!=len(set(recipient_ids))):
            raise AccessError('explicit_recipients_required')
        if deadline is not None and not _number(deadline,positive=True):raise AccessError('invalid_deadline')
        request=dict(paper_ref=paper_ref,recipient_ids=sorted(recipient_ids),deadline=deadline)
        if confirmed is True:request['confirmed']=True
        if student_display is not None:
            from .document_display import display_flags
            if classroom_source:raise AccessError('classroom_display_settings_required')
            student_display=display_flags(student_display);request['student_display']=student_display
        if knowledge_visibility is not None:
            from .classroom_common import KNOWLEDGE_VISIBILITY
            if not isinstance(knowledge_visibility,str) or knowledge_visibility not in KNOWLEDGE_VISIBILITY:raise AccessError('invalid_knowledge_visibility')
            if classroom_source:raise AccessError('classroom_knowledge_settings_required')
            request['knowledge_visibility']=knowledge_visibility
        operation='publish_scan_task' if photo_source else 'publish_task'
        if photo_source:request['photo_source']={'scan_id':photo_source[1],'expected_ref':photo_source[2]}
        if classroom_source:
            operation='publish_classroom_task';request['classroom_source']=dict(session_id=classroom_source[1],expected_ref=classroom_source[2])
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            index,current,p=self.papers._owned(c,actor,ref.id)
            self.papers._owned_class(c,actor,index['class_id'])
            if photo_source:photo_source[0]._teacher(c,actor,photo_source[1])
            prior=self._prior(c,actor,command_id,operation,request)
            if prior:return self._task_card(c,self._task(c,prior['task_id']))
            if p.get('work_origin')=='paper_scan_only' and photo_source is None:raise AccessError('photo_publish_route_required',409)
            if p.get('origin')=='agentarts_cloud' and confirmed is not True:
                raise AccessError('explicit_teacher_confirmation_required',409)
            if confirmed is True:approval=self.papers._confirm_for_publication(c,actor,index,current,p,ref)
            else:
                self.papers._publishable(c,actor,ref,index['class_id'])
                approval,_=self.papers._current(c,'approval',ref.id+'-approval')
            extra=photo_source[0]._publication(c,actor,photo_source[1],photo_source[2],ref,sorted(recipient_ids)) if photo_source else {}
            if knowledge_visibility is not None:extra['knowledge_visibility']=knowledge_visibility
            if student_display is not None:extra['student_display']=deepcopy(student_display)
            if p.get('learner_id') is not None and sorted(recipient_ids)!=[p['learner_id']]:
                raise AccessError('personal_paper_recipient_mismatch',403)
            now=self._now()
            if classroom_source:
                extra,deadline=classroom_source[0]._publication(c,actor,classroom_source[1],classroom_source[2],ref,sorted(recipient_ids),now)
            elif not photo_source and p.get('answer_duration_minutes') is not None:extra['answer_duration_minutes']=p['answer_duration_minutes']
            if deadline is not None and deadline<=now:raise AccessError('deadline_must_be_future')
            task_ref=self._create_in_transaction(c,actor,paper_ref=ref,approval_ref=approval,class_id=index['class_id'],
                recipient_ids=recipient_ids,deadline=deadline,extra=extra,now=now)
            tid=task_ref.id
            if photo_source:photo_source[0]._published(c,actor,photo_source[1],tid,task_ref)
            if classroom_source:classroom_source[0]._published(c,actor,classroom_source[1],classroom_source[2],tid,task_ref,now,deadline)
            self._remember(c,actor,command_id,operation,request,{'task_id':tid})
            return self._task_card(c,self._task(c,tid))

    def _create_in_transaction(self,c,actor,*,paper_ref,approval_ref,class_id,recipient_ids,deadline,extra,now,origin_task_ref=None,initiator_id=None):
        """The single canonical task writer, with no independent commit/command.

        A derived classroom task may reuse only an ACTUALLY published, exactly
        approved snapshot. This does not relax ordinary publication readiness.
        """
        if (not isinstance(recipient_ids,list) or not 1<=len(recipient_ids)<=self.RECIPIENT_LIMIT
                or not all(isinstance(sid,str) for sid in recipient_ids) or len(recipient_ids)!=len(set(recipient_ids))):
            raise AccessError('explicit_recipients_required')
        if deadline is not None and (not _number(deadline,positive=True) or deadline<=now):raise AccessError('deadline_must_be_future')
        if initiator_id is not None and initiator_id not in recipient_ids:raise AccessError('invalid_task_initiator')
        self.papers._owned_class(c,actor,class_id)
        index,_,_=self.papers._owned(c,actor,paper_ref.id)
        if index['class_id']!=class_id:raise AccessError('paper_revision_or_class_changed',409)
        approval=self.store._load(c,approval_ref);paper=self.store._load(c,paper_ref)
        if (approval_ref.kind!='approval' or approval.get('target_ref')!=paper_ref.to_dict()
                or approval.get('actor_id')!=actor.id or approval.get('confirmed') is not True):raise AccessError('paper_not_ready',409)
        if origin_task_ref is not None:
            original=self._task(c,origin_task_ref.id);self._teacher(c,actor,original)
            actual,receipt=self._current(c,'task',original['id'])
            if (origin_task_ref.kind!='task' or actual!=origin_task_ref or receipt['paper_ref']!=paper_ref.to_dict()
                    or receipt['approval_ref']!=approval_ref.to_dict() or receipt['class_id']!=class_id
                    or receipt.get('assignment_kind')!='in_class' or paper.get('work_origin')=='paper_scan_only'):
                raise AccessError('classroom_origin_snapshot_changed',409)
        if paper.get('learner_id') is not None and sorted(recipient_ids)!=[paper['learner_id']]:raise AccessError('personal_paper_recipient_mismatch',403)
        recipients=[]
        for sid in sorted(recipient_ids):
            member=c.execute('''SELECT m.version FROM ict_memberships m JOIN ict_accounts a ON a.id=m.student_id
                WHERE m.class_id=? AND m.student_id=? AND m.state='active' AND a.role='student' AND a.disabled=0''',(class_id,sid)).fetchone()
            if member is None:raise AccessError('recipient_not_current_member',409)
            recipients.append(dict(student_id=sid,membership_version=member['version']))
        tid=uuid.uuid4().hex
        payload=dict(paper_ref=paper_ref.to_dict(),approval_ref=approval_ref.to_dict(),owner_id=actor.id,class_id=class_id,
            recipients=recipients,deadline=deadline,published_at=now,**extra)
        task_ref=self.store._insert(c,'task',tid,payload,tuple(_embedded_refs(payload)))
        c.execute('INSERT INTO ict_tasks VALUES(?,?,?,?,?,?,?,?,?,?)',
            (tid,actor.id,class_id,paper_ref.kind,paper_ref.id,paper_ref.version,paper_ref.digest,'open',deadline,now))
        c.executemany('INSERT INTO ict_task_recipients VALUES(?,?,?,?)',[(tid,r['student_id'],r['membership_version'],now) for r in recipients])
        audit(c,initiator_id or actor.id,'task_published',now,class_id=class_id,target_id=tid)
        return task_ref

    def _student_view(self,c,actor,task):
        recipient=self._recipient(c,actor,task);_,paper=self._paper(c,task)
        events=self._events(c,task['id'],actor.id);answers={};kinds={}
        for e in events:answers[e['item_id']]=deepcopy(e['answer']);kinds[e['item_id']]=e['response_kind']
        submission=self._submission(c,task['id'],actor.id)
        out=self._task_card(c,task)
        timing=self._timing(c,task,recipient)
        out.update(state='submitted' if submission else ('in_progress' if events or self.attachments.has_drafts(c,task,recipient) else 'assigned'),
            can_answer=self._can_answer(c,task,recipient),answers=answers,response_kinds=kinds,last_event_id=self._last_event(c,task['id'],actor.id),
            submission_ref=submission.to_dict() if submission else None,feedback=None)
        if timing:
            out.update(timing=timing,can_submit=self._can_submit(c,task,recipient))
            if timing['state']=='not_started':return out
        out['paper']=student_paper_view(paper)
        _,receipt=self._current(c,'task',task['id'])
        if 'student_display' in receipt:out['student_display']=deepcopy(receipt['student_display'])
        if receipt.get('assignment_kind')=='related_thinking':
            relation=receipt['related_thinking_source']
            authority=self.thinking.authorize_task(c,actor,task,receipt=receipt)
            out['related_thinking']=dict(source_task_id=relation['source_task_ref']['id'],source_item_id=relation['source_item_id'],
                source_context_digest=authority['context_digest'],source_question_snapshot=authority['question_snapshot'],
                thinking_focus=relation['thinking_focus'],target_skill_ids=relation['target_skill_ids'],depth=relation['depth'],
                meaning='associated_reasoning_practice_not_unseen_retest')
        # Public type metadata is needed to render multiple-choice as an array;
        # answer_area alone deliberately only describes printable space.
        types={s['section_id']:s['question_type'] for s in paper['blueprint']}
        for section in out['paper']['sections']:section['question_type']=types[section['section_id']]
        if submission:
            from .grading import student_feedback_view
            feedback=student_feedback_view(c,self.store,task['id'],actor.id)
            if feedback is not None:
                out['feedback']=feedback
                out['state']='pending_review' if feedback['ungraded_numbers'] or feedback['correction_pending'] else 'completed'
        return out

    def student_task(self,token,task_id):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='student')
            return self._student_view(c,actor,self._task(c,task_id))

    def student_tasks(self,token):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='student')
            result=[]
            for task in c.execute('''SELECT t.* FROM ict_tasks t JOIN ict_task_recipients r
                ON r.task_id=t.id WHERE r.student_id=? ORDER BY t.published DESC,t.id''',(actor.id,)).fetchall():
                try:result.append(self._student_view(c,actor,task))
                except AccessError as error:
                    _,receipt=self._current(c,'task',task['id'])
                    if receipt.get('assignment_kind')!='related_thinking' or not error.code.startswith('related_'):raise
                    result.append(dict(id=task['id'],class_id=task['class_id'],title='关联推理练习（当前受限）',
                        status=task['status'],state='restricted',deadline=task['deadline'],published_at=task['published'],
                        can_answer=False,related_thinking_locked=True,restriction_reason=error.code,assignment_kind='related_thinking'))
            return result

    def save_answer(self,token,task_id,item_id,answer,*,client_event_id,response_kind='answer',expected_configuration_ref=None):
        answer=_answer_event_input(item_id,answer,response_kind,client_event_id)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='student');task=self._task(c,task_id)
            recipient=self._recipient(c,actor,task)
            prior=self._saved_event_receipt(c,task_id,actor.id,item_id,answer,response_kind,client_event_id,expected_configuration_ref)
            if prior:return prior
            configuration=self._configuration_for_write(c,task,recipient,expected_configuration_ref)
            if configuration:self.classroom.require_new_event_identity(c,task_id,actor.id,client_event_id)
            if not self._can_answer(c,task,recipient):raise AccessError('task_not_accepting_answers',409)
            if response_kind=='answer' and self._current(c,'task',task_id)[1].get('photo_only'):raise AccessError('photo_only_task',409)
            _,paper=self._paper(c,task)
            if item_id not in self._items(paper):raise AccessError('item_not_in_task')
            if c.execute('SELECT count(*) FROM ict_answer_events WHERE task_id=? AND student_id=?',(task_id,actor.id)).fetchone()[0]>=10000:
                raise AccessError('task_answer_event_limit',429)
            from .scan_context import online_independence_context
            item=self._items(paper)[item_id];snapshot=ArtifactRef.from_dict(paper['question_snapshots'][QuestionRef.from_dict(item['question_ref']).token])
            context=online_independence_context(c,self.store,task,recipient,snapshot)
            if configuration:context=self.classroom.independence_context(c,task,recipient,snapshot,context)
            from .help_exposure import append_help_context
            context=append_help_context(c,self.store,task,recipient,snapshot,context,now=self._now())
            event=uuid.uuid4().hex;now=self._now()
            payload={'answer':answer,'response_kind':response_kind,'independence_context':context}
            if configuration:payload['configuration_ref']=configuration.to_dict()
            c.execute('INSERT INTO ict_answer_events VALUES(?,?,?,?,?,?,?,?)',
                (event,task_id,actor.id,item_id,'save',client_event_id,_json(payload),now))
            result=dict(event_id=event,recorded_at=now)
            if configuration:result['configuration_ref']=configuration.to_dict()
            return result

    def _event_receipt(self,row):
        payload=json.loads(row['payload_json']);result=dict(event_id=row['id'],recorded_at=row['created'])
        if 'configuration_ref' in payload:result['configuration_ref']=deepcopy(payload.get('client_configuration_ref',payload['configuration_ref']))
        if 'late_acceptance_ref' in payload:
            result.update(accepted_configuration_ref=deepcopy(payload['configuration_ref']),late_received_at=payload['late_received_at'])
        return result

    def _saved_event_receipt(self,c,task_id,student_id,item_id,answer,response_kind,client_event_id,configuration):
        prior=c.execute('SELECT * FROM ict_answer_events WHERE task_id=? AND student_id=? AND client_event_id=?',(task_id,student_id,client_event_id)).fetchone()
        if prior is None:return None
        old=json.loads(prior['payload_json'])
        if (prior['action']!='save' or prior['item_id']!=item_id or old.get('answer')!=answer or old.get('response_kind','answer')!=response_kind
                or old.get('client_configuration_ref',old.get('configuration_ref'))!=configuration):raise AccessError('answer_event_conflict',409)
        return self._event_receipt(prior)

    def submit(self,token,task_id,*,last_event_id,command_id,expected_configuration_ref=None,expected_attachment_ids=None):
        if last_event_id is not None and not isinstance(last_event_id,str):raise AccessError('invalid_answer_cutoff')
        request=dict(task_id=task_id,last_event_id=last_event_id)
        if expected_configuration_ref is not None:request['expected_configuration_ref']=expected_configuration_ref
        if expected_attachment_ids is not None:request['expected_attachment_ids']=attachment_ids(expected_attachment_ids)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='student');task=self._task(c,task_id)
            recipient=self._recipient(c,actor,task)
            prior=self._prior(c,actor,command_id,'submit_task',request)
            if prior:return prior
            result=self._submit_in_transaction(c,actor,task,recipient,last_event_id,expected_configuration_ref=expected_configuration_ref,
                expected_attachment_ids=request.get('expected_attachment_ids'))
            self._remember(c,actor,command_id,'submit_task',request,result)
            return result

    def _submit_in_transaction(self,c,actor,task,recipient,last_event_id,*,photo=None,expected_configuration_ref=None,classroom_acceptance_ref=None,
                               expected_attachment_ids=None):
        task_id=task['id']
        acceptance=None;learner_id=actor.id
        if classroom_acceptance_ref is None:
            configuration=self._configuration_for_write(c,task,recipient,expected_configuration_ref)
            if actor.role!='student' or actor.id!=recipient['student_id']:raise AccessError('permission_denied',403)
            if not self._can_submit(c,task,recipient):raise AccessError('task_not_accepting_submission',409)
        else:
            if self.classroom is None:raise AccessError('classroom_service_unavailable',503)
            configuration=self.classroom.authorize_late_submission(c,actor,task,recipient,classroom_acceptance_ref,
                expected_configuration_ref=expected_configuration_ref,last_event_id=last_event_id,photo=photo)
            acceptance=self.store._load(c,ArtifactRef.from_dict(classroom_acceptance_ref));learner_id=recipient['student_id']
        if last_event_id!=self._last_event(c,task_id,learner_id):raise AccessError('pending_answer_events_not_synced',409)
        if photo is None and self._current(c,'task',task_id)[1].get('photo_only'):raise AccessError('photo_only_submission_required',409)
        if photo is None and c.execute("""SELECT 1 FROM ict_objects o JOIN ict_revisions r ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version
            WHERE o.kind='scan' AND json_extract(r.payload_json,'$.type')='paper_scan' AND json_extract(r.payload_json,'$.task_id')=?
            AND json_extract(r.payload_json,'$.owner_id')=? AND json_extract(r.payload_json,'$.membership_version')=?
            AND json_extract(r.payload_json,'$.state') IN ('ready','linked') AND json_type(r.payload_json,'$.photo_review_ref')='object' LIMIT 1""",
            (task_id,learner_id,recipient['membership_version'])).fetchone():raise AccessError('reviewed_photo_submission_required',409)
        paper_ref,paper=self._paper(c,task);task_ref,_=self._current(c,'task',task_id)
        events=self._events(c,task_id,learner_id);attempts=[]
        files_by_number=self.attachments.freeze(c,task,recipient,expected_attachment_ids)
        previous=self._submission(c,task_id,learner_id) if configuration else None
        prior_items={}
        if previous:
            for raw in self.store._load(c,previous)['attempt_refs']:
                old=self.store._load(c,ArtifactRef.from_dict(raw));prior_items[old['number']]=(raw,old)
        for number,item in self._items(paper).items():
            own=[e for e in events if e['item_id']==number]
            snapshot=ArtifactRef.from_dict(paper['question_snapshots'][QuestionRef.from_dict(item['question_ref']).token])
            payload=dict(task_ref=task_ref.to_dict(),paper_ref=paper_ref.to_dict(),question_ref=item['question_ref'],
                question_snapshot=snapshot.to_dict(),learner_id=learner_id,source='teacher_task',number=number,
                first_answer=deepcopy(own[0]['answer']) if own else None,final_answer=deepcopy(own[-1]['answer']) if own else None,
                first_response_kind=own[0]['response_kind'] if own else None,final_response_kind=own[-1]['response_kind'] if own else None,
                events=own,assistance_recorded=False,self_assessment=None)
            if number in files_by_number:
                payload.update(attachment_refs=files_by_number[number],assistance_recorded=None)
            if configuration:
                payload.update(configuration_ref=configuration.to_dict(),classroom_session_id=configuration.id,
                    classroom_window_number=self.store._load(c,configuration)['window_number'])
            if own:
                first=json.loads(c.execute('SELECT payload_json FROM ict_answer_events WHERE id=?',(own[0]['event_id'],)).fetchone()[0])
                payload['independence_context']=deepcopy(first.get('independence_context',dict(version='photo-exposure-v1',captured=False,sources=[])))
                if configuration:
                    context=payload['independence_context'];seen={_json(source) for source in context['sources']}
                    for event in own[1:]:
                        later=json.loads(c.execute('SELECT payload_json FROM ict_answer_events WHERE id=?',(event['event_id'],)).fetchone()[0]).get('independence_context')
                        if later is None or later.get('captured') is not True:context['captured']=False
                        for source in later.get('sources',[]) if later else []:
                            if _json(source) not in seen:context['sources'].append(source);seen.add(_json(source))
            from .help_exposure import append_help_context
            help_context=append_help_context(c,self.store,task,recipient,snapshot,payload.get('independence_context',dict(version='photo-exposure-v1',captured=False,sources=[])),now=self._now())
            if any(source.get('help_delivery_ref') for source in help_context['sources']):
                payload.update(independence_context=help_context,knowledge_help_provided=True,assistance_recorded=True)
            if any(source.get('thinking_contact_ref') for source in help_context['sources']):
                payload.update(independence_context=help_context,thinking_question_provided=True)
            if any(source.get('related_practice_ref') for source in help_context['sources']):
                payload.update(independence_context=help_context,related_thinking_practice=True)
            if any(e.get('late_acceptance_ref') for e in own):payload.update(assistance_recorded=None,late_timing_uncertain=True)
            if acceptance and number in acceptance['item_numbers']:
                payload.update(assistance_recorded=None,late_timing_uncertain=True,late_arrival_ref=acceptance['late_ref'],late_acceptance_ref=classroom_acceptance_ref)
            row=photo['items'].get(number) if photo else None
            prior_item=prior_items.get(number)
            if prior_item:
                prior_ref,old=prior_item
                if old.get('answer_origin')=='paper_scan' or old.get('prior_photo_contact_ref'):
                    # A new typed response replaces this item's photo, not its
                    # known prior contact. Other items keep their exact frozen
                    # review/media; resubmission is not an implicit clear-all.
                    payload.update(prior_photo_contact_ref=deepcopy(old.get('prior_photo_contact_ref',prior_ref)),assistance_recorded=None)
                if old.get('answer_origin')=='paper_scan' and row is None and [e['event_id'] for e in own]==[e['event_id'] for e in old['events']]:
                    for key in ('answer_origin','task_id','photo_review_ref','source_scan_ref','photo_regions','photo_presence','photo_source_number',
                                'printed_number','original_answer_time_known','late_timing_uncertain','late_arrival_ref','late_acceptance_ref'):
                        if key in old:payload[key]=deepcopy(old[key])
            if row:
                payload.update(answer_origin='paper_scan',task_id=task_id,photo_review_ref=row['photo_review_ref'],source_scan_ref=row['source_scan_ref'],
                    photo_regions=deepcopy(row['answer_regions']),photo_presence=row['answer_state'],photo_source_number=row['number'],
                    printed_number=row['printed_number'],original_answer_time_known=False,assistance_recorded=None)
            attempt=self.store._insert(c,'attempt',task_id+'-'+learner_id+'-'+number,payload,tuple(_embedded_refs(payload)))
            attempts.append(attempt)
        payload=dict(task_ref=task_ref.to_dict(),paper_ref=paper_ref.to_dict(),
            learner_id=learner_id,source='teacher_task',last_event_id=last_event_id,attempt_refs=[r.to_dict() for r in attempts],
            submitted_at=self._now())
        if configuration:
            payload.update(configuration_ref=configuration.to_dict(),classroom_session_id=configuration.id,
                classroom_window_number=self.store._load(c,configuration)['window_number'],supersedes_version=previous.version if previous else None)
        parents=[task_ref,paper_ref,*attempts]+([configuration] if configuration else [])
        if acceptance:
            payload.update(accepted_by=actor.id,late_arrival_ref=acceptance['late_ref'],late_acceptance_ref=classroom_acceptance_ref)
            parents.extend([ArtifactRef.from_dict(acceptance['late_ref']),ArtifactRef.from_dict(classroom_acceptance_ref)])
        ref=self.store._insert(c,'submission',task_id+'-'+learner_id,payload,tuple(parents))
        c.execute('INSERT INTO ict_task_submissions VALUES(?,?,?,?,?,?,?)',
            (task_id,learner_id,ref.kind,ref.id,ref.version,ref.digest,self._now()))
        result=dict(submission_ref=ref.to_dict(),state='submitted')
        if configuration:result['configuration_ref']=configuration.to_dict()
        audit(c,actor.id,'task_submitted',self._now(),class_id=task['class_id'],target_id=task_id)
        if self.points is not None:self.points.capture_task_sources(c,task_id,learner_id)
        return result

    def _teacher(self,c,actor,task):
        if task['owner_id']!=actor.id:raise AccessError('not_found',404)
        self.papers._owned_class(c,actor,task['class_id'])

    def close(self,token,task_id,*,reason,command_id):
        if not _text(reason,2000) or len(reason.strip())<5:raise AccessError('task_close_reason_required')
        request=dict(task_id=task_id,reason=reason.strip())
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');task=self._task(c,task_id)
            self._teacher(c,actor,task)
            prior=self._prior(c,actor,command_id,'close_task',request)
            if prior:return self._task_card(c,self._task(c,task_id))
            if self._classroom_receipt(c,task) is not None:raise AccessError('classroom_lifecycle_route_required',409)
            if task['status']=='open':
                task_ref,_=self._current(c,'task',task_id)
                self.store._insert(c,'policy',task_id+'-lifecycle',dict(type='task_closed',task_ref=task_ref.to_dict(),
                    actor_id=actor.id,reason=reason.strip(),closed_at=self._now()),(task_ref,))
                c.execute("UPDATE ict_tasks SET status='closed' WHERE id=? AND status='open'",(task_id,))
                audit(c,actor.id,'task_closed',self._now(),class_id=task['class_id'],target_id=task_id)
            elif task['status']!='closed':raise AccessError('task_state_conflict',409)
            self._remember(c,actor,command_id,'close_task',request,{'task_id':task_id})
            return self._task_card(c,self._task(c,task_id))

    def teacher_submissions(self,token,task_id):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');task=self._task(c,task_id)
            self._teacher(c,actor,task);result=[]
            for recipient in c.execute('SELECT * FROM ict_task_recipients WHERE task_id=? ORDER BY student_id',(task_id,)).fetchall():
                if not self._active_recipient(c,task,recipient):continue
                sid=recipient['student_id'];ref=self._submission(c,task_id,sid)
                account=c.execute("SELECT display_name FROM ict_accounts WHERE id=? AND role='student' AND disabled=0",(sid,)).fetchone()
                if account is None:continue
                payload=self.store._load(c,ref) if ref else None
                attempts=[]
                for raw in payload['attempt_refs'] if payload else []:
                    attempt=self.store._load(c,ArtifactRef.from_dict(raw))
                    files=[]
                    for file_ref in attempt.get('attachment_refs',[]):
                        file=self.store._load(c,ArtifactRef.from_dict(file_ref))
                        self.attachments._binding(c,task,recipient,file)
                        files.append(metadata(file,submitted=True))
                    if files:attempt['attachments']=files
                    attempts.append(attempt)
                result.append(dict(student_id=sid,display_name=account[0],state='submitted' if ref else 'not_submitted',
                    submission_ref=ref.to_dict() if ref else None,submitted_at=payload['submitted_at'] if payload else None,
                    attempts=attempts))
            return result

    def teacher_tasks(self,token):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            rows=c.execute('''SELECT t.* FROM ict_tasks t JOIN ict_classes cl ON cl.id=t.class_id
                WHERE t.owner_id=? AND cl.status='active' ORDER BY t.published DESC,t.id''',(actor.id,)).fetchall()
            return [self._task_card(c,r) for r in rows]

    def class_homework(self,token,class_id):
        """Teacher roster projection: assignment status, not answer or grade content."""
        from .grading import student_feedback_view
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            self.papers._owned_class(c,actor,class_id)
            members={m['student_id']:dict(m,homework=[]) for m in c.execute('''SELECT m.student_id,a.display_name
                FROM ict_memberships m JOIN ict_accounts a ON a.id=m.student_id
                WHERE m.class_id=? AND m.state='active' AND a.role='student' AND a.disabled=0
                ORDER BY a.display_name,m.student_id''',(class_id,))}
            cards={}
            for row in c.execute('''SELECT t.*,r.student_id,
                    EXISTS(SELECT 1 FROM ict_task_submissions s WHERE s.task_id=t.id AND s.student_id=r.student_id) AS submitted,
                    EXISTS(SELECT 1 FROM ict_answer_events e WHERE e.task_id=t.id AND e.student_id=r.student_id AND e.action='save') AS saved
                FROM ict_tasks t JOIN ict_task_recipients r ON r.task_id=t.id
                JOIN ict_memberships m ON m.class_id=t.class_id AND m.student_id=r.student_id
                    AND m.state='active' AND m.version=r.membership_version
                JOIN ict_accounts a ON a.id=r.student_id AND a.role='student' AND a.disabled=0
                WHERE t.class_id=? AND t.owner_id=? AND t.status!='withdrawn' ORDER BY t.published DESC,t.id''',(class_id,actor.id)):
                tid,sid=row['id'],row['student_id']
                if tid not in cards:
                    _,paper=self._paper(c,row);_,receipt=self._current(c,'task',tid)
                    cards[tid]=dict(id=tid,title=paper['student_paper']['title'],status=row['status'],
                        deadline=row['deadline'],assignment_kind=receipt.get('assignment_kind','homework'))
                state='in_progress' if row['saved'] else 'not_submitted'
                if row['submitted']:
                    feedback=student_feedback_view(c,self.store,tid,sid)
                    state='feedback_released' if feedback and not feedback['correction_pending'] else 'submitted'
                members[sid]['homework'].append(dict(cards[tid],state=state))
            return dict(items=list(members.values()))

    def teacher_task(self,token,task_id):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');task=self._task(c,task_id)
            self._teacher(c,actor,task);_,paper=self._paper(c,task)
            return dict(**self._task_card(c,task),paper=deepcopy(paper))
