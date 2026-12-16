"""Teacher-owned reward revisions and derived stock; no cash or cloud service."""
import uuid
from copy import deepcopy
from .identity import AccessError,audit
from .questions import _text
from .points_common import signed_integer,timestamp,reason_text

REWARD_FIELDS=frozenset(('name','description','cost','stock','per_student_limit','starts_at','ends_at','requires_approval','request_ttl_seconds','fulfillment_ttl_seconds','fulfillment_instructions'))
HOLDS=frozenset(('pending','approved','funds_review_required'))
MANUAL_REWARD_FIELDS=frozenset(('name','cost','stock','per_student_limit'))
MANUAL_REWARD_DEFAULTS=dict(description='',fulfillment_instructions='',starts_at=None,ends_at=None,
    requires_approval=False,request_ttl_seconds=86400,fulfillment_ttl_seconds=1209600)

def normalize_reward(raw):
    if not isinstance(raw,dict) or set(raw)!=REWARD_FIELDS:raise AccessError('invalid_points_reward')
    r=deepcopy(raw)
    if not _text(r['name'],200) or not r['name'].strip():raise AccessError('points_reward_name_required')
    r['name']=r['name'].strip()
    for k in ('description','fulfillment_instructions'):
        if not isinstance(r[k],str) or len(r[k])>2000:raise AccessError('invalid_points_reward_text')
    for k in ('cost','stock','per_student_limit','request_ttl_seconds','fulfillment_ttl_seconds'):
        if r[k] is None and k in ('stock','per_student_limit'):continue
        signed_integer(r[k])
        if r[k]<0 or k.endswith('_ttl_seconds') and r[k]==0:raise AccessError('invalid_points_reward_integer')
    if type(r['requires_approval']) is not bool:raise AccessError('invalid_points_reward_approval')
    for k in ('starts_at','ends_at'):
        if r[k] is not None:timestamp(r[k])
    if r['starts_at'] is not None and r['ends_at'] is not None and r['starts_at']>=r['ends_at']:raise AccessError('invalid_points_reward_period')
    return r

def normalize_manual_reward(raw):
    if not isinstance(raw,dict) or set(raw)!=MANUAL_REWARD_FIELDS:raise AccessError('invalid_points_reward')
    values=normalize_reward({**MANUAL_REWARD_DEFAULTS,**raw})
    return {k:values[k] for k in MANUAL_REWARD_FIELDS}

class PointsRewards:
    def _reward_owned(self,c,cid,rid):
        ref,p=self._current(c,'point_reward',rid)
        if p['class_id']!=cid:raise AccessError('not_found',404)
        return ref,p

    def _stock_occupied(self,c,cid,rid):
        return sum(1 for _,p in self._objects(c,'point_redemption',cid) if p['reward_ref']['id']==rid and
                   (p['status'] in HOLDS or p['status']=='fulfilled' or p['status']=='refunded' and not p['restock']))

    def _personal_reward_usage(self,c,cid,rid,sid):
        return sum(1 for _,p in self._objects(c,'point_redemption',cid) if p['reward_ref']['id']==rid and p['student_id']==sid and p['status'] in HOLDS|{'fulfilled','refunded'})

    def _reward_view(self,c,ref,p):
        occupied=self._stock_occupied(c,p['class_id'],ref.id);stock=p['reward']['stock']
        return dict(id=ref.id,reward_ref=ref.to_dict(),status=p['status'],reward=deepcopy(p['reward']),occupied_stock=occupied,
                    available_stock=None if stock is None else max(0,stock-occupied),stock_basis='total_capacity',refunded_usage='fulfilled_lifetime_count')

    def rewards(self,token,class_id):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token);self._class(c,actor,class_id,active=True);self._maintain_redemptions(c,class_id)
            return dict(items=[self._reward_view(c,r,p) for r,p in self._objects(c,'point_reward',class_id) if p['status']=='active'])

    def create_reward(self,token,class_id,*,reward,command_id):
        reward=normalize_manual_reward(reward) if self.manual_only else normalize_reward(reward)
        request=dict(class_id=class_id,reward=reward)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');cl=self._class(c,actor,class_id,active=True)
            self._maintain_redemptions(c,class_id)
            prior=self._prior(c,actor,command_id,'points_reward_create',request)
            if prior:return prior
            self._policy(c,cl)
            values={**MANUAL_REWARD_DEFAULTS,**reward} if self.manual_only else reward
            p=dict(type='point_reward',class_id=class_id,owner_id=actor.id,reward=values,status='active',created_at=self._now(),updated_at=self._now())
            ref=self._point_save(c,'point_reward',uuid.uuid4().hex,p);result=self._reward_view(c,ref,p)
            self._remember(c,actor,command_id,'points_reward_create',request,result);audit(c,actor.id,'points_reward_created',self._now(),class_id=class_id,target_id=ref.id);return result

    def update_reward(self,token,class_id,reward_id,*,expected_ref,reward,command_id):
        reward=normalize_manual_reward(reward) if self.manual_only else normalize_reward(reward)
        request=dict(class_id=class_id,reward_id=reward_id,expected_ref=expected_ref,reward=reward)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');self._class(c,actor,class_id,active=True)
            self._maintain_redemptions(c,class_id)
            prior=self._prior(c,actor,command_id,'points_reward_update',request)
            if prior:return prior
            ref,p=self._reward_owned(c,class_id,reward_id);self._expected(expected_ref,ref)
            if p['status']!='active':raise AccessError('points_reward_deleted',409)
            values={**p['reward'],**reward} if self.manual_only else reward
            p.update(reward=values,updated_at=self._now());new=self._point_save(c,'point_reward',ref.id,p);result=self._reward_view(c,new,p)
            self._remember(c,actor,command_id,'points_reward_update',request,result);audit(c,actor.id,'points_reward_updated',self._now(),class_id=class_id,target_id=ref.id);return result

    def delete_reward(self,token,class_id,reward_id,*,expected_ref,reason,command_id):
        reason=reason_text(reason);request=dict(class_id=class_id,reward_id=reward_id,expected_ref=expected_ref,reason=reason)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');self._class(c,actor,class_id,active=True)
            self._maintain_redemptions(c,class_id)
            prior=self._prior(c,actor,command_id,'points_reward_delete',request)
            if prior:return prior
            ref,p=self._reward_owned(c,class_id,reward_id);self._expected(expected_ref,ref)
            if p['status']!='active':raise AccessError('points_reward_deleted',409)
            p.update(status='deleted',deletion_reason=reason,updated_at=self._now());new=self._point_save(c,'point_reward',ref.id,p)
            # The simplified catalog deletion only stops new requests. Its
            # existing reservations retain their prices, terms and deadlines.
            if not self.manual_only:
                for rr,q in self._objects(c,'point_redemption',class_id):
                    if q['reward_ref']['id']==ref.id and q['status']=='pending':self._redemption_change(c,rr,q,'cancelled',actor.id,'reward_deleted')
            result=self._reward_view(c,new,p);self._remember(c,actor,command_id,'points_reward_delete',request,result)
            audit(c,actor.id,'points_reward_deleted',self._now(),class_id=class_id,target_id=ref.id);return result
