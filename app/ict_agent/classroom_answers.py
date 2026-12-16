"""Authoritative configuration gates shared by ordinary and classroom routes."""
from copy import deepcopy
from .identity import AccessError
from .models import ArtifactRef


class ClassroomAnswers:
    def _session_for_task(self,c,task):
        task_ref,receipt=self.tasks._current(c,'task',task['id']);sid=receipt.get('classroom_session_id')
        if receipt.get('assignment_kind')!='in_class' or not isinstance(sid,str):raise AccessError('classroom_context_changed',409)
        ref,p=self._current(c,'classroom_session',sid)
        if not any(r==task_ref and t['id']==task['id'] for t,r,_ in self._cohort_tasks(c,p)):raise AccessError('classroom_context_changed',409)
        return ref,p

    def public_context(self,c,task):
        ref,p=self._session_for_task(c,task)
        return dict(id=ref.id,configuration_ref=ref.to_dict(),state=p['state'],window_number=p['window_number'],
            opened_at=p['opened_at'],deadline=p['deadline'],server_time=self.tasks._now(),settings=deepcopy(p['settings']),available=True,
            associated_practice=p.get('origin_session_ref') is not None,practice_generation=p.get('practice_generation',0))

    def can_answer(self,c,task,recipient):
        ref,p=self._session_for_task(c,task)
        if not (p['state']=='open' and task['status']=='open' and self.tasks._active_recipient(c,task,recipient)
                and self.tasks._now()<p['deadline']):return False
        submission=self.tasks._submission(c,task['id'],recipient['student_id'])
        if submission is None:return True
        previous=self.store._load(c,submission);configuration=ArtifactRef.from_dict(previous['configuration_ref'])
        if configuration.kind!='classroom_session' or configuration.id!=ref.id:raise AccessError('classroom_submission_context_changed',409)
        old=self.store._load(c,configuration)
        if old['window_number']<p['window_number']:return p.get('window_allow_resubmit') is True
        return old['window_number']==p['window_number'] and p['settings']['allow_changes']

    def independence_context(self,c,task,recipient,snapshot,context):
        """Known actually released feedback remains known after policy changes."""
        task_ref,_=self.tasks._current(c,'task',task['id']);_,p=self._session_for_task(c,task);sources=deepcopy(context['sources'])
        sources.extend(self._feedback_contacts(c,task,task_ref,recipient['student_id'],snapshot))
        # Rejoining creates a new authorized cohort, not a new memory. Only
        # verified assignment/contact is inherited; old grades/access are not.
        for previous,previous_ref,receipt in self._cohort_tasks(c,p):
            if previous_ref==task_ref:continue
            original=next((r for r in receipt['recipients'] if r['student_id']==recipient['student_id']),None)
            if original is None:continue
            sources.append(dict(origin_task_ref=previous_ref.to_dict(),origin_membership_version=original['membership_version'],question_snapshot=snapshot.to_dict()))
            sources.extend(self._feedback_contacts(c,previous,previous_ref,recipient['student_id'],snapshot))
        sources.extend(self._origin_contacts(c,p,recipient,snapshot))
        return dict(version='classroom-evidence-v1',captured=context['captured'],sources=sources)

    def authorize_write(self,c,task,recipient,expected_configuration_ref):
        if expected_configuration_ref is None:raise AccessError('classroom_configuration_required',409)
        ref,p=self._session_for_task(c,task);self._expected(expected_configuration_ref,ref)
        if not self.can_answer(c,task,recipient):raise AccessError('classroom_not_accepting_answers',409)
        return ref

    def authorize_feedback(self,c,task,student_id):
        ref,p=self._session_for_task(c,task)
        if self.tasks._submission(c,task['id'],student_id) is None:raise AccessError('submission_required',409)
        if p['settings']['feedback_policy']=='after_close' and p['state']!='closed':raise AccessError('classroom_feedback_not_released',409)
        return ref

    def student_context(self,token,session_id):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='student');ref,p=self._current(c,'classroom_session',session_id)
            if p['task_id'] is None:raise AccessError('not_found',404)
            choices=[]
            for task,_,_ in reversed(self._cohort_tasks(c,p)):
                recipient=c.execute('SELECT * FROM ict_task_recipients WHERE task_id=? AND student_id=?',(task['id'],actor.id)).fetchone()
                if recipient is not None:
                    if self.tasks._active_recipient(c,task,recipient):return self.tasks._student_view(c,actor,task)
                    choices.append(task)
            if choices:return self.tasks._student_view(c,actor,choices[0])
            raise AccessError('not_found',404)
