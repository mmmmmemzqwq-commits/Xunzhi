"""Authoritative classroom preparation; publication is a separate operation.

Drafts may refer to a teacher-owned not-yet-approved full paper. They never
create assignments, grades, AI calls or student exposure. Opening must later
recheck the exact paper, approval and frozen binding versions atomically.
"""
from copy import deepcopy
import time,uuid
from .classroom_common import ClassroomCommon,classroom_settings,classroom_recipients,classroom_paper_ref
from .identity import AccessError,audit
from .models import ArtifactRef
from .paper_checks import student_paper_view
from .questions import _text
from .classroom_lifecycle import ClassroomLifecycle
from .classroom_answers import ClassroomAnswers
from .classroom_windows import ClassroomWindows
from .classroom_cohorts import ClassroomCohorts
from .classroom_late import ClassroomLate
from .classroom_evaluation import ClassroomEvaluation


class ClassroomService(ClassroomEvaluation,ClassroomLate,ClassroomCohorts,ClassroomWindows,ClassroomLifecycle,ClassroomAnswers,ClassroomCommon):
    def __init__(self,store,identity,tasks,*,clock=time.time):
        super().__init__(store,identity,clock=clock)
        if tasks.store is not store or tasks.auth is not identity:raise ValueError('classroom_context_mismatch')
        self.tasks=tasks;self.papers=tasks.papers;tasks.bind_classroom(self)

    def create(self,token,*,paper_ref,recipient_ids,settings,command_id):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            ref=classroom_paper_ref(paper_ref);ids=classroom_recipients(recipient_ids);config=classroom_settings(settings)
            request=dict(paper_ref=ref.to_dict(),recipient_ids=ids,settings=config)
            prior=self._prior(c,actor,command_id,'create_classroom_draft',request)
            if prior:return self._teacher_view(*self._owned_session(c,actor,prior['id']))
            self._validate_duration(config);cl,index,paper=self._paper_for_draft(c,actor,ref,ids)
            recipients=self._snapshot_recipients(c,cl['id'],ids);now=self._now();oid=uuid.uuid4().hex
            payload=dict(type='classroom_session',classroom_schema=1,id=oid,owner_id=actor.id,class_id=cl['id'],scope_id=cl['scope_id'],
                state='draft',paper_ref=ref.to_dict(),recipients=recipients,settings=config,task_id=None,
                created_at=now,updated_at=now,root_session_ref=None,supersedes_version=None,change_reason='教师创建课堂准备稿')
            saved=self._save_session(c,oid,payload);self._remember(c,actor,command_id,'create_classroom_draft',request,dict(id=oid))
            audit(c,actor.id,'classroom_draft_created',now,class_id=cl['id'],target_id=oid)
            return self._teacher_view(saved,payload)

    def update_draft(self,token,session_id,*,expected_ref,paper_ref,recipient_ids,settings,reason,command_id):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');current,old=self._owned_session(c,actor,session_id)
            ref=classroom_paper_ref(paper_ref);ids=classroom_recipients(recipient_ids);config=classroom_settings(settings)
            if not _text(reason,2000) or not reason.strip():raise AccessError('classroom_change_reason_required')
            request=dict(id=session_id,expected_ref=expected_ref,paper_ref=ref.to_dict(),recipient_ids=ids,settings=config,reason=reason.strip())
            prior=self._prior(c,actor,command_id,'update_classroom_draft',request)
            if prior:return self._teacher_view(current,old)
            self._expected(expected_ref,current)
            if old['state']!='draft':raise AccessError('classroom_not_draft',409)
            self._validate_duration(config);cl,index,paper=self._paper_for_draft(c,actor,ref,ids)
            if cl['id']!=old['class_id']:raise AccessError('classroom_class_is_fixed',409)
            recipients=self._snapshot_recipients(c,cl['id'],ids);p=deepcopy(old)
            # Each configuration is a complete teacher-issued fact. Keep the
            # immutable root and numerical revision link, not a recursive chain
            # of every historical configuration in each future answer's DAG.
            p.update(paper_ref=ref.to_dict(),recipients=recipients,settings=config,updated_at=self._now(),
                root_session_ref=old['root_session_ref'] or current.to_dict(),supersedes_version=current.version,change_reason=reason.strip())
            saved=self._save_session(c,session_id,p);self._remember(c,actor,command_id,'update_classroom_draft',request,dict(id=session_id))
            audit(c,actor.id,'classroom_draft_updated',self._now(),class_id=cl['id'],target_id=session_id)
            return self._teacher_view(saved,p)

    def get_teacher(self,token,session_id):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            return self._teacher_view(*self._owned_session(c,actor,session_id))

    def list_teacher(self,token,class_id):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');self.papers._owned_class(c,actor,class_id)
            ids=[r['object_id'] for r in c.execute('''SELECT o.object_id FROM ict_objects o JOIN ict_revisions r
                ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version
                WHERE o.kind='classroom_session' AND json_extract(r.payload_json,'$.owner_id')=? AND json_extract(r.payload_json,'$.class_id')=?
                ORDER BY json_extract(r.payload_json,'$.created_at'),o.object_id''',(actor.id,class_id))]
            items=[]
            for oid in ids:
                ref,session=self._owned_session(c,actor,oid)
                paper=self.store._load(c,ArtifactRef.from_dict(session['paper_ref']))
                items.append(dict(**self._teacher_view(ref,session),title=paper['student_paper']['title']))
            return dict(items=items)

    def list_student(self,token,class_id):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='student')
            member=c.execute("""SELECT m.version FROM ict_memberships m JOIN ict_classes cl ON cl.id=m.class_id
                WHERE m.class_id=? AND m.student_id=? AND m.state='active' AND cl.status='active'""",(class_id,actor.id)).fetchone()
            if member is None:raise AccessError('not_found',404)
            rows=c.execute("""SELECT o.object_id FROM ict_objects o JOIN ict_revisions r
                ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version
                WHERE o.kind='classroom_session' AND json_extract(r.payload_json,'$.type')='classroom_session'
                AND json_extract(r.payload_json,'$.class_id')=? ORDER BY json_extract(r.payload_json,'$.created_at') DESC,o.object_id""",(class_id,)).fetchall()
            result=[]
            for row in rows:
                _,p=self._current(c,'classroom_session',row[0])
                for task,_,receipt in reversed(self._cohort_tasks(c,p)):
                    recipient=next((r for r in receipt['recipients'] if r['student_id']==actor.id and r['membership_version']==member['version']),None)
                    if recipient is not None and self.tasks._active_recipient(c,task,recipient):
                        result.append(self.tasks._student_view(c,actor,task));break
            return dict(items=result)

    def preview(self,token,session_id,*,confirm_paper=None):
        if confirm_paper is not None and confirm_paper is not True:raise AccessError('explicit_teacher_confirmation_required')
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');ref,p=self._owned_session(c,actor,session_id)
            blocks=self._recipient_blockers(c,p);ids=[r['student_id'] for r in p['recipients']];paper=None
            if p['state']!='draft':blocks.append('classroom_not_draft')
            try:
                self._validate_duration(p['settings'])
                expected=ArtifactRef.from_dict(p['paper_ref']);cl,index,stored=self._paper_for_draft(c,actor,expected,ids)
                if cl['id']!=p['class_id']:raise AccessError('classroom_class_is_fixed',409)
                blocks.extend(self.papers._blockers(c,actor,index,expected,stored,
                    require_review=confirm_paper is not True,require_approval=confirm_paper is not True))
                paper=student_paper_view(stored)
            except AccessError as error:blocks.append(error.code)
            return dict(**self._teacher_view(ref,p),paper=paper,ready_to_open=not blocks,release_blockers=sorted(set(blocks)),
                task_created=p['task_id'] is not None,mode='local',ai_connected=False,server_time=self._now())
