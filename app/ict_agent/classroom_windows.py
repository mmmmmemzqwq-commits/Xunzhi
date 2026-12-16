"""Explicit server-authoritative windows and reasoned future policy changes."""
from copy import deepcopy
from .classroom_common import classroom_settings
from .identity import AccessError,audit
from .questions import _text


class ClassroomWindows:
    def _change_reason(self,reason):
        if not _text(reason,2000) or not reason.strip():raise AccessError('classroom_change_reason_required')
        return reason.strip()

    def reopen(self,token,session_id,*,expected_ref,duration_seconds,allow_resubmit,reason,command_id):
        reason=self._change_reason(reason)
        if type(allow_resubmit) is not bool:raise AccessError('invalid_classroom_resubmit_setting')
        request=dict(id=session_id,expected_ref=expected_ref,duration_seconds=duration_seconds,allow_resubmit=allow_resubmit,reason=reason)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');ref,p=self._owned_session(c,actor,session_id)
            prior=self._prior(c,actor,command_id,'classroom_reopen',request)
            if prior:return self._teacher_view(*self._owned_session(c,actor,prior['id']))
            self._expected(expected_ref,ref)
            if p['task_id'] is None:raise AccessError('classroom_not_started',409)
            if p['state']!='closed' and self._now()<p['deadline']:raise AccessError('classroom_window_still_open',409)
            config=classroom_settings(dict(p['settings'],duration_seconds=duration_seconds));self._validate_duration(config)
            if self._has_public_feedback(c,p):return self._new_practice(c,actor,ref,p,config,request,command_id)
            now=self._now();p.update(state='open',settings=config,opened_at=now,deadline=now+duration_seconds,
                window_number=p['window_number']+1,window_allow_resubmit=allow_resubmit,updated_at=now,
                supersedes_version=ref.version,change_reason=reason)
            saved=self._save_session(c,session_id,p)
            self._set_cohort_status(c,p,'open',deadline=p['deadline'])
            self._remember(c,actor,command_id,'classroom_reopen',request,dict(id=session_id))
            audit(c,actor.id,'classroom_reopened',now,class_id=p['class_id'],target_id=session_id)
            return self._teacher_view(saved,p)

    def revise_settings(self,token,session_id,*,expected_ref,settings,reason,command_id):
        reason=self._change_reason(reason);config=classroom_settings(settings)
        request=dict(id=session_id,expected_ref=expected_ref,settings=config,reason=reason)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');ref,p=self._owned_session(c,actor,session_id)
            if self._prior(c,actor,command_id,'classroom_settings',request):return self._teacher_view(ref,p)
            self._expected(expected_ref,ref)
            if p['task_id'] is None:raise AccessError('classroom_not_started',409)
            self._validate_duration(config)
            if p['settings']==config:
                self._remember(c,actor,command_id,'classroom_settings',request,dict(id=session_id))
                audit(c,actor.id,'classroom_settings_noop',self._now(),class_id=p['class_id'],target_id=session_id)
                return self._teacher_view(ref,p)
            # Future policy only. An explicit reopen is the sole way to extend
            # the window; already released feedback/exposure is never deleted.
            p.update(settings=deepcopy(config),updated_at=self._now(),supersedes_version=ref.version,change_reason=reason)
            saved=self._save_session(c,session_id,p)
            self._remember(c,actor,command_id,'classroom_settings',request,dict(id=session_id))
            audit(c,actor.id,'classroom_settings_changed',self._now(),class_id=p['class_id'],target_id=session_id)
            return self._teacher_view(saved,p)
