"""Associated frozen cohorts and explicit child practice, never rewritten tasks."""
from copy import deepcopy
import uuid
from .classroom_common import classroom_recipients
from .identity import AccessError,audit
from .models import ArtifactRef


class ClassroomCohorts:
    def _cohort_tasks(self,c,p):
        if p['task_id'] is None:return []
        entries=p.get('cohorts',[dict(task_id=p['task_id'],task_ref=p['task_ref'])]);seen=set();result=[]
        if not isinstance(entries,list) or not entries:raise AccessError('classroom_cohort_context_changed',409)
        for entry in entries:
            if not isinstance(entry,dict) or set(entry)!={'task_id','task_ref'}:raise AccessError('classroom_cohort_context_changed',409)
            try:ref=ArtifactRef.from_dict(entry['task_ref'])
            except (ValueError,TypeError):raise AccessError('classroom_cohort_context_changed',409) from None
            if ref.kind!='task' or ref.id!=entry['task_id'] or ref.id in seen:raise AccessError('classroom_cohort_context_changed',409)
            seen.add(ref.id);task=self.tasks._task(c,ref.id);actual,receipt=self.tasks._current(c,'task',ref.id)
            if (actual!=ref or receipt.get('assignment_kind')!='in_class' or receipt.get('classroom_session_id')!=p['id']
                    or task['owner_id']!=p['owner_id'] or task['class_id']!=p['class_id']
                    or receipt['owner_id']!=p['owner_id'] or receipt['class_id']!=p['class_id'] or receipt['paper_ref']!=p['paper_ref']
                    or receipt['paper_ref']!=ArtifactRef(task['paper_kind'],task['paper_id'],task['paper_version'],task['paper_digest']).to_dict()
                    or receipt['published_at']!=task['published']):
                raise AccessError('classroom_cohort_context_changed',409)
            recipients=[dict(row) for row in c.execute('SELECT student_id,membership_version FROM ict_task_recipients WHERE task_id=? ORDER BY student_id',(task['id'],))]
            if recipients!=receipt['recipients']:raise AccessError('classroom_cohort_context_changed',409)
            result.append((task,ref,receipt))
        if not any(ref.to_dict()==p['task_ref'] and task['id']==p['task_id'] for task,ref,_ in result):raise AccessError('classroom_cohort_context_changed',409)
        return result

    def _set_cohort_status(self,c,p,status,*,deadline=None):
        for task,_,_ in self._cohort_tasks(c,p):
            if deadline is None:c.execute('UPDATE ict_tasks SET status=? WHERE id=?',(status,task['id']))
            else:c.execute('UPDATE ict_tasks SET status=?,deadline=? WHERE id=?',(status,deadline,task['id']))

    def _has_public_feedback(self,c,p):
        return any(c.execute('SELECT 1 FROM ict_feedback_releases WHERE task_id=? LIMIT 1',(task['id'],)).fetchone()
            for task,_,_ in self._cohort_tasks(c,p))

    def add_recipients(self,token,session_id,*,expected_ref,recipient_ids,reason,command_id):
        ids=classroom_recipients(recipient_ids);reason=self._change_reason(reason)
        request=dict(id=session_id,expected_ref=expected_ref,recipient_ids=ids,reason=reason)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');ref,p=self._owned_session(c,actor,session_id)
            if self._prior(c,actor,command_id,'classroom_supplement',request):return self._teacher_view(ref,p)
            self._expected(expected_ref,ref)
            if p['task_id'] is None or p['state']!='open' or self._now()>=p['deadline']:raise AccessError('classroom_not_open_for_supplement',409)
            cohorts=self._cohort_tasks(c,p);bindings=self._snapshot_recipients(c,p['class_id'],ids)
            existing={(r['student_id'],r['membership_version']) for _,_,receipt in cohorts for r in receipt['recipients']}
            if any((r['student_id'],r['membership_version']) in existing for r in bindings):raise AccessError('classroom_recipient_already_assigned',409)
            origin=cohorts[0];now=self._now()
            extra=dict(assignment_kind='in_class',classroom_session_id=session_id,classroom_preparation_ref=p['root_session_ref'],classroom_supplement_ref=ref.to_dict())
            task_ref=self.tasks._create_in_transaction(c,actor,paper_ref=ArtifactRef.from_dict(p['paper_ref']),
                approval_ref=ArtifactRef.from_dict(origin[2]['approval_ref']),class_id=p['class_id'],recipient_ids=ids,
                deadline=p['deadline'],extra=extra,now=now,origin_task_ref=origin[1])
            p.update(cohorts=[dict(task_id=t['id'],task_ref=r.to_dict()) for t,r,_ in cohorts]+[dict(task_id=task_ref.id,task_ref=task_ref.to_dict())],
                updated_at=now,supersedes_version=ref.version,change_reason=reason)
            saved=self._save_session(c,session_id,p)
            self._remember(c,actor,command_id,'classroom_supplement',request,dict(id=session_id))
            audit(c,actor.id,'classroom_recipients_supplemented',now,class_id=p['class_id'],target_id=session_id)
            return self._teacher_view(saved,p)

    def _new_practice(self,c,actor,ref,p,config,request,command_id):
        cohorts=self._cohort_tasks(c,p);eligible=set()
        for task,_,receipt in cohorts:
            for recipient in receipt['recipients']:
                enabled=c.execute("SELECT 1 FROM ict_accounts WHERE id=? AND role='student' AND disabled=0",(recipient['student_id'],)).fetchone()
                if enabled and self.tasks._active_recipient(c,task,recipient):eligible.add(recipient['student_id'])
        if not eligible:raise AccessError('classroom_no_current_practice_recipients',409)
        now=self._now();oid=uuid.uuid4().hex;recipients=self._snapshot_recipients(c,p['class_id'],sorted(eligible))
        child=dict(type='classroom_session',classroom_schema=1,id=oid,owner_id=actor.id,class_id=p['class_id'],scope_id=p['scope_id'],
            state='draft',paper_ref=deepcopy(p['paper_ref']),recipients=recipients,settings=deepcopy(config),task_id=None,
            created_at=now,updated_at=now,root_session_ref=None,supersedes_version=None,change_reason=request['reason'],
            origin_session_ref=ref.to_dict(),origin_task_refs=[r.to_dict() for _,r,_ in cohorts],
            activity_root_id=p.get('activity_root_id',p['id']),practice_generation=p.get('practice_generation',0)+1)
        draft=self._save_session(c,oid,child);origin=cohorts[0]
        extra=dict(assignment_kind='in_class',classroom_session_id=oid,classroom_preparation_ref=draft.to_dict())
        ids=sorted(eligible);task_refs=[];limit=self.tasks.RECIPIENT_LIMIT
        for offset in range(0,len(ids),limit):
            task_refs.append(self.tasks._create_in_transaction(c,actor,paper_ref=ArtifactRef.from_dict(p['paper_ref']),
                approval_ref=ArtifactRef.from_dict(origin[2]['approval_ref']),class_id=p['class_id'],recipient_ids=ids[offset:offset+limit],
                deadline=now+config['duration_seconds'],extra=extra,now=now,origin_task_ref=origin[1]))
        primary=task_refs[0]
        self._published(c,actor,oid,draft.to_dict(),primary.id,primary,now,now+config['duration_seconds'],cohort_refs=task_refs)
        child_ref,child=self._owned_session(c,actor,oid)
        self._set_cohort_status(c,p,'closed')
        p.update(state='closed',practice_sessions=[*p.get('practice_sessions',[]),child_ref.to_dict()],updated_at=now,
            supersedes_version=ref.version,change_reason=request['reason'])
        self._save_session(c,p['id'],p)
        self._remember(c,actor,command_id,'classroom_reopen',request,dict(id=oid))
        audit(c,actor.id,'classroom_practice_created',now,class_id=p['class_id'],target_id=oid)
        return self._teacher_view(child_ref,child)

    def _feedback_contacts(self,c,task,task_ref,student_id,snapshot):
        rows=c.execute('''SELECT grading_kind,grading_id,grading_version,grading_digest FROM ict_feedback_releases
            WHERE task_id=? AND student_id=? ORDER BY release_version''',(task['id'],student_id)).fetchall()
        for raw in rows:
            grade_ref=ArtifactRef(*tuple(raw));grade=self.store._load(c,grade_ref)
            if (grade.get('type')!='teacher_grading' or grade.get('task_id')!=task['id'] or grade.get('learner_id')!=student_id
                    or grade.get('feedback_released') is not True):raise AccessError('classroom_feedback_context_changed',409)
            if any(self.store._load(c,ArtifactRef.from_dict(item['grading_ref'])).get('question_snapshot')==snapshot.to_dict() for item in grade['items']):
                # One actual earlier release is sufficient to prove contact.
                return [dict(task_ref=task_ref.to_dict(),feedback_ref=grade_ref.to_dict(),question_snapshot=snapshot.to_dict())]
        return []

    def _origin_contacts(self,c,p,recipient,snapshot):
        cursor=p;seen=set();sources=[]
        while cursor.get('origin_session_ref') is not None:
            try:origin=ArtifactRef.from_dict(cursor['origin_session_ref'])
            except (ValueError,TypeError):raise AccessError('classroom_origin_context_changed',409) from None
            if origin.kind!='classroom_session' or origin in seen:raise AccessError('classroom_origin_context_changed',409)
            seen.add(origin);previous=self.store._load(c,origin)
            if (previous.get('id')!=origin.id or previous.get('owner_id')!=p['owner_id'] or previous.get('class_id')!=p['class_id']
                    or previous.get('paper_ref')!=p['paper_ref']):raise AccessError('classroom_origin_context_changed',409)
            cohorts=self._cohort_tasks(c,previous)
            if cursor.get('origin_task_refs')!=[r.to_dict() for _,r,_ in cohorts]:raise AccessError('classroom_origin_context_changed',409)
            for task,task_ref,receipt in cohorts:
                original=next((r for r in receipt['recipients'] if r['student_id']==recipient['student_id']),None)
                if original is None:continue
                _,paper=self.tasks._paper(c,task)
                if snapshot.to_dict() not in paper['question_snapshots'].values():raise AccessError('classroom_origin_question_changed',409)
                # This is contact, not old grades/new learning credit. A leave /
                # rejoin cannot make actually assigned material unseen again.
                sources.append(dict(origin_task_ref=task_ref.to_dict(),origin_membership_version=original['membership_version'],question_snapshot=snapshot.to_dict()))
                sources.extend(self._feedback_contacts(c,task,task_ref,recipient['student_id'],snapshot))
            cursor=previous
        return sources
