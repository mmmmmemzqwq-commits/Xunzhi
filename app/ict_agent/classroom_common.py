"""Private classroom preparation checks, independent of cloud or grades."""
from copy import deepcopy
from .identity import AccessError
from .models import ArtifactRef,identifier
from .store import _embedded_refs,_validate_payload
from .workflow import WorkflowService

SETTINGS=frozenset(('duration_seconds','allow_changes','knowledge_visibility','feedback_policy'))
KNOWLEDGE_VISIBILITY=frozenset(('before_answer','on_demand','after_submission','after_feedback'))
MAX_TIME=253402300799


def classroom_settings(raw):
    if not isinstance(raw,dict) or not SETTINGS<=set(raw)<=SETTINGS|{'student_display'}:raise AccessError('invalid_classroom_settings')
    if (type(raw['duration_seconds']) is not int or not 1<=raw['duration_seconds']<=MAX_TIME or
        type(raw['allow_changes']) is not bool or not isinstance(raw['knowledge_visibility'],str) or
        raw['knowledge_visibility'] not in KNOWLEDGE_VISIBILITY or not isinstance(raw['feedback_policy'],str) or
        raw['feedback_policy'] not in ('after_close','after_submission')):
        raise AccessError('invalid_classroom_settings')
    out=deepcopy(raw)
    if 'student_display' in out:
        from .document_display import display_flags
        out['student_display']=display_flags(out['student_display'])
    return out


def classroom_recipients(raw):
    if not isinstance(raw,list) or not 1<=len(raw)<=256 or not all(isinstance(v,str) for v in raw) or len(set(raw))!=len(raw):
        raise AccessError('explicit_recipients_required')
    try:
        for sid in raw:identifier(sid)
    except ValueError:raise AccessError('invalid_classroom_recipient') from None
    return sorted(raw)


def classroom_paper_ref(raw):
    try:ref=ArtifactRef.from_dict(raw)
    except (ValueError,TypeError):raise AccessError('invalid_paper_revision') from None
    if ref.kind!='paper':raise AccessError('invalid_paper_revision')
    return ref


class ClassroomCommon(WorkflowService):
    def _owned_session(self,c,actor,oid):
        try:identifier(oid)
        except (ValueError,TypeError):raise AccessError('invalid_classroom_id') from None
        ref,p=self._current(c,'classroom_session',oid)
        if p.get('type')!='classroom_session' or p.get('owner_id')!=actor.id:raise AccessError('not_found',404)
        self.papers._owned_class(c,actor,p['class_id'])
        return ref,p

    def _paper_for_draft(self,c,actor,ref,ids):
        index,current,p=self.papers._owned(c,actor,ref.id)
        classroom=self.papers._owned_class(c,actor,index['class_id'])
        if ref!=current:raise AccessError('paper_revision_or_class_changed',409)
        if p.get('work_origin')=='paper_scan_only':raise AccessError('photo_publish_route_required',409)
        if p.get('learner_id') is not None and ids!=[p['learner_id']]:raise AccessError('personal_paper_recipient_mismatch',403)
        return classroom,index,p

    def _snapshot_recipients(self,c,cid,ids):
        result=[]
        for sid in ids:
            row=c.execute('''SELECT m.version FROM ict_memberships m JOIN ict_accounts a ON a.id=m.student_id
                WHERE m.class_id=? AND m.student_id=? AND m.state='active' AND a.role='student' AND a.disabled=0''',(cid,sid)).fetchone()
            if row is None:raise AccessError('recipient_not_current_member',409)
            result.append(dict(student_id=sid,membership_version=row['version']))
        return result

    def _recipient_blockers(self,c,p):
        try:current=self._snapshot_recipients(c,p['class_id'],[r['student_id'] for r in p['recipients']])
        except AccessError as error:
            if error.code!='recipient_not_current_member':raise
            return ['recipient_binding_changed']
        return [] if current==p['recipients'] else ['recipient_binding_changed']

    def _validate_duration(self,settings,*,now=None):
        if now is None:now=self._now()
        if not 0<=now<=MAX_TIME or now+settings['duration_seconds']>MAX_TIME:raise AccessError('classroom_duration_out_of_range')

    def _save_session(self,c,oid,p):
        _validate_payload('classroom_session',p)
        return self.store._insert(c,'classroom_session',oid,p,tuple(_embedded_refs(p)))

    def _teacher_view(self,ref,p):
        result={key:deepcopy(p[key]) for key in ('id','state','class_id','paper_ref','recipients','settings','task_id','created_at','updated_at')}
        result.update(session_ref=ref.to_dict(),configuration_ref=ref.to_dict())
        for key in ('task_ref','opened_at','deadline','window_number','window_allow_resubmit','cohorts',
                'origin_session_ref','origin_task_refs','practice_sessions','activity_root_id','practice_generation'):
            if key in p:result[key]=deepcopy(p[key])
        return result
