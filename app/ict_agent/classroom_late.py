"""Immutable late intake and narrowly authorized canonical teacher incorporation."""
from copy import deepcopy
import json,uuid
from .identity import AccessError,audit
from .models import ArtifactRef,QuestionRef,identifier
from .store import _hash,_json,_embedded_refs
from .tasks import _answer_event_input
from .scan_context import online_independence_context
from .help_exposure import append_help_context


class ClassroomLate:
    def bind_scan_work(self,work):
        if (work.tasks is not self.tasks or work.scans.tasks is not self.tasks or work.scans.store is not self.store
                or work.scans.auth is not self.auth or work.scans.clock is not self.clock
                or work.grading.store is not self.store or work.grading.auth is not self.auth
                or work.grading.tasks is not self.tasks or work.grading.clock is not self.clock):
            raise ValueError('classroom_photo_context_mismatch')
        self.scan_work=work

    def _scan_work(self):
        work=getattr(self,'scan_work',None)
        if work is None:raise AccessError('classroom_photo_service_unavailable',503)
        return work

    def can_stage_photo(self,c,task,recipient):
        _,p=self._session_for_task(c,task)
        return p['state'] in ('open','paused','closed') and self.tasks._active_recipient(c,task,recipient)

    def _late_id(self,task_id,student_id,client_event_id):return 'late-'+_hash([task_id,student_id,client_event_id])

    def _existing_late(self,c,oid):
        row=c.execute("SELECT 1 FROM ict_objects WHERE kind='run' AND object_id=?",(oid,)).fetchone()
        return self._current(c,'run',oid) if row else None

    def require_new_event_identity(self,c,task_id,student_id,client_event_id):
        if self._existing_late(c,self._late_id(task_id,student_id,client_event_id)) is not None:raise AccessError('classroom_late_event_requires_review',409)

    def _source_task(self,c,session_id,configuration_ref,student_id):
        try:ref=ArtifactRef.from_dict(configuration_ref)
        except (ValueError,TypeError):raise AccessError('invalid_classroom_configuration') from None
        if ref.kind!='classroom_session' or ref.id!=session_id:raise AccessError('invalid_classroom_configuration')
        source=self.store._load(c,ref);fallback=None
        if source.get('type')!='classroom_session' or source.get('id')!=session_id:raise AccessError('invalid_classroom_configuration')
        for task,_,_ in reversed(self._cohort_tasks(c,source)):
            recipient=c.execute('SELECT * FROM ict_task_recipients WHERE task_id=? AND student_id=?',(task['id'],student_id)).fetchone()
            if recipient is not None:
                if self.tasks._active_recipient(c,task,recipient):return ref,source,task,recipient
                if fallback is None:fallback=(ref,source,task,recipient)
        if fallback:return fallback
        raise AccessError('not_found',404)

    def _item_event(self,c,task_id,student_id,item):
        return c.execute("SELECT * FROM ict_answer_events WHERE task_id=? AND student_id=? AND item_id=? AND action='save' ORDER BY rowid DESC LIMIT 1",(task_id,student_id,item)).fetchone()

    def _arrival(self,c,task,recipient,source_ref,source,now):
        current,p=self._session_for_task(c,task)
        reason=('deadline_elapsed' if now>=p['deadline'] else 'paused' if p['state']=='paused' else 'closed' if p['state']=='closed'
            else 'stale_configuration' if current!=source_ref else 'already_submitted' if self.tasks._submission(c,task['id'],recipient['student_id']) else 'teacher_review_requested')
        return reason,now>=source['deadline'],current

    def _save_arrival(self,c,actor,session_id,source_ref,source,task,recipient,request,*,kind,item_numbers,extra,arrived_at):
        if not self.tasks._active_recipient(c,task,recipient):raise AccessError('student_binding_inactive',404)
        oid=self._late_id(task['id'],actor.id,request['client_event_id']);reason,elapsed,observed=self._arrival(c,task,recipient,source_ref,source,arrived_at)
        task_ref,_=self.tasks._current(c,'task',task['id']);anchors={}
        for number in item_numbers:
            row=self._item_event(c,task['id'],actor.id,number);anchors[number]=row['id'] if row else None
        payload=dict(type='classroom_late_arrival',kind=kind,session_id=session_id,task_ref=task_ref.to_dict(),owner_id=actor.id,
            teacher_id=task['owner_id'],class_id=task['class_id'],membership_version=recipient['membership_version'],
            configuration_ref=source_ref.to_dict(),received_at=arrived_at,observed_configuration_ref=observed.to_dict(),observed_at=self._now(),request=deepcopy(request),item_anchors=anchors,
            task_last_event_id=self.tasks._last_event(c,task['id'],actor.id),arrival_reason=reason,arrived_after_source_deadline=elapsed,**extra)
        ref=self.store._insert(c,'run',oid,payload,tuple(_embedded_refs(payload)))
        audit(c,actor.id,'classroom_late_received',self._now(),class_id=task['class_id'],target_id=oid)
        return self._late_view(c,actor,ref,payload)

    def receive_late(self,token,session_id,*,item_id,answer,response_kind,configuration_ref,client_event_id):
        arrived_at=self._now()
        answer=_answer_event_input(item_id,answer,response_kind,client_event_id)
        request=dict(kind='text',item_id=item_id,answer=answer,response_kind=response_kind,configuration_ref=configuration_ref,client_event_id=client_event_id)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='student');source_ref,source,task,recipient=self._source_task(c,session_id,configuration_ref,actor.id)
            prior=self.tasks._saved_event_receipt(c,task['id'],actor.id,item_id,answer,response_kind,client_event_id,configuration_ref)
            if prior:return dict(status='already_saved',late_ref=None,event_ack=prior)
            old=self._existing_late(c,self._late_id(task['id'],actor.id,client_event_id))
            if old:
                if old[1].get('request')!=request:raise AccessError('answer_event_conflict',409)
                return self._late_view(c,actor,*old)
            _,paper=self.tasks._paper(c,task)
            if item_id not in self.tasks._items(paper):raise AccessError('item_not_in_task')
            return self._save_arrival(c,actor,session_id,source_ref,source,task,recipient,request,kind='text',item_numbers=[item_id],extra=dict(item_id=item_id,answer=answer,response_kind=response_kind),arrived_at=arrived_at)

    def _photo_context(self,c,actor,task,scan_id,expected_ref,expected_sources,*,subject_id):
        work=self._scan_work();ref,p=work.scans._access(c,actor,scan_id)
        self._expected(expected_ref,ref)
        if not work.scans._active(c,p) or p['task_id']!=task['id'] or p['owner_id']!=subject_id:
            raise AccessError('photo_task_mismatch',409)
        photo,sources=work._collect_submission(c,actor,task,ref,p,expected_sources)
        return photo,sources

    def receive_late_photo(self,token,session_id,*,scan_id,expected_ref,configuration_ref,client_event_id,expected_sources=None):
        arrived_at=self._now()
        try:identifier(client_event_id)
        except ValueError:raise AccessError('invalid_answer_event') from None
        request=dict(kind='photo',scan_id=scan_id,expected_ref=expected_ref,configuration_ref=configuration_ref,client_event_id=client_event_id,expected_sources=expected_sources)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='student');source_ref,source,task,recipient=self._source_task(c,session_id,configuration_ref,actor.id)
            old=self._existing_late(c,self._late_id(task['id'],actor.id,client_event_id))
            if old:
                if old[1].get('request')!=request:raise AccessError('answer_event_conflict',409)
                return self._late_view(c,actor,*old)
            photo,_=self._photo_context(c,actor,task,scan_id,expected_ref,expected_sources,subject_id=actor.id)
            return self._save_arrival(c,actor,session_id,source_ref,source,task,recipient,request,kind='photo',item_numbers=sorted(photo['items']),
                extra=dict(scan_id=scan_id,scan_ref=expected_ref,photo_sources=photo['sources']),arrived_at=arrived_at)

    def _load_late(self,c,raw):
        try:ref=ArtifactRef.from_dict(raw)
        except (ValueError,TypeError):raise AccessError('invalid_late_reference') from None
        if ref.kind!='run':raise AccessError('invalid_late_reference')
        p=self.store._load(c,ref)
        required={'type','kind','session_id','task_ref','owner_id','teacher_id','class_id','membership_version','configuration_ref','received_at','request','item_anchors','task_last_event_id','arrival_reason','arrived_after_source_deadline'}
        if not required<=set(p) or p['type']!='classroom_late_arrival' or p['kind'] not in ('text','photo'):raise AccessError('not_found',404)
        return ref,p

    def _late_access(self,c,actor,session_id,raw):
        ref,late=self._load_late(c,raw)
        if late['session_id']!=session_id:raise AccessError('not_found',404)
        _,p=self._current(c,'classroom_session',session_id)
        task=next((t for t,r,_ in self._cohort_tasks(c,p) if r.to_dict()==late['task_ref']),None)
        if task is None:raise AccessError('classroom_late_context_changed',409)
        recipient=c.execute('SELECT * FROM ict_task_recipients WHERE task_id=? AND student_id=?',(task['id'],late['owner_id'])).fetchone()
        if (recipient is None or recipient['membership_version']!=late['membership_version'] or late['teacher_id']!=task['owner_id'] or late['class_id']!=task['class_id']):
            raise AccessError('classroom_late_context_changed',409)
        try:source_ref=ArtifactRef.from_dict(late['configuration_ref'])
        except (ValueError,TypeError):raise AccessError('classroom_late_context_changed',409) from None
        if source_ref.kind!='classroom_session' or source_ref.id!=session_id:raise AccessError('classroom_late_context_changed',409)
        source=self.store._load(c,source_ref)
        if not any(r.to_dict()==late['task_ref'] for _,r,_ in self._cohort_tasks(c,source)):raise AccessError('classroom_late_context_changed',409)
        if actor.role=='teacher':
            self.tasks._teacher(c,actor,task)
            if not self.tasks._active_recipient(c,task,recipient):raise AccessError('student_binding_inactive',404)
        elif actor.id!=late['owner_id']:raise AccessError('not_found',404)
        return ref,late,task,recipient

    def _resolution(self,c,ref,late):
        rows=c.execute('''SELECT submission_kind,submission_id,submission_version,submission_digest FROM ict_task_submissions
            WHERE task_id=? AND student_id=? ORDER BY submission_version DESC''',(late['task_ref']['id'],late['owner_id'])).fetchall()
        for row in rows:
            sr=ArtifactRef(*tuple(row));sub=self.store._load(c,sr)
            if sub.get('late_arrival_ref')==ref.to_dict():
                rr=ArtifactRef.from_dict(sub['late_acceptance_ref']);review=self.store._load(c,rr)
                if review.get('type')!='classroom_late_acceptance' or review.get('late_ref')!=ref.to_dict() or review.get('teacher_id')!=late['teacher_id']:
                    raise AccessError('classroom_late_context_changed',409)
                return 'accepted',sr,rr,review
            if late['kind']=='photo' and sub.get('configuration_ref'):
                cfg=self.store._load(c,ArtifactRef.from_dict(sub['configuration_ref']));source=self.store._load(c,ArtifactRef.from_dict(late['configuration_ref']))
                pairs=[]
                for raw in sub['attempt_refs']:
                    a=self.store._load(c,ArtifactRef.from_dict(raw))
                    if a.get('answer_origin')=='paper_scan':
                        pair=dict(scan_ref=a['source_scan_ref'],review_ref=a['photo_review_ref'])
                        if pair not in pairs:pairs.append(pair)
                if cfg['window_number']>source['window_number'] and sorted(map(_hash,pairs))==sorted(map(_hash,late['photo_sources'])):
                    return 'submitted_in_new_window',sr,None,None
        return 'pending',None,None,None

    def _late_view(self,c,actor,ref,late):
        status,sr,rr,review=self._resolution(c,ref,late)
        result=dict(late_ref=ref.to_dict(),status=status,kind=late['kind'],session_id=late['session_id'],task_id=late['task_ref']['id'],student_id=late['owner_id'],
            configuration_ref=deepcopy(late['configuration_ref']),received_at=late['received_at'],arrival_reason=late['arrival_reason'],
            arrived_after_source_deadline=late['arrived_after_source_deadline'],last_event_id=late['task_last_event_id'],
            current_last_event_id=self.tasks._last_event(c,late['task_ref']['id'],late['owner_id']),submission_ref=sr.to_dict() if sr else None,
            acceptance_ref=rr.to_dict() if rr else None)
        for key in ('item_id','answer','response_kind','scan_id','photo_sources'):
            if key in late:result[key]=deepcopy(late[key])
        if review:
            result.update(accepted_at=review['accepted_at'],accepted_by=review['teacher_id'])
            if actor.role=='teacher':result['acceptance_reason']=review['reason']
        return result

    def get_late(self,token,session_id,late_ref):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token);ref,p,_,_=self._late_access(c,actor,session_id,late_ref)
            return self._late_view(c,actor,ref,p)

    def list_late(self,token,session_id):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token);_,p=self._current(c,'classroom_session',session_id)
            if actor.role=='teacher':self._owned_session(c,actor,session_id)
            elif not any(c.execute('SELECT 1 FROM ict_task_recipients WHERE task_id=? AND student_id=?',(task['id'],actor.id)).fetchone()
                    for task,_,_ in self._cohort_tasks(c,p)):raise AccessError('not_found',404)
            rows=c.execute("""SELECT r.version,r.digest,o.object_id FROM ict_objects o JOIN ict_revisions r
                ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version WHERE o.kind='run'
                AND json_extract(r.payload_json,'$.type')='classroom_late_arrival' AND json_extract(r.payload_json,'$.session_id')=? ORDER BY o.object_id""",(session_id,)).fetchall()
            result=[]
            for row in rows:
                ref=ArtifactRef('run',row['object_id'],row['version'],row['digest']);late=self.store._load(c,ref)
                if actor.role=='student' and late['owner_id']!=actor.id:continue
                try:self._late_access(c,actor,session_id,ref.to_dict())
                except AccessError as e:
                    if e.code=='student_binding_inactive':continue
                    raise
                result.append(self._late_view(c,actor,ref,late))
            return result

    def _check_late_conflicts(self,c,late):
        for number,anchor in late['item_anchors'].items():
            current=self._item_event(c,late['task_ref']['id'],late['owner_id'],number)
            if (current['id'] if current else None)!=anchor:raise AccessError('late_conflicts_with_newer_answer',409)
            if current:
                cfg=json.loads(current['payload_json']).get('configuration_ref')
                if cfg and cfg['id']==late['configuration_ref']['id'] and cfg['version']>late['configuration_ref']['version']:
                    raise AccessError('late_conflicts_with_newer_answer',409)

    def _accepted_result(self,c,sr,rr,review):
        row=c.execute('SELECT * FROM ict_answer_events WHERE id=?',(review['event_id'],)).fetchone() if review['event_id'] else None
        return dict(status='accepted',submission_ref=sr.to_dict(),acceptance_ref=rr.to_dict(),event_ack=self.tasks._event_receipt(row) if row else None)

    def accept_late(self,token,session_id,late_ref,*,expected_ref,expected_last_event_id,reason,command_id):
        reason=self._change_reason(reason)
        if expected_last_event_id is not None and not isinstance(expected_last_event_id,str):raise AccessError('invalid_answer_cutoff')
        request=dict(id=session_id,late_ref=late_ref,expected_ref=expected_ref,expected_last_event_id=expected_last_event_id,reason=reason)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');current,p=self._owned_session(c,actor,session_id)
            ref,late,task,recipient=self._late_access(c,actor,session_id,late_ref)
            prior=self._prior(c,actor,command_id,'classroom_accept_late',request)
            if prior:return prior
            self._expected(expected_ref,current)
            status,sr,rr,review=self._resolution(c,ref,late)
            if sr:
                result=self._accepted_result(c,sr,rr,review) if rr else dict(status=status,submission_ref=sr.to_dict(),acceptance_ref=None,event_ack=None)
                self._remember(c,actor,command_id,'classroom_accept_late',request,result);audit(c,actor.id,'classroom_late_accept_noop',self._now(),class_id=task['class_id'],target_id=ref.id)
                return result
            if expected_last_event_id!=self.tasks._last_event(c,task['id'],late['owner_id']):raise AccessError('late_answer_cutoff_changed',409)
            self._check_late_conflicts(c,late);photo=None;sources=[]
            if late['kind']=='photo':photo,sources=self._photo_context(c,actor,task,late['scan_id'],late['scan_ref'],late['photo_sources'],subject_id=late['owner_id'])
            event_id=uuid.uuid4().hex if late['kind']=='text' else None
            review=dict(type='classroom_late_acceptance',late_ref=ref.to_dict(),session_id=session_id,task_ref=late['task_ref'],learner_id=late['owner_id'],
                teacher_id=actor.id,configuration_ref=current.to_dict(),source_configuration_ref=late['configuration_ref'],received_at=late['received_at'],
                accepted_at=self._now(),reason=reason,expected_last_event_id=expected_last_event_id,event_id=event_id,item_numbers=sorted(late['item_anchors']),kind=late['kind'])
            rr=self.store._insert(c,'review',ref.id+'-acceptance',review,tuple(_embedded_refs(review)))
            if event_id:
                if c.execute('SELECT COUNT(*) FROM ict_answer_events WHERE task_id=? AND student_id=?',(task['id'],late['owner_id'])).fetchone()[0]>=10000:raise AccessError('task_answer_event_limit',429)
                _,paper=self.tasks._paper(c,task);item=self.tasks._items(paper)[late['item_id']];snapshot=ArtifactRef.from_dict(paper['question_snapshots'][QuestionRef.from_dict(item['question_ref']).token])
                context=online_independence_context(c,self.store,task,recipient,snapshot);context=self.independence_context(c,task,recipient,snapshot,context)
                context=append_help_context(c,self.store,task,recipient,snapshot,context,now=review['accepted_at'])
                payload=dict(answer=late['answer'],response_kind=late['response_kind'],configuration_ref=current.to_dict(),client_configuration_ref=late['configuration_ref'],
                    independence_context=context,late_arrival_ref=ref.to_dict(),late_acceptance_ref=rr.to_dict(),late_received_at=late['received_at'])
                c.execute('INSERT INTO ict_answer_events VALUES(?,?,?,?,?,?,?,?)',(event_id,task['id'],late['owner_id'],late['item_id'],'save',late['request']['client_event_id'],_json(payload),review['accepted_at']))
            last=event_id or expected_last_event_id
            submitted=self.tasks._submit_in_transaction(c,actor,task,recipient,last,photo=photo,expected_configuration_ref=current.to_dict(),classroom_acceptance_ref=rr.to_dict())
            for _,source in sources:
                source.update(state='submitted',submission_ref=submitted['submission_ref'],updated_at=self._now());self._scan_work().scans._save(c,'scan',source['id'],source)
            result=self._accepted_result(c,ArtifactRef.from_dict(submitted['submission_ref']),rr,review)
            self._remember(c,actor,command_id,'classroom_accept_late',request,result)
            audit(c,actor.id,'classroom_late_accepted',self._now(),class_id=task['class_id'],target_id=ref.id)
            return result

    def authorize_late_submission(self,c,actor,task,recipient,raw,*,expected_configuration_ref,last_event_id,photo):
        try:rr=ArtifactRef.from_dict(raw)
        except (ValueError,TypeError):raise AccessError('invalid_late_acceptance') from None
        if rr.kind!='review' or actor.role!='teacher':raise AccessError('invalid_late_acceptance',409)
        review=self.store._load(c,rr)
        if review.get('type')!='classroom_late_acceptance' or review.get('teacher_id')!=actor.id or review.get('learner_id')!=recipient['student_id']:
            raise AccessError('invalid_late_acceptance',409)
        ref,late,actual_task,actual_recipient=self._late_access(c,actor,review['session_id'],review['late_ref'])
        current,_=self._session_for_task(c,task)
        if (actual_task['id']!=task['id'] or review['task_ref']!=late['task_ref'] or review['configuration_ref']!=current.to_dict()
                or expected_configuration_ref!=current.to_dict() or not late['received_at']<=review['accepted_at']<=self._now()
                or review['kind']!=late['kind'] or review['source_configuration_ref']!=late['configuration_ref']
                or review['item_numbers']!=sorted(late['item_anchors']) or rr.id!=ref.id+'-acceptance' or rr.version!=1):raise AccessError('invalid_late_acceptance',409)
        if self._resolution(c,ref,late)[1] is not None:raise AccessError('late_acceptance_already_applied',409)
        if review['kind']=='text':
            row=c.execute('SELECT * FROM ict_answer_events WHERE id=? AND task_id=? AND student_id=?',(review['event_id'],task['id'],recipient['student_id'])).fetchone()
            payload=json.loads(row['payload_json']) if row else {}
            if (photo is not None or row is None or row['item_id']!=late['item_id'] or last_event_id!=review['event_id']
                    or payload.get('late_acceptance_ref')!=rr.to_dict() or payload.get('late_arrival_ref')!=ref.to_dict()
                    or payload.get('answer')!=late['answer'] or payload.get('configuration_ref')!=current.to_dict()
                    or payload.get('response_kind')!=late['response_kind'] or payload.get('client_configuration_ref')!=late['configuration_ref']
                    or row['client_event_id']!=late['request']['client_event_id'] or row['created']!=review['accepted_at']):raise AccessError('invalid_late_acceptance',409)
        else:
            actual,_=self._photo_context(c,actor,task,late['scan_id'],late['scan_ref'],late['photo_sources'],subject_id=recipient['student_id'])
            if photo!=actual or last_event_id!=review['expected_last_event_id']:raise AccessError('invalid_late_acceptance',409)
        return current
