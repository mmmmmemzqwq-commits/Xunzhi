"""Verified rules are suggestions; actual teachers confirm and release feedback.

Unrecognized answers and process marking stay unknown. Corrections append versions,
invalidate effective error receipts immediately, and never overwrite original work.
"""
from copy import deepcopy
import math
from fractions import Fraction
import time,uuid

from learning_grading import evaluate_answer
from .identity import AccessError,audit
from .models import ArtifactRef
from .questions import _number,_text
from .store import _refs,_validate_payload,_embedded_refs
from .workflow import WorkflowService
from .learning_evidence import current_confirmed_errors
from .scan_context import current_photo_item,photo_review_valid


def _score_total(values):
    # JSON numbers are interpreted by their declared decimal value, not binary
    # float accumulation. Rubric validation uses the same exact rational sum.
    return float(sum((Fraction(str(value)) for value in values),Fraction()))


def _aggregate(items):
    pending=[x['number'] for x in items if x['score'] is None]
    subtotal=_score_total(x['score'] for x in items if x['score'] is not None)
    return dict(score=None if pending else subtotal,max_score=_score_total(x['max_score'] for x in items),
                graded_subtotal=subtotal,ungraded_numbers=pending)


def _submission_reference(raw):
    try:ref=ArtifactRef.from_dict(raw)
    except ValueError:raise AccessError('explicit_submission_revision_required') from None
    if ref.kind!='submission':raise AccessError('explicit_submission_revision_required')


def _latest_release(c,task_id,student_id):
    return c.execute('''SELECT * FROM ict_feedback_releases WHERE task_id=? AND student_id=?
        ORDER BY release_version DESC LIMIT 1''',(task_id,student_id)).fetchone()


def student_feedback_view(c,store,task_id,student_id):
    """Caller must already have authenticated this task's actual assigned student."""
    release=_latest_release(c,task_id,student_id)
    if release is None:return None
    ref=ArtifactRef(release['grading_kind'],release['grading_id'],release['grading_version'],release['grading_digest'])
    p=store._load(c,ref)
    current=c.execute('SELECT current_version FROM ict_objects WHERE kind=? AND object_id=?',(ref.kind,ref.id)).fetchone()
    latest_submission=c.execute('''SELECT submission_kind,submission_id,submission_version,submission_digest
        FROM ict_task_submissions WHERE task_id=? AND student_id=? ORDER BY submission_version DESC LIMIT 1''',(task_id,student_id)).fetchone()
    superseded=latest_submission is None or p.get('submission_ref')!=ArtifactRef(*tuple(latest_submission)).to_dict()
    out={k:deepcopy(p[k]) for k in ('score','max_score','graded_subtotal','ungraded_numbers')}
    out.update(release_version=release['release_version'],grading_ref=ref.to_dict(),released_at=release['released'],
               correction_pending=superseded or not current or current[0]!=ref.version,items=[])
    if superseded:out['submission_superseded']=True
    for raw in p['items']:
        item=store._load(c,ArtifactRef.from_dict(raw['grading_ref']))
        row={k:deepcopy(item[k]) for k in ('number','score','max_score','skills','teacher_comment')}
        row.update(state=item['grading_state'],criteria=deepcopy(item['criteria_scores']))
        if not photo_review_valid(c,store,item):
            out['correction_pending']=True;row.update(state='pending',score=None,criteria=[],teacher_comment='照片复核依据已修订，等待教师重新批改。')
        # Descriptions/rule inputs may themselves disclose the answer: omit them
        # unless the teacher separately releases answers. Plain comments are an
        # intentional teacher feedback channel, not model-owned hidden fields.
        if p['answers_released']:
            row['answer']=deepcopy(store._load(c,ArtifactRef.from_dict(item['answer_ref']))['answer'])
            q=store._load(c,ArtifactRef.from_dict(item['question_snapshot']))
            row['explanation']=item['teacher_comment'] if item['answer_overridden'] else q['explanation']
        out['items'].append(row)
    if out['correction_pending'] and any(r['score'] is None for r in out['items']):
        out.update(score=None,graded_subtotal=_score_total(r['score'] for r in out['items'] if r['score'] is not None),ungraded_numbers=[r['number'] for r in out['items'] if r['score'] is None])
    return out


