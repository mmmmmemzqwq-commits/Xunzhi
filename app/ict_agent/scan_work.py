"""Actual manual paper-work review and the existing paper/task/grade domains."""
from copy import deepcopy
import math,json
from .identity import AccessError,audit
from .models import ArtifactRef,QuestionRef
from .questions import _text
from .tasks import _answer
from .store import _hash
from .workflow import WorkflowService
from .scan_context import current_ref,photo_paper_current,public_photo_review

class PaperScanService(WorkflowService):
 def __init__(self,scans,papers,tasks,grading):
  super().__init__(scans.store,scans.auth,clock=scans.clock);self.scans,self.papers,self.tasks,self.grading=scans,papers,tasks,grading
 def _teacher(self,c,actor,scan_id):
  if actor.role!='teacher':raise AccessError('permission_denied',403)
  ref,p=self.scans._access(c,actor,scan_id)
  if not self.scans._active(c,p):raise AccessError('scan_binding_inactive',404)
  return ref,p
 def _review(self,c,p):
  ref=current_ref(c,'review',p['id']+'-photo-review')
  if not ref or p.get('photo_review_ref')!=ref.to_dict():raise AccessError('photo_review_required',409)
  return ref,self.store._load(c,ref)
 def _regions(self,c,p,raw):
  if not isinstance(raw,list) or len(raw)>64:raise AccessError('invalid_photo_regions')
  pages={r['id']:r for r in p['pages']};out=[]
  for row in raw:
   if not isinstance(row,dict) or set(row)!={'page_id','box'} or not isinstance(row['page_id'],str) or row['page_id'] not in pages or row['page_id'] not in p['shared_pages']:raise AccessError('invalid_photo_regions')
   box=row['box']
   if not isinstance(box,dict) or set(box)!={'x','y','width','height'} or any(type(v) not in (float,int) or not math.isfinite(v) for v in box.values()):raise AccessError('invalid_photo_regions')
   if not (0<=box['x']<1 and 0<=box['y']<1 and 0<box['width']<=1 and 0<box['height']<=1 and box['x']+box['width']<=1+1e-12 and box['y']+box['height']<=1+1e-12):raise AccessError('invalid_photo_regions')
   page=pages[row['page_id']];out.append(dict(page_id=row['page_id'],page_ref=page['page_ref'],box=deepcopy(box),coordinate_space='normalized_preview'))
  return out
 def _verify_media(self,c,p,items):
  # Confirmation/submission cannot attach unreadable/missing bytes as real evidence.
  ids={r['page_id'] for row in items for kind in ('question_regions','answer_regions','mark_regions') for r in row[kind]}
  for pid in sorted(ids):
   page=self.scans._page(c,p,pid)
   for key,size,sha in (('original_name','size','sha256'),('preview_name','preview_size','preview_sha256')):
    self.scans._file('read',p['owner_id'],p['id'],page[key],page[size],page[sha])
 def _items(self,c,actor,p,items,old=None):
  if not isinstance(items,list) or not 1<=len(items)<=256:raise AccessError('photo_items_required')
  task=None;frozen={}
  if p['task_id']:
   task=self.tasks._task(c,p['task_id']);self.tasks._teacher(c,actor,task);_,paper=self.tasks._paper(c,task)
   frozen={n:ArtifactRef.from_dict(paper['question_snapshots'][QuestionRef.from_dict(q['question_ref']).token]) for n,q in self.tasks._items(paper).items()}
  old_rows={x['number']:x for x in old['items']} if old else {};seen=set();snapshots=set();out=[]
  for row in items:
   keys={'number','printed_number','question_snapshot','question_regions','answer_regions','mark_regions','answer_state','answer_text','blank_confirmed'}
   if not isinstance(row,dict) or set(row)!=keys or not isinstance(row['number'],str) or not row['number'].isdigit() or str(int(row['number']))!=row['number'] or not 1<=int(row['number'])<=256 or row['number'] in seen or not _text(row['printed_number'],100):raise AccessError('invalid_photo_item')
   try:qref=ArtifactRef.from_dict(row['question_snapshot'])
   except ValueError:raise AccessError('invalid_photo_question') from None
   if qref.kind!='question' or qref in snapshots:raise AccessError('invalid_photo_question')
   q=self.store._load(c,qref)
   if q.get('status')!='confirmed' or q.get('owner_id')!=actor.id or q.get('scope_id')!=p['scope_id']:raise AccessError('photo_question_not_confirmed',409)
   if task:
    if p.get('external_photo_task'):
     if qref not in frozen.values():raise AccessError('photo_question_task_mismatch',409)
    elif frozen.get(row['number'])!=qref:raise AccessError('photo_question_task_mismatch',409)
   elif current_ref(c,'question',qref.id)!=qref:raise AccessError('question_revision_changed',409)
   state=row['answer_state'];text=row['answer_text'];blank=row['blank_confirmed']
   if state not in ('readable','partially_readable','unreadable','blank','not_provided') or type(blank) is not bool or blank!=(state=='blank'):raise AccessError('invalid_photo_readability')
   if text is not None:
    if state!='readable':raise AccessError('unclear_photo_transcription')
    text=_answer(text)
   qregions=self._regions(c,p,row['question_regions']);aregions=self._regions(c,p,row['answer_regions']);marks=self._regions(c,p,row['mark_regions'])
   if not qregions or state!='not_provided' and not aregions or state=='not_provided' and aregions:raise AccessError('photo_regions_required')
   out.append(dict(number=row['number'],printed_number=row['printed_number'],question_snapshot=qref.to_dict(),question_regions=qregions,answer_regions=aregions,
      mark_regions=marks,answer_state=state,answer_text=text,blank_confirmed=blank));seen.add(row['number']);snapshots.add(qref)
  if old and self._mapping_locked(c,p) and {x['number']:x['question_snapshot'] for x in out}!={x['number']:x['question_snapshot'] for x in old['items']}:raise AccessError('submitted_photo_mapping_frozen',409)
  return sorted(out,key=lambda r:int(r['number']))
 def _do_review(self,token,scan_id,*,expected_ref,items,reason,command_id,correction):
  if not _text(reason,2000) or len(reason.strip())<5:raise AccessError('photo_review_reason_required')
  request=dict(scan_id=scan_id,expected_ref=expected_ref,items=items,reason=reason.strip(),correction=correction)
  with self.store._connection(True) as c:
   actor=self.auth.require_in_transaction(c,token,role='teacher');sref,p=self._teacher(c,actor,scan_id)
   prior=self._prior(c,actor,command_id,'correct_photo_review' if correction else 'review_photo_work',request)
   if prior:return self.scans._view(c,actor,sref,p)
   self._expected(expected_ref,sref)
   if p['state'] not in ('submitted_for_review','reviewing','ready','linked','submitted'):raise AccessError('scan_not_ready_for_review',409)
   existing=current_ref(c,'review',scan_id+'-photo-review');old=self.store._load(c,existing) if existing else None
   if bool(existing)!=correction:raise AccessError('explicit_photo_correction_required',409)
   normalized=self._items(c,actor,p,items,old);self._verify_media(c,p,normalized);review=dict(type='photo_work_review',scan_id=scan_id,scan_ref=sref.to_dict(),learner_id=p['owner_id'],
    class_id=p['class_id'],scope_id=p['scope_id'],membership_version=p['membership_version'],task_id=p['task_id'],actor_id=actor.id,
    method='teacher_manual',items=normalized,reason=reason.strip(),corrects=existing.to_dict() if existing else None,reviewed_at=self._now())
   ref=self.scans._save(c,'review',scan_id+'-photo-review',review)
   p.update(photo_review_ref=ref.to_dict(),state='submitted' if p.get('submission_ref') else p['state'] if p['state'] in ('linked','submitted') else 'ready',updated_at=self._now())
   sref=self.scans._save(c,'scan',scan_id,p);self._remember(c,actor,command_id,'correct_photo_review' if correction else 'review_photo_work',request,dict(id=scan_id))
   audit(c,actor.id,'photo_review_corrected' if correction else 'photo_work_reviewed',self._now(),class_id=p['class_id'],target_id=scan_id)
   if self.tasks.points is not None and p['task_id'] and self.tasks._submission(c,p['task_id'],p['owner_id']):self.tasks.points.capture_task_sources(c,p['task_id'],p['owner_id'])
   return self.scans._view(c,actor,sref,p)
 def review(self,token,scan_id,**kwargs):return self._do_review(token,scan_id,correction=False,**kwargs)
 def correct_review(self,token,scan_id,**kwargs):return self._do_review(token,scan_id,correction=True,**kwargs)
 def withdraw_review(self,token,scan_id,*,expected_ref,reason,command_id):
  """Explicitly retract a mistaken pre-submit confirmation, not its originals."""
  if not _text(reason,2000) or len(reason.strip())<5:raise AccessError('photo_review_reason_required')
  request=dict(scan_id=scan_id,expected_ref=expected_ref,reason=reason.strip())
  with self.store._connection(True) as c:
   actor=self.auth.require_in_transaction(c,token,role='teacher');sref,p=self._teacher(c,actor,scan_id)
   if self._prior(c,actor,command_id,'withdraw_photo_review',request):return self.scans._view(c,actor,sref,p)
   self._expected(expected_ref,sref);rr,review=self._review(c,p)
   if p['state'] not in ('ready','linked') or not review['items']:raise AccessError('photo_review_not_withdrawable',409)
   if self._mapping_locked(c,p):raise AccessError('submitted_photo_mapping_frozen',409)
   revised=dict(review,scan_ref=sref.to_dict(),items=[],reason=reason.strip(),corrects=rr.to_dict(),reviewed_at=self._now(),withdrawn=True,actor_id=actor.id)
   new=self.scans._save(c,'review',scan_id+'-photo-review',revised);p.update(photo_review_ref=new.to_dict(),state='reviewing',updated_at=self._now())
   sref=self.scans._save(c,'scan',scan_id,p);self._remember(c,actor,command_id,'withdraw_photo_review',request,dict(id=scan_id))
   audit(c,actor.id,'photo_review_withdrawn',self._now(),class_id=p['class_id'],target_id=scan_id)
   return self.scans._view(c,actor,sref,p)
 def _classroom_source(self,c,p):
  return bool(p['task_id'] and self.tasks._classroom_receipt(c,self.tasks._task(c,p['task_id'])) is not None)
 def _mapping_locked(self,c,p):
  """A classroom task revision does not academically use every future upload.

  Ordinary tasks retain their original task-wide lock. Classroom sources lock
  once their own actual canonical history uses them, not because another source
  already supplied an earlier submission of the same task.
  """
  if p.get('submission_ref'):return True
  if not p['task_id']:return False
  if not self._classroom_source(c,p):return self.tasks._submission(c,p['task_id'],p['owner_id']) is not None
  return c.execute("""SELECT 1 FROM ict_task_submissions t JOIN ict_revisions s
   ON s.kind=t.submission_kind AND s.object_id=t.submission_id AND s.version=t.submission_version AND s.digest=t.submission_digest
   JOIN json_each(s.payload_json,'$.attempt_refs') a
   JOIN ict_revisions r ON r.kind=json_extract(a.value,'$.kind') AND r.object_id=json_extract(a.value,'$.id')
    AND r.version=json_extract(a.value,'$.version') AND r.digest=json_extract(a.value,'$.digest')
   WHERE t.task_id=? AND t.student_id=? AND json_extract(r.payload_json,'$.answer_origin')='paper_scan'
    AND json_extract(r.payload_json,'$.task_id')=? AND json_extract(r.payload_json,'$.learner_id')=?
    AND json_extract(r.payload_json,'$.source_scan_ref.id')=? LIMIT 1""",(p['task_id'],p['owner_id'],p['task_id'],p['owner_id'],p['id'])).fetchone() is not None
 def get(self,token,scan_id):
  with self.store._connection(True) as c:
   actor=self.auth.require_in_transaction(c,token);ref,p=self.scans._access(c,actor,scan_id);rr=current_ref(c,'review',scan_id+'-photo-review')
   review=self.store._load(c,rr) if rr else None
   submitted=bool(p['task_id'] and self.tasks._submission(c,p['task_id'],p['owner_id']))
   classroom=self._classroom_source(c,p);locked=self._mapping_locked(c,p)
   sources=self._ready_sources(c,p) if p['task_id'] and self.scans._active(c,p) and (not submitted or classroom) else []
   return dict(scan=self.scans._view(c,actor,ref,p),review=(dict(review,review_ref=rr.to_dict()) if actor.role=='teacher' else public_photo_review(review,rr)) if review else None,
    can_change_mapping=actor.role=='teacher' and not locked,
    submission_sources=[dict(scan_ref=r.to_dict(),review_ref=s['photo_review_ref'],title=s['title'],page_count=len(s['shared_pages'])) for r,s in sources])
 def _ready_sources(self,c,basis):
  rows=c.execute("""SELECT r.payload_json,r.version,r.digest,o.object_id FROM ict_objects o JOIN ict_revisions r ON
   r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version WHERE o.kind='scan'
   AND json_extract(r.payload_json,'$.type')='paper_scan' AND json_extract(r.payload_json,'$.task_id')=?
   AND json_extract(r.payload_json,'$.class_id')=? AND json_extract(r.payload_json,'$.owner_id')=?
   AND json_extract(r.payload_json,'$.membership_version')=? AND json_extract(r.payload_json,'$.state') IN ('ready','linked')
   AND json_type(r.payload_json,'$.photo_review_ref')='object' ORDER BY o.object_id""",
   (basis['task_id'],basis['class_id'],basis['owner_id'],basis['membership_version'])).fetchall()
  return [(ArtifactRef('scan',r['object_id'],r['version'],r['digest']),json.loads(r['payload_json'])) for r in rows]
 def _paper_context(self,c,actor,scan_id,expected_ref):
  ref,p=self._teacher(c,actor,scan_id);self._expected(expected_ref,ref)
  if p['state']!='ready' or p['task_id'] is not None:raise AccessError('external_photo_paper_required',409)
  rr,review=self._review(c,p)
  return ref,p,rr,review
 def prepare_paper(self,token,scan_id,*,expected_ref,title,teaching_goal,command_id):
  request=dict(scan_id=scan_id,expected_ref=expected_ref,title=title,teaching_goal=teaching_goal)
  with self.store._connection(True) as c:
   actor=self.auth.require_in_transaction(c,token,role='teacher');sref,p=self._teacher(c,actor,scan_id)
   prior=self._prior(c,actor,command_id,'prepare_scan_paper',request)
   if prior:
    index,pref,paper=self.papers._owned(c,actor,prior['paper_id']);return dict(scan=self.scans._view(c,actor,sref,p),paper=self.papers._view(c,actor,index,pref,paper))
   sref,p,rr,review=self._paper_context(c,actor,scan_id,expected_ref)
   qs=[self.store._load(c,ArtifactRef.from_dict(x['question_snapshot'])) for x in review['items']]
   req=dict(paper_type='unit',requested_items=len(qs),total_points=sum(q['rubric']['max_score'] for q in qs),max_minutes=None,
      question_types=list(dict.fromkeys(q['question_type'] for q in qs)),allow_family_repeat=False,avoid_recent=False,target_skills=sorted({s for q in qs for s in q['skills']}))
   owner=p['owner_id'];class_id=p['class_id'];refs=[x['question_snapshot'] for x in review['items']]
  paper=self.papers.create(token,class_id=class_id,learner_id=owner,question_refs=refs,title=title,teaching_goal=teaching_goal,requirements=req,
      command_id='scan-paper-'+_hash([scan_id,command_id]),_photo_source=(self,scan_id,expected_ref))
  with self.store._connection(True) as c:
   actor=self.auth.require_in_transaction(c,token,role='teacher');ref,p=self._teacher(c,actor,scan_id)
   prior=self._prior(c,actor,command_id,'prepare_scan_paper',request)
   if prior:
    index,pref,paperp=self.papers._owned(c,actor,prior['paper_id']);return dict(scan=self.scans._view(c,actor,ref,p),paper=self.papers._view(c,actor,index,pref,paperp))
   self._expected(expected_ref,ref);p.update(prepared_paper_ref=paper['artifact_ref'],updated_at=self._now());ref=self.scans._save(c,'scan',scan_id,p)
   self._remember(c,actor,command_id,'prepare_scan_paper',request,dict(paper_id=paper['id']));return dict(scan=self.scans._view(c,actor,ref,p),paper=paper)
 def _publication(self,c,actor,scan_id,expected_ref,paper_ref,recipients):
  ref,p=self._teacher(c,actor,scan_id);self._expected(expected_ref,ref);rr,review=self._review(c,p)
  if p['state']!='ready' or p['task_id'] is not None or p.get('prepared_paper_ref')!=paper_ref.to_dict() or recipients!=[p['owner_id']]:raise AccessError('photo_publication_changed',409)
  paper=self.store._load(c,paper_ref)
  if not photo_paper_current(c,self.store,paper) or paper.get('photo_review_ref')!=rr.to_dict():raise AccessError('photo_review_changed',409)
  return dict(photo_only=True,source_scan_id=scan_id,source_scan_ref=ref.to_dict(),photo_review_ref=rr.to_dict())
 def _published(self,c,actor,scan_id,task_id,task_ref):
  _,p=self._teacher(c,actor,scan_id);p.update(task_id=task_id,task_ref=task_ref.to_dict(),external_photo_task=True,state='linked',updated_at=self._now());self.scans._save(c,'scan',scan_id,p)
 def publish(self,token,scan_id,*,expected_ref,paper_ref,deadline,command_id):
  with self.store._connection(True) as c:
   actor=self.auth.require_in_transaction(c,token,role='teacher');_,p=self._teacher(c,actor,scan_id);owner=p['owner_id']
  return self.tasks._publish(token,paper_ref=paper_ref,recipient_ids=[owner],deadline=deadline,command_id=command_id,photo_source=(self,scan_id,expected_ref))
 def _submission_context(self,c,actor,task,p,sref):
  rr,review=self._review(c,p);_,paper=self.tasks._paper(c,task);self._verify_media(c,p,review['items'])
  if p['state'] not in ('ready','linked') or p['task_id']!=task['id'] or p['class_id']!=task['class_id']:raise AccessError('photo_task_mismatch',409)
  by={str(ArtifactRef.from_dict(row['question_snapshot']).token):row for row in review['items']};mapped={}
  for number,item in self.tasks._items(paper).items():
   snapshot=paper['question_snapshots'][QuestionRef.from_dict(item['question_ref']).token];row=by.get(ArtifactRef.from_dict(snapshot).token)
   if row:mapped[number]=deepcopy(row)
  if len(mapped)!=len(review['items']):raise AccessError('photo_task_mapping_changed',409)
  return dict(scan_ref=sref.to_dict(),review_ref=rr.to_dict(),items=mapped)
 def _collect_submission(self,c,actor,task,sref,p,expected_sources=None):
  sources=self._ready_sources(c,p)
  if not any(r==sref for r,_ in sources):raise AccessError('photo_task_mismatch',409)
  actual=[dict(scan_ref=r.to_dict(),review_ref=s['photo_review_ref']) for r,s in sources]
  if expected_sources is None:
   if len(sources)!=1:raise AccessError('photo_sources_confirmation_required',409)
  else:
   if not isinstance(expected_sources,list) or not 1<=len(expected_sources)<=64 or any(not isinstance(x,dict) or set(x)!={'scan_ref','review_ref'} for x in expected_sources):raise AccessError('invalid_photo_sources')
   if sorted((_hash(x) for x in actual))!=sorted((_hash(x) for x in expected_sources)):raise AccessError('photo_sources_changed',409)
  photo=dict(items={},sources=actual)
  for source_ref,source in sources:
   if not self.scans._active(c,source) or source['teacher_id']!=task['owner_id']:raise AccessError('photo_task_mismatch',409)
   part=self._submission_context(c,actor,task,source,source_ref)
   for number,row in part['items'].items():
    if number in photo['items']:raise AccessError('photo_sources_overlap',409)
    row.update(source_scan_ref=part['scan_ref'],photo_review_ref=part['review_ref']);photo['items'][number]=row
  if self.tasks._current(c,'task',task['id'])[1].get('photo_only') and len(photo['items'])!=len(self.tasks._items(self.tasks._paper(c,task)[1])):raise AccessError('complete_photo_mapping_required',409)
  return photo,sources
 def submit(self,token,scan_id,*,task_id,expected_ref,last_event_id,command_id,expected_sources=None,expected_configuration_ref=None):
  request=dict(scan_id=scan_id,task_id=task_id,expected_ref=expected_ref,last_event_id=last_event_id)
  if expected_sources is not None:request['expected_sources']=expected_sources
  if expected_configuration_ref is not None:request['expected_configuration_ref']=expected_configuration_ref
  with self.store._connection(True) as c:
   actor=self.auth.require_in_transaction(c,token,role='student');sref,p=self.scans._access(c,actor,scan_id)
   if not self.scans._active(c,p):raise AccessError('scan_binding_inactive',404)
   task=self.tasks._task(c,task_id);recipient=self.tasks._recipient(c,actor,task)
   if not self.tasks._active_recipient(c,task,recipient) or p['task_id']!=task_id:raise AccessError('photo_task_mismatch',409)
   prior=self._prior(c,actor,command_id,'submit_photo_task',request)
   if prior:return prior
   self._expected(expected_ref,sref);photo,sources=self._collect_submission(c,actor,task,sref,p,expected_sources)
   result=self.tasks._submit_in_transaction(c,actor,task,recipient,last_event_id,photo=photo,expected_configuration_ref=expected_configuration_ref)
   for _,source in sources:
    source.update(state='submitted',submission_ref=result['submission_ref'],updated_at=self._now());self.scans._save(c,'scan',source['id'],source)
   self._remember(c,actor,command_id,'submit_photo_task',request,result);return result
