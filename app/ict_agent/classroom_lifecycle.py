"""Canonical first-window publication and explicit classroom state changes."""
from copy import deepcopy
from .identity import AccessError,audit
from .models import ArtifactRef
from .questions import _text


class ClassroomLifecycle:
    def start(self,token,session_id,*,expected_ref,command_id,confirm_paper=None):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');self._owned_session(c,actor,session_id)
            try:requested=ArtifactRef.from_dict(expected_ref)
            except (ValueError,TypeError):raise AccessError('invalid_expected_revision') from None
            if requested.kind!='classroom_session' or requested.id!=session_id:raise AccessError('invalid_expected_revision')
            intended=self.store._load(c,requested)
            if intended['owner_id']!=actor.id:raise AccessError('not_found',404)
            paper=deepcopy(intended['paper_ref']);ids=[r['student_id'] for r in intended['recipients']]
        # Stable original intent: wall-clock deadline is chosen INSIDE publication,
        # never inserted into a retry's request body. Old exact ACK can be recovered
        # even when the current session is already paused or closed.
        self.tasks._publish(token,paper_ref=paper,recipient_ids=ids,deadline=None,command_id=command_id,
            classroom_source=(self,session_id,requested.to_dict()),confirmed=confirm_paper)
        return self.get_teacher(token,session_id)

    def _publication(self,c,actor,session_id,expected_ref,paper_ref,recipient_ids,now):
        ref,p=self._owned_session(c,actor,session_id);self._expected(expected_ref,ref)
        if p['state']!='draft':raise AccessError('classroom_not_draft',409)
        if p['paper_ref']!=paper_ref.to_dict() or [r['student_id'] for r in p['recipients']]!=recipient_ids:
            raise AccessError('classroom_preparation_changed',409)
        if self._recipient_blockers(c,p):raise AccessError('recipient_binding_changed',409)
        self._validate_duration(p['settings'],now=now)
        return dict(assignment_kind='in_class',classroom_session_id=session_id,classroom_preparation_ref=ref.to_dict()),now+p['settings']['duration_seconds']

    def _published(self,c,actor,session_id,expected_ref,task_id,task_ref,now,deadline,*,cohort_refs=None):
        ref,p=self._owned_session(c,actor,session_id);self._expected(expected_ref,ref)
        task=self.tasks._task(c,task_id)
        if task['owner_id']!=actor.id or task['class_id']!=p['class_id']:raise AccessError('classroom_publication_context_changed',409)
        p.update(state='open',task_id=task_id,task_ref=task_ref.to_dict(),opened_at=now,deadline=deadline,window_number=1,
            cohorts=[dict(task_id=r.id,task_ref=r.to_dict()) for r in ([task_ref] if cohort_refs is None else cohort_refs)],
            updated_at=now,root_session_ref=p['root_session_ref'] or ref.to_dict(),supersedes_version=ref.version,change_reason='教师开始本次随堂活动')
        self._cohort_tasks(c,p)
        self._save_session(c,session_id,p);audit(c,actor.id,'classroom_opened',now,class_id=p['class_id'],target_id=session_id)

    def _transition(self,token,session_id,*,expected_ref,reason,command_id,action):
        if not _text(reason,2000) or not reason.strip():raise AccessError('classroom_change_reason_required')
        request=dict(id=session_id,expected_ref=expected_ref,reason=reason.strip())
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');ref,p=self._owned_session(c,actor,session_id)
            operation='classroom_'+action
            if self._prior(c,actor,command_id,operation,request):return self._teacher_view(ref,p)
            self._expected(expected_ref,ref)
            if p['task_id'] is None:raise AccessError('classroom_not_started',409)
            target={'pause':'paused','resume':'open','close':'closed'}[action]
            if p['state']==target:
                self._remember(c,actor,command_id,operation,request,dict(id=session_id));audit(c,actor.id,operation+'_noop',self._now(),class_id=p['class_id'],target_id=session_id)
                return self._teacher_view(ref,p)
            allowed={'pause':('open',),'resume':('paused',),'close':('open','paused')}
            if p['state'] not in allowed[action]:raise AccessError('classroom_state_conflict',409)
            if action=='resume' and self._now()>=p['deadline']:raise AccessError('classroom_original_window_expired',409)
            p.update(state=target,updated_at=self._now(),supersedes_version=ref.version,change_reason=reason.strip())
            saved=self._save_session(c,session_id,p)
            self._set_cohort_status(c,p,'open' if target=='open' else 'closed')
            self._remember(c,actor,command_id,operation,request,dict(id=session_id));audit(c,actor.id,operation,self._now(),class_id=p['class_id'],target_id=session_id)
            return self._teacher_view(saved,p)

    def pause(self,token,session_id,**kwargs):return self._transition(token,session_id,action='pause',**kwargs)
    def resume(self,token,session_id,**kwargs):return self._transition(token,session_id,action='resume',**kwargs)
    def close(self,token,session_id,**kwargs):return self._transition(token,session_id,action='close',**kwargs)
