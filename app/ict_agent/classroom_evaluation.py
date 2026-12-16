"""Cohort-aware teacher evaluation; no parallel grades or inferred mastery."""
from copy import deepcopy
import uuid
from .identity import AccessError,audit
from .models import ArtifactRef,QuestionRef
from .questions import _text
from .store import _embedded_refs,_validate_payload
from .scan_context import photo_review_valid

OBSERVATION_KINDS=frozenset(('oral_reasoning','reasoning_chain','discussion','independent_work','prompted_work','strategy','not_observed'))


def objective_rule(store,c,q):
    """A final-answer rule cannot establish marks for reasoning criteria."""
    rule=store._load(c,ArtifactRef.from_dict(q['grading_rule_ref']))
    criteria=q['rubric']['criteria']
    return (q['question_type'] in ('number','linear_expression','choice','multiple_choice','judgment')
        and rule.get('automatic') is True and len(criteria)==1 and criteria[0]['criterion_id']=='final'
        and criteria[0]['points']==q['rubric']['max_score'])


class ClassroomEvaluation:
    def bind_grading(self,grading):
        if (grading.store is not self.store or grading.auth is not self.auth or grading.tasks is not self.tasks
                or grading.clock is not self.clock):raise ValueError('classroom_grading_context_mismatch')
        self.grading=grading

    def _grading(self):
        result=getattr(self,'grading',None)
        if result is None:raise AccessError('classroom_grading_unavailable',503)
        return result

    def _evaluation_members(self,c,p):
        members={}
        for task,task_ref,receipt in self._cohort_tasks(c,p):
            for r in receipt['recipients']:
                account=c.execute("SELECT display_name FROM ict_accounts WHERE id=? AND role='student' AND disabled=0",(r['student_id'],)).fetchone()
                if not account or not self.tasks._active_recipient(c,task,r):continue
                if r['student_id'] in members:raise AccessError('classroom_duplicate_current_recipient',409)
                members[r['student_id']]=(task,task_ref,r,account['display_name'])
        return members

    def _evaluation_target(self,c,actor,session_id,student_id):
        ref,p=self._owned_session(c,actor,session_id)
        if not isinstance(student_id,str):raise AccessError('invalid_student_id')
        member=self._evaluation_members(c,p).get(student_id)
        if member is None:raise AccessError('student_binding_inactive',404)
        return ref,p,member

    def suggest_rules(self,token,session_id,student_id,*,expected_submission_ref,command_id):
        grading=self._grading()
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            _,_,(task,_,_,_)=self._evaluation_target(c,actor,session_id,student_id)
            task_id=task['id']
        # The canonical service rechecks ownership, binding and exact work in its
        # own transaction. Never nest its writable public method under ours.
        return grading.suggest_rules(token,task_id,student_id,expected_submission_ref=expected_submission_ref,command_id=command_id)

    def confirm_rule_scores(self,token,session_id,student_id,*,expected_submission_ref,expected_suggestion_ref,reason,command_id):
        return self._grading()._confirm_classroom_rules(token,self,session_id,student_id,
            expected_submission_ref=expected_submission_ref,expected_suggestion_ref=expected_suggestion_ref,reason=reason,command_id=command_id)

    def _pending_arrivals(self,c,actor,p):
        rows=c.execute("""SELECT o.object_id,r.version,r.digest FROM ict_objects o JOIN ict_revisions r
            ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version WHERE o.kind='run'
            AND json_extract(r.payload_json,'$.type')='classroom_late_arrival'
            AND json_extract(r.payload_json,'$.session_id')=?""",(p['id'],)).fetchall()
        result={}
        for row in rows:
            ref=ArtifactRef('run',*tuple(row))
            try:_,late,_,_=self._late_access(c,actor,p['id'],ref.to_dict())
            except AccessError as error:
                if error.code=='student_binding_inactive':continue
                raise
            if self._resolution(c,ref,late)[0]=='pending':result[late['owner_id']]=result.get(late['owner_id'],0)+1
        return result

    def statistics(self,token,session_id):
        grading=self._grading()
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');ref,p=self._owned_session(c,actor,session_id)
            members=self._evaluation_members(c,p);pending=self._pending_arrivals(c,actor,p)
            _,paper=self.tasks._paper(c,next(iter(members.values()))[0]) if members else (None,self.store._load(c,ArtifactRef.from_dict(p['paper_ref'])))
            item_defs=self.tasks._items(paper);per_item={};questions={}
            for number,item in item_defs.items():
                snapshot=ArtifactRef.from_dict(paper['question_snapshots'][QuestionRef.from_dict(item['question_ref']).token]);q=self.store._load(c,snapshot);questions[number]=q
                per_item[number]=dict(number=number,assigned=len(members),submitted=0,not_submitted=0,declared_unknown=0,empty=0,answered=0,photo_pending=0,pending_grading=0,
                    objective=dict(denominator=0,correct=0,incorrect=0,partial=0,correct_rate=None),option_distribution={o['id']:0 for o in q['options']},option_response_denominator=0)
            summary={k:0 for k in ('assigned','submitted','not_submitted','in_progress','pending_grading','confirmed_private','feedback_released','pending_late_students','declared_unknown_students','empty_students')}
            summary['assigned']=len(members);summary['pending_late_students']=len(pending);students=[];skill_errors={}
            for sid,(task,_,recipient,name) in sorted(members.items()):
                sub=self.tasks._submission(c,task['id'],sid);events=self.tasks._events(c,task['id'],sid)
                row=dict(student_id=sid,display_name=name,task_id=task['id'],membership_version=recipient['membership_version'],
                    state='submitted' if sub else 'in_progress' if events else 'not_submitted',submission_ref=sub.to_dict() if sub else None,pending_late_count=pending.get(sid,0))
                students.append(row)
                if not sub:
                    summary['not_submitted']+=1;summary['in_progress']+=bool(events)
                    for item in per_item.values():item['not_submitted']+=1
                    continue
                summary['submitted']+=1;ctx=grading._context(c,actor,task['id'],sid);grade_ref,grade=grading._existing(c,ctx['grade_id'])
                marks={r['number']:self.store._load(c,ArtifactRef.from_dict(r['grading_ref'])) for r in grade['items']} if grade else {}
                release=c.execute('SELECT grading_kind,grading_id,grading_version,grading_digest FROM ict_feedback_releases WHERE task_id=? AND student_id=? ORDER BY release_version DESC LIMIT 1',(task['id'],sid)).fetchone()
                released=self.store._load(c,ArtifactRef(*tuple(release))) if release else None
                current_public=bool(released and grade_ref and ArtifactRef(*tuple(release))==grade_ref and released.get('submission_ref')==sub.to_dict()
                    and all(photo_review_valid(c,self.store,m) for m in marks.values()))
                pending_count=0;unknown=False;empty=False
                for item in ctx['items']:
                    out=per_item[item['number']];out['submitted']+=1;attempt=item['attempt'];photo=item['photo'];mark=marks.get(item['number'])
                    is_photo=attempt.get('answer_origin')=='paper_scan';answer=attempt['final_answer'];kind=attempt.get('final_response_kind')
                    if is_photo:
                        present=bool(photo and photo[1]['answer_state']=='readable')
                        category='answered' if present else 'empty' if photo and photo[1]['answer_state']=='blank' else 'photo_pending'
                    else:category='declared_unknown' if kind=='declared_unknown' else 'empty' if answer in (None,'',[]) else 'answered'
                    out[category]+=1;unknown|=category=='declared_unknown';empty|=category=='empty'
                    valid=bool(mark and mark.get('submission_ref')==sub.to_dict() and mark.get('confirmed') is True
                        and mark.get('score') is not None and not mark.get('invalidated') and photo_review_valid(c,self.store,mark))
                    if not valid:out['pending_grading']+=1;pending_count+=1
                    if valid and category=='answered' and objective_rule(self.store,c,item['question']):
                        objective=out['objective'];objective['denominator']+=1
                        objective['correct' if mark['grading_state']=='correct' else 'partial' if mark['grading_state']=='partial' else 'incorrect']+=1
                    if valid and category=='answered' and mark['grading_state'] in ('incorrect','partial'):
                        for skill in set(mark['skills']):
                            cluster=skill_errors.setdefault(skill,dict(students=set(),confirmed=0,public=0))
                            cluster['students'].add(sid);cluster['confirmed']+=1;cluster['public']+=current_public
                    if category=='answered' and not is_photo and out['option_distribution']:
                        values=answer if isinstance(answer,list) else [answer]
                        if values and all(v in out['option_distribution'] for v in values):
                            out['option_response_denominator']+=1
                            for v in values:out['option_distribution'][v]+=1
                summary['pending_grading']+=bool(pending_count);summary['declared_unknown_students']+=unknown;summary['empty_students']+=empty
                summary['feedback_released']+=current_public
                summary['confirmed_private']+=bool(grade and not pending_count and not current_public)
                row.update(pending_grading_items=pending_count,feedback_released=current_public)
            for item in per_item.values():
                objective=item['objective'];n=objective['denominator'];objective['correct_rate']=objective['correct']/n if n else None
            clusters=[dict(skill_id=sid,affected_students=len(v['students']),confirmed_error_items=v['confirmed'],public_error_items=v['public']) for sid,v in sorted(skill_errors.items())]
            return dict(session_id=session_id,configuration_ref=ref.to_dict(),server_time=self._now(),summary=summary,students=students,items=list(per_item.values()),knowledge_errors=clusters,
                denominators=dict(assigned='current_active_frozen_recipients_only',objective='current_confirmed_supported_objective_answered_items_only',
                    options='latest_effective_submissions_only',knowledge_errors='current_confirmed_answered_errors; multiple skills are nonadditive; not mastery',
                    pending_late='overlaps_not_submitted_or_submitted; not a grade'),mode='local',ai_connected=False)

    def _observation_member(self,c,p,student_id):
        member=c.execute("""SELECT m.* FROM ict_memberships m JOIN ict_accounts a ON a.id=m.student_id
            WHERE m.class_id=? AND m.student_id=? AND m.state='active' AND a.role='student' AND a.disabled=0""",(p['class_id'],student_id)).fetchone()
        if member is None:raise AccessError('student_binding_inactive',404)
        return member

    def observe(self,token,session_id,student_id,*,target_skills,observation_kind,statement,command_id):
        if (not isinstance(target_skills,list) or not target_skills or len(target_skills)>64 or not all(isinstance(x,str) for x in target_skills)
                or len(set(target_skills))!=len(target_skills)):raise AccessError('invalid_observation_skills')
        if not isinstance(observation_kind,str) or observation_kind not in OBSERVATION_KINDS:raise AccessError('invalid_observation_kind')
        if not _text(statement,4000) or not statement.strip():raise AccessError('observation_statement_required')
        if not isinstance(student_id,str):raise AccessError('invalid_student_id')
        request=dict(session_id=session_id,student_id=student_id,target_skills=target_skills,observation_kind=observation_kind,statement=statement.strip())
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');ref,p=self._owned_session(c,actor,session_id)
            if p['task_id'] is None:raise AccessError('classroom_not_started',409)
            member=self._observation_member(c,p,student_id);prior=self._prior(c,actor,command_id,'classroom_observe',request)
            if prior:
                saved=self.store._load(c,ArtifactRef.from_dict(prior['observation_ref']))
                if saved['membership_version']!=member['version']:raise AccessError('student_binding_inactive',404)
                return prior
            paper=self.store._load(c,ArtifactRef.from_dict(p['paper_ref']));snapshot=next(iter(paper['question_snapshots'].values()))
            q=self.store._load(c,ArtifactRef.from_dict(snapshot));scope_ref=ArtifactRef.from_dict(q['catalog_ref']);catalog=self.store._load(c,scope_ref)
            known={n['id']:n for n in catalog['catalog']['skills']}
            if not set(target_skills)<=set(known):raise AccessError('unknown_knowledge_point')
            skill_refs=[self.papers.questions._insert_once(c,'skill','skill-'+catalog['catalog_sha256']+'-'+sid,
                dict(node=known[sid],scope_id=q['scope_id'],catalog_ref=scope_ref.to_dict()),(scope_ref,)) for sid in target_skills]
            now=self._now();payload=dict(type='classroom_process_observation',session_id=session_id,class_id=p['class_id'],scope_id=p['scope_id'],
                actor_id=actor.id,student_id=student_id,membership_version=member['version'],configuration_ref=ref.to_dict(),
                target_skills=deepcopy(target_skills),skill_refs=[r.to_dict() for r in skill_refs],observation_kind=observation_kind,
                statement=statement.strip(),occurred_at=now,visibility='teacher_private',method='teacher_observation_not_ai',academic_grade=False)
            # The public points marker contains no private note/ref/hash. The
            # private observation points TO that marker, never the reverse.
            if self.tasks.points is not None and observation_kind!='not_observed':
                cl=self.papers._owned_class(c,actor,p['class_id'])
                source=self.tasks.points._record_observation(c,actor,cl,member,'教师已记录一次随堂过程观察；这不代表正式成绩。',now)
                payload['point_observation_ref']=source['observation_ref']
            _validate_payload('review',payload);saved=self.store._insert(c,'review',uuid.uuid4().hex,payload,tuple(_embedded_refs(payload)))
            result=dict(observation_ref=saved.to_dict());self._remember(c,actor,command_id,'classroom_observe',request,result)
            audit(c,actor.id,'classroom_process_observed',now,class_id=p['class_id'],target_id=student_id)
            return result

    def list_observations(self,token,session_id):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');_,p=self._owned_session(c,actor,session_id)
            rows=c.execute("""SELECT o.object_id,r.version,r.digest FROM ict_objects o JOIN ict_revisions r
                ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version WHERE o.kind='review'
                AND json_extract(r.payload_json,'$.type')='classroom_process_observation'
                AND json_extract(r.payload_json,'$.session_id')=? ORDER BY json_extract(r.payload_json,'$.occurred_at'),o.object_id""",(session_id,)).fetchall()
            result=[]
            for row in rows:
                ref=ArtifactRef('review',*tuple(row));note=self.store._load(c,ref)
                try:member=self._observation_member(c,p,note['student_id'])
                except AccessError:continue
                if note['membership_version']!=member['version']:continue
                result.append(dict(**note,observation_ref=ref.to_dict()))
            return dict(items=result)
