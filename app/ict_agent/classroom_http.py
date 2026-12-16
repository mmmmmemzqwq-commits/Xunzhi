"""Closed local classroom routes, behind existing origin/auth/CSRF boundaries."""
import re
from .identity import AccessError

ID=r'([a-f0-9]{32})'
LATE=r'(late-[a-f0-9]{64})'

def fields(data,required,optional=()):
    if not isinstance(data,dict) or not set(required)<=set(data) or not set(data)<=set(required)|set(optional):raise AccessError('invalid_fields')


class ClassroomHTTP:
    def __init__(self,classroom,respond,*,after_learning=None):
        self.classroom,self.respond,self.after_learning=classroom,respond,after_learning

    def handle(self,method,path,token,data=None,*,actor):
        if not path.startswith('/classrooms'):return None
        s=self.classroom;R=self.respond
        if method=='GET':
            m=re.fullmatch('/classrooms/classes/'+ID,path)
            if m:return R(s.list_teacher(token,m[1]) if actor.role=='teacher' else s.list_student(token,m[1]))
            m=re.fullmatch('/classrooms/'+ID,path)
            if m:return R(s.get_teacher(token,m[1]) if actor.role=='teacher' else s.student_context(token,m[1]))
            m=re.fullmatch('/classrooms/'+ID+'/(statistics|observations|late)',path)
            if m:
                result=getattr(s,{'statistics':'statistics','observations':'list_observations','late':'list_late'}[m[2]])(token,m[1])
                return R(dict(items=result) if m[2]=='late' else result)
            m=re.fullmatch('/classrooms/'+ID+'/late/'+LATE,path)
            if m:
                # Only typed late-arrival lookup, never generic artifact access.
                with s.store._connection() as c:ref,_=s._current(c,'run',m[2])
                return R(s.get_late(token,m[1],ref.to_dict()))
            raise AccessError('not_found',404)
        if method!='POST':raise AccessError('not_found',404)
        if path=='/classrooms':
            fields(data,{'paper_ref','recipient_ids','settings','command_id'});return R(s.create(token,**data),201)
        m=re.fullmatch('/classrooms/'+ID+'/(draft|preview|start|pause|resume|close|settings|reopen|recipients|observations|late|late-photo)',path)
        if m:
            oid,action=m.groups()
            required={
                'draft':{'expected_ref','paper_ref','recipient_ids','settings','reason','command_id'},'preview':set(),
                'start':{'expected_ref','command_id'},'pause':{'expected_ref','reason','command_id'},'resume':{'expected_ref','reason','command_id'},
                'close':{'expected_ref','reason','command_id'},'settings':{'expected_ref','settings','reason','command_id'},
                'reopen':{'expected_ref','duration_seconds','allow_resubmit','reason','command_id'},'recipients':{'expected_ref','recipient_ids','reason','command_id'},
                'observations':{'student_id','target_skills','observation_kind','statement','command_id'},
                'late':{'item_id','answer','response_kind','configuration_ref','client_event_id'},
                'late-photo':{'scan_id','expected_ref','configuration_ref','client_event_id'}}[action]
            optional={'late-photo':{'expected_sources'},'preview':{'confirm_paper'},'start':{'confirm_paper'}}
            fields(data,required,optional.get(action,()))
            args=dict(data)
            if action=='observations':return R(s.observe(token,oid,args.pop('student_id'),**args),201)
            fn={'draft':s.update_draft,'preview':s.preview,'start':s.start,'pause':s.pause,'resume':s.resume,'close':s.close,
                'settings':s.revise_settings,'reopen':s.reopen,'recipients':s.add_recipients,'late':s.receive_late,'late-photo':s.receive_late_photo}[action]
            return R(fn(token,oid,**args))
        m=re.fullmatch('/classrooms/'+ID+'/students/'+ID+'/(rules|confirm-rule-scores)',path)
        if m:
            oid,sid,action=m.groups()
            fields(data,{'expected_submission_ref','command_id'} if action=='rules' else {'expected_submission_ref','expected_suggestion_ref','reason','command_id'})
            result=(s.suggest_rules if action=='rules' else s.confirm_rule_scores)(token,oid,sid,**data)
            return self.after_learning(token,actor,result['task_id'],sid,result) if action!='rules' and self.after_learning else R(result)
        m=re.fullmatch('/classrooms/'+ID+'/late/'+LATE+'/accept',path)
        if m:
            fields(data,{'late_ref','expected_ref','expected_last_event_id','reason','command_id'})
            raw=data['late_ref']
            if not isinstance(raw,dict) or raw.get('id')!=m[2]:raise AccessError('invalid_late_reference')
            # Context is captured before commit; projection failure must not
            # destroy the durable teacher incorporation acknowledgement.
            late=s.get_late(token,m[1],raw);args=dict(data);args.pop('late_ref')
            result=s.accept_late(token,m[1],raw,**args)
            return self.after_learning(token,actor,late['task_id'],late['student_id'],result) if self.after_learning else R(result)
        raise AccessError('not_found',404)
