"""Canonical academic capture in its write transaction; retryable points projection."""
from .identity import AccessError,audit
from .models import ArtifactRef
from .scan_context import current_photo_item,current_ref,photo_review_valid

class PointsSources:
    def _academic_context(self,c,task_id,student_id):
        task=c.execute('SELECT * FROM ict_tasks WHERE id=?',(task_id,)).fetchone()
        recipient=c.execute('SELECT * FROM ict_task_recipients WHERE task_id=? AND student_id=?',(task_id,student_id)).fetchone()
        sub=c.execute('SELECT submission_kind,submission_id,submission_version,submission_digest FROM ict_task_submissions WHERE task_id=? AND student_id=? ORDER BY submission_version DESC LIMIT 1',(task_id,student_id)).fetchone()
        if task is None or recipient is None or sub is None:raise AccessError('points_actual_submission_required',409)
        sr=ArtifactRef(*tuple(sub));submission=self.store._load(c,sr)
        if submission.get('learner_id')!=student_id or submission.get('source')!='teacher_task' or submission['task_ref']['id']!=task_id:raise AccessError('points_submission_context_invalid',409)
        cl=c.execute('SELECT * FROM ict_classes WHERE id=?',(task['class_id'],)).fetchone();member=self._target(c,cl,student_id)
        if member['version']!=recipient['membership_version']:raise AccessError('points_source_binding_invalid',409)
        return task,recipient,sr,submission,cl

    def capture_task_sources(self,c,task_id,student_id):
        """Internal only. Call after canonical task/grade/photo mutation, same c."""
        if self.manual_only:return []
        task,recipient,sr,submission,cl=self._academic_context(c,task_id,student_id);self._policy(c,cl)
        paper=self.store._load(c,ArtifactRef.from_dict(submission['paper_ref']))
        expected={q['number'] for section in paper['student_paper']['sections'] for q in section['items']}
        attempts=[self.store._load(c,ArtifactRef.from_dict(raw)) for raw in submission['attempt_refs']]
        complete=bool(expected) and {a['number'] for a in attempts}==expected;photo_refs=[];has_photo=False;photo_confirmed=True
        for a in attempts:
            events=a.get('events',[])
            declared=bool(a.get('final_response_kind')=='declared_unknown' and a.get('final_answer') is None and events
                and events[-1].get('response_kind')=='declared_unknown' and events[-1].get('answer') is None)
            if a.get('answer_origin')=='paper_scan':
                has_photo=True;found=current_photo_item(c,self.store,a)
                if not found:complete=False;photo_confirmed=False;continue
                rr,item=found;review=self.store._load(c,rr)
                if (review['actor_id']!=task['owner_id'] or review['class_id']!=task['class_id'] or review['membership_version']!=recipient['membership_version']):raise AccessError('points_photo_context_invalid',409)
                photo_refs.append(rr)
                if (item['answer_state']!='readable' and not (item['answer_state']=='blank' and declared)) or not item['answer_regions']:complete=False
            else:
                value=a.get('final_answer')
                if not (declared or isinstance(value,str) and bool(value.strip()) or isinstance(value,list) and bool(value) and all(isinstance(v,str) and v.strip() for v in value)):complete=False
        release=c.execute('SELECT grading_kind,grading_id,grading_version,grading_digest,released FROM ict_feedback_releases WHERE task_id=? AND student_id=? ORDER BY release_version DESC LIMIT 1',(task_id,student_id)).fetchone()
        public=False;grade_ref=None;grade=None
        if release:
            candidate=ArtifactRef(*tuple(release)[:4]);current=current_ref(c,'grading',candidate.id);p=self.store._load(c,candidate)
            if current==candidate and p.get('submission_ref')==sr.to_dict() and p.get('feedback_released') is True and all(photo_review_valid(c,self.store,self.store._load(c,ArtifactRef.from_dict(r['grading_ref']))) for r in p['items']):public=True;grade_ref=candidate;grade=p
        facts=dict(full_unit=complete,feedback_public=public,has_learning_refs=True)
        if has_photo and photo_confirmed:facts['teacher_confirmed']=True
        if public and grade.get('confirmed') is True and all(r['score'] is not None for r in grade['items']):
            facts.update(teacher_confirmed=True,correct_count=sum(r['score']==r['max_score'] for r in grade['items']),graded_count=len(grade['items']))
            if grade['score'] is not None and grade['max_score']>0:facts['score_ratio']=grade['score']/grade['max_score']
        bases=tuple(dict.fromkeys([sr,*photo_refs,*([grade_ref] if grade_ref else [])]));base_key='teacher-task:'+task_id+':'+student_id+':'+str(recipient['membership_version'])
        # A submission revision updates the same semantic milestone, not its
        # identity/time or applicable rule snapshot. Latest work remains in
        # basis_refs with its own immutable, actual submitted_at timestamp.
        first_submission=c.execute('''SELECT submission_kind,submission_id,submission_version,submission_digest
            FROM ict_task_submissions WHERE task_id=? AND student_id=? ORDER BY submission_version LIMIT 1''',(task_id,student_id)).fetchone()
        milestone_at=self.store._load(c,ArtifactRef(*tuple(first_submission)))['submitted_at']
        result=[]
        for kind,qualified in [('task_submitted',True),('unit_completed',complete)]:
            result.append(self._capture_source(c,class_id=task['class_id'],teacher_id=task['owner_id'],student_id=student_id,membership_version=recipient['membership_version'],
                source_key=base_key+':'+kind,source_type=kind,occurred_at=milestone_at,facts=facts,available_fields=list(facts),basis_refs=bases,valid=qualified,task_id=task_id))
        # Disclosure is one semantic milestone, not one award per grade version.
        # Private drafts after publication withdraw current qualification without
        # fingerprinting the private grade ref/value anywhere in point artifacts.
        if release:
            first=c.execute('SELECT MIN(released) FROM ict_feedback_releases WHERE task_id=? AND student_id=?',(task_id,student_id)).fetchone()[0]
            result.append(self._capture_source(c,class_id=task['class_id'],teacher_id=task['owner_id'],student_id=student_id,membership_version=recipient['membership_version'],
                source_key=base_key+':feedback_released',source_type='feedback_released',occurred_at=first,facts=facts,available_fields=list(facts),basis_refs=bases,valid=public,task_id=task_id))
        return result

    def _processing_status(self,c,sref,source,status):
        oid='processing-'+sref.id;exists=c.execute("SELECT 1 FROM ict_objects WHERE kind='point_evaluation' AND object_id=?",(oid,)).fetchone()
        previous=self._current(c,'point_evaluation',oid)[1] if exists else None
        if status=='updated' and (not previous or previous['status']=='updated' and previous['source_ref']==sref.to_dict()):return
        p=dict(type='point_evaluation',purpose='source_processing',class_id=source['class_id'],source_ref=sref.to_dict(),status=status,
            reason_code='point_projection_pending' if status=='pending' else 'point_projection_recovered',recorded_at=self._now())
        if previous!=p:self._point_save(c,'point_evaluation',oid,p)

    def _drain_sources(self,c,cid,*,student_id=None,task_id=None):
        if self.manual_only:return dict(processed=0)
        rows=[(r,p) for r,p in self._objects(c,'point_source',cid) if (student_id is None or p['student_id']==student_id) and (task_id is None or p.get('task_id')==task_id) and self._source_context_valid(c,p)]
        rows.sort(key=lambda x:(x[1]['occurred_at'],x[1].get('source_sequence',2**53-1),x[0].id));failed_students=set();pending=0
        for sr,source in rows:
            if source['student_id'] in failed_students:pending+=1;continue
            c.execute('SAVEPOINT point_source_projection')
            try:
                self._evaluate_source(c,sr,source);self._rebalance_claims(c,cid);self._processing_status(c,sr,source,'updated')
                c.execute('RELEASE point_source_projection')
            except Exception:
                c.execute('ROLLBACK TO point_source_projection');c.execute('RELEASE point_source_projection')
                self._processing_status(c,sr,source,'pending');failed_students.add(source['student_id']);pending+=1
                audit(c,None,'point_projection_pending',self._now(),class_id=cid,target_id=sr.id)
        return dict(processed=len(rows),**({'pending':pending} if pending else {}))

    def project_task(self,token,task_id,student_id):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token);task=c.execute('SELECT * FROM ict_tasks WHERE id=?',(task_id,)).fetchone()
            if task is None:raise AccessError('not_found',404)
            self._class(c,actor,task['class_id'],active=True)
            if actor.role=='student' and actor.id!=student_id:raise AccessError('not_found',404)
            return self._drain_sources(c,task['class_id'],student_id=student_id)

    def _drain_account(self,c,cid,sid):
        cl=c.execute('SELECT * FROM ict_classes WHERE id=?',(cid,)).fetchone();m=c.execute('SELECT * FROM ict_memberships WHERE class_id=? AND student_id=?',(cid,sid)).fetchone()
        if cl and cl['status']=='active' and m and m['state']=='active':self._drain_sources(c,cid,student_id=sid)
