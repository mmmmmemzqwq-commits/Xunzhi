"""Internal trusted-provider capture. There is deliberately no public raw event API."""
from copy import deepcopy
import uuid
from .identity import AccessError,audit
from .models import ArtifactRef
from .questions import _text
from .store import _hash,StoreError
from .points_common import timestamp,reason_text
from .points_conditions import TRIGGERS,GRADE_FIELDS,validate_facts

class PointsEvents:
    def _applicable_rules(self,c,source,*,backfill=False):
        result=[]
        for ref,p in self._objects(c,'point_rule',source['class_id']):
            r=p['rule'];when=source['occurred_at']
            if p['status']!='active' or not r['enabled'] or r['mode']!='automatic' or r['trigger']!=source['source_type']:continue
            if not backfill and p['created_at']>when:continue
            if r['starts_at'] is not None and when<r['starts_at'] or r['ends_at'] is not None and when>=r['ends_at']:continue
            if r['student_ids'] and source['student_id'] not in r['student_ids'] or r['task_ids'] and source.get('task_id') not in r['task_ids']:continue
            result.append(ref)
        return sorted(result,key=lambda ref:ref.id)

    def _source_context_valid(self,c,p):
        cl=c.execute('SELECT * FROM ict_classes WHERE id=?',(p['class_id'],)).fetchone()
        if cl is None or cl['status']!='active' or cl['owner_id']!=p['owner_id']:return False
        try:member=self._target(c,cl,p['student_id'])
        except AccessError:return False
        return member['version']==p['membership_version']

    def _capture_source(self,c,*,class_id,teacher_id,student_id,membership_version,source_key,source_type,occurred_at,facts,available_fields,basis_refs,valid=True,task_id=None):
        self._require_legacy_points()
        if not _text(source_key,240) or source_type not in TRIGGERS or type(valid) is not bool or type(membership_version) is not int:raise AccessError('invalid_points_source')
        timestamp(occurred_at);validate_facts(facts,available_fields)
        if occurred_at>self._now() or not isinstance(basis_refs,tuple) or not basis_refs or not all(isinstance(r,ArtifactRef) for r in basis_refs):raise AccessError('invalid_points_source_basis')
        context=dict(class_id=class_id,owner_id=teacher_id,student_id=student_id,membership_version=membership_version)
        if not self._source_context_valid(c,context):raise AccessError('points_source_binding_invalid',409)
        joined=c.execute('SELECT joined_at FROM ict_memberships WHERE class_id=? AND student_id=?',(class_id,student_id)).fetchone()[0]
        if occurred_at<joined:raise AccessError('points_source_before_binding',409)
        if task_id is not None and not c.execute('''SELECT 1 FROM ict_tasks t JOIN ict_task_recipients r ON r.task_id=t.id
            WHERE t.id=? AND t.class_id=? AND t.owner_id=? AND r.student_id=? AND r.membership_version=?''',(task_id,class_id,teacher_id,student_id,membership_version)).fetchone():raise AccessError('points_source_task_invalid',409)
        for ref in basis_refs:
            try:basis=self.store._load(c,ref)
            except StoreError:raise AccessError('points_source_basis_invalid',409) from None
            if ref.kind=='grading' and basis.get('feedback_released') is not True:raise AccessError('points_private_grade_basis',409)
        # Point artifacts and their digests are visible via claim receipts.
        # Do not merely hide unpublished values in the output projection:
        # exclude them from stored point payloads/reference fingerprints too.
        visible={k:deepcopy(v) for k,v in facts.items() if k in available_fields}
        if visible.get('feedback_public') is not True:visible={k:v for k,v in visible.items() if k not in GRADE_FIELDS}
        oid='src-'+_hash([class_id,student_id,source_key]);existing=next(((r,p) for r,p in self._objects(c,'point_source',class_id) if r.id==oid),None)
        payload=dict(type='point_source',**context,source_key=source_key,source_type=source_type,occurred_at=occurred_at,task_id=task_id,
            facts=visible,available_fields=sorted(visible),basis_refs=[r.to_dict() for r in basis_refs],valid=valid)
        if existing:
            old_ref,old=existing
            if 'source_sequence' in old:payload['source_sequence']=old['source_sequence']
            if any(payload[k]!=old[k] for k in ('owner_id','membership_version','source_type','occurred_at','task_id')):raise AccessError('points_source_identity_changed',409)
            payload['rule_refs']=old['rule_refs']
            if old.get('backfill_ref'):payload['backfill_ref']=old['backfill_ref']
            if payload==old:return dict(source_ref=old_ref.to_dict())
        else:
            payload['rule_refs']=[r.to_dict() for r in self._applicable_rules(c,payload)]
            payload['source_sequence']=max((p.get('source_sequence',0) for _,p in self._objects(c,'point_source',class_id)),default=0)+1
        ref=self._point_save(c,'point_source',oid,payload);return dict(source_ref=ref.to_dict())

    def process_pending(self,token,class_id):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token);self._class(c,actor,class_id,active=True)
            return self._drain_sources(c,class_id,student_id=actor.id if actor.role=='student' else None)

    def observe(self,token,class_id,student_id,*,statement,command_id):
        self._require_legacy_points()
        statement=reason_text(statement);request=dict(class_id=class_id,student_id=student_id,statement=statement)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');cl=self._class(c,actor,class_id,active=True)
            prior=self._prior(c,actor,command_id,'points_observe',request)
            if prior:return prior
            member=self._target(c,cl,student_id);now=self._now()
            result=self._record_observation(c,actor,cl,member,statement,now)
            self._remember(c,actor,command_id,'points_observe',request,result);audit(c,actor.id,'points_observed',now,class_id=class_id,target_id=student_id);return result

    def _record_observation(self,c,actor,cl,member,statement,now):
        """Trusted in-transaction teacher provider; no client raw-event route."""
        if actor.role!='teacher' or cl['owner_id']!=actor.id or cl['status']!='active':raise AccessError('permission_denied',403)
        current=self._target(c,cl,member['student_id'])
        if current['version']!=member['version']:raise AccessError('points_source_binding_invalid',409)
        statement=reason_text(statement);cid=cl['id'];sid=member['student_id']
        observation=self._point_save(c,'point_observation',uuid.uuid4().hex,dict(type='point_observation',class_id=cid,student_id=sid,membership_version=member['version'],actor_id=actor.id,statement=statement,occurred_at=now,method='teacher_observation_not_ai'))
        if self.manual_only:return dict(observation_ref=observation.to_dict())
        source=self._capture_source(c,class_id=cid,teacher_id=actor.id,student_id=sid,membership_version=member['version'],source_key='observation:'+observation.id,source_type='classroom_participation',occurred_at=now,facts=dict(teacher_confirmed=True),available_fields=['teacher_confirmed'],basis_refs=(observation,))
        ref=ArtifactRef.from_dict(source['source_ref']);self._evaluate_source(c,ref,self.store._load(c,ref));self._rebalance_claims(c,cid)
        return dict(observation_ref=observation.to_dict(),**source)