class GradingService(WorkflowService):
    def __init__(self,store,identity,tasks,*,clock=time.time):
        super().__init__(store,identity,clock=clock);self.tasks=tasks

    def _existing(self,c,object_id):
        if c.execute("SELECT 1 FROM ict_objects WHERE kind='grading' AND object_id=?",(object_id,)).fetchone():
            return self._current(c,'grading',object_id)
        return None,None

    def _context(self,c,actor,task_id,student_id,expected=None):
        if not isinstance(student_id,str):raise AccessError('invalid_student_id')
        task=self.tasks._task(c,task_id);self.tasks._teacher(c,actor,task)
        recipient=c.execute('SELECT * FROM ict_task_recipients WHERE task_id=? AND student_id=?',(task_id,student_id)).fetchone()
        if recipient is None or not self.tasks._active_recipient(c,task,recipient):raise AccessError('student_binding_inactive',404)
        submission=self.tasks._submission(c,task_id,student_id)
        if submission is None:raise AccessError('submission_required',409)
        if expected is not None:self._expected(expected,submission)
        p=self.store._load(c,submission);paper_ref,paper=self.tasks._paper(c,task)
        items=[]
        for raw in p['attempt_refs']:
            attempt_ref=ArtifactRef.from_dict(raw);attempt=self.store._load(c,attempt_ref)
            snapshot=ArtifactRef.from_dict(attempt['question_snapshot']);q=self.store._load(c,snapshot)
            items.append(dict(number=attempt['number'],attempt_ref=attempt_ref,attempt=attempt,snapshot=snapshot,question=q,photo=current_photo_item(c,self.store,attempt)))
        grading_base=submission.id+('-v'+str(submission.version) if submission.version>1 else '')
        return dict(task=task,submission_ref=submission,submission=p,paper_ref=paper_ref,paper=paper,items=items,
                    grade_id=grading_base+'-teacher',suggestion_id=grading_base+'-suggestions')

    def _view(self,c,ref):
        p=deepcopy(self.store._load(c,ref));current,_=self._existing(c,ref.id)
        p.update(grading_ref=ref.to_dict(),current=ref==current)
        if p.get('type')=='teacher_grading':p['photo_context_current']=all(photo_review_valid(c,self.store,self.store._load(c,ArtifactRef.from_dict(r['grading_ref']))) for r in p['items'])
        return p

    def _insert_grade(self,c,object_id,payload,refs):
        _validate_payload('grading',payload)
        return self.store._insert(c,'grading',object_id,payload,_refs(tuple(refs)))

    def suggest_rules(self,token,task_id,student_id,*,expected_submission_ref,command_id):
        _submission_reference(expected_submission_ref)
        request=dict(task_id=task_id,student_id=student_id,expected_submission_ref=expected_submission_ref)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            ctx=self._context(c,actor,task_id,student_id)
            prior=self._prior(c,actor,command_id,'suggest_rules',request)
            if prior:return self._view(c,ArtifactRef.from_dict(prior))
            self._expected(expected_submission_ref,ctx['submission_ref'])
            existing,_=self._existing(c,ctx['suggestion_id'])
            if existing:
                self._remember(c,actor,command_id,'suggest_rules',request,existing.to_dict())
                return self._view(c,existing)
            rows=[];receipts=[]
            for item in ctx['items']:
                q=item['question'];rule_ref=ArtifactRef.from_dict(q['grading_rule_ref'])
                rule=self.store._load(c,rule_ref);answer=item['attempt']['final_answer']
                status='manual';correct=None;score=None
                if rule['automatic'] and item['attempt'].get('answer_origin')!='paper_scan' and not item['attempt'].get('attachment_refs'):
                    result=evaluate_answer({'grading':rule['grading'],'options':q['options']},answer)
                    status=result['status'];correct=result['correct']
                    if status=='graded':score=q['rubric']['max_score'] if correct else 0
                    elif answer in (None,'',[]):status='unanswered'
                payload=dict(type='rule_receipt',number=item['number'],status=status,correct=correct,score=score,
                    max_score=q['rubric']['max_score'],confirmed=False,feedback_released=False,method='validated_rule',
                    submission_ref=ctx['submission_ref'].to_dict(),attempt_ref=item['attempt_ref'].to_dict(),
                    question_snapshot=item['snapshot'].to_dict(),rule_ref=rule_ref.to_dict(),rubric_ref=q['rubric']['ref'])
                receipt=self._insert_grade(c,ctx['suggestion_id']+'-'+item['number'],payload,
                    [ctx['submission_ref'],item['attempt_ref'],item['snapshot'],rule_ref,ArtifactRef.from_dict(q['rubric']['ref'])])
                receipts.append(receipt);rows.append(dict(number=item['number'],status=status,correct=correct,score=score,
                    max_score=q['rubric']['max_score'],rule_receipt_ref=receipt.to_dict()))
            payload=dict(type='rule_suggestions',items=rows,confirmed=False,feedback_released=False,
                submission_ref=ctx['submission_ref'].to_dict(),**_aggregate(rows))
            ref=self._insert_grade(c,ctx['suggestion_id'],payload,[ctx['submission_ref'],*receipts])
            self._remember(c,actor,command_id,'suggest_rules',request,ref.to_dict())
            audit(c,actor.id,'rule_grading_suggested',self._now(),class_id=ctx['task']['class_id'],target_id=task_id)
            return self._view(c,ref)

    def _mapping(self,c,item,raw,previous,review,object_id):
        q=item['question'];skills=raw.get('knowledge_skills',previous['skills'] if previous else q['skills'])
        if (not isinstance(skills,list) or not skills or not all(isinstance(x,str) for x in skills)
                or len(skills)!=len(set(skills))):raise AccessError('invalid_confirmed_knowledge')
        scope_ref=ArtifactRef.from_dict(q['catalog_ref']);scope=self.store._load(c,scope_ref)
        known={s['id']:s for s in scope['catalog']['skills']}
        if not set(skills)<=set(known):raise AccessError('unknown_knowledge_point')
        prior_skills=previous['skills'] if previous else q['skills']
        prior_mapping=previous['mapping_ref'] if previous else q['mapping_ref']
        if skills==prior_skills:return skills,ArtifactRef.from_dict(prior_mapping)
        skill_refs=[]
        for sid in skills:
            node=self.tasks.papers.questions._insert_once(c,'skill','skill-'+scope['catalog_sha256']+'-'+sid,
                dict(node=known[sid],scope_id=q['scope_id'],catalog_ref=scope_ref.to_dict()),(scope_ref,))
            skill_refs.append(node)
        original=ArtifactRef.from_dict(q['mapping_ref'])
        ref=self.store._insert(c,'skill_mapping',object_id+'-mapping',dict(skills=skills,review=review,
            catalog_ref=scope_ref.to_dict(),skill_refs=[r.to_dict() for r in skill_refs],original_mapping_ref=original.to_dict()),
            tuple([scope_ref,original,*skill_refs]))
        return skills,ref

    def _item_grade(self,c,ctx,item,raw,review,previous):
        q=item['question'];rubric=q['rubric'];criteria=rubric['criteria'];given=raw['criteria_scores']
        if given is None:score=None;points=[]
        else:
            if not isinstance(given,list) or len(given)!=len(criteria):raise AccessError('complete_criterion_scores_required')
            by_id={r['criterion_id']:r for r in criteria};seen=set();points=[]
            for mark in given:
                if (not isinstance(mark,dict) or set(mark)!={'criterion_id','score'} or not isinstance(mark['criterion_id'],str)
                        or mark['criterion_id'] not in by_id or mark['criterion_id'] in seen
                        or not _number(mark['score']) or mark['score']>by_id[mark['criterion_id']]['points']):
                    raise AccessError('invalid_criterion_score')
                seen.add(mark['criterion_id'])
                points.append(dict(criterion_id=mark['criterion_id'],score=mark['score'],max_score=by_id[mark['criterion_id']]['points']))
            score=_score_total(p['score'] for p in points)
        oid=ctx['grade_id']+'-'+item['number']
        skills,mapping=self._mapping(c,item,raw,previous,review,oid)
        answer_ref=ArtifactRef.from_dict(previous['answer_ref'] if previous else q['answer_ref'])
        if 'corrected_answer' in raw:
            answer=raw['corrected_answer']
            valid=(_text(answer,30000) or (isinstance(answer,list) and answer and len(answer)<=8 and all(_text(a,240) for a in answer)))
            if not valid:raise AccessError('invalid_corrected_answer')
            if q['question_type'] in ('choice','multiple_choice','judgment'):
                ids={o['id'] for o in q['options']}
                if (q['question_type']=='multiple_choice' and (not isinstance(answer,list) or len(answer)!=len(set(answer)) or not set(answer)<=ids)
                        or q['question_type']!='multiple_choice' and (not isinstance(answer,str) or answer not in ids)):
                    raise AccessError('corrected_answer_option_mismatch')
            elif not isinstance(answer,str):raise AccessError('invalid_corrected_answer')
            if answer!=self.store._load(c,answer_ref)['answer']:
                original=ArtifactRef.from_dict(q['answer_ref'])
                answer_ref=self.store._insert(c,'answer_key',oid+'-answer',dict(answer=answer,review=review,
                    original_answer_ref=original.to_dict()),(original,))
        photo=item.get('photo');is_photo=item['attempt'].get('answer_origin')=='paper_scan'
        if is_photo and score is not None:
            if not photo or photo[1]['answer_state'] not in ('readable','blank'):raise AccessError('photo_requires_manual_review',409)
            if photo[1]['answer_state']=='blank' and score!=0:raise AccessError('blank_photo_has_no_credit')
        final=item['attempt']['final_answer']
        present=bool(photo and photo[1]['answer_state']=='readable' or item['attempt'].get('attachment_refs'))
        state=('pending' if score is None else 'unanswered' if final in (None,'',[]) and not present else 'correct' if score==rubric['max_score']
               else 'incorrect' if score==0 else 'partial')
        payload=dict(type='teacher_item_grade',number=item['number'],score=score,max_score=rubric['max_score'],
            grading_state=state,confirmed=score is not None,feedback_released=False,invalidated=False,
            criteria_scores=points,teacher_comment=raw['teacher_comment'],private_review_reason=review['reason'],review=review,
            learner_id=ctx['submission']['learner_id'],task_id=ctx['task']['id'],scope_id=q['scope_id'],
            submission_ref=ctx['submission_ref'].to_dict(),attempt_ref=item['attempt_ref'].to_dict(),
            question_ref=q['ref'],question_snapshot=item['snapshot'].to_dict(),rubric_ref=rubric['ref'],
            skills=skills,mapping_ref=mapping.to_dict(),answer_ref=answer_ref.to_dict(),
            answer_overridden=self.store._load(c,answer_ref)['answer']!=q['answer'],rule_conflict=False)
        refs=[ctx['submission_ref'],item['attempt_ref'],item['snapshot'],ArtifactRef.from_dict(rubric['ref']),mapping,answer_ref,*_embedded_refs(review)]
        if is_photo:
            payload.update(photo_review_ref=photo[0].to_dict() if photo else item['attempt']['photo_review_ref'],source_scan_ref=item['attempt']['source_scan_ref'])
            refs.extend(ArtifactRef.from_dict(payload[k]) for k in ('photo_review_ref','source_scan_ref'))
        suggestion,_=self._existing(c,ctx['suggestion_id'])
        if suggestion:
            sp=self.store._load(c,suggestion)
            receipt=next(r['rule_receipt_ref'] for r in sp['items'] if r['number']==item['number'])
            payload['rule_receipt_ref']=receipt;refs.append(ArtifactRef.from_dict(receipt))
            proposed=self.store._load(c,ArtifactRef.from_dict(receipt))['score']
            payload['rule_conflict']=(score is not None and proposed is not None
                and not math.isclose(score,proposed,rel_tol=1e-12,abs_tol=1e-9))
        ref=self._insert_grade(c,oid,payload,refs)
        return ref,payload

    def _grade(self,token,task_id,student_id,*,expected_submission_ref,expected_grading_ref,items,command_id,correction,review_reason='',expected_photo_review_ref=None,expected_photo_review_refs=None):
        _submission_reference(expected_submission_ref)
        if not _text(review_reason,2000,empty=True):raise AccessError('invalid_teacher_grading_reason')
        review_reason=review_reason.strip()
        if not isinstance(items,list) or not 1<=len(items)<=256:raise AccessError('complete_item_scores_required')
        incoming={}
        for row in items:
            if (not isinstance(row,dict) or not {'number','criteria_scores','teacher_comment'}<=set(row)
                    or not set(row)<={'number','criteria_scores','teacher_comment','knowledge_skills','corrected_answer'}
                    or not isinstance(row['number'],str) or row['number'] in incoming or not _text(row['teacher_comment'],4000,empty=True)):
                raise AccessError('invalid_teacher_grading_item')
            incoming[row['number']]=deepcopy(row)
        request=dict(task_id=task_id,student_id=student_id,expected_submission_ref=expected_submission_ref,
            expected_grading_ref=expected_grading_ref,items=items,review_reason=review_reason,correction=correction)
        if expected_photo_review_ref is not None:request['expected_photo_review_ref']=expected_photo_review_ref
        if expected_photo_review_refs is not None:request['expected_photo_review_refs']=expected_photo_review_refs
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');ctx=self._context(c,actor,task_id,student_id)
            prior=self._prior(c,actor,command_id,'correct_feedback' if correction else 'teacher_grade',request)
            if prior:return self._view(c,ArtifactRef.from_dict(prior))
            self._expected(expected_submission_ref,ctx['submission_ref'])
            photos=[x for x in ctx['items'] if x['attempt'].get('answer_origin')=='paper_scan']
            if photos:
                refs={x['photo'][0] for x in photos if x['photo']}
                if not refs or any(not x['photo'] for x in photos):raise AccessError('photo_review_required',409)
                if expected_photo_review_refs is not None:
                    if expected_photo_review_ref is not None or not isinstance(expected_photo_review_refs,list) or len(expected_photo_review_refs)!=len(refs):raise AccessError('invalid_photo_reviews')
                    try:expected={ArtifactRef.from_dict(r) for r in expected_photo_review_refs}
                    except ValueError:raise AccessError('invalid_photo_reviews') from None
                    if expected!=refs:raise AccessError('photo_review_changed',409)
                elif len(refs)==1:self._expected(expected_photo_review_ref,next(iter(refs)))
                else:raise AccessError('photo_reviews_confirmation_required',409)
            elif expected_photo_review_ref is not None or expected_photo_review_refs is not None:raise AccessError('unexpected_photo_review')
            current,old=self._existing(c,ctx['grade_id'])
            if current is None:
                if expected_grading_ref is not None:raise AccessError('grading_revision_changed',409)
            else:self._expected(expected_grading_ref,current)
            if correction:
                release=_latest_release(c,task_id,student_id)
                if release is None:raise AccessError('released_feedback_required',409)
                released=self.store._load(c,ArtifactRef(release['grading_kind'],release['grading_id'],release['grading_version'],release['grading_digest']))
                if released.get('submission_ref')!=ctx['submission_ref'].to_dict():raise AccessError('released_feedback_required',409)
            if set(incoming)!={x['number'] for x in ctx['items']}:raise AccessError('complete_item_scores_required')
            review=dict(actor_id=actor.id,reason=review_reason,method='teacher_manual',created=self._now(),
                correction=correction,supersedes_version=current.version if current else None)
            ref=self._persist_teacher_grade(c,ctx,student_id,incoming,review,old)
            self._remember(c,actor,command_id,'correct_feedback' if correction else 'teacher_grade',request,ref.to_dict())
            audit(c,actor.id,'grading_corrected' if correction else 'grading_teacher_confirmed',self._now(),class_id=ctx['task']['class_id'],target_id=task_id)
            if self.tasks.points is not None:self.tasks.points.capture_task_sources(c,task_id,student_id)
            return self._view(c,ref)

    def _persist_teacher_grade(self,c,ctx,student_id,incoming,review,old=None):
        """The sole canonical teacher grade writer, shared with rule confirmation."""
        old_items={r['number']:self.store._load(c,ArtifactRef.from_dict(r['grading_ref'])) for r in old['items']} if old else {}
        results=[];refs=[]
        for item in ctx['items']:
            r,p=self._item_grade(c,ctx,item,incoming[item['number']],review,old_items.get(item['number']))
            refs.append(r);results.append(dict(number=item['number'],grading_ref=r.to_dict(),score=p['score'],max_score=p['max_score']))
        payload=dict(type='teacher_grading',task_id=ctx['task']['id'],learner_id=student_id,items=results,review=review,
            submission_ref=ctx['submission_ref'].to_dict(),paper_ref=ctx['paper_ref'].to_dict(),
            confirmed=all(r['score'] is not None for r in results),feedback_released=False,answers_released=False,**_aggregate(results))
        return self._insert_grade(c,ctx['grade_id'],payload,[ctx['submission_ref'],ctx['paper_ref'],*refs,*_embedded_refs(review)])

    def _confirm_classroom_rules(self,token,room,session_id,student_id,*,expected_submission_ref,expected_suggestion_ref,reason,command_id):
        """Registered local classroom boundary, not a client bypass flag."""
        from .classroom_evaluation import objective_rule
        if (self.tasks.classroom is not room or room.store is not self.store or room.auth is not self.auth
                or room.tasks is not self.tasks or room.clock is not self.clock or room._grading() is not self):
            raise ValueError('classroom_grading_context_mismatch')
        _submission_reference(expected_submission_ref)
        if not _text(reason,2000) or len(reason.strip())<5:raise AccessError('teacher_grading_reason_required')
        request=dict(session_id=session_id,student_id=student_id,expected_submission_ref=expected_submission_ref,
            expected_suggestion_ref=expected_suggestion_ref,reason=reason.strip())
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            cfg,p,(task,_,_,_)=room._evaluation_target(c,actor,session_id,student_id)
            prior=self._prior(c,actor,command_id,'classroom_confirm_rule_scores',request)
            if prior:
                if prior['task_id']!=task['id']:raise AccessError('student_binding_inactive',404)
                return prior
            ctx=self._context(c,actor,task['id'],student_id,expected_submission_ref)
            suggestion,sp=self._existing(c,ctx['suggestion_id'])
            if suggestion is None:raise AccessError('rule_suggestions_required',409)
            self._expected(expected_suggestion_ref,suggestion)
            if sp.get('type')!='rule_suggestions' or sp.get('submission_ref')!=ctx['submission_ref'].to_dict():raise AccessError('rule_suggestion_context_changed',409)
            if self._existing(c,ctx['grade_id'])[0] is not None:raise AccessError('teacher_grading_exists',409)
            proposed={r['number']:r for r in sp['items']};incoming={};eligible=[];receipts=[]
            if set(proposed)!={x['number'] for x in ctx['items']}:raise AccessError('rule_suggestion_context_changed',409)
            for item in ctx['items']:
                q=item['question'];row=proposed[item['number']];rr=ArtifactRef.from_dict(row['rule_receipt_ref']);receipt=self.store._load(c,rr)
                if (receipt.get('type')!='rule_receipt' or receipt.get('submission_ref')!=ctx['submission_ref'].to_dict()
                        or receipt.get('attempt_ref')!=item['attempt_ref'].to_dict() or receipt.get('number')!=item['number']
                        or receipt.get('question_snapshot')!=item['snapshot'].to_dict() or receipt.get('rule_ref')!=q['grading_rule_ref']
                        or receipt.get('rubric_ref')!=q['rubric']['ref']):raise AccessError('rule_suggestion_context_changed',409)
                supported=(objective_rule(self.store,c,q) and item['attempt'].get('answer_origin')!='paper_scan'
                    and not item['attempt'].get('attachment_refs')
                    and item['attempt'].get('final_response_kind')!='declared_unknown' and item['attempt']['final_answer'] not in (None,'',[])
                    and receipt['status']=='graded' and type(receipt['correct']) is bool
                    and receipt['score']==(q['rubric']['max_score'] if receipt['correct'] else 0))
                criteria=None
                if supported:
                    eligible.append(item['number']);receipts.append(rr)
                    criteria=[dict(criterion_id='final',score=receipt['score'])]
                incoming[item['number']]=dict(number=item['number'],criteria_scores=criteria,
                    teacher_comment='教师核对并确认已验证规则的结果。' if supported else '此项不适用最终答案规则确认，待教师人工评价。')
            if not eligible:raise AccessError('no_supported_rule_scores',409)
            now=self._now();confirmation=dict(type='classroom_rule_confirmation',actor_id=actor.id,class_id=p['class_id'],student_id=student_id,
                task_id=task['id'],configuration_ref=cfg.to_dict(),submission_ref=ctx['submission_ref'].to_dict(),suggestion_ref=suggestion.to_dict(),
                rule_receipt_refs=[r.to_dict() for r in receipts],confirmed_numbers=eligible,reason=reason.strip(),created_at=now)
            cr=self.store._insert(c,'review',uuid.uuid4().hex,confirmation,tuple(_embedded_refs(confirmation)))
            review=dict(actor_id=actor.id,reason=reason.strip(),method='teacher_rule_confirmation',created=now,correction=False,supersedes_version=None,classroom_confirmation_ref=cr.to_dict())
            ref=self._persist_teacher_grade(c,ctx,student_id,incoming,review);result=self._view(c,ref)
            self._remember(c,actor,command_id,'classroom_confirm_rule_scores',request,result)
            audit(c,actor.id,'classroom_rule_scores_confirmed',now,class_id=p['class_id'],target_id=task['id'])
            if self.tasks.points is not None:self.tasks.points.capture_task_sources(c,task['id'],student_id)
            return result

    def grade(self,token,task_id,student_id,**kwargs):return self._grade(token,task_id,student_id,correction=False,**kwargs)
    def correct_feedback(self,token,task_id,student_id,**kwargs):return self._grade(token,task_id,student_id,correction=True,**kwargs)

    def release_feedback(self,token,task_id,student_id,*,expected_grading_ref,include_answers,command_id):
        if type(include_answers) is not bool:raise AccessError('invalid_answer_release_setting')
        request=dict(task_id=task_id,student_id=student_id,expected_grading_ref=expected_grading_ref,include_answers=include_answers)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');ctx=self._context(c,actor,task_id,student_id)
            prior=self._prior(c,actor,command_id,'release_feedback',request)
            if prior:return prior
            configuration=self.tasks._feedback_configuration(c,ctx['task'],student_id)
            ref,p=self._existing(c,ctx['grade_id'])
            if ref is None:raise AccessError('teacher_grading_required',409)
            self._expected(expected_grading_ref,ref)
            for row in p['items']:
                if not photo_review_valid(c,self.store,self.store._load(c,ArtifactRef.from_dict(row['grading_ref']))):raise AccessError('photo_review_changed',409)
            now=self._now();rows=[];new_refs=[]
            if p['feedback_released']:
                # Disclosure is not a new learning outcome. Keep every released
                # item grade/ref/time intact so valid wrong-answer basis and
                # already reviewed followups do not become stale.
                if p['answers_released'] or not include_answers:raise AccessError('feedback_already_released',409)
                for row in p['items']:
                    item_ref=ArtifactRef.from_dict(row['grading_ref']);current,_=self._existing(c,item_ref.id)
                    if current!=item_ref:raise AccessError('item_grading_revision_changed',409)
                payload=deepcopy(p);payload.update(answers_released=True,answers_released_by=actor.id,answers_released_at=now)
                inputs=self.store._inputs(c,ref)
            else:
                for row in p['items']:
                    old_ref=ArtifactRef.from_dict(row['grading_ref']);item=self.store._load(c,old_ref)
                    current,_=self._existing(c,old_ref.id)
                    if current!=old_ref:raise AccessError('item_grading_revision_changed',409)
                    item.update(feedback_released=True,released_by=actor.id,released_at=now)
                    new=self._insert_grade(c,old_ref.id,item,self.store._inputs(c,old_ref))
                    new_refs.append(new);rows.append(dict(number=row['number'],grading_ref=new.to_dict(),score=row['score'],max_score=row['max_score']))
                payload=deepcopy(p);payload.update(items=rows,feedback_released=True,answers_released=include_answers,released_by=actor.id,released_at=now)
                inputs=[ctx['submission_ref'],ctx['paper_ref'],*new_refs,*_embedded_refs(payload['review'])]
            if configuration:
                payload['answers_release_configuration_ref' if p['feedback_released'] else 'release_configuration_ref']=configuration.to_dict()
                inputs=[*inputs,configuration]
            released=self._insert_grade(c,ref.id,payload,inputs)
            previous=_latest_release(c,task_id,student_id);version=previous['release_version']+1 if previous else 1
            c.execute('INSERT INTO ict_feedback_releases VALUES(?,?,?,?,?,?,?,?,?)',
                (task_id,student_id,version,released.kind,released.id,released.version,released.digest,actor.id,now))
            result=dict(grading_ref=released.to_dict(),release_version=version)
            self._remember(c,actor,command_id,'release_feedback',request,result)
            audit(c,actor.id,'answers_released' if p['feedback_released'] else 'feedback_released',now,class_id=ctx['task']['class_id'],target_id=task_id)
            if self.tasks.points is not None:self.tasks.points.capture_task_sources(c,task_id,student_id)
            return result

    def get(self,token,task_id,student_id):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');ctx=self._context(c,actor,task_id,student_id)
            grading,_=self._existing(c,ctx['grade_id']);suggestions,_=self._existing(c,ctx['suggestion_id'])
            marked=[self.store._load(c,ArtifactRef.from_dict(r['grading_ref'])) for r in self.store._load(c,grading)['items']] if grading else []
            for item in marked:
                item['effective_answer']=deepcopy(self.store._load(c,ArtifactRef.from_dict(item['answer_ref']))['answer'])
            return dict(submission_ref=ctx['submission_ref'].to_dict(),grading=self._view(c,grading) if grading else None,marked_items=marked,
                rule_suggestions=self._view(c,suggestions) if suggestions else None,
                current_photo_review_ref=next((x['photo'][0].to_dict() for x in ctx['items'] if x['photo']),None) if len({x['photo'][0] for x in ctx['items'] if x['photo']})==1 else None,
                current_photo_review_refs=[r.to_dict() for r in sorted({x['photo'][0] for x in ctx['items'] if x['photo']},key=lambda r:r.token)],
                last_released_feedback=student_feedback_view(c,self.store,task_id,student_id))

    def effective_errors(self,token,class_id,student_id):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            self.tasks.papers._owned_class(c,actor,class_id)
            _,records=current_confirmed_errors(c,self.store,actor.id,class_id,student_id)
            return [dict(grading_ref=ref.to_dict(),task_id=item['task_id'],learner_id=student_id,scope_id=item['scope_id'],
                number=item['number'],question_ref=item['question_ref'],skills=item['skills']) for ref,item in records.items()]
