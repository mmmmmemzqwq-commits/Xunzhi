"""Append-only teacher adjustments, isolated balances and current class rankings."""
import uuid
from copy import deepcopy
from .identity import AccessError,audit
from .models import ArtifactRef,identifier
from .questions import _text
from .points_common import signed_integer,timestamp,reason_text,MAX_INTEGER


class PointsLedger:
    def _entries(self,c,cid,sid=None):
        return [(r,p) for r,p in self._objects(c,'point_entry',cid) if sid is None or p['student_id']==sid]

    def _exact_total(self,value,*,contribution=False):
        if type(value) is not int or abs(value)>MAX_INTEGER:
            raise AccessError('points_contribution_overflow' if contribution else 'points_integer_overflow',409)
        return value

    def _balance(self,c,cid,sid):
        return self._exact_total(sum(p['signed_delta'] for _,p in self._entries(c,cid,sid)))

    def _entry_capacity_reason(self,c,cid,sid,delta,contribution,period_at):
        rows=self._entries(c,cid,sid)
        if abs(sum(p['signed_delta'] for _,p in rows)+delta)>MAX_INTEGER:return 'balance_representation_limit'
        # A fixed or natural [start,end) period cannot separate equal timestamps.
        # Every selectable interval is a difference of two grouped prefixes;
        # their full range bounds BOTH positive and negative contiguous sums.
        groups={}
        for _,p in rows:groups[p['period_at']]=groups.get(p['period_at'],0)+p['contribution_delta']
        groups[period_at]=groups.get(period_at,0)+contribution
        prefix=low=high=0
        for when in sorted(groups):
            prefix+=groups[when];low=min(low,prefix);high=max(high,prefix)
            if high-low>MAX_INTEGER:return 'contribution_representation_limit'
        return None

    def _require_entry_capacity(self,c,p):
        reason=self._entry_capacity_reason(c,p['class_id'],p['student_id'],p['signed_delta'],p['contribution_delta'],p['period_at'])
        if reason:raise AccessError('points_integer_overflow' if reason=='balance_representation_limit' else 'points_contribution_overflow',409)

    def _reserved(self,c,cid,sid):
        self._reconcile_redemptions(c,cid,sid)
        return sum(p['cost'] for _,p in self._objects(c,'point_redemption',cid) if p['student_id']==sid and p['status'] in ('pending','approved','funds_review_required'))

    def _write_batch(self,c,actor,cl,targets,delta,reason,period_at,*,batch_id=None,reverses=None,original_entries=None,rule_ref=None):
        for sid in targets:
            self._require_entry_capacity(c,dict(class_id=cl['id'],student_id=sid,signed_delta=delta,contribution_delta=delta,period_at=period_at))
        self._policy(c,cl);self._ensure_roster(c,cl)
        bid=batch_id or uuid.uuid4().hex;category='teacher_reversal' if reverses else 'teacher_adjustment';now=self._now()
        payload=dict(type='point_adjustment',class_id=cl['id'],actor_id=actor.id,student_ids=sorted(targets),signed_delta=delta,reason=reason,
            occurred_at=now,period_at=period_at,category=category,reverses_ref=reverses.to_dict() if reverses else None)
        if rule_ref:payload['manual_rule_ref']=rule_ref.to_dict()
        batch=self._point_save(c,'point_adjustment',bid,payload)
        sequence=max((p['sequence'] for _,p in self._entries(c,cl['id'])),default=0);receipt=[]
        for sid,member in sorted(targets.items()):
            sequence+=1
            row=dict(type='point_entry',class_id=cl['id'],student_id=sid,membership_version=member['version'],actor_id=actor.id,
                adjustment_ref=batch.to_dict(),signed_delta=delta,contribution_delta=delta,category=category,sequence=sequence,
                reason=reason,occurred_at=now,period_at=period_at)
            if original_entries:row['reverses_entry_ref']=original_entries[sid].to_dict()
            if rule_ref:row['manual_rule_ref']=rule_ref.to_dict()
            ref=self._point_save(c,'point_entry',bid+'-'+sid,row);receipt.append(dict(student_id=sid,entry_ref=ref.to_dict(),signed_delta=delta,sequence=sequence))
            if hasattr(self,'_reconcile_redemptions'):self._reconcile_redemptions(c,cl['id'],sid)
        audit(c,actor.id,'points_adjustment_reversed' if reverses else 'points_manually_adjusted',now,class_id=cl['id'],target_id=bid)
        return dict(adjustment_ref=batch.to_dict(),entries=receipt)

    def adjust(self,token,class_id,*,student_ids,signed_delta,command_id,reason=None,period_at=None,rule_ref=None):
        signed_integer(signed_delta)
        if self.manual_only:
            if period_at is not None or rule_ref is not None:self._require_legacy_points()
            if not signed_delta:raise AccessError('points_nonzero_adjustment_required')
            reason='' if reason is None else reason
            if not _text(reason,2000,empty=True):raise AccessError('invalid_points_note')
            reason=reason.strip()
        else:reason=reason_text(reason)
        if period_at is not None:timestamp(period_at)
        if not isinstance(student_ids,list) or not 1<=len(student_ids)<=(1 if self.manual_only else 256) or not all(isinstance(s,str) for s in student_ids) or len(student_ids)!=len(set(student_ids)):
            raise AccessError('explicit_points_targets_required')
        request=dict(class_id=class_id,student_ids=sorted(student_ids),signed_delta=signed_delta,reason=reason,period_at=period_at)
        if rule_ref is not None:request['rule_ref']=rule_ref
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');cl=self._class(c,actor,class_id,active=self.manual_only)
            prior=self._prior(c,actor,command_id,'points_adjust',request)
            if prior:return prior
            when=self._now() if period_at is None else timestamp(period_at)
            if when>self._now():raise AccessError('points_period_in_future')
            targets={sid:self._target(c,cl,sid,history=not self.manual_only) for sid in student_ids}
            selected=self._manual_rule(c,class_id,rule_ref) if rule_ref is not None else None
            result=self._write_batch(c,actor,cl,targets,signed_delta,reason,when,rule_ref=selected)
            self._remember(c,actor,command_id,'points_adjust',request,result);return result

    def reverse(self,token,class_id,adjustment_id,*,expected_ref,reason,command_id):
        self._require_legacy_points()
        reason=reason_text(reason)
        try:identifier(adjustment_id)
        except ValueError:raise AccessError('invalid_points_adjustment') from None
        request=dict(class_id=class_id,adjustment_id=adjustment_id,expected_ref=expected_ref,reason=reason)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');cl=self._class(c,actor,class_id)
            prior=self._prior(c,actor,command_id,'points_reverse',request)
            if prior:return prior
            ref,p=self._current(c,'point_adjustment',adjustment_id)
            if p.get('class_id')!=class_id:raise AccessError('not_found',404)
            self._expected(expected_ref,ref)
            if p['category']!='teacher_adjustment':raise AccessError('points_not_manual_adjustment')
            undo_id='undo-'+adjustment_id
            if c.execute("SELECT 1 FROM ict_objects WHERE kind='point_adjustment' AND object_id=?",(undo_id,)).fetchone():raise AccessError('points_already_reversed',409)
            targets={sid:self._target(c,cl,sid,history=True) for sid in p['student_ids']}
            originals={row['student_id']:r for r,row in self._entries(c,class_id) if row.get('adjustment_ref')==ref.to_dict()}
            if set(originals)!=set(targets):raise AccessError('points_ledger_inconsistent',409)
            result=self._write_batch(c,actor,cl,targets,-p['signed_delta'],reason,p['period_at'],batch_id=undo_id,reverses=ref,original_entries=originals)
            self._remember(c,actor,command_id,'points_reverse',request,result);return result

    def wallet(self,token,class_id,student_id):
        with self.store._connection(True) as c:
            self._account_context(c,token,class_id,student_id);self._drain_account(c,class_id,student_id);balance=self._balance(c,class_id,student_id);frozen=self._reserved(c,class_id,student_id)
            return dict(class_id=class_id,student_id=student_id,balance=balance,frozen=frozen,available=max(0,balance-frozen),currency='class_points',is_cash=False)

    def ledger(self,token,class_id,student_id,*,before=None,limit=50):
        if type(limit) is not int or not 1<=limit<=100 or before is not None and (type(before) is not int or before<1):raise AccessError('invalid_points_page')
        with self.store._connection(True) as c:
            self._account_context(c,token,class_id,student_id)
            self._reconcile_redemptions(c,class_id,student_id)
            rows=sorted(((r,p) for r,p in self._entries(c,class_id,student_id) if before is None or p['sequence']<before),key=lambda v:v[1]['sequence'],reverse=True)
            keys=('signed_delta','contribution_delta','category','sequence','reason','occurred_at','period_at','adjustment_ref','reverses_entry_ref','redemption_ref','refunds_entry_ref')
            items=[dict(entry_ref=r.to_dict(),**{k:deepcopy(p[k]) for k in keys if k in p}) for r,p in rows[:limit]]
            return dict(items=items,next_before=items[-1]['sequence'] if len(rows)>limit else None)

    def leaderboard(self,token,class_id):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token);cl=self._class(c,actor,class_id,active=True)
            if self.manual_only:
                if actor.role=='student' and any(not p['settings']['show_to_students'] for _,p in self._objects(c,'point_policy',class_id)):
                    raise AccessError('points_board_hidden',403)
                return self._balance_board(c,class_id)
            ref,policy=self._policy(c,cl)
            self._maintain_redemptions(c,class_id)
            if actor.role=='student' and not policy['settings']['show_to_students']:raise AccessError('points_board_hidden',403)
            self._ensure_roster(c,cl);period=self._period(policy['settings']);members=self._members(c,class_id);scores={m['student_id']:0 for m in members}
            for _,row in self._entries(c,class_id):
                if row['student_id'] in scores and period['starts_at']<=row['period_at'] and (period['ends_at'] is None or row['period_at']<period['ends_at']):scores[row['student_id']]+=row['contribution_delta']
            items=[];previous=None;rank=0
            for i,m in enumerate(sorted(members,key=lambda m:(-scores[m['student_id']],m['student_id'])),1):
                score=self._exact_total(scores[m['student_id']],contribution=True)
                if score!=previous:rank=i
                items.append(dict(student_id=m['student_id'],display_name=m['display_name'],contribution=score,rank=rank));previous=score
            return dict(class_id=class_id,policy_ref=ref.to_dict(),period=period,items=items,updated_at=self._now(),method='class_points_not_academic_mastery')

    def _balance_board(self,c,cid):
        members=self._members(c,cid);balances={m['student_id']:0 for m in members}
        for _,row in self._entries(c,cid):
            if row['student_id'] in balances:balances[row['student_id']]+=row['signed_delta']
        items=[];previous=None;rank=0
        for i,m in enumerate(sorted(members,key=lambda m:(-balances[m['student_id']],m['student_id'])),1):
            balance=self._exact_total(balances[m['student_id']])
            if balance!=previous:rank=i
            items.append(dict(student_id=m['student_id'],display_name=m['display_name'],balance=balance,rank=rank));previous=balance
        return dict(class_id=cid,items=items,updated_at=self._now(),method='current_class_balance')

    def adjustment_log(self,token,class_id,*,student_id=None,before=None,limit=50):
        if type(limit) is not int or not 1<=limit<=100 or before is not None and (type(before) is not int or before<1):raise AccessError('invalid_points_page')
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');cl=self._class(c,actor,class_id)
            if student_id is not None:self._target(c,cl,student_id,history=True)
            names=dict(c.execute('''SELECT m.student_id,a.display_name FROM ict_memberships m
                JOIN ict_accounts a ON a.id=m.student_id WHERE m.class_id=?''',(class_id,)).fetchall())
            rows=sorted((p for _,p in self._entries(c,class_id,student_id)
                if p['category'] in ('teacher_adjustment','teacher_reversal') and (before is None or p['sequence']<before)),
                key=lambda p:p['sequence'],reverse=True)
            items=[dict(student_id=p['student_id'],display_name=names.get(p['student_id'],'已离班学生'),
                signed_delta=p['signed_delta'],occurred_at=p['occurred_at'],note=p['reason'],sequence=p['sequence']) for p in rows[:limit]]
            return dict(items=items,next_before=items[-1]['sequence'] if len(rows)>limit else None)
