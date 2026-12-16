"""One frozen canonical paper, human quality review, then separate teacher approval.

No cloud call is invented. Cloud publication stays unavailable until verified A5
runtime receipts exist; the explicitly labelled human route uses actual actors.
"""
from contextlib import nullcontext
from copy import deepcopy
import time
import uuid
from .identity import AccessError,audit
from .models import ArtifactRef,QuestionRef
from .paper_checks import check_paper
from .questions import _text,_number
from .store import _refs
from .workflow import WorkflowService
from .learning_evidence import learner_binding,confirmed_error_basis
from .exposure import observe_exposure
from .scan_context import photo_provenance,photo_paper_current

QUALITY_CHECKS=frozenset({'completeness','answers','rubric','knowledge','layout','selection'})
DRAFT_FIELDS=('paper_type','audience_ref','scope_refs','source_error_refs','teaching_goal_refs','blueprint',
              'student_paper','teacher_key','selection_rationale','constraint_checks','shortages','export_requirements')
REQUIREMENTS=frozenset({'paper_type','requested_items','total_points','max_minutes','question_types',
                        'allow_family_repeat','avoid_recent','target_skills'})


def _requirements(raw):
    if (not isinstance(raw,dict) or not REQUIREMENTS<=set(raw) or
            not set(raw)<=REQUIREMENTS|{'family_repeat_reason','min_difficulty','max_difficulty','recent_days','exposure_relaxation_reason'}):
        raise AccessError('invalid_paper_requirements')
    r=deepcopy(raw)
    if (r['paper_type'] not in ('unit','diagnostic','remedial','retest') or type(r['requested_items']) is not int
            or not 1<=r['requested_items']<=256 or not _number(r['total_points'],positive=True)
            or (r['max_minutes'] is not None and not _number(r['max_minutes'],positive=True))
            or type(r['allow_family_repeat']) is not bool or type(r['avoid_recent']) is not bool):
        raise AccessError('invalid_paper_requirements')
    for field in ('target_skills','question_types'):
        if (not isinstance(r[field],list) or not r[field] or not all(isinstance(v,str) for v in r[field])
                or len(r[field])!=len(set(r[field])) or len(r[field])>256):raise AccessError('invalid_paper_requirements')
    if r['allow_family_repeat'] and not _text(r.get('family_repeat_reason'),1000):
        raise AccessError('family_repeat_needs_explicit_reason')
    for field in ('min_difficulty','max_difficulty'):
        if field in r and not _number(r[field]):raise AccessError('invalid_paper_requirements')
    if 'recent_days' in r and (type(r['recent_days']) is not int or not 1<=r['recent_days']<=365):raise AccessError('invalid_exposure_period')
    if 'exposure_relaxation_reason' in r and not _text(r['exposure_relaxation_reason'],2000):raise AccessError('invalid_exposure_relaxation_reason')
    return r


