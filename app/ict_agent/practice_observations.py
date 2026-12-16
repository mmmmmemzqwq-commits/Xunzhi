"""Canonical source observations and explicit current-membership teacher receipts.

This is NOT yet grade/mapping release or an automatic class knowledge collector.
Unknown courses and pre-binding history are never silently shared or interpreted.
"""
from copy import deepcopy
import time
from .identity import AccessError,audit
from .models import ArtifactRef
from .store import StoreError,_hash,_embedded_refs
from .workflow import WorkflowService
from .practice_observation_sources import learning_rows,library_rows,observe_learning,observe_library


class PracticeEvidenceService(WorkflowService):
    def __init__(self,store,identity,learning,library,*,clock=time.time):
        super().__init__(store,identity,clock=clock)
        if (learning.store is not store or library.store is not store or learning.auth is not identity
                or library.auth is not identity or learning.practice.instance_id!=library.practice.instance_id):
            raise AccessError('practice_evidence_identity_mismatch',503)
        self.learning,self.library,self.practice=learning,library,learning.practice

    def _student(self,c,token):
        actor=self.auth.require_in_transaction(c,token,role='student')
        learner=self.practice._bind_authenticated_account(actor.id,self._now())
        return actor,learner

    def _maybe(self,c,oid):
        if not c.execute("SELECT 1 FROM ict_objects WHERE kind='run' AND object_id=?",(oid,)).fetchone():return None,None
        return self._current(c,'run',oid)

    def sync(self,token,*,limit=100):
        if type(limit) is not int or not 1<=limit<=200:raise AccessError('invalid_practice_sync_limit')
        with self.store._connection(True) as c:
            actor,learner=self._student(c,token)
            oid='practice-observation-cursor-'+_hash(dict(account=actor.id,instance=self.practice.instance_id))
            old,cursor=self._maybe(c,oid);core_after=cursor['learning_seq'] if cursor else 0;lib_after=cursor['library_seq'] if cursor else 0
            core=learning_rows(self.practice,learner,core_after,limit)
            library=library_rows(c,actor.id,self.practice.instance_id,lib_after,limit)
            refs=[]
            for row in core[:limit]:
                refs.append(observe_learning(self,c,actor,learner,row));core_after=row['server_seq']
            for row in library[:limit]:
                refs.append(observe_library(self,c,actor,learner,row));lib_after=row['source_seq']
            from .practice_course_provenance import share_observations
            share_observations(self,c,refs)
            current=old
            if refs:
                payload=dict(type='practice_observation_cursor_v1',learner_id=actor.id,source_learner_id=learner,
                    practice_instance_id=self.practice.instance_id,learning_seq=core_after,library_seq=lib_after,
                    observations=[r.to_dict() for r in refs])
                current=self._insert_once(c,'run',oid,payload,tuple(refs)) if old is None else self.store._insert(c,'run',oid,payload,tuple(refs))
            return dict(schema_version=1,imported=len(refs),pending=len(core)>limit or len(library)>limit,
                cursor_ref=current.to_dict() if current else None)

    @staticmethod
    def _page(limit,before):
        if type(limit) is not int or not 1<=limit<=100 or (before is not None and (type(before) is not int or not 1<=before<2**63)):
            raise AccessError('invalid_practice_record_page')

    def _observation(self,c,raw,account):
        try:
            ref=ArtifactRef.from_dict(raw)
            if ref.kind!='run' or ref.version!=1:raise ValueError('not_immutable_observation')
            p=self.store._load(c,ref)
        except (ValueError,StoreError):raise AccessError('practice_observation_not_found',404) from None
        if p.get('type')!='practice_observation_v1' or p.get('learner_id')!=account or p.get('practice_instance_id')!=self.practice.instance_id:
            raise AccessError('practice_observation_not_found',404)
        return ref,p

    @staticmethod
    def _public(ref,p,*,teacher=False):
        fields=('learner_id','source_learner_id','practice_instance_id','source_kind','source_event_id','source_client_seq',
                'source_session_id','source_event_kind','question_ref','question_snapshot','raw_event_ref','received_at',
                'client_occurred_at','activity_time_basis','accepted','help_before_action','source_scope_claim',
                'course_mapping_state','assessment_state','independent','independence_reason')
        result={k:deepcopy(p[k]) for k in fields};result['observation_ref']=ref.to_dict()
        result['input']=deepcopy(p['source_input'])
        if p['source_kind']=='collected_library':result['input']={'action':p['source_event_kind'],**result['input']}
        if teacher:result['source_comparison']=deepcopy(p['source_comparison'])
        return result

    def _question_preview(self,c,p):
        source=self.store._load(c,ArtifactRef.from_dict(p['question_snapshot']));q=source['snapshot']
        if source.get('type') not in ('practice_core_snapshot_v1','practice_collected_snapshot_v1'):
            raise AccessError('practice_question_source_invalid',409)
        return dict(source_ref=deepcopy(p['question_ref']),stem=q['stem'],question_type=q['question_type'],
            options=deepcopy(q['options']),media=[deepcopy(m) for m in q.get('media',[]) if m.get('role')=='question'],
            source_review_status=q.get('review',{}).get('status',q.get('review_status')),
            interpretation='frozen_source_pending_teacher_review')

    def records(self,token,*,limit=50,before=None):
        self._page(limit,before)
        with self.store._connection(True) as c:
            actor,_=self._student(c,token)
            rows=c.execute('''SELECT r.object_id,r.version,r.digest,r.rowid AS cursor FROM ict_objects o JOIN ict_revisions r
                ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version
                WHERE o.kind='run' AND json_extract(r.payload_json,'$.type')='practice_observation_v1'
                AND json_extract(r.payload_json,'$.learner_id')=? AND json_extract(r.payload_json,'$.practice_instance_id')=?
                AND (? IS NULL OR r.rowid<?) ORDER BY r.rowid DESC LIMIT ?''',(actor.id,self.practice.instance_id,before,before,limit+1)).fetchall()
            items=[]
            for row in rows[:limit]:
                ref,p=self._observation(c,ArtifactRef('run',row['object_id'],row['version'],row['digest']).to_dict(),actor.id)
                public=self._public(ref,p)
                grants=c.execute('''SELECT r.object_id,r.version,r.digest,x.name FROM ict_objects o JOIN ict_revisions r ON
                    r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version
                    JOIN ict_classes x ON x.id=json_extract(r.payload_json,'$.class_id')
                    WHERE o.kind='run' AND json_extract(r.payload_json,'$.type')='practice_record_share_v1'
                    AND json_extract(r.payload_json,'$.learner_id')=? AND json_extract(r.payload_json,'$.observation_ref.id')=?
                    AND json_extract(r.payload_json,'$.observation_ref.digest')=?
                    ORDER BY json_extract(r.payload_json,'$.membership_version') DESC,r.version DESC''',(actor.id,ref.id,ref.digest)).fetchall()
                shared={}
                for g in grants:
                    gr=ArtifactRef('run',g['object_id'],g['version'],g['digest']);payload=self.store._load(c,gr);cid=payload['class_id']
                    if cid not in shared:
                        status=self._share_status(c,dict(grant_ref=gr.to_dict()))
                        shared[cid]=dict(class_id=cid,class_name=g['name'],grant_ref=gr.to_dict(),current_state=status['current_state'])
                public['shared_classes']=list(shared.values());items.append(public)
            return dict(schema_version=1,items=items,next_cursor=rows[limit-1]['cursor'] if len(rows)>limit else None)

    @staticmethod
    def _binding(c,class_id,learner_id,teacher_id=None):
        row=c.execute('''SELECT x.*,m.version AS membership_version,m.joined_at FROM ict_classes x
            JOIN ict_memberships m ON m.class_id=x.id JOIN ict_accounts s ON s.id=m.student_id
            JOIN ict_accounts t ON t.id=x.owner_id WHERE x.id=? AND m.student_id=?
            AND x.status='active' AND m.state='active' AND s.role='student' AND s.disabled=0
            AND t.role='teacher' AND t.disabled=0''',(class_id,learner_id)).fetchone()
        if row is None or teacher_id is not None and row['owner_id']!=teacher_id:raise AccessError('student_binding_inactive',404)
        return row

    def _share_status(self,c,result):
        # Original ACK/ref is immutable; current visibility is a distinct fact.
        original=ArtifactRef.from_dict(result['grant_ref']);current,p=self._current(c,'run',original.id)
        state=p['state']
        if state=='active' and p.get('class_context_ref'):
            from .practice_library_contexts import context_record,context_state
            ctx,cp=context_record(c,self.store,self.practice.instance_id,p['class_context_ref'],p['learner_id'])
            context_status=context_state(c,self.store,ctx,cp)
            if context_status!='active':state='context_'+context_status
        try:member=self._binding(c,p['class_id'],p['learner_id'],p['teacher_id'])
        except AccessError:state='binding_inactive'
        else:
            if member['membership_version']!=p['membership_version'] or member['scope_id']!=p['scope_id']:
                state='binding_changed'
        return dict(result,current_state=state,current_grant_ref=current.to_dict())

    def share(self,token,class_id,observation_ref,*,command_id,include_history=False,reason):
        if type(include_history) is not bool or not isinstance(reason,str) or not 1<=len(reason.strip())<=2000:
            raise AccessError('explicit_practice_share_reason_required')
        request=dict(class_id=class_id,observation_ref=observation_ref,include_history=include_history,reason=reason.strip())
        with self.store._connection(True) as c:
            actor,_=self._student(c,token);prior=self._prior(c,actor,command_id,'practice_share',request)
            if prior:return self._share_status(c,prior)
            member=self._binding(c,class_id,actor.id);ref,p=self._observation(c,observation_ref,actor.id)
            if p['received_at']<member['joined_at'] and not include_history:raise AccessError('practice_history_consent_required',409)
            oid='practice-share-'+_hash(dict(account=actor.id,class_id=class_id,observation=ref.token,membership=member['membership_version']))
            old,_=self._maybe(c,oid);roots=(ref,)+( (old,) if old else () )
            payload=dict(type='practice_record_share_v1',learner_id=actor.id,teacher_id=member['owner_id'],class_id=class_id,
                scope_id=member['scope_id'],membership_version=member['membership_version'],state='active',
                observation_ref=ref.to_dict(),include_history=include_history,reason=reason.strip(),authorized_at=self._now(),
                authorization='student_explicit_record_share',previous_grant_ref=old.to_dict() if old else None)
            grant=self.store._insert(c,'run',oid,payload,roots)
            result=dict(schema_version=1,grant_ref=grant.to_dict(),observation_ref=ref.to_dict(),state='active',include_history=include_history)
            self._remember(c,actor,command_id,'practice_share',request,result)
            audit(c,actor.id,'practice_record_shared',self._now(),class_id=class_id,target_id=ref.id)
            return self._share_status(c,result)

    def revoke(self,token,grant_ref,*,command_id):
        request=dict(grant_ref=grant_ref)
        with self.store._connection(True) as c:
            actor,_=self._student(c,token);prior=self._prior(c,actor,command_id,'practice_share_revoke',request)
            if prior:return self._share_status(c,prior)
            try:expected=ArtifactRef.from_dict(grant_ref)
            except ValueError:raise AccessError('invalid_practice_grant') from None
            ref,p=self._current(c,'run',expected.id);self._expected(grant_ref,ref)
            if p.get('type')!='practice_record_share_v1' or p.get('learner_id')!=actor.id:raise AccessError('practice_grant_not_found',404)
            q={**p,'state':'revoked','revoked_at':self._now(),'previous_grant_ref':ref.to_dict()}
            obs=ArtifactRef.from_dict(q['observation_ref']);grant=self.store._insert(c,'run',ref.id,q,tuple(_embedded_refs(q)))
            result=dict(schema_version=1,grant_ref=grant.to_dict(),state='revoked')
            self._remember(c,actor,command_id,'practice_share_revoke',request,result)
            audit(c,actor.id,'practice_share_revoked',self._now(),class_id=p['class_id'],target_id=obs.id)
            return self._share_status(c,result)

    def teacher_records(self,token,class_id,learner_id,*,limit=50,before=None):
        self._page(limit,before)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');member=self._binding(c,class_id,learner_id,actor.id)
            rows=c.execute('''SELECT r.object_id,r.version,r.digest,r.rowid AS cursor FROM ict_objects o JOIN ict_revisions r
                ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version
                WHERE o.kind='run' AND json_extract(r.payload_json,'$.type')='practice_record_share_v1'
                AND json_extract(r.payload_json,'$.learner_id')=? AND json_extract(r.payload_json,'$.teacher_id')=?
                AND json_extract(r.payload_json,'$.class_id')=? AND json_extract(r.payload_json,'$.membership_version')=?
                AND json_extract(r.payload_json,'$.state')='active' AND (? IS NULL OR r.rowid<?)
                ORDER BY r.rowid DESC LIMIT ?''',(learner_id,actor.id,class_id,member['membership_version'],before,before,limit+1)).fetchall()
            items=[]
            for row in rows[:limit]:
                grant=ArtifactRef('run',row['object_id'],row['version'],row['digest']);g=self.store._load(c,grant)
                if g['scope_id']!=member['scope_id']:raise AccessError('practice_grant_scope_changed',409)
                from .practice_library_contexts import grant_context_valid
                if not grant_context_valid(c,self.store,g):continue
                ref,p=self._observation(c,g['observation_ref'],learner_id)
                if p['received_at']<member['joined_at'] and g['include_history'] is not True:
                    raise AccessError('practice_history_consent_required',409)
                items.append(dict(**self._public(ref,p,teacher=True),grant_ref=grant.to_dict(),
                    class_id=class_id,membership_version=member['membership_version'],include_history=g['include_history'],
                    sharing_authorization=g['authorization'],course_context_ref=g.get('course_context_ref'),class_context_ref=g.get('class_context_ref'),
                    question=self._question_preview(c,p)))
            automatic=any(v['sharing_authorization']=='class_linked_prospective_practice' for v in items)
            library_auto=any(v['sharing_authorization']=='student_prospective_class_practice' for v in items)
            return dict(schema_version=1,items=items,next_cursor=rows[limit-1]['cursor'] if len(rows)>limit else None,
                source_coverage='explicit_and_prospective_class_practice' if library_auto else 'explicit_and_verified_prospective_class_practice' if automatic else 'explicit_student_shares_only',automatic_course_mapping=False)
