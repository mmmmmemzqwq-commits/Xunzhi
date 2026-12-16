"""Explicit teacher review/publication for actual practice, without fake tasks."""
from copy import deepcopy
import json
import time
from learning_assessment import policy as assessment_policy
from .identity import AccessError,audit
from .models import ArtifactRef
from .questions import _text
from .store import _hash,_embedded_refs,_validate_payload
from .workflow import WorkflowService
from .practice_assessment_basis import activity_key,active_grant,current_ref,current_practice_grades
from .practice_assessment_validation import validate_mapping,validate_rubric

TIME_BASIS='first_reviewed_authorized_observation_server_received'


class PracticeAssessmentService(WorkflowService):
    def __init__(self,store,identity,evidence,knowledge,*,clock=time.time):
        super().__init__(store,identity,clock=clock)
        if evidence.store is not store or knowledge.store is not store or evidence.auth is not identity or knowledge.auth is not identity:
            raise AccessError('practice_assessment_identity_mismatch',503)
        self.evidence,self.knowledge=evidence,knowledge

    def _save(self,c,kind,oid,p):
        _validate_payload(kind,p)
        return self.store._insert(c,kind,oid,p,tuple(_embedded_refs(p)))

    def _maybe(self,c,oid):
        ref=current_ref(c,'run',oid)
        return (ref,self.store._load(c,ref)) if ref else (None,None)

    @staticmethod
    def _match(expected,actual):
        if expected is None and actual is None:return
        try:ref=ArtifactRef.from_dict(expected)
        except ValueError:raise AccessError('practice_review_revision_changed',409) from None
        if ref!=actual:raise AccessError('practice_review_revision_changed',409)

    def _context(self,c,actor,cid,sid,raw,expected_grant=None):
        ref,p=self.evidence._observation(c,raw,sid)
        try:expected=ArtifactRef.from_dict(expected_grant) if expected_grant is not None else None
        except ValueError:raise AccessError('invalid_practice_grant') from None
        member,p,grant,g=active_grant(c,self.store,actor.id,cid,sid,ref,expected=expected)
        key=activity_key(p,cid,member['membership_version'])
        dp,draft=self._maybe(c,'practice-draft-pointer-'+key);rp,release=self._maybe(c,'practice-release-pointer-'+key)
        return member,ref,p,grant,key,dp,draft,rp,release

    @staticmethod
    def _revision(draft,release):
        return (ArtifactRef.from_dict(draft['draft_ref']) if draft else None,
                ArtifactRef.from_dict(release['grading_ref']) if release else None)

    def draft(self,token,class_id,learner_id,observation_ref,*,expected_grant_ref,expected_draft_ref,expected_release_ref,
              mapping,rubric,criteria_scores,teacher_comment,review_reason,command_id):
        if not _text(review_reason,2000) or len(review_reason.strip())<5 or not _text(teacher_comment,4000,empty=True):
            raise AccessError('practice_review_reason_required')
        request=dict(class_id=class_id,learner_id=learner_id,observation_ref=observation_ref,expected_grant_ref=expected_grant_ref,
            expected_draft_ref=expected_draft_ref,expected_release_ref=expected_release_ref,mapping=mapping,rubric=rubric,
            criteria_scores=criteria_scores,teacher_comment=teacher_comment,review_reason=review_reason.strip())
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            member,obs,p,grant,key,dp,old,rp,pub=self._context(c,actor,class_id,learner_id,observation_ref,expected_grant_ref)
            # Reject non-JSON/NaN and malformed score payloads before request hashing.
            rubric,scores,score,state=validate_rubric(rubric,criteria_scores)
            prior=self._prior(c,actor,command_id,'practice_review_draft',request)
            if prior:return prior
            dr,gr=self._revision(old,pub);self._match(expected_draft_ref,dr);self._match(expected_release_ref,gr)
            if not p['accepted'] or p['source_event_kind'] not in ('attempt','check','paper_attempt'):
                raise AccessError('practice_answer_required',409)
            cat_ref,cat,_,_,tref,tax=self.knowledge._configuration(c,member)
            mapped=validate_mapping(mapping,cat,tax)
            answer=p['source_input'].get('answer')
            if scores is not None and (p['source_event_kind']=='paper_attempt' or answer in (None,'',[])):
                raise AccessError('practice_submitted_work_required',409)
            aid='practice-activity-'+key;anchor=current_ref(c,'run',aid)
            if anchor is None:
                anchor=self._save(c,'run',aid,dict(type='practice_activity_anchor_v1',review_key=key,
                    learner_id=learner_id,activity_at=p['received_at'],activity_time_basis=TIME_BASIS,observation_ref=obs.to_dict()))
            at=self.store._load(c,anchor)['activity_at'];uid=_hash(dict(actor=actor.id,command=command_id))
            mp=dict(type='practice_reviewed_mapping_v1',scope_id=member['scope_id'],class_id=class_id,
                teacher_id=actor.id,catalog_ref=cat_ref.to_dict(),observation_ref=obs.to_dict(),method='teacher_confirmation',**mapped)
            if mapped['question_type_id'] is not None:mp['taxonomy_ref']=tref.to_dict()
            mapping_ref=self._save(c,'skill_mapping','practice-mapping-'+uid,mp)
            rr=self._save(c,'rubric','practice-rubric-'+uid,dict(type='practice_teacher_rubric_v1',teacher_id=actor.id,
                observation_ref=obs.to_dict(),**rubric))
            attempt=dict(type='practice_attempt_v1',review_key=key,learner_id=learner_id,class_id=class_id,
                observation_ref=obs.to_dict(),question_snapshot=p['question_snapshot'],raw_event_ref=p['raw_event_ref'],
                activity_anchor_ref=anchor.to_dict(),activity_at=at,activity_time_basis=TIME_BASIS,answer=deepcopy(answer),source_kind=p['source_kind'],
                help_recorded=p['help_before_action'],independent=False,independence_reason=p['independence_reason'])
            ar=self._insert_once(c,'attempt','practice-attempt-'+_hash(dict(key=key,observation=obs.token)),attempt,tuple(_embedded_refs(attempt)))
            mark=dict(type='practice_grade_draft_v1',review_key=key,learner_id=learner_id,teacher_id=actor.id,
                class_id=class_id,scope_id=member['scope_id'],membership_version=member['membership_version'],
                practice_instance_id=p['practice_instance_id'],task_id=None,number='1',observation_ref=obs.to_dict(),
                grant_ref=grant.to_dict(),attempt_ref=ar.to_dict(),question_ref=p['question_ref'],question_snapshot=p['question_snapshot'],
                catalog_ref=cat_ref.to_dict(),mapping_ref=mapping_ref.to_dict(),rubric_ref=rr.to_dict(),
                taxonomy_ref=tref.to_dict() if mapped['question_type_id'] is not None else None,
                skills=[mapped['primary_skill']],related_skills=mapped['skills'],primary_skill=mapped['primary_skill'],
                question_type_id=mapped['question_type_id'],family_id=mapped['family_id'],score=score,max_score=rubric['max_score'],
                criteria_scores=scores,grading_state=state,confirmed=score is not None,feedback_released=False,invalidated=False,
                teacher_comment=teacher_comment,review_reason=review_reason.strip(),method='teacher_manual',created_at=self._now(),
                activity_at=at,activity_time_basis=TIME_BASIS,independent=False,independence_reason=p['independence_reason'])
            draft=self._save(c,'grading','practice-grade-draft-'+uid,mark)
            self._save(c,'run','practice-draft-pointer-'+key,dict(type='practice_review_draft_pointer_v1',review_key=key,
                draft_ref=draft.to_dict(),base_release_ref=gr.to_dict() if gr else None))
            result=dict(schema_version=1,draft_ref=draft.to_dict(),published_ref=gr.to_dict() if gr else None,assessment=mark)
            self._remember(c,actor,command_id,'practice_review_draft',request,result)
            audit(c,actor.id,'practice_review_drafted',self._now(),class_id=class_id,target_id=obs.id)
            return result

    def _disclosure(self,p):
        if p['source_kind']!='learning_v1':return
        with self.evidence.practice.db() as c:
            row=c.execute('SELECT * FROM l_sessions WHERE id=? AND learner=?',
                (p['source_session_id'],p['source_learner_id'])).fetchone()
            if row is None:raise AccessError('practice_source_session_missing',409)
            session=dict(row);session['snapshot']=json.loads(row['snapshot_json'])
            if row['state']=='open' and assessment_policy(c,session)['workflow_mode']=='check':
                raise AccessError('practice_check_feedback_not_releasable',409)

    def release(self,token,class_id,learner_id,observation_ref,*,expected_grant_ref,expected_draft_ref,expected_release_ref,confirmed,command_id):
        if confirmed is not True:raise AccessError('explicit_practice_release_required')
        request=dict(class_id=class_id,learner_id=learner_id,observation_ref=observation_ref,expected_grant_ref=expected_grant_ref,
            expected_draft_ref=expected_draft_ref,expected_release_ref=expected_release_ref,confirmed=confirmed)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            prior=self._prior(c,actor,command_id,'practice_release',request)
            if prior:return prior  # Opaque old ACK only; no new mutation/authority.
            member,obs,p,grant,key,dp,draft,rp,pub=self._context(c,actor,class_id,learner_id,observation_ref,expected_grant_ref)
            dr,gr=self._revision(draft,pub);self._match(expected_draft_ref,dr);self._match(expected_release_ref,gr)
            if dr is None:raise AccessError('practice_review_draft_required',409)
            mark=self.store._load(c,dr)
            if mark['observation_ref']!=obs.to_dict() or mark['grant_ref']!=grant.to_dict():raise AccessError('practice_review_context_changed',409)
            self._match(expected_release_ref,ArtifactRef.from_dict(draft['base_release_ref']) if draft['base_release_ref'] else None)
            cat,_,_,_,types,_=self.knowledge._configuration(c,member)
            if mark['catalog_ref']!=cat.to_dict() or mark['taxonomy_ref'] is not None and mark['taxonomy_ref']!=types.to_dict():
                raise AccessError('practice_mapping_changed',409)
            if gr and self.store._load(c,gr).get('draft_ref')==dr.to_dict():raise AccessError('practice_feedback_already_released',409)
            self._disclosure(p)
            payload=deepcopy(mark);payload.update(type='practice_item_grade',feedback_released=True,draft_ref=dr.to_dict(),
                released_at=self._now(),released_by=actor.id)
            uid=_hash(dict(actor=actor.id,command=command_id));ref=self._save(c,'grading','practice-grade-'+uid,payload)
            pointer=dict(type='practice_feedback_release_v1',review_key=key,class_id=class_id,teacher_id=actor.id,
                learner_id=learner_id,membership_version=member['membership_version'],grading_ref=ref.to_dict(),
                previous_release_ref=rp.to_dict() if rp else None,released_at=self._now())
            pr=self._save(c,'run','practice-release-pointer-'+key,pointer)
            result=dict(schema_version=1,grading_ref=ref.to_dict(),release_ref=pr.to_dict())
            self._remember(c,actor,command_id,'practice_release',request,result)
            audit(c,actor.id,'practice_feedback_released',self._now(),class_id=class_id,target_id=obs.id)
            return result

    def review(self,token,class_id,learner_id,observation_ref):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            member,obs,p,grant,key,dp,draft,rp,pub=self._context(c,actor,class_id,learner_id,observation_ref)
            dr,gr=self._revision(draft,pub)
            q=self.store._load(c,ArtifactRef.from_dict(p['question_snapshot']))['snapshot']
            reference=dict(answer=deepcopy(q.get('answer')),explanation=deepcopy(q.get('explanation')),
                media=deepcopy(q.get('media',[])),status='frozen_reference_requires_teacher_verification')
            def visible(ref):
                if ref is None:return None
                mark=self.store._load(c,ref)
                try:active_grant(c,self.store,actor.id,class_id,learner_id,ArtifactRef.from_dict(mark['observation_ref']),
                    expected=ArtifactRef.from_dict(mark['grant_ref']))
                except AccessError:return None
                return mark
            def rubric(mark):
                if mark is None:return None
                raw=self.store._load(c,ArtifactRef.from_dict(mark['rubric_ref']))
                return {k:deepcopy(raw[k]) for k in ('max_score','criteria')}
            visible_draft,visible_grade=visible(dr),visible(gr)
            return dict(schema_version=1,observation=self.evidence._public(obs,p,teacher=True),question=self.evidence._question_preview(c,p),
                reference=reference,
                grant_ref=grant.to_dict(),draft_ref=dr.to_dict() if dr else None,draft=visible_draft,draft_rubric=rubric(visible_draft),
                published_ref=gr.to_dict() if gr else None,published=visible_grade,published_rubric=rubric(visible_grade))

    def review_authority(self,token,class_id,learner_id,observation_ref,*,expected_grant_ref):
        if expected_grant_ref is None:raise AccessError('invalid_practice_grant')
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            obs,_=self.evidence._observation(c,observation_ref,learner_id)
            try:expected=ArtifactRef.from_dict(expected_grant_ref)
            except ValueError:raise AccessError('invalid_practice_grant') from None
            active_grant(c,self.store,actor.id,class_id,learner_id,obs,expected=expected)
        return {'current':True}

    def media(self,token,class_id,learner_id,observation_ref,*,path):
        if not isinstance(path,str) or len(path)>500:raise AccessError('practice_media_not_found',404)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            _,_,p,_,_,_,_,_,_=self._context(c,actor,class_id,learner_id,observation_ref)
            source=self.store._load(c,ArtifactRef.from_dict(p['question_snapshot']));q=source['snapshot']
            media=next((m for m in q.get('media',[]) if m.get('path')==path),None)
            if media is None:raise AccessError('practice_media_not_found',404)
            if p['source_kind']=='collected_library' and media.get('role') in ('question','solution'):
                raw,mime=self.evidence.library.catalog.asset(path)
            elif p['source_kind']=='learning_v1':
                raw,mime=self.evidence.learning.engine._asset_bytes(media)
            else:raise AccessError('practice_media_not_found',404)
        self.auth.authenticate(token)
        return raw,mime

    def feedback(self,token,class_id,observation_ref):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='student');obs,p=self.evidence._observation(c,observation_ref,actor.id)
            # Own released feedback is retained after revocation/leave. Only its
            # eligibility for new teacher actions/evidence requires live binding.
            rows=c.execute('''SELECT r.payload_json FROM ict_objects o JOIN ict_revisions r ON
                r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version
                WHERE o.kind='run' AND json_extract(r.payload_json,'$.type')='practice_feedback_release_v1'
                AND json_extract(r.payload_json,'$.class_id')=? AND json_extract(r.payload_json,'$.learner_id')=?
                ORDER BY json_extract(r.payload_json,'$.membership_version') DESC''',(class_id,actor.id)).fetchall()
            for row in rows:
                pub=json.loads(row[0]);key=activity_key(p,class_id,pub['membership_version'])
                if pub['review_key']!=key:continue
                ref=ArtifactRef.from_dict(pub['grading_ref']);mark=self.store._load(c,ref);eligible=False
                try:
                    member=self.evidence._binding(c,class_id,actor.id,pub['teacher_id'])
                    member=dict(version=member['membership_version'],scope_id=member['scope_id'])
                    eligible=ref in current_practice_grades(c,self.store,pub['teacher_id'],class_id,actor.id,member)
                except AccessError:pass
                fields=('score','max_score','grading_state','teacher_comment','criteria_scores','skills','related_skills','primary_skill',
                    'question_type_id','family_id','rubric_ref','mapping_ref','observation_ref','question_ref','activity_at','activity_time_basis',
                    'independent','independence_reason','method','released_at')
                assessment={k:deepcopy(mark[k]) for k in fields}
                rubric=self.store._load(c,ArtifactRef.from_dict(mark['rubric_ref']))
                assessment['rubric']={k:deepcopy(rubric[k]) for k in ('max_score','criteria')}
                return dict(schema_version=1,state='released',grading_ref=ref.to_dict(),assessment=assessment,
                    current_evidence_eligible=eligible)
            return dict(schema_version=1,state='unpublished',grading_ref=None,current_evidence_eligible=False)
