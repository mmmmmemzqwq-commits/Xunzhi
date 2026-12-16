"""Atomic reservations, explicit fulfillment/refunds and deterministic shortfalls."""
import uuid
from copy import deepcopy
from .identity import AccessError,audit
from .points_common import MAX_INTEGER,timestamp,reason_text
from .points_rewards import HOLDS

class PointsRedemptions:
    def _redemption_view(self,ref,p):
        keys=('class_id','student_id','reward_ref','reward_name','cost','status','sequence','created_at','approved_at','expires_at',
              'fulfillment_instructions','fulfilled_at','refunded_at','restock','negative_allowance','decision_reason','entry_ref','refund_entry_ref')
        return dict(id=ref.id,redemption_ref=ref.to_dict(),**{k:deepcopy(p[k]) for k in keys if k in p})

    def _redemption_owned(self,c,cid,rid):
        ref,p=self._current(c,'point_redemption',rid)
        if p['class_id']!=cid:raise AccessError('not_found',404)
        return ref,p

    def _redemption_change(self,c,ref,p,status,actor,reason,**changes):
        p.update(status=status,last_actor_id=actor,decision_reason=reason,updated_at=self._now(),**changes)
        new=self._point_save(c,'point_redemption',ref.id,p)
        audit(c,actor,'points_redemption_'+status,self._now(),class_id=p['class_id'],target_id=ref.id)
        return new,p

    def _student_redemptions(self,c,cid,sid):
        return sorted(((r,p) for r,p in self._objects(c,'point_redemption',cid) if p['student_id']==sid),key=lambda x:x[1]['sequence'])

    def _expire_redemptions(self,c,cid,sid=None):
        for ref,p in self._objects(c,'point_redemption',cid):
            if (sid is None or p['student_id']==sid) and p['status'] in HOLDS and self._now()>=p['expires_at']:
                self._redemption_change(c,ref,p,'expired',None,'original_deadline_elapsed',expired_at=self._now())

    def _reconcile_redemptions(self,c,cid,sid):
        self._expire_redemptions(c,cid,sid);balance=max(0,self._balance(c,cid,sid));rows=self._student_redemptions(c,cid,sid)
        frozen=sum(p['cost'] for _,p in rows if p['status'] in HOLDS)
        for ref,p in reversed(rows):
            if frozen<=balance:break
            if p['status']=='pending':
                self._redemption_change(c,ref,p,'cancelled',None,'balance_shortfall_latest_pending');frozen-=p['cost']
        committed=0
        for ref,p in self._student_redemptions(c,cid,sid):
            if p['status'] in ('approved','funds_review_required'):
                committed+=p['cost']
                if committed>balance and p['status']=='approved':self._redemption_change(c,ref,p,'funds_review_required',None,'balance_shortfall_original_deadline_retained')

    def _maintain_redemptions(self,c,cid):
        self._expire_redemptions(c,cid)
        for sid in sorted({p['student_id'] for _,p in self._objects(c,'point_redemption',cid) if p['status'] in HOLDS}):self._reconcile_redemptions(c,cid,sid)

    def _commitment_covered(self,c,cid,sid,rid):
        committed=0
        for ref,p in self._student_redemptions(c,cid,sid):
            if p['status'] in ('approved','funds_review_required'):committed+=p['cost']
            if ref.id==rid:return committed<=max(0,self._balance(c,cid,sid))
        return False

    def redemptions(self,token,class_id,*,student_id=None):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token);self._class(c,actor,class_id)
            if actor.role=='student':
                if student_id is not None and student_id!=actor.id:raise AccessError('not_found',404)
                student_id=actor.id
            self._maintain_redemptions(c,class_id)
            rows=[(r,p) for r,p in self._objects(c,'point_redemption',class_id) if student_id is None or p['student_id']==student_id]
            return dict(items=[self._redemption_view(r,p) for r,p in sorted(rows,key=lambda x:x[1]['sequence'],reverse=True)])

    def request_reward(self,token,class_id,reward_id,*,expected_ref,command_id):
        request=dict(class_id=class_id,reward_id=reward_id,expected_ref=expected_ref)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='student');cl=self._class(c,actor,class_id,active=True)
            self._maintain_redemptions(c,class_id)
            prior=self._prior(c,actor,command_id,'points_reward_request',request)
            if prior:return prior
            member=self._target(c,cl,actor.id);ref,p=self._reward_owned(c,class_id,reward_id);self._expected(expected_ref,ref);r=p['reward'];now=self._now()
            if p['status']!='active' or r['starts_at'] is not None and now<r['starts_at'] or r['ends_at'] is not None and now>=r['ends_at']:raise AccessError('points_reward_unavailable',409)
            if r['stock'] is not None and self._stock_occupied(c,class_id,ref.id)>=r['stock']:raise AccessError('points_reward_stock_exhausted',409)
            if r['per_student_limit'] is not None and self._personal_reward_usage(c,class_id,ref.id,actor.id)>=r['per_student_limit']:raise AccessError('points_reward_personal_limit',409)
            balance=self._balance(c,class_id,actor.id);frozen=sum(q['cost'] for _,q in self._student_redemptions(c,class_id,actor.id) if q['status'] in HOLDS)
            if balance<0 or balance-frozen<r['cost']:raise AccessError('points_insufficient_available',409)
            status='pending' if r['requires_approval'] else 'approved';expires=timestamp(now+r['request_ttl_seconds' if status=='pending' else 'fulfillment_ttl_seconds'])
            sequence=max((q['sequence'] for _,q in self._objects(c,'point_redemption',class_id)),default=0)+1
            payload=dict(type='point_redemption',class_id=class_id,owner_id=cl['owner_id'],student_id=actor.id,membership_version=member['version'],
                reward_ref=ref.to_dict(),reward_name=r['name'],cost=r['cost'],status=status,sequence=sequence,created_at=now,updated_at=now,expires_at=expires,
                approved_at=now if status=='approved' else None,request_ttl_seconds=r['request_ttl_seconds'],fulfillment_ttl_seconds=r['fulfillment_ttl_seconds'],
                fulfillment_instructions=r['fulfillment_instructions'])
            new=self._point_save(c,'point_redemption',uuid.uuid4().hex,payload);result=self._redemption_view(new,payload)
            self._remember(c,actor,command_id,'points_reward_request',request,result);audit(c,actor.id,'points_redemption_requested',now,class_id=class_id,target_id=new.id);return result

    def approve_redemption(self,token,class_id,redemption_id,*,expected_ref,command_id):
        request=dict(class_id=class_id,redemption_id=redemption_id,expected_ref=expected_ref)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');cl=self._class(c,actor,class_id)
            self._maintain_redemptions(c,class_id)
            prior=self._prior(c,actor,command_id,'points_redemption_approve',request)
            if prior:return prior
            ref,p=self._redemption_owned(c,class_id,redemption_id);self._expected(expected_ref,ref)
            if p['status']=='pending':
                member=self._target(c,cl,p['student_id'])
                if member['version']!=p['membership_version']:raise AccessError('points_binding_changed',409)
                expires=timestamp(self._now()+p['fulfillment_ttl_seconds']);changes=dict(approved_at=self._now(),expires_at=expires)
            elif p['status']=='funds_review_required':
                if not self._commitment_covered(c,class_id,p['student_id'],ref.id):raise AccessError('points_insufficient_commitment',409)
                changes={}
            else:raise AccessError('points_redemption_not_approvable',409)
            new,p=self._redemption_change(c,ref,p,'approved',actor.id,'teacher_explicit_approval',**changes);result=self._redemption_view(new,p)
            self._remember(c,actor,command_id,'points_redemption_approve',request,result);return result

    def _redemption_entry(self,c,ref,p,actor,*,refund,reason):
        delta=p['cost'] if refund else -p['cost']
        if abs(self._balance(c,p['class_id'],p['student_id'])+delta)>MAX_INTEGER:raise AccessError('points_integer_overflow',409)
        sequence=max((q['sequence'] for _,q in self._entries(c,p['class_id'])),default=0)+1;now=self._now()
        payload=dict(type='point_entry',class_id=p['class_id'],student_id=p['student_id'],membership_version=p['membership_version'],actor_id=actor.id,
            redemption_ref=ref.to_dict(),signed_delta=delta,contribution_delta=0,category='redemption_refund' if refund else 'redemption_fulfillment',
            sequence=sequence,reason=reason,occurred_at=now,period_at=now)
        if refund:payload['refunds_entry_ref']=p['entry_ref']
        return self._point_save(c,'point_entry',('refund-' if refund else 'redeem-')+ref.id,payload)

    def fulfill_redemption(self,token,class_id,redemption_id,*,expected_ref,reason,command_id,allow_negative=False):
        reason=reason_text(reason)
        if type(allow_negative) is not bool:raise AccessError('points_explicit_negative_choice_required')
        request=dict(class_id=class_id,redemption_id=redemption_id,expected_ref=expected_ref,reason=reason,allow_negative=allow_negative)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');self._class(c,actor,class_id)
            self._maintain_redemptions(c,class_id)
            prior=self._prior(c,actor,command_id,'points_redemption_fulfill',request)
            if prior:return prior
            ref,p=self._redemption_owned(c,class_id,redemption_id);self._expected(expected_ref,ref)
            if p['status'] not in ('approved','funds_review_required'):raise AccessError('points_redemption_not_fulfillable',409)
            if not allow_negative and (p['status']=='funds_review_required' or not self._commitment_covered(c,class_id,p['student_id'],ref.id)):raise AccessError('points_explicit_shortfall_resolution_required',409)
            entry=self._redemption_entry(c,ref,p,actor,refund=False,reason=reason)
            new,p=self._redemption_change(c,ref,p,'fulfilled',actor.id,reason,fulfilled_at=self._now(),entry_ref=entry.to_dict(),negative_allowance=allow_negative)
            self._reconcile_redemptions(c,class_id,p['student_id']);result=self._redemption_view(new,p);self._remember(c,actor,command_id,'points_redemption_fulfill',request,result);return result

    def cancel_redemption(self,token,class_id,redemption_id,*,expected_ref,reason,command_id,reject=False):
        reason=reason_text(reason)
        if type(reject) is not bool:raise AccessError('invalid_points_rejection')
        request=dict(class_id=class_id,redemption_id=redemption_id,expected_ref=expected_ref,reason=reason,reject=reject)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token);self._class(c,actor,class_id)
            self._maintain_redemptions(c,class_id)
            prior=self._prior(c,actor,command_id,'points_redemption_cancel',request)
            if prior:return prior
            ref,p=self._redemption_owned(c,class_id,redemption_id)
            if actor.role=='student' and (actor.id!=p['student_id'] or reject):raise AccessError('not_found',404)
            self._expected(expected_ref,ref)
            if p['status'] not in HOLDS or reject and p['status']!='pending':raise AccessError('points_redemption_not_cancellable',409)
            new,p=self._redemption_change(c,ref,p,'rejected' if reject else 'cancelled',actor.id,reason)
            self._reconcile_redemptions(c,class_id,p['student_id']);result=self._redemption_view(new,p);self._remember(c,actor,command_id,'points_redemption_cancel',request,result);return result

    def refund_redemption(self,token,class_id,redemption_id,*,expected_ref,reason,restock,command_id):
        reason=reason_text(reason)
        if type(restock) is not bool:raise AccessError('points_explicit_restock_choice_required')
        request=dict(class_id=class_id,redemption_id=redemption_id,expected_ref=expected_ref,reason=reason,restock=restock)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');self._class(c,actor,class_id)
            self._maintain_redemptions(c,class_id)
            prior=self._prior(c,actor,command_id,'points_redemption_refund',request)
            if prior:return prior
            ref,p=self._redemption_owned(c,class_id,redemption_id);self._expected(expected_ref,ref)
            if p['status']!='fulfilled':raise AccessError('points_redemption_not_refundable',409)
            entry=self._redemption_entry(c,ref,p,actor,refund=True,reason=reason)
            new,p=self._redemption_change(c,ref,p,'refunded',actor.id,reason,refunded_at=self._now(),restock=restock,refund_entry_ref=entry.to_dict())
            self._reconcile_redemptions(c,class_id,p['student_id']);result=self._redemption_view(new,p);self._remember(c,actor,command_id,'points_redemption_refund',request,result);return result
