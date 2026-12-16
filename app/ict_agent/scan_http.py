"""Typed scan routes under the existing JSON+CSRF boundary; no binary-size exemption."""
import re
from .identity import AccessError

def fields(data,names,optional=()):
 if not isinstance(data,dict) or not set(names)<=set(data) or not set(data)<=set(names)|set(optional):raise AccessError('invalid_fields')

class ScanHTTP:
 def __init__(self,scans,respond,*,work=None,after_learning=None):self.scans,self.respond,self.work,self.after_learning=scans,respond,work,after_learning
 def handle(self,method,path,token,data=None,*,actor=None):
  s=self.scans;R=self.respond
  if method=='GET':
   m=re.fullmatch(r'/scans/([a-f0-9]{32})/work',path)
   if m and self.work:return R(self.work.get(token,m[1]))
   if path=='/scans':return R(dict(items=s.list(token)))
   if path=='/scans/unassigned':return R(dict(items=s.teacher_inbox(token)))
   m=re.fullmatch(r'/scans/tasks/([a-f0-9]{32})',path)
   if m:return R(dict(items=s.teacher_inbox(token,task_id=m[1])))
   m=re.fullmatch(r'/scans/classes/([a-f0-9]{32})',path)
   if m:return R(dict(items=s.list(token,class_id=m[1])))
   m=re.fullmatch(r'/scans/([a-f0-9]{32})(?:/(history|recognition))?',path)
   if m:return R(s.get(token,m[1]) if m[2] is None else getattr(s,m[2])(token,m[1]))
   m=re.fullmatch(r'/scan-uploads/([a-f0-9]{32})',path)
   if m:return R(s.upload_status(token,m[1]))
   m=re.fullmatch(r'/scans/([a-f0-9]{32})/pages/([a-f0-9]{32})/(original|preview)',path)
   if m:
    raw,mime=s.media(token,m[1],m[2],m[3]);headers={}
    if m[3]=='original':headers['Content-Disposition']='attachment; filename="ict-paper-page.'+('png' if mime=='image/png' else 'jpg')+'"';mime='application/octet-stream'
    return R(raw,content_type=mime,headers=headers)
  if method=='POST':
   m=re.fullmatch(r'/scans/([a-f0-9]{32})/(review|correct-review|withdraw-review|prepare-paper|publish|submit)',path)
   if m and self.work:
    sid,action=m.groups()
    required={'review':{'expected_ref','items','reason','command_id'},'correct-review':{'expected_ref','items','reason','command_id'},
       'prepare-paper':{'expected_ref','title','teaching_goal','command_id'},'publish':{'expected_ref','paper_ref','deadline','command_id'},
       'submit':{'task_id','expected_ref','last_event_id','command_id'},'withdraw-review':{'expected_ref','reason','command_id'}}[action]
    fields(data,required,{'expected_sources','expected_configuration_ref'} if action=='submit' else ())
    fn={'review':self.work.review,'correct-review':self.work.correct_review,'withdraw-review':self.work.withdraw_review,'prepare-paper':self.work.prepare_paper,'publish':self.work.publish,'submit':self.work.submit}[action]
    # Capture observer context before the domain commit. A later read outage must
    # not turn a durable, idempotent publication/submission into a failed ACK.
    basis=s.get(token,sid) if self.after_learning and action in ('publish','submit') else None
    result=fn(token,sid,**data)
    if self.after_learning and action!='prepare-paper':
     scan=result if action in ('review','correct-review','withdraw-review') else basis
     task_id=result['id'] if action=='publish' else data['task_id'] if action=='submit' else scan['task_id']
     if task_id:return self.after_learning(token,actor,task_id,scan['student_id'],result)
    return R(result)
   if path=='/scans':
    fields(data,{'class_id','title','task_id','command_id'});return R(s.create(token,**data),201)
   m=re.fullmatch(r'/scans/([a-f0-9]{32})/(uploads|layout|request-review|request-pages|recognize)',path)
   if m:
    sid,action=m.groups()
    if action=='uploads':fields(data,{'expected_ref','size','sha256','mime','command_id'});return R(s.start_upload(token,sid,**data),201)
    if action=='layout':fields(data,{'expected_ref','pages','annotations','command_id'});return R(s.update_pages(token,sid,**data))
    if action=='request-review':fields(data,{'expected_ref','command_id'});return R(s.request_review(token,sid,**data))
    if action=='request-pages':fields(data,{'expected_ref','reason','command_id'});return R(s.request_pages(token,sid,**data))
    fields(data,{'expected_ref','command_id'});s.get(token,sid);raise AccessError('scan_ai_not_connected',409)
   m=re.fullmatch(r'/scan-uploads/([a-f0-9]{32})/(chunks|finish|cancel)',path)
   if m:
    uid,action=m.groups()
    if action=='chunks':fields(data,{'offset','data_b64','command_id'});return R(s.append_upload(token,uid,**data))
    if action=='finish':fields(data,{'expected_ref','command_id'});return R(s.finish_upload(token,uid,**data))
    fields(data,{'command_id'});return R(s.cancel_upload(token,uid,**data))
  return None
