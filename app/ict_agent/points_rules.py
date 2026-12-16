"""Versioned own-class rules and optional, completely removable templates."""
import uuid
from copy import deepcopy
from .identity import AccessError,audit
from .models import ArtifactRef
from .points_common import reason_text
from .points_conditions import normalize_rule,LIMITS

def template(name):
    data={'unit':('完成计划学习单元',4,'unit_completed','full_unit'),
          'reflection':('关联活动复盘',2,'reflection_confirmed','linked_completed_unit'),
          'weekly':('每周回顾与目标',4,'weekly_review_confirmed','has_learning_refs')}
    if name not in data:raise AccessError('unknown_points_template')
    title,delta,trigger,field=data[name]
    limits={k:None for k in LIMITS};limits['per_week_count' if name=='weekly' else 'per_day_count']=1
    return dict(name=title,description='可修改、停用或删除的过程激励示例，不是系统强制规则。',mode='automatic',trigger=trigger,signed_delta=delta,enabled=True,
        starts_at=None,ends_at=None,student_ids=[],task_ids=[],conditions=[dict(field=field,op='eq',value=True)],requires_confirmation=name!='unit',limits=limits,stack_group=None,priority=0)

class PointsRules:
    def _rule_owned(self,c,cid,rid):
        ref,p=self._current(c,'point_rule',rid)
        if p['class_id']!=cid:raise AccessError('not_found',404)
        return ref,p

    def _rule_view(self,ref,p,*,student=False):
        r=deepcopy(p['rule'])
        if student:r.pop('student_ids');r.pop('task_ids')
        return dict(id=ref.id,rule_ref=ref.to_dict(),rule=r,status=p['status'],created_seq=p['created_seq'],template_id=p.get('template_id'))

    def _validate_rule_scope(self,c,cl,rule):
        for sid in rule['student_ids']:self._target(c,cl,sid)
        for tid in rule['task_ids']:
            if not c.execute('SELECT 1 FROM ict_tasks WHERE id=? AND class_id=? AND owner_id=?',(tid,cl['id'],cl['owner_id'])).fetchone():raise AccessError('points_task_scope_invalid',404)

    def rules(self,token,class_id):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token);self._class(c,actor,class_id,active=True)
            rows=[(r,p) for r,p in self._objects(c,'point_rule',class_id) if p['status']=='active']
            if actor.role=='student':rows=[(r,p) for r,p in rows if p['rule']['enabled'] and (not p['rule']['student_ids'] or actor.id in p['rule']['student_ids'])]
            return dict(items=[self._rule_view(r,p,student=actor.role=='student') for r,p in sorted(rows,key=lambda x:x[1]['created_seq'])])

    def create_rule(self,token,class_id,*,rule,command_id,_template_id=None):
        self._require_legacy_points()
        rule=normalize_rule(rule);request=dict(class_id=class_id,rule=rule,template_id=_template_id)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');cl=self._class(c,actor,class_id,active=True)
            prior=self._prior(c,actor,command_id,'points_rule_create',request)
            if prior:return prior
            self._validate_rule_scope(c,cl,rule);self._policy(c,cl);seq=max((p['created_seq'] for _,p in self._objects(c,'point_rule',class_id)),default=0)+1
            p=dict(type='point_rule',class_id=class_id,owner_id=actor.id,rule=rule,status='active',created_seq=seq,created_at=self._now(),updated_at=self._now(),template_id=_template_id)
            ref=self._point_save(c,'point_rule',uuid.uuid4().hex,p);result=self._rule_view(ref,p);self._remember(c,actor,command_id,'points_rule_create',request,result)
            audit(c,actor.id,'points_rule_created',self._now(),class_id=class_id,target_id=ref.id);return result

    def import_template(self,token,class_id,*,template_id,command_id):
        self._require_legacy_points()
        return self.create_rule(token,class_id,rule=template(template_id),command_id=command_id,_template_id=template_id)

    def update_rule(self,token,class_id,rule_id,*,expected_ref,rule,command_id):
        self._require_legacy_points()
        rule=normalize_rule(rule);request=dict(class_id=class_id,rule_id=rule_id,expected_ref=expected_ref,rule=rule)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');cl=self._class(c,actor,class_id,active=True)
            prior=self._prior(c,actor,command_id,'points_rule_update',request)
            if prior:return prior
            ref,p=self._rule_owned(c,class_id,rule_id);self._expected(expected_ref,ref)
            if p['status']!='active':raise AccessError('points_rule_deleted',409)
            self._validate_rule_scope(c,cl,rule);p.update(rule=rule,updated_at=self._now());new=self._point_save(c,'point_rule',ref.id,p);result=self._rule_view(new,p)
            self._remember(c,actor,command_id,'points_rule_update',request,result);audit(c,actor.id,'points_rule_updated',self._now(),class_id=class_id,target_id=ref.id);return result

    def delete_rule(self,token,class_id,rule_id,*,expected_ref,reason,command_id):
        self._require_legacy_points()
        reason=reason_text(reason);request=dict(class_id=class_id,rule_id=rule_id,expected_ref=expected_ref,reason=reason)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');self._class(c,actor,class_id,active=True)
            prior=self._prior(c,actor,command_id,'points_rule_delete',request)
            if prior:return prior
            ref,p=self._rule_owned(c,class_id,rule_id);self._expected(expected_ref,ref)
            p.update(status='deleted',updated_at=self._now(),deletion_reason=reason);new=self._point_save(c,'point_rule',ref.id,p)
            self._cancel_rule_claims(c,class_id,ref.id);self._rebalance_claims(c,class_id)
            result=self._rule_view(new,p);self._remember(c,actor,command_id,'points_rule_delete',request,result);audit(c,actor.id,'points_rule_deleted',self._now(),class_id=class_id,target_id=ref.id);return result

    def _manual_rule(self,c,cid,raw):
        try:ref=ArtifactRef.from_dict(raw)
        except ValueError:raise AccessError('invalid_points_rule_ref') from None
        if ref.kind!='point_rule':raise AccessError('invalid_points_rule_ref')
        current,p=self._rule_owned(c,cid,ref.id);self._expected(raw,current)
        if p['status']!='active':raise AccessError('points_rule_deleted',409)
        return ref
