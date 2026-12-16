"""Student-owned paper intake. Upload/preview is never recognition, grading or mastery."""
from copy import deepcopy
import base64,binascii,hashlib,json,math,uuid
from .identity import AccessError,audit
from .models import ArtifactRef,identifier,digest
from .questions import _text
from .store import _embedded_refs
from .workflow import WorkflowService
from .scan_files import ScanFiles
from .scan_images import preview_image

EDITABLE=frozenset({'draft','needs_pages'})

class ScanService(WorkflowService):
 def __init__(self,store,identity,tasks,*,clock=__import__('time').time):
  super().__init__(store,identity,clock=clock);self.tasks=tasks;self.files=ScanFiles(store.workspace)
 def _save(self,c,kind,oid,p):return self.store._insert(c,kind,oid,p,tuple(_embedded_refs(p)))
 def _active(self,c,p):
  if p.get('purpose')=='personal_repractice':
   return c.execute('SELECT 1 FROM ict_accounts WHERE id=? AND role=? AND disabled=0',(p['owner_id'],'student')).fetchone() is not None
  row=c.execute("""SELECT m.version,m.state,x.status,x.owner_id,x.scope_id,a.disabled FROM ict_memberships m JOIN ict_classes x ON x.id=m.class_id
      JOIN ict_accounts a ON a.id=m.student_id WHERE m.class_id=? AND m.student_id=?""",(p['class_id'],p['owner_id'])).fetchone()
  return bool(row and row['state']=='active' and row['version']==p['membership_version'] and row['status']=='active'
              and row['owner_id']==p['teacher_id'] and row['scope_id']==p['scope_id'] and not row['disabled'])
 def _access(self,c,actor,sid):
  ref,p=self._current(c,'scan',sid)
  if p.get('type')!='paper_scan':raise AccessError('not_found',404)
  if actor.role=='student':
   if actor.id!=p['owner_id']:raise AccessError('not_found',404)
   if p['task_id']:
    task=self.tasks._task(c,p['task_id']);_,receipt=self.tasks._current(c,'task',task['id'])
    if receipt.get('assignment_kind')=='related_thinking' or 'related_thinking_source' in receipt:
     self.tasks._recipient(c,actor,task)
  elif actor.id!=p['teacher_id'] or p['shared_at'] is None or not self._active(c,p):raise AccessError('not_found',404)
  return ref,p
 def _editable(self,c,actor,p):
  if actor.role!='student' or actor.id!=p['owner_id']:raise AccessError('permission_denied',403)
  if not self._active(c,p):raise AccessError('scan_binding_inactive',404)
  if p['state'] not in EDITABLE:raise AccessError('scan_not_editable',409)
  if not self._task_allows_edit(c,actor,p):raise AccessError('task_not_accepting_answers',409)
 def _task_allows_edit(self,c,actor,p):
  if not p['task_id']:return True
  task=self.tasks._task(c,p['task_id']);recipient=self.tasks._recipient(c,actor,task)
  if self.tasks._can_answer(c,task,recipient):return True
  if self.tasks.classroom is not None and self.tasks._classroom_receipt(c,task) is not None:
   return self.tasks.classroom.can_stage_photo(c,task,recipient)
  submitted=self.tasks._submission(c,task['id'],actor.id)
  return bool(p['state']=='needs_pages' and submitted and p.get('reshoot_for_submission')==submitted.to_dict()
              and self.tasks._active_recipient(c,task,recipient))
 def _page(self,c,p,pid):
  _,page=self._current(c,'media',pid+'-page')
  if page.get('type')!='scan_page' or page.get('scan_id')!=p['id'] or page.get('owner_id')!=p['owner_id']:raise AccessError('not_found',404)
  return page
 def _view(self,c,actor,ref,p):
  task=self.tasks._task(c,p['task_id']) if p['task_id'] else None
  classroom=task is not None and self.tasks._classroom_receipt(c,task) is not None
  visible=[v for v in p['pages'] if actor.role=='student' or v['id'] in p['shared_pages']];pages=[]
  for row in visible:
   page=self.store._load(c,ArtifactRef.from_dict(row['page_ref']))
   out={k:page[k] for k in ('id','mime','sha256','size','width','height','original_width','original_height','preview_sha256','decoder')}
   out.update(page_ref=row['page_ref'],rotation=row['rotation'],preview_url='/api/ict/workflow/scans/'+p['id']+'/pages/'+row['id']+'/preview',
              original_url='/api/ict/workflow/scans/'+p['id']+'/pages/'+row['id']+'/original');pages.append(out)
   if classroom:out['uploaded_at']=page['uploaded_at']
  allowed={v['id'] for v in visible};annotations=[deepcopy(a) for a in p['annotations'] if a['page_id'] in allowed]
  can_edit=actor.role=='student' and p['state'] in EDITABLE and self._active(c,p)
  if can_edit:can_edit=self._task_allows_edit(c,actor,p)
  result=dict(id=p['id'],scan_ref=ref.to_dict(),class_id=p['class_id'],student_id=p['owner_id'],membership_version=p['membership_version'],
    title=p['title'],task_id=p['task_id'],state=p['state'],ai_status='not_connected',pages=pages,annotations=annotations,
    photo_review_ref=p.get('photo_review_ref'),prepared_paper_ref=p.get('prepared_paper_ref') if actor.role=='teacher' else None,
    annotation_method='student_observation_not_teacher_confirmation',issues=deepcopy(p['issues']),can_edit=bool(can_edit),
    can_request_pages=actor.role=='teacher' and p['state'] in ('submitted_for_review','reviewing','ready','linked','submitted'),created_at=p['created_at'],updated_at=p['updated_at'])
  if p.get('purpose')=='personal_repractice':result['purpose']='personal_repractice'
  if classroom:
   recipient=c.execute('SELECT * FROM ict_task_recipients WHERE task_id=? AND student_id=?',(task['id'],p['owner_id'])).fetchone()
   allowed=bool(recipient is not None and self.tasks._can_answer(c,task,recipient))
   result['classroom_intake']=dict(source_configuration_ref=p.get('classroom_source_configuration_ref'),submission_allowed=allowed,
    status='can_submit' if allowed else 'awaiting_teacher_window_or_acceptance',original_answer_time_known=False)
  return result
 def create(self,token,*,class_id,title,task_id=None,command_id,personal=False):
  if (personal and (class_id is not None or task_id is not None)) or (not personal and (not isinstance(class_id,str) or task_id is not None and not isinstance(task_id,str))):raise AccessError('invalid_scan_context')
  if not _text(title,300):raise AccessError('scan_title_required')
  req=dict(class_id=class_id,title=title,task_id=task_id)
  with self.store._connection(True) as c:
   actor=self.auth.require_in_transaction(c,token,role='student')
   row=dict(version=None,owner_id=None,scope_id=None) if personal else c.execute("""SELECT m.version,x.owner_id,x.scope_id FROM ict_memberships m JOIN ict_classes x ON x.id=m.class_id
      WHERE m.class_id=? AND m.student_id=? AND m.state='active' AND x.status='active'""",(class_id,actor.id)).fetchone()
   if row is None:raise AccessError('not_found',404)
   prior=self._prior(c,actor,command_id,'create_scan',req)
   if prior:
    ref,p=self._access(c,actor,prior['id']);return self._view(c,actor,ref,p)
   count=c.execute("SELECT COUNT(*) FROM ict_revisions r JOIN ict_objects o ON o.kind=r.kind AND o.object_id=r.object_id AND o.current_version=r.version WHERE o.kind='scan' AND json_extract(r.payload_json,'$.owner_id')=?",(actor.id,)).fetchone()[0]
   if count>=64:raise AccessError('scan_count_limit',429)
   task_ref=None;classroom_ref=None
   if task_id is not None:
    task=self.tasks._task(c,task_id);recipient=self.tasks._recipient(c,actor,task)
    accepting=self.tasks._can_answer(c,task,recipient)
    if self.tasks.classroom is not None and self.tasks._classroom_receipt(c,task) is not None:
     accepting=accepting or self.tasks.classroom.can_stage_photo(c,task,recipient)
     classroom_ref=self.tasks.classroom.public_context(c,task)['configuration_ref']
    if task['class_id']!=class_id or not accepting:raise AccessError('task_not_accepting_answers',409)
    task_ref=self._current(c,'task',task_id)[0].to_dict()
   sid=uuid.uuid4().hex;now=self._now();p=dict(type='paper_scan',id=sid,owner_id=actor.id,teacher_id=row['owner_id'],scope_id=row['scope_id'],
     class_id=class_id,membership_version=row['version'],title=title,task_id=task_id,task_ref=task_ref,state='draft',pages=[],annotations=[],
     shared_at=None,shared_pages=[],issues=[],created_at=now,updated_at=now)
   if personal:p['purpose']='personal_repractice'
   if classroom_ref is not None:p['classroom_source_configuration_ref']=classroom_ref
   ref=self._save(c,'scan',sid,p);self._remember(c,actor,command_id,'create_scan',req,dict(id=sid));audit(c,actor.id,'scan_created',now,class_id=class_id,target_id=sid)
   return self._view(c,actor,ref,p)
 def get(self,token,scan_id):
  with self.store._connection(True) as c:
   actor=self.auth.require_in_transaction(c,token);ref,p=self._access(c,actor,scan_id);return self._view(c,actor,ref,p)
 def list(self,token,*,class_id=None,personal=False):
  with self.store._connection(True) as c:
   actor=self.auth.require_in_transaction(c,token)
   if personal and actor.role!='student':raise AccessError('permission_denied',403)
   if actor.role=='teacher':
    if not c.execute("SELECT 1 FROM ict_classes WHERE id=? AND owner_id=? AND status='active'",(class_id,actor.id)).fetchone():raise AccessError('not_found',404)
   rows=c.execute("SELECT object_id FROM ict_objects WHERE kind='scan' ORDER BY object_id").fetchall();out=[]
   for r in rows:
    try:
     ref,p=self._access(c,actor,r[0])
     if (p.get('purpose')=='personal_repractice')==personal and (class_id is None or p['class_id']==class_id):out.append(self._view(c,actor,ref,p))
    except AccessError as e:
     if actor.role=='student' and e.code.startswith('related_'):
      _,p=self._current(c,'scan',r[0])
      if p.get('type')=='paper_scan' and p['owner_id']==actor.id and (class_id is None or p['class_id']==class_id):
       out.append(dict(id=p['id'],class_id=p['class_id'],student_id=actor.id,task_id=p['task_id'],
        title='关联推理纸上作答（当前受限）',state='restricted',pages=[],annotations=[],can_edit=False,
        related_thinking_locked=True,restriction_reason=e.code,ai_status='not_connected'))
     elif e.status!=404:raise
   return out
 def teacher_inbox(self,token,*,task_id=None):
  """Only shared scans under a current binding; no original or page metadata."""
  with self.store._connection(True) as c:
   actor=self.auth.require_in_transaction(c,token,role='teacher')
   if task_id is not None:self.tasks._teacher(c,actor,self.tasks._task(c,task_id))
   rows=c.execute("""SELECT o.object_id FROM ict_objects o JOIN ict_revisions r
       ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version
       WHERE o.kind='scan' AND json_extract(r.payload_json,'$.teacher_id')=?
       AND json_extract(r.payload_json,'$.shared_at') IS NOT NULL
       AND json_extract(r.payload_json,'$.task_id') IS ?
       ORDER BY json_extract(r.payload_json,'$.updated_at') DESC,o.object_id""",(actor.id,task_id)).fetchall()
   out=[]
   for row in rows:
    try:_,p=self._access(c,actor,row[0])
    except AccessError as e:
     if e.status==404:continue
     raise
    name=c.execute('SELECT display_name FROM ict_accounts WHERE id=?',(p['owner_id'],)).fetchone()[0]
    out.append(dict(id=p['id'],title=p['title'],state=p['state'],display_name=name))
   return out
 def _upload(self,c,actor,uid):
  ref,u=self._current(c,'media',uid)
  if u.get('type')!='scan_upload' or actor.role!='student' or u['owner_id']!=actor.id:raise AccessError('not_found',404)
  scan_ref,p=self._access(c,actor,u['scan_id'])
  return ref,u,scan_ref,p
 def _upload_view(self,ref,u):return dict(id=u['id'],upload_ref=ref.to_dict(),scan_id=u['scan_id'],size=u['size'],sha256=u['sha256'],mime=u['mime'],received_bytes=u['received_bytes'],state=u['state'])
 def upload_status(self,token,upload_id):
  with self.store._connection(True) as c:
   actor=self.auth.require_in_transaction(c,token,role='student');ref,u,_,_=self._upload(c,actor,upload_id);return self._upload_view(ref,u)
 def _uploads(self,c):
  return [json.loads(r[0]) for r in c.execute("SELECT r.payload_json FROM ict_objects o JOIN ict_revisions r ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version WHERE o.kind='media' AND json_extract(r.payload_json,'$.type')='scan_upload'").fetchall()]
 def start_upload(self,token,scan_id,*,expected_ref,size,sha256,mime,command_id):
  if type(size) is not int or not 1<=size<=8*1024*1024 or mime not in ('image/png','image/jpeg'):raise AccessError('scan_upload_limits',413)
  try:digest(sha256)
  except ValueError:raise AccessError('invalid_file_digest') from None
  req=dict(scan_id=scan_id,expected_ref=expected_ref,size=size,sha256=sha256,mime=mime)
  with self.store._connection(True) as c:
   actor=self.auth.require_in_transaction(c,token,role='student');scan_ref,p=self._access(c,actor,scan_id);self._editable(c,actor,p)
   prior=self._prior(c,actor,command_id,'start_scan_upload',req)
   if prior:
    ref,u,_,_=self._upload(c,actor,prior['id']);return self._upload_view(ref,u)
   self._expected(expected_ref,scan_ref);uploads=self._uploads(c);own=[v for v in uploads if v['scan_id']==scan_id]
   if len(own)>=40 or len(p['pages'])+sum(v['state']=='open' for v in own)>=20:raise AccessError('scan_page_limit',413)
   live=[u for u in uploads if u['state']!='cancelled']
   if sum(u['size'] for u in live if u['scan_id']==scan_id)+size>80*1024*1024 or sum(u['size'] for u in live if u['owner_id']==actor.id)+size>256*1024*1024 or sum(u['size'] for u in live)+size>1024*1024*1024:raise AccessError('scan_storage_budget',413)
   uid=uuid.uuid4().hex;u=dict(type='scan_upload',id=uid,scan_id=scan_id,owner_id=actor.id,scan_ref=scan_ref.to_dict(),size=size,sha256=sha256,
      mime=mime,received_bytes=0,parts=[],state='open',created_at=self._now())
   ref=self._save(c,'media',uid,u);self._remember(c,actor,command_id,'start_scan_upload',req,dict(id=uid));return self._upload_view(ref,u)
 def _file(self,method,*args):
  try:return getattr(self.files,method)(*args)
  except (OSError,ValueError) as e:
   if str(e)=='scan_disk_budget':raise AccessError('scan_disk_budget',413) from None
   raise AccessError('scan_file_unavailable',503) from None
 def append_upload(self,token,upload_id,*,offset,data_b64,command_id):
  if type(offset) is not int or offset<0 or not isinstance(data_b64,str) or not 1<=len(data_b64)<=43692:raise AccessError('invalid_scan_chunk')
  try:raw=base64.b64decode(data_b64,validate=True)
  except (ValueError,binascii.Error):raise AccessError('invalid_scan_chunk') from None
  if not 1<=len(raw)<=32768:raise AccessError('invalid_scan_chunk')
  sha=hashlib.sha256(raw).hexdigest();req=dict(upload_id=upload_id,offset=offset,size=len(raw),sha256=sha)
  with self.store._connection(True) as c:
   actor=self.auth.require_in_transaction(c,token,role='student');_,u,_,p=self._upload(c,actor,upload_id);self._editable(c,actor,p)
   prior=self._prior(c,actor,command_id,'append_scan_upload',req)
   if prior:return prior
   if u['state']!='open':raise AccessError('scan_upload_closed',409)
   if offset<u['received_bytes']:
    old=next((v for v in u['parts'] if v['offset']==offset),None)
    if old is None or old['size']!=len(raw) or old['sha256']!=sha:raise AccessError('scan_chunk_conflict',409)
   else:
    if offset!=u['received_bytes'] or offset+len(raw)>u['size']:raise AccessError('scan_chunk_offset',409)
    if len(raw)!=min(32768,u['size']-offset):raise AccessError('scan_chunk_size')
    name=upload_id+'.'+str(offset).zfill(10)+'.part';self._file('write',actor.id,p['id'],name,raw)
    u['parts'].append(dict(offset=offset,size=len(raw),sha256=sha,name=name));u['received_bytes']+=len(raw);self._save(c,'media',upload_id,u)
   ack=dict(upload_id=upload_id,received_bytes=u['received_bytes'],state=u['state']);self._remember(c,actor,command_id,'append_scan_upload',req,ack);return ack
 def cancel_upload(self,token,upload_id,*,command_id):
  req=dict(upload_id=upload_id)
  with self.store._connection(True) as c:
   actor=self.auth.require_in_transaction(c,token,role='student');ref,u,_,p=self._upload(c,actor,upload_id);self._editable(c,actor,p)
   prior=self._prior(c,actor,command_id,'cancel_scan_upload',req)
   if prior:return self._upload_view(ref,u)
   if u['state']=='complete':raise AccessError('scan_upload_already_complete',409)
   u['state']='cancelled';ref=self._save(c,'media',upload_id,u);self._remember(c,actor,command_id,'cancel_scan_upload',req,dict(id=upload_id));return self._upload_view(ref,u)
 def finish_upload(self,token,upload_id,*,expected_ref,command_id):
  req=dict(upload_id=upload_id,expected_ref=expected_ref)
  with self.store._connection(True) as c:
   actor=self.auth.require_in_transaction(c,token,role='student');uref,u,sref,p=self._upload(c,actor,upload_id);self._editable(c,actor,p)
   prior=self._prior(c,actor,command_id,'finish_scan_upload',req)
   if prior or u['state']=='complete':return self._view(c,actor,sref,p)
   self._expected(expected_ref,sref)
   if u['state']!='open' or u['received_bytes']!=u['size']:raise AccessError('scan_upload_incomplete',409)
   raw=b''.join(self._file('read',actor.id,p['id'],v['name'],v['size'],v['sha256']) for v in u['parts'])
   if len(raw)!=u['size'] or hashlib.sha256(raw).hexdigest()!=u['sha256']:raise AccessError('scan_file_digest_mismatch',409)
  # No writer lock around decoding. Only actual bytes, in owned browser; all I/O blocked.
  try:preview=preview_image(raw,u['mime'])
  except ValueError as e:
   unavailable=('scan_decoder_busy','scan_decoder_unavailable')
   code=str(e) if str(e) in (*unavailable,'scan_image_decode_failed','scan_preview_size','scan_image_type','scan_image_pixels','scan_image_invalid','scan_image_size') else 'scan_image_decode_failed'
   raise AccessError(code,503 if code in unavailable else 422) from None
  with self.store._connection(True) as c:
   actor=self.auth.require_in_transaction(c,token,role='student');now_ref,now,sref,p=self._upload(c,actor,upload_id);self._editable(c,actor,p)
   prior=self._prior(c,actor,command_id,'finish_scan_upload',req)
   if prior or now['state']=='complete':return self._view(c,actor,sref,p)
   self._expected(expected_ref,sref)
   if now_ref!=uref:raise AccessError('scan_upload_changed',409)
   if len(p['pages'])>=20:raise AccessError('scan_page_limit',413)
   original_name=upload_id+'.original';preview_name=upload_id+'-'+preview['preview_sha256'][:16]+'.jpg'
   self._file('write',actor.id,p['id'],original_name,raw);self._file('write',actor.id,p['id'],preview_name,preview['preview_bytes'])
   page=dict(type='scan_page',id=upload_id,scan_id=p['id'],owner_id=actor.id,upload_ref=uref.to_dict(),size=len(raw),sha256=u['sha256'],mime=u['mime'],
     original_name=original_name,preview_name=preview_name,preview_size=len(preview['preview_bytes']),
     **{k:preview[k] for k in ('width','height','original_width','original_height','oriented_width','oriented_height','preview_sha256','decoder')},uploaded_at=self._now())
   page_ref=self._save(c,'media',upload_id+'-page',page);p['pages'].append(dict(id=upload_id,page_ref=page_ref.to_dict(),rotation=0));p['updated_at']=self._now()
   sref=self._save(c,'scan',p['id'],p);now.update(state='complete',page_ref=page_ref.to_dict());self._save(c,'media',upload_id,now)
   self._remember(c,actor,command_id,'finish_scan_upload',req,dict(id=p['id'],page_id=upload_id));audit(c,actor.id,'scan_page_uploaded',self._now(),class_id=p['class_id'],target_id=p['id'])
   return self._view(c,actor,sref,p)
 def update_pages(self,token,scan_id,*,expected_ref,pages,annotations,command_id):
  if not isinstance(pages,list) or len(pages)>20 or not isinstance(annotations,list) or len(annotations)>256:raise AccessError('invalid_scan_layout')
  req=dict(scan_id=scan_id,expected_ref=expected_ref,pages=pages,annotations=annotations)
  with self.store._connection(True) as c:
   actor=self.auth.require_in_transaction(c,token,role='student');ref,p=self._access(c,actor,scan_id);self._editable(c,actor,p)
   prior=self._prior(c,actor,command_id,'update_scan_pages',req)
   if prior:return self._view(c,actor,ref,p)
   self._expected(expected_ref,ref);old={v['id']:v for v in p['pages']};ids=[];ordered=[]
   for row in pages:
    if not isinstance(row,dict) or set(row)!={'id','rotation'} or not isinstance(row['id'],str) or row['id'] not in old or row['id'] in ids or type(row['rotation']) is not int or row['rotation'] not in (0,90,180,270):raise AccessError('invalid_scan_layout')
    ids.append(row['id']);ordered.append(dict(old[row['id']],rotation=row['rotation']))
   seen=set();result=[]
   for a in annotations:
    if not isinstance(a,dict) or set(a)!={'id','page_id','kind','printed_number','box','readability'}:raise AccessError('invalid_scan_annotation')
    try:identifier(a['id'])
    except ValueError:raise AccessError('invalid_scan_annotation') from None
    box=a['box']
    if a['id'] in seen or a['page_id'] not in ids or a['kind'] not in ('question','answer','existing_mark') or a['readability'] not in ('readable','partially_readable','unreadable','blank','not_provided') or not _text(a['printed_number'],100) or not isinstance(box,dict) or set(box)!={'x','y','width','height'}:raise AccessError('invalid_scan_annotation')
    if any(type(v) not in (int,float) or not math.isfinite(v) for v in box.values()) or not (0<=box['x']<1 and 0<=box['y']<1 and 0<box['width']<=1 and 0<box['height']<=1 and box['x']+box['width']<=1+1e-12 and box['y']+box['height']<=1+1e-12):raise AccessError('invalid_scan_annotation')
    seen.add(a['id']);result.append(deepcopy(a))
   p.update(pages=ordered,annotations=result,updated_at=self._now());ref=self._save(c,'scan',scan_id,p)
   self._remember(c,actor,command_id,'update_scan_pages',req,dict(id=scan_id));return self._view(c,actor,ref,p)
 def request_review(self,token,scan_id,*,expected_ref,command_id):
  req=dict(scan_id=scan_id,expected_ref=expected_ref)
  with self.store._connection(True) as c:
   actor=self.auth.require_in_transaction(c,token,role='student');ref,p=self._access(c,actor,scan_id)
   if p.get('purpose')=='personal_repractice':raise AccessError('personal_scan_cannot_share',403)
   prior=self._prior(c,actor,command_id,'request_scan_review',req)
   if prior:return self._view(c,actor,ref,p)
   self._editable(c,actor,p);self._expected(expected_ref,ref)
   if not p['pages']:raise AccessError('scan_pages_required')
   if any(u['scan_id']==scan_id and u['state']=='open' for u in self._uploads(c)):raise AccessError('scan_uploads_pending',409)
   p.update(state='submitted_for_review',shared_at=p['shared_at'] or self._now(),shared_pages=sorted(set(p['shared_pages'])|{v['id'] for v in p['pages']}),updated_at=self._now())
   ref=self._save(c,'scan',scan_id,p);self._remember(c,actor,command_id,'request_scan_review',req,dict(id=scan_id));audit(c,actor.id,'scan_shared_for_review',self._now(),class_id=p['class_id'],target_id=scan_id)
   return self._view(c,actor,ref,p)
 def request_pages(self,token,scan_id,*,expected_ref,reason,command_id):
  if not _text(reason,2000) or len(reason.strip())<5:raise AccessError('scan_reshoot_reason_required')
  req=dict(scan_id=scan_id,expected_ref=expected_ref,reason=reason.strip())
  with self.store._connection(True) as c:
   actor=self.auth.require_in_transaction(c,token,role='teacher');ref,p=self._access(c,actor,scan_id)
   prior=self._prior(c,actor,command_id,'request_scan_pages',req)
   if prior:return self._view(c,actor,ref,p)
   self._expected(expected_ref,ref)
   if p['state'] not in ('submitted_for_review','reviewing','ready','linked','submitted'):raise AccessError('scan_review_state_changed',409)
   if p.get('submission_ref'):
    submitted=self.tasks._submission(c,p['task_id'],p['owner_id'])
    if submitted is None or submitted.to_dict()!=p['submission_ref']:raise AccessError('photo_submission_changed',409)
    p['reshoot_for_submission']=submitted.to_dict()
   p.update(state='needs_pages',issues=p['issues']+[dict(reason=reason.strip(),requested_at=self._now())],updated_at=self._now());ref=self._save(c,'scan',scan_id,p)
   self._remember(c,actor,command_id,'request_scan_pages',req,dict(id=scan_id));return self._view(c,actor,ref,p)
 def media(self,token,scan_id,page_id,variant):
  if variant not in ('original','preview'):raise AccessError('not_found',404)
  with self.store._connection(True) as c:
   actor=self.auth.require_in_transaction(c,token);_,p=self._access(c,actor,scan_id)
   if actor.role=='teacher' and page_id not in p['shared_pages']:raise AccessError('not_found',404)
   page=self._page(c,p,page_id);binding=p['membership_version'];owner=p['owner_id']
  key='original_name' if variant=='original' else 'preview_name';size=page['size'] if variant=='original' else page['preview_size'];sha=page['sha256'] if variant=='original' else page['preview_sha256']
  raw=self._file('read',owner,scan_id,page[key],size,sha)
  with self.store._connection(True) as c:
   actor=self.auth.require_in_transaction(c,token);_,current=self._access(c,actor,scan_id)
   if current['membership_version']!=binding or actor.role=='teacher' and page_id not in current['shared_pages']:raise AccessError('not_found',404)
  return raw,page['mime'] if variant=='original' else 'image/jpeg'
 def recognition(self,token,scan_id):
  scan=self.get(token,scan_id);return dict(state='not_connected',method='manual_only',scan_ref=scan['scan_ref'],pages=[p['page_ref'] for p in scan['pages']],items=[],message='当前未连接AI；上传及学生标注不是自动识别结果。')
 def history(self,token,scan_id):
  with self.store._connection(True) as c:
   actor=self.auth.require_in_transaction(c,token);_,current=self._access(c,actor,scan_id);out=[]
   for r in c.execute("SELECT version,digest FROM ict_revisions WHERE kind='scan' AND object_id=? ORDER BY version DESC LIMIT 20",(scan_id,)):
    ref=ArtifactRef('scan',scan_id,*r);p=self.store._load(c,ref)
    if actor.role=='teacher' and p['shared_at'] is None:continue
    visible=[v for v in p['pages'] if actor.role=='student' or v['id'] in p['shared_pages']]
    out.append(dict(scan_ref=ref.to_dict(),state=p['state'],page_count=len(visible),updated_at=p['updated_at'],historical=True))
   return dict(items=out,note='历史快照不代表当前处理或学习状态。')