class PaperService(WorkflowService):
    def __init__(self,store,identity,questions,*,clock=time.time):
        super().__init__(store,identity,clock=clock);self.questions=questions
        self._agentarts_adoption=None

    def _owned_class(self,c,actor,cid,*,active=True):
        if not isinstance(cid,str):raise AccessError('invalid_class')
        row=c.execute('SELECT * FROM ict_classes WHERE id=? AND owner_id=?',(cid,actor.id)).fetchone()
        if row is None:raise AccessError('not_found',404)
        if active and row['status']!='active':raise AccessError('class_archived',409)
        return row

    def _owned(self,c,actor,pid):
        if not isinstance(pid,str):raise AccessError('invalid_paper_id')
        row=c.execute('SELECT * FROM ict_papers WHERE id=? AND owner_id=?',(pid,actor.id)).fetchone()
        if row is None:raise AccessError('not_found',404)
        ref,p=self._current(c,'paper',pid)
        self._personal_binding(c,row,p)
        return row,ref,p

    def _personal_binding(self,c,index,p):
        if p.get('learner_id') is not None:
            return learner_binding(c,index['owner_id'],index['class_id'],p['learner_id'],
                                   expected_version=p['learner_membership_version'])

    def _error_basis(self,c,p):
        if not p['source_error_refs']:return {}
        scope=p['learning_scope']
        _,records=confirmed_error_basis(c,self.store,scope['owner_id'],scope['class_id'],p['learner_id'],p['source_error_refs'],
                                        expected_version=p['learner_membership_version'])
        return records

    def _optional_current(self,c,kind,oid):
        if c.execute('SELECT 1 FROM ict_objects WHERE kind=? AND object_id=?',(kind,oid)).fetchone():
            return self._current(c,kind,oid)
        return None,None

    def _basis_current(self,c,ref):
        from .practice_assessment_basis import practice_grade_is_current
        closure=self.store._closure(c,(ref,))
        practice=[r for r in closure if r.kind=='grading' and self.store._load(c,r).get('type')=='practice_item_grade']
        if any(not practice_grade_is_current(c,self.store,r) for r in practice):return False
        from .practice_exposure import authority_current
        exposure_authorities={ArtifactRef.from_dict(raw) for r in closure if r.kind=='policy'
            for raw in self.store._load(c,r).get('practice_refs',[])}
        if any(not authority_current(c,self.store,r) for r in exposure_authorities):return False
        exposure_grants={r.id for r in exposure_authorities if self.store._load(c,r).get('type')=='practice_record_share_v1'}
        cloud_heads={}
        for mapping in (r for r in closure if r.kind=='policy'):
            record=self.store._load(c,mapping)
            if record.get('type')!='agentarts-paper-review-mapping-v1':continue
            try:
                head=ArtifactRef.from_dict(record['run_ref'])
                latest,state=self._current(c,'run',head.id)
            except (AccessError,KeyError,TypeError,ValueError):return False
            if (head.kind!='run' or latest!=head or head not in closure or state.get('status')!='response_ready'
                    or state.get('purpose')!='agentarts-remedial-run-v1'
                    or state.get('policy',{}).get('execution_source')!='agentarts_live'):
                return False
            cloud_heads[head.id]=(head,state)
        for r in closure:
            payload=self.store._load(c,r)
            if r.kind=='policy' and payload.get('type')=='class_remedial_template':
                # A template revision records the slots used by this paper;
                # editing the next template does not edit an existing paper.
                continue
            if r.kind=='policy' and payload.get('type')=='class_remedial_plan':
                from .class_remedial import class_remedial_plan_current
                if not class_remedial_plan_current(c,self.store,payload):return False
            if (practice or r.id in exposure_grants) and r.kind=='run' and payload.get('type')=='practice_record_share_v1':
                # Revocation/renewal transitions are historical audit facts, not
                # current authorities. The exact live grade/grant/release above
                # must pass first; no exemption for stale grades or mappings.
                continue
            if r.kind=='run' and r.id in cloud_heads:
                head,state=cloud_heads[r.id]
                # Only the pinned, verified chain has historical transitions.
                # Its terminal head must remain current; no exception for
                # unrelated runs, grading, scope or candidate revisions.
                if (r.version<=head.version and payload.get('purpose')==state['purpose']
                        and payload.get('owner_id')==state['owner_id'] and payload.get('class_id')==state['class_id']):
                    continue
                return False
            if photo_provenance(payload,r.kind):continue
            if r.kind=='classroom_session':
                # Historical teacher-issued window/policy facts remain true.
                # A routine pause/close/settings revision must not withdraw an
                # otherwise current confirmed error. Submission/grading/skill
                # parents are STILL checked, and _error_basis verifies the
                # current published error and exact learner binding separately.
                if payload.get('type')!='classroom_session' or payload.get('id')!=r.id or payload.get('classroom_schema')!=1:return False
                continue
            row=c.execute('SELECT current_version FROM ict_objects WHERE kind=? AND object_id=?',(r.kind,r.id)).fetchone()
            if row is None or row[0]!=r.version:return False
        return True

    def _checked(self,c,p):
        basis=tuple(ArtifactRef.from_dict(v) for v in p['basis_refs'])
        questions={}
        for raw in p['question_snapshots'].values():
            snapshot=ArtifactRef.from_dict(raw)
            q=self.questions._view(c,snapshot)['canonical']
            if q is None:raise AccessError('candidate_not_confirmed',409)
            questions[QuestionRef.from_dict(q['ref'])]=q
        if p.get('exposure_observation_ref'):
            scope=p['learning_scope'];observed=self.store._load(c,ArtifactRef.from_dict(p['exposure_observation_ref']))
            questions,_,_=observe_exposure(c,self.store,scope['owner_id'],scope['class_id'],p['learner_id'],questions,
                now=self._now(),recent_days=observed['recent_days'],expected_version=p['learner_membership_version'])
        result=check_paper({k:deepcopy(p[k]) for k in DRAFT_FIELDS},questions=questions,basis_refs=basis,
                           requirements=p['requirements'],basis_records=self._error_basis(c,p))
        return result.blockers

    def _blockers(self,c,actor,index,ref,p,*,require_approval=True,require_review=True):
        blocks=[]
        classroom=self._owned_class(c,actor,index['class_id'],active=False)
        if classroom['status']!='active':blocks.append('class_archived')
        cloud_origin=(p.get('origin')=='agentarts_cloud' or p.get('execution_mode')=='agentarts_live' or 'agentarts_review_ref' in p)
        cloud_ok=bool(cloud_origin and self._agentarts_adoption is not None and
                      self._agentarts_adoption.paper_current(c,actor,classroom,ref,p))
        if (cloud_origin and not cloud_ok) or (not cloud_origin and p.get('execution_mode')!='manual'):
            blocks.append('verified_cloud_review_not_available')
        if p.get('mode')!='pilot':blocks.append('content_mode_not_publishable')
        personal_blocks=[]
        try:self._personal_binding(c,index,p);self._error_basis(c,p)
        except AccessError:personal_blocks.append('confirmed_error_basis_changed')
        blocks.extend(personal_blocks)
        if not photo_paper_current(c,self.store,p):blocks.append('photo_review_changed')
        if not self._basis_current(c,ref):blocks.append('input_revision_changed')
        elif not personal_blocks:
            try:blocks.extend(self._checked(c,p))
            except AccessError as error:blocks.append(error.code)
        quality,q=self._optional_current(c,'review',ref.id+'-quality')
        approval,a=self._optional_current(c,'approval',ref.id+'-approval') if require_approval else (None,None)
        direct=bool(approval and a.get('method')=='teacher_direct_publish'
            and a.get('target_ref')==ref.to_dict() and a.get('actor_id')==actor.id
            and a.get('confirmed') is True and self._basis_current(c,approval))
        if (require_review and not direct and not cloud_ok and
                (quality is None or q.get('target_ref')!=ref.to_dict() or q.get('method')!='teacher_manual'
                 or q.get('actor_id')!=actor.id or q.get('verdict')!='pass' or not self._basis_current(c,quality))):
            blocks.append('quality_review_missing_or_stale')
        if require_approval and not direct:
            if (approval is None or a.get('target_ref')!=ref.to_dict() or a.get('actor_id')!=actor.id
                    or quality is None or a.get('review_ref')!=quality.to_dict()
                    or a.get('confirmed') is not True or not self._basis_current(c,approval)):
                blocks.append('teacher_approval_missing_or_stale')
        return sorted(set(blocks))

    def _view(self,c,actor,index,ref,p):
        blocks=self._blockers(c,actor,index,ref,p)
        if not blocks:status='ready'
        elif set(blocks)&{'input_revision_changed','confirmed_error_basis_changed','recent_exposure_not_excluded','retest_not_unseen','exposure_scan_limit','photo_review_changed'}:status='stale'
        elif blocks==['teacher_approval_missing_or_stale']:status='reviewed'
        else:status='draft'
        quality,_=self._optional_current(c,'review',ref.id+'-quality') if status=='reviewed' else (None,None)
        return dict(id=ref.id,artifact_ref=ref.to_dict(),class_id=index['class_id'],status=status,
                    paper=deepcopy(p),release_blockers=blocks,agent_a5_called=p.get('origin')=='agentarts_cloud',
                    **({'review_ref':quality.to_dict()} if quality else {}))

    def create(self,token,*,class_id,question_refs,title,teaching_goal,requirements,command_id,execution_mode='manual',
               learner_id=None,source_error_refs=None,selection_plan_ref=None,_photo_source=None,answer_duration_minutes=None,
               _class_remedial=None,_agentarts_run=None):
        if execution_mode!='manual':raise AccessError('verified_cloud_review_not_available',409)
        if _agentarts_run is not None and (_class_remedial is None or self._agentarts_adoption is None
                                         or type(_agentarts_run) is not ArtifactRef or _agentarts_run.kind!='run'):
            raise AccessError('verified_cloud_review_not_available',409)
        if answer_duration_minutes is not None and (type(answer_duration_minutes) is not int or not 1<=answer_duration_minutes<=1440 or _photo_source):
            raise AccessError('invalid_answer_duration')
        if not _text(title,200) or not _text(teaching_goal,4000):raise AccessError('paper_title_and_goal_required')
        requested=_requirements(requirements)
        if source_error_refs is None:source_error_refs=[]
        if not isinstance(source_error_refs,list):raise AccessError('invalid_confirmed_error_reference')
        if requested['paper_type']=='remedial' and (not source_error_refs or learner_id is None):
            raise AccessError('confirmed_personal_error_basis_required')
        if source_error_refs and learner_id is None:raise AccessError('learner_binding_required')
        if (requested['avoid_recent'] or requested['paper_type']=='retest') and learner_id is None:
            raise AccessError('personal_exposure_scope_required')
        if not isinstance(question_refs,list) or not 1<=len(question_refs)<=256:raise AccessError('question_selection_required')
        try:refs=tuple(ArtifactRef.from_dict(q) for q in question_refs)
        except ValueError:raise AccessError('invalid_question_revision') from None
        if any(r.kind!='question' for r in refs):raise AccessError('invalid_question_revision')
        request=dict(class_id=class_id,question_refs=question_refs,title=title.strip(),teaching_goal=teaching_goal.strip(),
                     requirements=requested,execution_mode=execution_mode,learner_id=learner_id,source_error_refs=source_error_refs,
                     selection_plan_ref=selection_plan_ref)
        if answer_duration_minutes is not None:request['answer_duration_minutes']=answer_duration_minutes
        if _photo_source:request['photo_source']={'scan_id':_photo_source[1],'expected_ref':_photo_source[2]}
        plan_ref=_class_remedial[1] if _class_remedial else None
        if plan_ref:request['class_remedial_plan_ref']=plan_ref.to_dict()
        if _agentarts_run is not None:request['agentarts_run_ref']=_agentarts_run.to_dict()
        # Only the internal class selector supplies its transaction, so its
        # template/latest grade checks and complete paper are committed together.
        with (nullcontext(_class_remedial[0]) if _class_remedial else self.store._connection(True)) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            classroom=self._owned_class(c,actor,class_id)
            prior=self._prior(c,actor,command_id,'create_paper',request)
            if prior:
                ref=ArtifactRef.from_dict(prior);index,current,p=self._owned(c,actor,ref.id)
                return self._view(c,actor,index,current,p)
            class_plan=None
            if plan_ref:
                class_plan=self.store._load(c,plan_ref)
                if (not c.in_transaction or plan_ref.kind!='policy' or class_plan.get('type')!='class_remedial_plan'
                        or class_plan.get('owner_id')!=actor.id or class_plan.get('class_id')!=class_id
                        or class_plan.get('question_refs')!=question_refs or learner_id is not None or _photo_source
                        or source_error_refs or selection_plan_ref or requested['paper_type']!='unit'):
                    raise AccessError('invalid_class_remedial_plan',409)
            photo_fields={}
            if _photo_source:
                work,sid,expected=_photo_source;sref,scan,rr,photo_review=work._paper_context(c,actor,sid,expected)
                if question_refs!=[row['question_snapshot'] for row in photo_review['items']]:raise AccessError('photo_question_selection_mismatch',409)
                if learner_id!=scan['owner_id'] or class_id!=scan['class_id']:raise AccessError('photo_paper_scope_mismatch',409)
                photo_fields=dict(work_origin='paper_scan_only',source_scan_ref=sref.to_dict(),photo_review_ref=rr.to_dict())
            member=None;error_records={}
            if learner_id is not None:
                member=learner_binding(c,actor.id,class_id,learner_id)
                if source_error_refs:
                    member,error_records=confirmed_error_basis(c,self.store,actor.id,class_id,learner_id,source_error_refs)
            error_refs=tuple(error_records)
            selection_ref=None
            if selection_plan_ref is not None:
                try:selection_ref=ArtifactRef.from_dict(selection_plan_ref)
                except ValueError:raise AccessError('invalid_selection_plan') from None
                plan=self.store._load(c,selection_ref)
                if (selection_ref.kind!='policy' or plan.get('type')!='remedial_selection' or plan.get('method')!='rule_retrieval'
                        or plan.get('status')!='selected' or plan.get('actor_id')!=actor.id or plan.get('class_id')!=class_id
                        or plan.get('learner_id')!=learner_id or member is None or plan.get('membership_version')!=member['version']
                        or plan.get('source_error_refs')!=source_error_refs or plan.get('selected_question_refs')!=question_refs
                        or plan.get('paper_requirements')!=requested or not self._basis_current(c,selection_ref)):
                    raise AccessError('selection_plan_changed_or_unauthorized',409)
            if error_records:
                error_skills={s for record in error_records.values() for s in record['skills']}
                if not set(requested['target_skills'])<=error_skills:raise AccessError('goal_not_supported_by_confirmed_errors')
            questions={};scope_refs=set();skill_refs={}
            for ref in refs:
                current,_=self.questions._owned(c,actor,ref.id)
                if ref!=current or not self._basis_current(c,ref):raise AccessError('question_revision_changed',409)
                q=self.questions._view(c,ref)['canonical']
                if q is None or q['review_scope']!='teacher_local' or q['scope_id']!=classroom['scope_id']:
                    raise AccessError('candidate_not_confirmed_in_scope',409)
                if error_records and not set(q['skills'])&error_skills:raise AccessError('candidate_not_related_to_confirmed_error')
                questions[QuestionRef.from_dict(q['ref'])]=q
                scope_refs.update(ArtifactRef.from_dict(s) for s in q['scope_refs'])
                for raw in q['skill_refs']:
                    r=ArtifactRef.from_dict(raw);node=self.store._load(c,r)['node']
                    skill_refs[node['id']]=r
            if not set(requested['target_skills'])<=set(skill_refs):raise AccessError('target_skills_not_covered',409)
            # Never silently mix curriculum/catalog revisions in a single local paper.
            if len(scope_refs)!=1:raise AccessError('mixed_curriculum_revisions',409)
            scope=next(iter(scope_refs));pid=uuid.uuid4().hex
            exposure_ref=None
            if requested['avoid_recent'] or requested['paper_type']=='retest':
                questions,observation,history_refs=observe_exposure(c,self.store,actor.id,class_id,learner_id,questions,
                    now=self._now(),recent_days=requested.get('recent_days',14),expected_version=member['version'])
                exposure_ref=self.store._insert(c,'policy',pid+'-exposure',observation,tuple([*refs,*history_refs]))
            goal_inputs=tuple([scope,*[skill_refs[s] for s in requested['target_skills']],*error_refs])
            goal=self.store._insert(c,'goal',pid+'-goal',dict(text=teaching_goal.strip(),actor_id=actor.id,class_id=class_id,
                target_skill_refs=[skill_refs[s].to_dict() for s in requested['target_skills']],scope_ref=scope.to_dict(),
                source_error_refs=source_error_refs),goal_inputs)
            hard=dict(paper_type=requested['paper_type'],audience_ref='learner-'+learner_id if learner_id is not None else 'class-'+class_id,scope_refs=[scope.to_dict()],
                teaching_goal_refs=[goal.to_dict()],source_error_refs=source_error_refs,skill_refs=requested['target_skills'],
                **{k:requested[k] for k in ('requested_items','total_points','max_minutes','question_types','allow_family_repeat','avoid_recent')})
            for k in ('min_difficulty','max_difficulty','recent_days'):
                if k in requested:hard[k]=requested[k]
            policy=self.store._insert(c,'policy',pid+'-requirements',dict(requirements=hard,teacher_request=requested,
                actor_id=actor.id,execution_mode='manual'),tuple([goal,scope,*error_refs]))
            basis=self.store._closure(c,tuple([policy,goal,scope,*refs,*error_refs]+([exposure_ref] if exposure_ref else [])+
                                            ([selection_ref] if selection_ref else [])+([plan_ref] if plan_ref else [])))
            sections=[];blueprint=[];key=[];rationale=[]
            ordered=[self.questions._view(c,r)['canonical'] for r in refs]
            if class_plan:
                from .class_remedial import _sections
                layout=_sections(class_plan['sections'])
                grouped=[(row['question_type'],ordered[row['start']-1:row['end']]) for row in layout]
                if (layout[-1]['end']!=len(ordered)
                        or any(q['question_type']!=typ for typ,items in grouped for q in items)):
                    raise AccessError('invalid_class_remedial_plan',409)
            else:
                by_type={}
                for q in ordered:by_type.setdefault(q['question_type'],[]).append(q)
                grouped=by_type.items()
            number=0
            for n,(typ,items) in enumerate(grouped,1):
                sid='section'+str(n);student_items=[]
                for q in items:
                    number+=1;kind='choice' if typ in {'choice','multiple_choice','judgment'} else ('written' if typ=='written' else 'text')
                    student_items.append(dict(question_ref=q['ref'],content_version=q['content_version'],number=str(number),
                        stem=q['stem'],options=deepcopy(q['options']),figure_refs=deepcopy(q['figure_refs']),points=q['rubric']['max_score'],
                        answer_area=dict(kind=kind,lines=0 if kind=='choice' else (6 if kind=='written' else 2))))
                    key.append(dict(question_ref=q['ref'],content_version=q['content_version'],answer=q['answer'],
                        explanation_refs=q['explanation_refs'],rubric_ref=q['rubric']['ref'],criteria=q['rubric']['criteria'],disputes=[]))
                    matched=[r.to_dict() for r,p in error_records.items() if set(p['skills'])&set(q['skills'])]
                    rationale.append(dict(question_ref=q['ref'],goal_refs=[goal.to_dict()],source_error_refs=matched,
                        evidence_refs=[goal.to_dict(),q['snapshot_ref'],*matched,*([plan_ref.to_dict()] if plan_ref else [])],
                        purpose=q.get('variant_kind') or 'foundation',reason=teaching_goal.strip()))
                sections.append(dict(section_id=sid,title={'number':'数值填空题' if class_plan else '计算题','linear_expression':'代数式','choice':'选择题',
                    'multiple_choice':'多选题','judgment':'判断题','written':'解答题'}[typ],items=student_items))
                blueprint.append(dict(section_id=sid,goal_refs=[goal.to_dict()],question_type=typ,item_count=len(items),
                    points=sum(q['rubric']['max_score'] for q in items),difficulty_basis=None,estimated_minutes=None,time_basis=None))
            draft=dict(paper_type=hard['paper_type'],audience_ref=hard['audience_ref'],scope_refs=hard['scope_refs'],
                teaching_goal_refs=hard['teaching_goal_refs'],source_error_refs=source_error_refs,blueprint=blueprint,
                student_paper=dict(title=title.strip(),instructions=['请按题目要求作答。'] if _agentarts_run is not None
                    else ['请独立作答；提交前可检查修改，答案须待教师发布反馈后查看。'],sections=sections),
                teacher_key=dict(items=key),selection_rationale=rationale,constraint_checks=[],shortages=[],
                export_requirements=dict(formats=['online','print'],paper_size='A4',answer_space_note='学生卷保留作答空间，教师版包含答案和评分细则。'))
            checked=check_paper(draft,questions=questions,basis_refs=basis,requirements=hard,basis_records=error_records)
            if checked.blockers:
                error=AccessError('paper_checks_failed',409);error.blockers=list(checked.blockers);raise error
            payload=checked.normalized_paper
            payload.update(execution_mode='manual',origin='teacher_curated',requirements=hard,request_ref=policy.to_dict())
            if answer_duration_minutes is not None:payload['answer_duration_minutes']=answer_duration_minutes
            if exposure_ref:payload['exposure_observation_ref']=exposure_ref.to_dict()
            if selection_ref:payload.update(selection_plan_ref=selection_ref.to_dict(),selection_method='rule_retrieval')
            if plan_ref:payload.update(class_remedial_plan_ref=plan_ref.to_dict(),selection_method='class_error_retrieval')
            if learner_id is not None:
                payload.update(learner_id=learner_id,learner_membership_version=member['version'],
                    learning_scope=dict(owner_id=actor.id,class_id=class_id))
            if photo_fields:
                payload.update(photo_fields);payload['student_paper']['instructions']=['请核对原纸卷及整理结果后确认提交；纸卷独立性未由系统验证。']
                basis=tuple([*basis,ArtifactRef.from_dict(photo_fields['source_scan_ref']),ArtifactRef.from_dict(photo_fields['photo_review_ref'])])
            if _agentarts_run is not None:
                mapping=self._agentarts_adoption.record_mapping(c,actor,classroom,_agentarts_run,pid,payload)
                payload.update(execution_mode='agentarts_live',origin='agentarts_cloud',agentarts_review_ref=mapping.to_dict())
                basis=(*basis,mapping)
            ref=self.store._insert(c,'paper',pid,payload,basis)
            c.execute('INSERT INTO ict_papers VALUES(?,?,?,?)',(pid,actor.id,class_id,self._now()))
            self._remember(c,actor,command_id,'create_paper',request,ref.to_dict())
            audit(c,actor.id,'paper_draft_created',self._now(),class_id=class_id,target_id=pid)
            index=c.execute('SELECT * FROM ict_papers WHERE id=?',(pid,)).fetchone()
            return self._view(c,actor,index,ref,payload)

    def create_from_agentarts(self,token,*,verified_run_ref,command_id):
        if self._agentarts_adoption is None:
            raise AccessError('verified_cloud_review_not_available',409)
        return self._agentarts_adoption.create_verified(token,verified_run_ref=verified_run_ref,command_id=command_id)

    def rename(self,token,paper_id,*,expected_ref,title,command_id):
        if not _text(title,200):raise AccessError('invalid_paper_title')
        title=title.strip()
        request=dict(paper_id=paper_id,expected_ref=expected_ref,title=title)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            index,ref,p=self._owned(c,actor,paper_id)
            # Scanned papers are selected by an exact prepared-paper reference
            # in the separate photo review workflow, not composed in the library.
            if p.get('work_origin')=='paper_scan_only':raise AccessError('scan_paper_rename_not_available',409)
            if self._prior(c,actor,command_id,'rename_paper',request):
                return self._view(c,actor,index,ref,p)
            self._expected(expected_ref,ref)
            if title!=p['student_paper']['title']:
                # Tasks keep their pinned paper revision. A new name affects
                # only this library revision and future publications/downloads.
                inputs=self.store._inputs(c,ref)
                p['student_paper']['title']=title
                ref=self.store._insert(c,'paper',ref.id,p,inputs)
                audit(c,actor.id,'paper_renamed',self._now(),class_id=index['class_id'],target_id=ref.id)
            self._remember(c,actor,command_id,'rename_paper',request,ref.to_dict())
            return self._view(c,actor,index,ref,p)

    def review(self,token,paper_id,*,expected_ref,checks,verdict,review_reason,command_id):
        if (verdict not in ('pass','return_for_revision') or not isinstance(checks,list) or not all(isinstance(v,str) for v in checks)
                or len(checks)!=len(set(checks)) or not set(checks)<=QUALITY_CHECKS
                or (verdict=='pass' and set(checks)!=QUALITY_CHECKS) or not _text(review_reason,2000)
                or len(review_reason.strip())<5):raise AccessError('explicit_quality_review_required')
        request=dict(paper_id=paper_id,expected_ref=expected_ref,checks=sorted(checks),verdict=verdict,review_reason=review_reason.strip())
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            index,ref,p=self._owned(c,actor,paper_id);self._owned_class(c,actor,index['class_id'])
            prior=self._prior(c,actor,command_id,'review_paper',request)
            if prior:quality=ArtifactRef.from_dict(prior)
            else:
                self._expected(expected_ref,ref)
                if not photo_paper_current(c,self.store,p):raise AccessError('photo_review_changed',409)
                if not self._basis_current(c,ref):raise AccessError('input_revision_changed',409)
                if self._checked(c,p):raise AccessError('paper_checks_failed',409)
                basis=self.store._closure(c,(ref,))
                quality=self.store._insert(c,'review',ref.id+'-quality',dict(target_ref=ref.to_dict(),actor_id=actor.id,
                    method='teacher_manual',verdict=verdict,checks=sorted(checks),reason=review_reason.strip(),
                    basis_refs=[r.to_dict() for r in basis],created=self._now()),basis)
                self._remember(c,actor,command_id,'review_paper',request,quality.to_dict())
                audit(c,actor.id,'paper_human_quality_reviewed',self._now(),class_id=index['class_id'],target_id=ref.id)
            q=self.store._load(c,quality)
            return dict(review_ref=quality.to_dict(),method=q['method'],verdict=q['verdict'],agent_a5_called=False)

    def approve(self,token,paper_id,*,expected_ref,review_ref,confirmed,command_id):
        if confirmed is not True:raise AccessError('explicit_teacher_confirmation_required')
        try:quality=ArtifactRef.from_dict(review_ref)
        except ValueError:raise AccessError('invalid_review_revision') from None
        request=dict(paper_id=paper_id,expected_ref=expected_ref,review_ref=review_ref,confirmed=True)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            index,ref,p=self._owned(c,actor,paper_id);self._owned_class(c,actor,index['class_id'])
            prior=self._prior(c,actor,command_id,'approve_paper',request)
            if prior:approval=ArtifactRef.from_dict(prior)
            else:
                self._expected(expected_ref,ref)
                current,q=self._optional_current(c,'review',ref.id+'-quality')
                blocks=self._blockers(c,actor,index,ref,p,require_approval=False)
                if quality!=current or blocks:raise AccessError('review_missing_or_stale',409)
                basis=self.store._closure(c,(ref,quality))
                approval=self.store._insert(c,'approval',ref.id+'-approval',dict(target_ref=ref.to_dict(),review_ref=quality.to_dict(),
                    actor_id=actor.id,confirmed=True,method='teacher_manual',created=self._now()),basis)
                self._remember(c,actor,command_id,'approve_paper',request,approval.to_dict())
                audit(c,actor.id,'paper_teacher_approved',self._now(),class_id=index['class_id'],target_id=ref.id)
            blocks=self._blockers(c,actor,index,ref,p)
            return dict(approval_ref=approval.to_dict(),status='ready' if not blocks else 'stale',
                        release_blockers=blocks,agent_a5_called=False)

    def _confirm_for_publication(self,c,actor,index,current,p,expected):
        if current!=expected:raise AccessError('paper_revision_or_class_changed',409)
        blocks=self._blockers(c,actor,index,current,p,require_review=False,require_approval=False)
        if blocks:
            error=AccessError('paper_checks_failed',409);error.blockers=blocks;raise error
        approval,_=self._optional_current(c,'approval',current.id+'-approval')
        if approval and not self._blockers(c,actor,index,current,p):return approval
        result=self.store._insert(c,'approval',current.id+'-approval',
            dict(target_ref=current.to_dict(),actor_id=actor.id,confirmed=True,method='teacher_direct_publish',created=self._now()),
            self.store._closure(c,(current,)))
        audit(c,actor.id,'paper_confirmed_for_direct_publication',self._now(),class_id=index['class_id'],target_id=current.id)
        return result

    def _publishable(self,c,actor,paper_ref,class_id):
        index,ref,p=self._owned(c,actor,paper_ref.id)
        if ref!=paper_ref or index['class_id']!=class_id:raise AccessError('paper_revision_or_class_changed',409)
        blocks=self._blockers(c,actor,index,ref,p)
        if blocks:raise AccessError('paper_not_ready',409)
        return p

    def get(self,token,paper_id):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            index,ref,p=self._owned(c,actor,paper_id)
            return self._view(c,actor,index,ref,p)

    def list(self,token):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            result=[]
            for row in c.execute('SELECT * FROM ict_papers WHERE owner_id=? ORDER BY created,id',(actor.id,)).fetchall():
                ref,p=self._current(c,'paper',row['id'])
                try:self._personal_binding(c,row,p)
                except AccessError:continue
                result.append(self._view(c,actor,row,ref,p))
            return result
