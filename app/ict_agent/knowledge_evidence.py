"""Read only actual current teacher-task records, with no anonymous ownership inference."""
from .models import ArtifactRef,QuestionRef
from .knowledge_rules import independent_first
from .identity import AccessError
from .scan_context import photo_review_valid,current_photo_item
from .practice_assessment_basis import current_practice_grades


def _current_ref(c,kind,oid):
    row=c.execute('''SELECT r.version,r.digest FROM ict_objects o JOIN ict_revisions r ON
        r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version
        WHERE o.kind=? AND o.object_id=?''',(kind,oid)).fetchone()
    return ArtifactRef(kind,oid,*row) if row else None


def collect_evidence(c,store,tasks,ctx,catalog):
    """ctx has already been authorized against this connection's membership."""
    records=[];roots=set();assigned=submitted=awaiting=0;known={s['id'] for s in catalog['skills']}
    rows=c.execute('''SELECT t.* FROM ict_tasks t JOIN ict_task_recipients r ON r.task_id=t.id
        WHERE t.class_id=? AND t.owner_id=? AND r.student_id=? AND r.membership_version=? ORDER BY t.published,t.id''',
        (ctx['class_id'],ctx['owner_id'],ctx['learner_id'],ctx['membership_version'])).fetchall()
    for task in rows:
        assigned+=1;paper_ref,paper=tasks._paper(c,task);task_ref=_current_ref(c,'task',task['id'])
        related=store._load(c,task_ref).get('assignment_kind')=='related_thinking'
        roots.update((task_ref,paper_ref));submission_ref=tasks._submission(c,task['id'],ctx['learner_id'])
        attempts={};grades={};reason='awaiting_submission';submitted_at=None
        if submission_ref:
            submitted+=1;roots.add(submission_ref);sub=store._load(c,submission_ref);submitted_at=sub['submitted_at']
            if sub.get('learner_id')!=ctx['learner_id'] or sub.get('source')!='teacher_task':raise AccessError('knowledge_evidence_invalid',409)
            for raw in sub['attempt_refs']:
                ref=ArtifactRef.from_dict(raw);p=store._load(c,ref)
                if p.get('learner_id')!=ctx['learner_id'] or p.get('paper_ref')!=paper_ref.to_dict():raise AccessError('knowledge_evidence_invalid',409)
                roots.add(ref);attempts[p['number']]=(ref,p)
            release=c.execute('''SELECT grading_kind,grading_id,grading_version,grading_digest FROM ict_feedback_releases
                WHERE task_id=? AND student_id=? ORDER BY release_version DESC LIMIT 1''',(task['id'],ctx['learner_id'])).fetchone()
            reason='awaiting_feedback'
            if release:
                ref=ArtifactRef(*tuple(release));current=_current_ref(c,ref.kind,ref.id)
                if current!=ref:reason='correction_pending'
                else:
                    grade=store._load(c,ref)
                    if (grade.get('type')!='teacher_grading' or grade.get('task_id')!=task['id']
                            or grade.get('learner_id')!=ctx['learner_id']
                            or grade.get('feedback_released') is not True):raise AccessError('knowledge_evidence_invalid',409)
                    superseded=grade.get('submission_ref')!=submission_ref.to_dict()
                    if superseded:
                        try:previous=ArtifactRef.from_dict(grade.get('submission_ref'))
                        except (ValueError,TypeError):raise AccessError('knowledge_evidence_invalid',409) from None
                        history=c.execute('''SELECT 1 FROM ict_task_submissions WHERE task_id=? AND student_id=?
                            AND submission_kind=? AND submission_id=? AND submission_version=? AND submission_digest=?''',
                            (task['id'],ctx['learner_id'],previous.kind,previous.id,previous.version,previous.digest)).fetchone()
                        if history is None or previous.kind!='submission' or previous.id!=submission_ref.id or previous.version>=submission_ref.version:
                            raise AccessError('knowledge_evidence_invalid',409)
                    for raw in [] if superseded else grade['items']:
                        item_ref=ArtifactRef.from_dict(raw['grading_ref']);item=store._load(c,item_ref)
                        if (_current_ref(c,item_ref.kind,item_ref.id)==item_ref and item.get('type')=='teacher_item_grade'
                                and item.get('task_id')==task['id'] and item.get('learner_id')==ctx['learner_id']
                                and item.get('scope_id')==ctx['scope_id'] and item.get('confirmed') is True
                                and item.get('feedback_released') is True and item.get('invalidated') is False and photo_review_valid(c,store,item)):
                            roots.add(item_ref);grades[item['number']]=(item_ref,item)
                    reason='correction_pending' if superseded else 'teacher_confirmed'
            if len(grades)<len(attempts):awaiting+=1
        events=tasks._events(c,task['id'],ctx['learner_id']) if not submission_ref else []
        for number,item in tasks._items(paper).items():
            snapshot=ArtifactRef.from_dict(paper['question_snapshots'][QuestionRef.from_dict(item['question_ref']).token]);q=store._load(c,snapshot)
            if q.get('scope_id')!=ctx['scope_id']:raise AccessError('knowledge_evidence_invalid',409)
            roots.add(snapshot);attempt_ref,attempt=attempts.get(number,(None,None));mark_ref,mark=grades.get(number,(None,None))
            own=[e for e in events if e['item_id']==number]
            answer=attempt['final_answer'] if attempt else own[-1]['answer'] if own else None
            photo=bool(attempt and attempt.get('answer_origin')=='paper_scan')
            current_photo=current_photo_item(c,store,attempt) if photo else None
            photo_active=bool(current_photo[1]['answer_regions'] and current_photo[1]['answer_state'] not in ('blank','not_provided')) if current_photo else bool(photo and attempt.get('photo_regions') and attempt.get('photo_presence') not in ('blank','not_provided'))
            active=answer not in (None,'',[]) or photo_active
            if not attempt and not active:continue
            if mark and (mark.get('attempt_ref')!=attempt_ref.to_dict() or mark.get('question_snapshot')!=snapshot.to_dict()):
                raise AccessError('knowledge_evidence_invalid',409)
            skills=mark['skills'] if mark else q['skills']
            if not skills or not set(skills)<=known:raise AccessError('knowledge_mapping_pending',409)
            state=mark['grading_state'] if mark else 'pending'
            if state not in ('correct','incorrect','partial','unanswered'):state='pending'
            row=dict(key=attempt_ref.token if attempt_ref else 'activity:'+task['id']+':'+number,
                source='teacher_task',answer_origin='paper_scan' if photo else 'online',task_id=task['id'],task_title='关联推理练习' if related else paper['student_paper']['title'],number=number,
                question_ref=q['ref'],question_snapshot=snapshot.to_dict(),attempt_ref=attempt_ref.to_dict() if attempt_ref else None,
                submission_ref=submission_ref.to_dict() if submission_ref else None,grading_ref=mark_ref.to_dict() if mark_ref else None,
                skills=skills,family_id=q.get('family_id'),answer_format=q['question_type'],state=state,
                independent=bool(mark and state=='correct' and active and independent_first(attempt)),has_activity=active,
                first_changed=bool(attempt and attempt.get('first_answer')!=attempt.get('final_answer')),
                help_recorded=attempt.get('assistance_recorded') if attempt else None,
                independence_context=attempt.get('independence_context') if attempt else None,
                independence_reason=('photo_original_timing_unknown' if photo else 'knowledge_help_provided' if attempt and attempt.get('knowledge_help_provided') else 'related_thinking_practice' if attempt and attempt.get('related_thinking_practice') else 'thinking_question_previously_provided' if attempt and attempt.get('thinking_question_provided') else 'known_same_question_photo' if attempt and attempt.get('independence_context',{}).get('sources') else 'first_event_context_unknown' if attempt and attempt.get('independence_context',{}).get('captured') is False else None),
                self_assessment_recorded=bool(attempt and attempt.get('self_assessment') is not None),
                occurred_at=submitted_at if attempt else own[-1]['recorded_at'],paper_type=paper['requirements']['paper_type'],
                feedback_state=('photo_review_pending' if photo and not mark and reason=='teacher_confirmed' else reason) if not mark else 'teacher_confirmed')
            records.append(row)
    practice=current_practice_grades(c,store,ctx['owner_id'],ctx['class_id'],ctx['learner_id'],
        dict(version=ctx['membership_version'],scope_id=ctx['scope_id']))
    for ref,p in practice.items():
        if not p['skills'] or not set(p['skills'])<=known:raise AccessError('knowledge_mapping_pending',409)
        obs=ArtifactRef.from_dict(p['observation_ref']);source=store._load(c,obs)
        attempt=ArtifactRef.from_dict(p['attempt_ref']);a=store._load(c,attempt)
        snapshot=ArtifactRef.from_dict(p['question_snapshot']);q=store._load(c,snapshot)['snapshot']
        if a.get('review_key')!=p['review_key'] or a.get('observation_ref')!=obs.to_dict():
            raise AccessError('knowledge_evidence_invalid',409)
        active=a['answer'] not in (None,'',[])
        roots.update((ref,obs,attempt,snapshot))
        records.append(dict(key='practice:'+p['review_key'],source='reviewed_practice',source_kind=source['source_kind'],
            source_observation_ref=obs.to_dict(),answer_origin='online' if active else 'paper_declaration_unverified',
            task_id=None,task_title='教师已复核的自主练习',number='1',question_ref=p['question_ref'],
            question_snapshot=snapshot.to_dict(),attempt_ref=attempt.to_dict(),submission_ref=None,grading_ref=ref.to_dict(),
            skills=p['skills'],related_skills=p['related_skills'],question_type_id=p['question_type_id'],family_id=p['family_id'],answer_format=q['question_type'],
            state=p['grading_state'],independent=False,has_activity=active,first_changed=source['source_client_seq']>1,
            help_recorded=source['help_before_action'],independence_context=dict(captured=False),
            independence_reason=source['independence_reason'],self_assessment_recorded=False,
            occurred_at=p['activity_at'],activity_time_basis=p['activity_time_basis'],paper_type='practice',feedback_state='teacher_confirmed'))
    return records,roots,dict(assigned=assigned,submitted=submitted,not_submitted=assigned-submitted,awaiting_feedback=awaiting)
